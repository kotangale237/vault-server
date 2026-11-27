// Small pieces shared by the Review Changes screens: labels, how values are written out, filter choices.

export const DECISION_LABELS = {
  accepted: { color: 'green', label: 'Accept' },
  rejected_breach: { color: 'red', label: 'Reject (breach)' },
  retained: { color: 'blue', label: 'Retain' },
  removed: { color: 'red', label: 'Remove' },
};

export const CHANGE_TYPES = [
  { key: 'new', label: 'New' },
  { key: 'conflict', label: 'Conflicts' },
  { key: 'missing', label: 'Missing' },
];

export function resolutionActions(changeType) {
  if (changeType === 'conflict') {
    return [
      { status: 'accepted', label: 'Accept', color: 'green' },
      { status: 'rejected_breach', label: 'Reject (flag breach)', color: 'red' },
    ];
  }
  if (changeType === 'missing') {
    return [
      { status: 'retained', label: 'Retain on Vault', color: 'blue' },
      { status: 'removed', label: 'Remove from Vault', color: 'red' },
    ];
  }
  return [
    { status: 'accepted', label: 'Add', color: 'green' },
    { status: 'rejected_breach', label: 'Reject (flag breach)', color: 'red' },
  ];
}

export const REVIEW_FILTERS = [
  { value: 'all', label: 'All changes' },
  { value: 'undecided_by_me', label: 'Not decided by me yet' },
  { value: 'waiting_for_me', label: 'Waiting for my decision' },
  { value: 'disputed', label: 'Disputed' },
];

export const SORTS = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'key', label: 'By key' },
];

export const MAX_DISPLAY_LENGTH = 300;

// A binary file in a column (a PDF, a photo...) arrives as a small summary: { __binary__, size, mime, kind, sha256 }.
export const isBinary = (val) => Boolean(val && typeof val === 'object' && val.__binary__);

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  return `${mb < 10 ? mb.toFixed(1) : Math.round(mb)} MB`;
}

const FILE_LABELS = {
  'application/pdf': 'PDF document',
  'image/jpeg': 'JPEG image',
  'image/png': 'PNG image',
  'image/gif': 'GIF image',
  'image/webp': 'WebP image',
};
export const fileLabel = (info) => FILE_LABELS[info.mime] ?? 'Binary file';

// A value as text. Database JSON columns arrive as objects, which String() would turn into "[object Object]".
export function asText(val) {
  if (val === null || val === undefined) return '';
  if (isBinary(val)) return `${fileLabel(val)} · ${formatBytes(val.size)}`;
  // A very long text cut by the server for a list: the start of it, and how long it really is.
  if (val && typeof val === 'object' && val.__truncated__) return `${val.preview}... (${val.length} chars total)`;
  if (typeof val === 'object') return JSON.stringify(val);
  return String(val);
}

export function formatValue(val) {
  const text = asText(val);
  if (text.length <= MAX_DISPLAY_LENGTH) return text;
  return `${text.slice(0, MAX_DISPLAY_LENGTH)}... (${text.length} chars total)`;
}

export const cellStyle = { wordBreak: 'break-word', overflowWrap: 'anywhere' };

// "roll = A1, term = 2" -- what identifies the row.
export const keyText = (record) => Object.entries(record?.natural_key ?? {})
  .map(([k, v]) => `${k} = ${asText(v)}`).join(', ');

// For a conflict: "marks: 80 → 99" for each changed column, as the list shows it.
export function changeSummary(record, limit = 3) {
  const fields = record.changed_fields ?? [];
  const shown = fields.slice(0, limit).map((f) => (
    `${f}: ${formatValue(record.old_value?.[f]) || '(empty)'} → ${formatValue(record.new_value?.[f]) || '(empty)'}`
  ));
  return { lines: shown, more: Math.max(0, fields.length - limit) };
}

// The one-line outcome of a bulk decision, for the notification.
export function bulkSummary(result) {
  const parts = [];
  if (result.applied) parts.push(`${result.applied} applied (two people agreed)`);
  if (result.awaiting_second) parts.push(`${result.awaiting_second} waiting for a second person's decision`);
  if (result.disputed) parts.push(`${result.disputed} disputed`);
  if (result.out_of_date) parts.push(`${result.out_of_date} out of date (the baseline changed since they were found; they were withdrawn)`);
  if (result.failed?.length) parts.push(`${result.failed.length} failed`);
  return parts.join(', ') || 'Nothing to decide.';
}
