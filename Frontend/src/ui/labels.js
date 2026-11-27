// What each status means and how it looks, defined once. A tone (not a colour)
// is what a status carries; StatusBadge turns it into a colour AND an icon, so
// meaning never depends on colour alone.

export const BATCH_STATUS = {
  pending: { label: 'Queued', tone: 'busy' },
  staging: { label: 'Loading file', tone: 'busy' },
  diffing: { label: 'Comparing', tone: 'busy' },
  diffed: { label: 'Ready for review', tone: 'good' },
  needs_confirmation: { label: 'Needs confirmation', tone: 'warn' },
  seeded: { label: 'Baseline set', tone: 'good' },
  failed: { label: 'Failed', tone: 'bad' },
  discarded: { label: 'Discarded', tone: 'neutral' },
  withdrawn: { label: 'Withdrawn', tone: 'neutral' },
  applied: { label: 'Applied', tone: 'good' },
};

export const INTEGRITY_STATUS = {
  running: { label: 'Checking', tone: 'busy' },
  ok: { label: 'Matches ledger', tone: 'good' },
  tampered: { label: 'Differs from ledger', tone: 'bad' },
  error: { label: 'Could not run', tone: 'warn' },
};

export const ROLE_TONES = { admin: 'bad', reviewer: 'busy', auditor: 'neutral' };

export const TONE_COLORS = { good: 'green', bad: 'red', warn: 'orange', busy: 'blue', neutral: 'gray' };
