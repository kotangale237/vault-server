"""Remember decisions, so the same difference isn't asked about every upload.

A difference is the pair (what the Vault holds, what the upload holds) for one
row. If a reviewer already decided to leave that exact pair as it is --
Retain a row Fusion deleted, or Reject (breach) a value or row Fusion still
disagrees about -- the next upload showing the identical pair has nothing new
to decide. It's counted and listed under "Known differences" instead of being
queued again.

It only ever matches an *identical* pair. If Fusion's value changes again, or
the Vault's own row changes, the fingerprint differs and it's reviewed afresh.
Decisions that change the baseline (accept, remove) need no memory: after they
apply, the two sides agree and no difference is produced.

The same fingerprints deal with unreviewed leftovers:
  * identical to a still-pending item from an earlier upload -> carried over
    (kept, with any votes already cast, instead of duplicated);
  * same row, but the state moved on -> the old item is superseded;
  * no longer different at all -> the old item is superseded.

Fingerprints are HMACs under INTEGRITY_KEY, like the integrity ledger. They
decide what is *not shown for review*, so they must not be forgeable by
someone who can only write to the database.
"""
import hashlib
import hmac
import json
from dataclasses import dataclass, field

from django.conf import settings

from .integrity import row_digest
from .models import DiffRecord, DiffSighting

ABSENT = 'absent'
BULK_CHUNK = 1000


def _sign(message):
    return hmac.new(settings.INTEGRITY_KEY.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).hexdigest()


def _canonical_key(natural_key):
    return json.dumps(natural_key, sort_keys=True, separators=(',', ':'), default=str)


def state_fingerprint(table_name, row, ignored_columns):
    """Fingerprint of one side of a difference, over the same columns the diff
    engine compares: ignored columns left out, NULL and absent treated alike."""
    if row is None:
        return ABSENT
    kept = {k: v for k, v in row.items() if k not in ignored_columns}
    return row_digest(table_name, kept)


def row_key_hash(table_id, natural_key):
    return _sign(f'row|{table_id}|{_canonical_key(natural_key)}')


def pair_hash(table_id, natural_key, vault_state, incoming_state):
    return _sign(f'pair|{table_id}|{_canonical_key(natural_key)}|{vault_state}|{incoming_state}')


@dataclass
class TableMemory:
    """What the Vault already knows about one tracked table's differences."""

    decided: dict = field(default_factory=dict)          # pair_hash -> record id (retained / rejected)
    pending_by_pair: dict = field(default_factory=dict)  # pair_hash -> record id
    pending_by_row: dict = field(default_factory=dict)   # row_key_hash -> record id
    legacy_pending: set = field(default_factory=set)     # pending items from before fingerprints existed
    seen: set = field(default_factory=set)               # ids matched again in this upload
    superseded: set = field(default_factory=set)
    counts: dict = field(default_factory=lambda: {'new_pending': 0, 'known': 0, 'carried_over': 0, 'superseded': 0})

    @classmethod
    def load(cls, tracked_table):
        memory = cls()
        rows = DiffRecord.objects.filter(
            tracked_table=tracked_table,
            status__in=[DiffRecord.STATUS_PENDING, *DiffRecord.KNOWN_STATUSES],
        ).values_list('id', 'status', 'pair_hash', 'row_key_hash')
        for record_id, status, pair, row_key in rows:
            if not pair:
                # Created before this feature: no fingerprint to match on. The
                # new upload re-describes every current difference, so these
                # are replaced (see finish) rather than duplicated.
                if status == DiffRecord.STATUS_PENDING:
                    memory.legacy_pending.add(record_id)
                continue
            if status == DiffRecord.STATUS_PENDING:
                memory.pending_by_pair[pair] = record_id
                memory.pending_by_row[row_key] = record_id
            else:
                memory.decided[pair] = record_id
        return memory

    def classify(self, table_id, natural_key, vault_row, incoming_row, ignored_columns, table_name):
        """Returns (action, pair, row_key) where action is 'known', 'carried' or 'new'."""
        pair = pair_hash(
            table_id, natural_key,
            state_fingerprint(table_name, vault_row, ignored_columns),
            state_fingerprint(table_name, incoming_row, ignored_columns),
        )
        row_key = row_key_hash(table_id, natural_key)

        if pair in self.decided:
            self.seen.add(self.decided[pair])
            self.counts['known'] += 1
            return 'known', pair, row_key
        if pair in self.pending_by_pair:
            self.seen.add(self.pending_by_pair[pair])
            self.counts['carried_over'] += 1
            return 'carried', pair, row_key

        older = self.pending_by_row.get(row_key)
        if older is not None:
            self.superseded.add(older)  # same row, but the situation has moved on
        self.counts['new_pending'] += 1
        return 'new', pair, row_key

    def finish(self, batch):
        """Write the bookkeeping once the whole table has been looked at."""
        if self.seen:
            DiffSighting.objects.bulk_create(
                [DiffSighting(record_id=record_id, batch=batch) for record_id in self.seen], ignore_conflicts=True,
            )
        # Pending items from earlier uploads that this upload didn't match are
        # stale: the row no longer differs in that way.
        stale = (set(self.pending_by_pair.values()) - self.seen) | self.superseded | self.legacy_pending
        if stale:
            DiffRecord.objects.filter(id__in=stale, status=DiffRecord.STATUS_PENDING).update(
                status=DiffRecord.STATUS_SUPERSEDED, superseded_by=batch,
            )
        self.counts['superseded'] = len(stale)
        return self.counts


def add_counts(total, table_counts):
    for key, value in table_counts.items():
        total[key] = total.get(key, 0) + value
    return total


def bulk_create_records(records, batch):
    """Create new differences and note that this upload saw each of them."""
    for start in range(0, len(records), BULK_CHUNK):
        created = DiffRecord.objects.bulk_create(records[start:start + BULK_CHUNK])
        DiffSighting.objects.bulk_create([DiffSighting(record=record, batch=batch) for record in created])


def reopen(record):
    """Put a remembered decision back in the review queue. It clears the votes
    (the audit log keeps who voted what), so it needs two fresh decisions."""
    record.status = DiffRecord.STATUS_PENDING
    record.resolved_by = None
    record.resolved_at = None
    record.resolution_note = ''
    record.save()
    record.decisions.all().delete()
