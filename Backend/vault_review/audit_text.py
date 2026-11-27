"""Turn raw audit-log entries into sentences people can read.

The log itself stays raw (an action code plus a details blob) so it remains an
accurate record; this module only describes it. Anything it doesn't recognise
falls back to the action code with underscores turned into spaces, so a new
kind of entry is never hidden, just plainer.
"""

DECISION_LABELS = {
    'accepted': 'Accept',
    'rejected_breach': 'Reject (possible breach)',
    'retained': 'Retain',
    'removed': 'Remove',
}

# Filter groups for the Audit Log screen: category -> action prefixes.
CATEGORIES = {
    'uploads': ('sync_batch_', 'baseline_seed_', 'batch_', 'baseline_exported'),
    'review': ('diff_record',),
    'integrity': ('integrity_', 'baseline_table_', 'baseline_row_', 'baseline_file_'),
    'users': ('user_', 'password_changed', 'initial_', 'admin_password_reset'),
    'settings': ('tier_', 'tracked_table'),
}

# Entries that someone should notice rather than just file away.
ALERT_ACTIONS = {
    'integrity_check_tampered', 'integrity_check_error', 'batch_held_for_confirmation',
    'diff_record_vote_rejected_breach', 'diff_record_rejected_breach', 'batch_withdrawn',
    'diff_records_bulk_voted_rejected_breach',
    'admin_password_reset_by_command', 'diff_record_out_of_date',
}


def category_of(action):
    for category, prefixes in CATEGORIES.items():
        if action.startswith(prefixes):
            return category
    return 'other'


def severity_of(action):
    return 'alert' if action in ALERT_ACTIONS else 'normal'


def _clip(text, limit=90):
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _row(entry):
    """'grades row roll = A1' for entries about one difference."""
    record = entry.diff_record
    if record is None:
        return 'a change'
    table = record.tracked_table.display_name or record.tracked_table.table_name
    key = ', '.join(f'{k} = {v}' for k, v in (record.natural_key or {}).items())
    return f'{table}: {_clip(key)}' if key else table


def _file(entry):
    return f'"{entry.batch.source_filename}"' if entry.batch else 'an upload'


def _note(details):
    note = (details or {}).get('note')
    return f' (reason: {_clip(note, 120)})' if note else ''


def describe(entry):
    """One plain sentence about what happened, without the actor's name."""
    action, d = entry.action, entry.details or {}

    if action.startswith('diff_record_vote_'):
        label = DECISION_LABELS.get(action[len('diff_record_vote_'):], action[len('diff_record_vote_'):])
        return f'decided "{label}" on {_row(entry)}{_note(d)}'
    if action in ('diff_record_accepted', 'diff_record_rejected_breach', 'diff_record_retained', 'diff_record_removed'):
        label = DECISION_LABELS.get(action[len('diff_record_'):], action)
        agreed = d.get('consensus_of') or []
        by = f' (agreed by {" and ".join(agreed)})' if agreed else ''
        return f'resolved {_row(entry)} as "{label}"{by}'
    if action == 'diff_records_bulk_voted_accept_new':
        parts = [f'{d.get(k)} {text}' for k, text in (
            ('applied', 'applied'), ('awaiting_second', 'waiting for a second person'),
            ('disputed', 'disputed'), ('skipped', 'skipped'),
        ) if d.get(k)]
        return 'chose Accept for all new rows' + (f': {", ".join(parts)}' if parts else '')
    if action.startswith('diff_records_bulk_voted_') and action != 'diff_records_bulk_voted_accept_new':
        label = DECISION_LABELS.get(d.get('decision'), d.get('decision') or 'a decision')
        kind = {'new': 'new', 'conflict': 'conflicting', 'missing': 'missing'}.get(d.get('change_type'), '')
        parts = [f'{d.get(k)} {text}' for k, text in (
            ('applied', 'applied'), ('awaiting_second', 'waiting for a second person'),
            ('disputed', 'disputed'), ('out_of_date', 'out of date'), ('skipped', 'skipped'),
        ) if d.get(k)]
        return f'chose {label} for {d.get("handled", 0)} {kind} rows at once'.replace('  ', ' ') + (
            f': {", ".join(parts)}' if parts else '')
    if action == 'baseline_table_viewed':
        searched = f' (searched for "{_clip(d.get("search"), 60)}")' if d.get('search') else ''
        return f'opened the baseline table {d.get("table")}{searched}'
    if action == 'baseline_row_viewed':
        key = ', '.join(f'{k} = {v}' for k, v in (d.get('key') or {}).items())
        return f'viewed a row of the baseline table {d.get("table")}' + (f' ({_clip(key)})' if key else '')
    if action == 'baseline_file_downloaded':
        return f'downloaded the file in column {d.get("column")} of the baseline table {d.get("table")} ({str(d.get("sha256", ""))[:8]})'
    if action == 'diff_record_file_downloaded':
        side = 'baseline' if d.get('side') == 'old' else 'uploaded'
        return f'downloaded the {side} file in column {d.get("column")} of {_row(entry)} ({_clip(str(d.get("sha256", ""))[:8], 8)})'
    if action == 'diff_record_out_of_date':
        return f'could not apply {_row(entry)}: the baseline changed after it was reviewed ({_clip(d.get("reason", ""), 100)})'
    if action == 'diff_record_reopened':
        return f'reopened {_row(entry)} (it had been "{DECISION_LABELS.get(d.get("previous_decision"), d.get("previous_decision"))}")'

    simple = {
        'sync_batch_uploaded': lambda: f'uploaded {_file(entry)}',
        'baseline_seed_uploaded': lambda: f'uploaded {_file(entry)} as the starting baseline',
        'batch_diffed': lambda: (
            f'finished comparing {_file(entry)}: {d.get("new_pending", 0)} to review, '
            f'{d.get("known", 0)} already decided, {d.get("carried_over", 0)} still waiting from before'
        ),
        'batch_held_for_confirmation': lambda: (
            f'held {_file(entry)} for confirmation because it looked unusual ({", ".join(d.get("warnings", [])) or "see report"})'
        ),
        'batch_confirmed': lambda: f'confirmed {_file(entry)} and sent it to review{_note(d)}',
        'batch_discarded': lambda: f'discarded {_file(entry)}{_note(d)}',
        'batch_retried': lambda: f'retried {_file(entry)}',
        'batch_withdrawn': lambda: (
            f'withdrew {_file(entry)}: {d.get("removed_from_review", 0)} removed from review, '
            f'{d.get("earlier_items_restored", 0)} earlier items restored, '
            f'{d.get("already_applied_and_kept", 0)} already-applied changes kept{_note(d)}'
        ),
        'baseline_exported': lambda: f'exported the baseline as {d.get("filename", "a file")}',
        'integrity_check_started': lambda: 'started a baseline integrity check',
        'integrity_check_tampered': lambda: (
            'ran an integrity check: FAILED, the baseline differs from what Vault wrote'
            + (f' ({"; ".join(d["summary"][:3])})' if d.get('summary') else '')
        ),
        'integrity_check_error': lambda: f'ran an integrity check that could not complete: {_clip(d.get("summary") or "see report", 120)}',
        'integrity_ledger_initialized': lambda: f'set up the integrity ledger from the current baseline ({d.get("rows", 0)} rows)',
        'user_created': lambda: f'created the account {d.get("username")} ({d.get("role")})',
        'user_updated': lambda: _user_update(d),
        'user_password_reset': lambda: f'reset the password for {d.get("username")}',
        'password_changed': lambda: 'chose a new password' if d.get('was_required') else 'changed their own password',
        'user_renamed': lambda: f'renamed the account {d.get("from")} to {d.get("to")}',
        'initial_admin_created': lambda: f'created the starting admin account ({d.get("username")})',
        'initial_setup_completed': lambda: (
            f'completed first-time setup as {d.get("full_name")}'
            + (f' (username {d.get("username_from")} changed to {d.get("username_to")})' if d.get('username_from') != d.get('username_to') else '')
        ),
        'admin_password_reset_by_command': lambda: (
            f'reset the password of {d.get("username")} to the starting password (run from the server)'
            + (' and switched the account back on' if d.get('reactivated') else '')
        ),
        'tier_created': lambda: f'created the tier "{d.get("name")}"',
        'tier_updated': lambda: f'changed the tier "{d.get("name")}"',
        'tier_deleted': lambda: f'deleted the tier "{d.get("name")}"',
        'tracked_table_keys_detected': lambda: f'set the row key for {len(d.get("tables", []))} table(s) from the database\'s own keys',
        'tracked_table_created': lambda: f'started tracking {d.get("table_name")} (tier {d.get("tier")})',
        'tracked_table_updated': lambda: f'changed the settings of {d.get("table_name")} (tier {d.get("tier")})',
        'tracked_tables_discovered': lambda: (
            f'found {len(d.get("tables", []))} new table(s) in the baseline and put them in tier {d.get("tier")}'
        ),
    }
    if action in simple:
        return simple[action]()
    return action.replace('_', ' ')


def _user_update(d):
    changes = []
    if 'role' in d:
        changes.append(f'role {d["role"].get("from")} to {d["role"].get("to")}')
    if 'is_active' in d:
        changes.append('activated' if d['is_active'] else 'deactivated')
    return f'updated the account {d.get("username")}' + (f' ({", ".join(changes)})' if changes else '')
