"""Verify the baseline against the integrity ledger. Meant for Windows Task Scheduler:

    venv\Scripts\python.exe manage.py verify_baseline

Exits 0 if the baseline matches, 1 if it differs or the check couldn't run, so a
scheduler can alert on failure.
"""
import sys

from django.core.management.base import BaseCommand

from vault_review import integrity
from vault_review.models import IntegrityCheck


class Command(BaseCommand):
    help = 'Compare the baseline database with the integrity ledger and record the result.'

    def handle(self, *args, **options):
        check = integrity.verify_baseline(IntegrityCheck.objects.create())
        self.stdout.write(f'{check.get_status_display()} ({check.tables_checked} tables, {check.rows_checked} rows)')
        if check.status != IntegrityCheck.STATUS_OK:
            for line in integrity._summary(check) or [check.details]:
                self.stderr.write(str(line))
            sys.exit(1)
