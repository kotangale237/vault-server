from django.contrib.auth import get_user_model
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from vault_review.models import (
    AuditLogEntry, DiffRecord, DiffRecordDecision, IntegrityCheck, SyncBatch, Tier, TrackedTable, UserProfile,
)
from vault_review import audit_text, binary_files
from vault_review.permissions import ADMIN, role_of


class TierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tier
        fields = ['id', 'name', 'order']


class TrackedTableSerializer(serializers.ModelSerializer):
    tier_name = serializers.CharField(source='tier.name', read_only=True)

    class Meta:
        model = TrackedTable
        fields = [
            'id', 'table_name', 'display_name', 'tier', 'tier_name', 'natural_key_columns', 'ignored_columns',
            'is_active', 'notes', 'created_at', 'updated_at',
        ]


class SyncBatchSerializer(serializers.ModelSerializer):
    uploaded_by = serializers.StringRelatedField()

    class Meta:
        model = SyncBatch
        fields = [
            'id', 'batch_type', 'source_filename', 'uploaded_by', 'uploaded_at', 'status', 'error_message',
            'diff_summary', 'dump_date', 'file_sha256', 'preflight',
        ]


class DiffRecordDecisionSerializer(serializers.ModelSerializer):
    actor = serializers.StringRelatedField()

    class Meta:
        model = DiffRecordDecision
        fields = ['id', 'actor', 'decision', 'note', 'created_at', 'updated_at']


class DiffRecordSerializer(serializers.ModelSerializer):
    tracked_table_name = serializers.SerializerMethodField()
    batch_filename = serializers.CharField(source='batch.source_filename', read_only=True)
    resolved_by = serializers.StringRelatedField()
    decisions = DiffRecordDecisionSerializer(many=True, read_only=True)
    is_disputed = serializers.SerializerMethodField()
    times_seen = serializers.SerializerMethodField()
    changed_fields = serializers.SerializerMethodField()
    old_value = serializers.SerializerMethodField()
    new_value = serializers.SerializerMethodField()

    def _binary_columns(self, obj):
        # One schema lookup per table per request (a list page is usually one table).
        cache = self.context.setdefault('_binary_columns', {})
        name = obj.tracked_table.table_name
        if name not in cache:
            cache[name] = binary_files.binary_columns_of(name)
        return cache[name]

    def get_old_value(self, obj):
        # Files are summarised (type, size, fingerprint); the file itself comes from the file endpoint.
        return binary_files.summarise_row(obj.old_value, self._binary_columns(obj) if obj.old_value else None)

    def get_new_value(self, obj):
        return binary_files.summarise_row(obj.new_value, self._binary_columns(obj) if obj.new_value else None)

    def get_changed_fields(self, obj):
        """For a conflict: the columns whose value differs between the Vault and the upload. A column
        missing on one side and null on the other is not a difference."""
        if obj.change_type != 'conflict':
            return []
        old, new = obj.old_value or {}, obj.new_value or {}
        columns = list(new) + [c for c in old if c not in new]
        return [c for c in columns if old.get(c) != new.get(c)]

    def get_tracked_table_name(self, obj):
        return obj.tracked_table.display_name or obj.tracked_table.table_name

    def get_times_seen(self, obj):
        # Annotated by the list/detail queryset; falls back to a count for a bare instance.
        value = getattr(obj, 'times_seen', None)
        return value if value is not None else obj.sightings.count()

    def get_is_disputed(self, obj):
        decisions = list(obj.decisions.all())
        return len({d.actor_id for d in decisions}) >= 2 and len({d.decision for d in decisions}) > 1

    class Meta:
        model = DiffRecord
        fields = [
            'id', 'batch', 'batch_filename', 'tracked_table', 'tracked_table_name', 'tier_at_diff_time',
            'natural_key', 'change_type', 'old_value', 'new_value', 'status',
            'resolved_by', 'resolved_at', 'resolution_note', 'created_at',
            'decisions', 'is_disputed', 'times_seen', 'changed_fields',
        ]
        read_only_fields = [
            'batch', 'tracked_table', 'tier_at_diff_time', 'natural_key',
            'change_type', 'old_value', 'new_value', 'created_at',
        ]


class AuditLogEntrySerializer(serializers.ModelSerializer):
    actor = serializers.StringRelatedField()
    actor_name = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()
    severity = serializers.SerializerMethodField()

    class Meta:
        model = AuditLogEntry
        fields = [
            'id', 'timestamp', 'actor', 'actor_name', 'action', 'category', 'severity', 'summary',
            'batch', 'diff_record', 'details',
        ]

    def get_actor_name(self, obj):
        if obj.actor is None:
            return 'Vault'
        profile = getattr(obj.actor, 'profile', None)
        return (profile.full_name if profile else '') or obj.actor.username

    def get_summary(self, obj):
        return audit_text.describe(obj)

    def get_category(self, obj):
        return audit_text.category_of(obj.action)

    def get_severity(self, obj):
        return audit_text.severity_of(obj.action)


class IntegrityCheckSerializer(serializers.ModelSerializer):
    triggered_by = serializers.StringRelatedField()

    class Meta:
        model = IntegrityCheck
        fields = ['id', 'started_at', 'finished_at', 'triggered_by', 'status', 'tables_checked', 'rows_checked', 'details']


class UserSerializer(serializers.ModelSerializer):
    """A person's account: username, full name, role, password.

    full_name/role live on UserProfile, so they're declared write-only here and
    added to the output by hand (a superuser made with `createsuperuser` has no
    profile yet and must still list cleanly)."""

    full_name = serializers.CharField(max_length=200, write_only=True)
    role = serializers.ChoiceField(choices=UserProfile.ROLE_CHOICES, write_only=True)
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)

    class Meta:
        model = get_user_model()
        fields = ['id', 'username', 'full_name', 'role', 'is_active', 'password', 'last_login', 'date_joined']
        read_only_fields = ['last_login', 'date_joined']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        profile = getattr(instance, 'profile', None)
        data['full_name'] = profile.full_name if profile else ''
        data['role'] = role_of(instance) if instance.is_active else (profile.role if profile else None)
        data['must_change_password'] = bool(profile and profile.must_change_password)
        return data

    def validate_password(self, value):
        try:
            password_validation.validate_password(value, user=self.instance)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value

    def validate_username(self, value):
        value = value.strip()
        # Names that differ only in capitals would look like the same person in the audit log.
        clash = get_user_model().objects.filter(username__iexact=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError('That username is already taken (usernames are not case-sensitive).')
        return value

    def validate(self, attrs):
        if self.instance is None:
            if not attrs.get('password'):
                raise serializers.ValidationError({'password': 'A password is required.'})
            return attrs

        request = self.context.get('request')
        new_role = attrs.get('role', role_of(self.instance))
        new_active = attrs.get('is_active', self.instance.is_active)
        if request and self.instance.pk == request.user.pk:
            if new_role != role_of(self.instance) or not new_active:
                raise serializers.ValidationError(
                    'You cannot change your own role or deactivate yourself. Ask another admin.'
                )
        if role_of(self.instance) == ADMIN and (new_role != ADMIN or not new_active):
            others = UserProfile.objects.filter(
                role=ADMIN, user__is_active=True,
            ).exclude(user=self.instance).exists()
            if not others:
                raise serializers.ValidationError('There must always be at least one active admin.')
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        full_name = validated_data.pop('full_name')
        role = validated_data.pop('role')
        password = validated_data.pop('password')
        user = get_user_model()(**validated_data)
        user.set_password(password)
        user.save()
        # The admin chose this password, so it is only temporary: the person picks their own at first sign-in.
        UserProfile.objects.create(user=user, full_name=full_name, role=role, must_change_password=True)
        return user

    @transaction.atomic
    def update(self, instance, validated_data):
        full_name = validated_data.pop('full_name', None)
        role = validated_data.pop('role', None)
        password = validated_data.pop('password', None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if password:
            instance.set_password(password)
        instance.save()
        request = self.context.get('request')
        temporary = bool(password) and not (request and request.user.pk == instance.pk)
        if full_name is not None or role is not None or temporary:
            # Edit the profile object already attached to `instance` (not a fresh
            # copy), otherwise the response would show its stale cached values.
            profile = getattr(instance, 'profile', None) or UserProfile(
                user=instance, full_name=instance.username, role=role_of(instance),
            )
            if full_name is not None:
                profile.full_name = full_name
            if role is not None:
                profile.role = role
            if temporary:
                profile.must_change_password = True  # an admin knows this password, so it must be replaced
            profile.save()
        return instance
