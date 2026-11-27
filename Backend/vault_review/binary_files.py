"""Binary files (PDFs, photos, signatures...) held in database columns, as they appear on a review item.

A row is kept on a review item as JSON, where binary data is a long hex string. That is exact, but it
cannot be read, and sending it with every list page is heavy. So reviewers are shown a small summary
(what it is, how big, a fingerprint) and the file itself is fetched only when someone opens it.

What a file is is decided from its own first bytes, never from the column name or a stored type: a
"photo" column can hold a PDF, and the dump is untrusted input. Only formats a browser can show safely
are previewed; anything else (including SVG, which can carry scripts) is download-only.
"""
import hashlib
import re

from django.http import HttpResponse

BINARY_MARK = '__binary__'

# (signature, mime) in the order they are tried.
_SIGNATURES = (
    (b'%PDF-', 'application/pdf'),
    (b'\xff\xd8\xff', 'image/jpeg'),
    (b'\x89PNG\r\n\x1a\n', 'image/png'),
    (b'GIF87a', 'image/gif'),
    (b'GIF89a', 'image/gif'),
)
EXTENSIONS = {
    'application/pdf': 'pdf', 'image/jpeg': 'jpg', 'image/png': 'png', 'image/gif': 'gif',
    'image/webp': 'webp', 'application/octet-stream': 'bin',
}
OTHER = 'application/octet-stream'


def sniff_mime(data):
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return OTHER


def kind_of(mime):
    if mime == 'application/pdf':
        return 'pdf'
    if mime.startswith('image/'):
        return 'image'
    return 'other'


def from_hex(text):
    """The bytes behind a stored hex string, or None if it is not hex."""
    if not isinstance(text, str):
        return None
    try:
        return bytes.fromhex(text)
    except ValueError:
        return None


def describe(data):
    mime = sniff_mime(data)
    return {
        BINARY_MARK: True,
        'size': len(data),
        'mime': mime,
        'kind': kind_of(mime),
        'sha256': hashlib.sha256(data).hexdigest(),
    }


def summarise_row(row, binary_columns):
    """A copy of a stored row with each binary column's hex replaced by its summary."""
    if not row or not binary_columns:
        return row
    summarised = dict(row)
    for column in binary_columns:
        data = from_hex(summarised.get(column))
        if data is not None:
            summarised[column] = describe(data)
    return summarised


def binary_columns_of(table_name):
    """Names of a table's binary (bytea) columns, from the baseline's own schema. Empty if it cannot be read."""
    from vault_review import pipeline  # imported here: pipeline is heavy and this module is also used by the serializer

    try:
        with pipeline.baseline_connection() as conn:
            types = pipeline._column_types(conn, table_name)
    except Exception:  # noqa: BLE001 -- showing plain values is better than failing the whole page
        return set()
    return {column for column, data_type in types.items() if data_type == 'bytea'}


def file_response(data, info, stem, download):
    """The HTTP response for one file. Only PDFs and pictures are ever offered for display in the browser;
    everything else is always a download. `stem` is the filename without its extension."""
    previewable = info['kind'] in ('pdf', 'image')
    safe_stem = re.sub(r'[^A-Za-z0-9._-]+', '_', stem)[:120]
    filename = f"{safe_stem}.{EXTENSIONS.get(info['mime'], 'bin')}"
    response = HttpResponse(data, content_type=info['mime'])
    disposition = 'inline' if previewable and not download else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response['Cache-Control'] = 'private, no-store'
    return response
