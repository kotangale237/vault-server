"""Reject uploaded dumps that could make psql do anything but load data.

A dump is restored with `psql -f`, and psql executes backslash meta-commands
found in the script: `\\!` runs a shell command, `\\c` switches to another
database (e.g. the trusted baseline), `\\i`/`\\o`/`\\copy` touch the server's
filesystem. The dump comes from Fusion -- the very system the Vault guards
against -- so it can't be trusted not to contain them.

A legitimate plain-format pg_dump has no backslash outside COPY data blocks,
apart from the `\\restrict`/`\\unrestrict` lines newer pg_dump versions emit.
So the policy is deliberately blunt and fails closed:

* Outside COPY data: any backslash is rejected (except those two lines).
* Inside COPY data: only the escape sequences COPY itself writes are allowed,
  plus the `\\.` terminator on its own line. That second layer means that even
  if this scanner and psql disagree about where a COPY block starts, a
  meta-command like `\\!` or `\\c` still can't slip through as "data".

Known false positive: a dump taken with --inserts (or containing function
bodies) whose text includes a backslash is rejected; re-export it with COPY.
"""
import re

_RESTRICT_LINE = re.compile(rb'^\\(?:un)?restrict [A-Za-z0-9]{1,128}\r?$')

# Single-line `COPY tbl (cols) FROM stdin;` exactly as pg_dump writes it. Anything
# fancier (quoted names containing ';', multi-line) simply isn't recognised as a
# COPY block and is then held to the strict no-backslash rule instead.
# Quoted identifiers may contain spaces ("Cpda Application"), so they're matched properly.
_IDENT = rb'(?:"(?:[^"\r\n]|"")+"|[A-Za-z0-9_$]+)'
_COPY_START = re.compile(
    rb'^COPY\s+' + _IDENT + rb'(?:\.' + _IDENT + rb')?'
    rb'(?:\s*\([^\';\\]*\))?\s+FROM\s+stdin(?:\s+WITH\s*\([^\';\\]*\))?;\r?$',
    re.IGNORECASE,
)

# The escapes COPY text format writes: \N \\ \b \f \n \r \t \v \xHH and octal.
# Matched as whole pairs so the second backslash of `\\` isn't read as the
# start of a new escape; whatever backslash survives removal is a violation.
_VALID_COPY_ESCAPE = re.compile(rb'\\[N\\bfnrtvx0-7]')

_BLOCK_TOKEN = re.compile(r'/\*|\*/')
_TOKEN = re.compile(r"--|/\*|\*/|'|\"|(?<![A-Za-z0-9_$])\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$|;")


class UnsafeDumpError(ValueError):
    pass


def _fail(line_no, reason):
    raise UnsafeDumpError(f'Dump rejected (line {line_no}): {reason}')


def validate_dump_file(path):
    """Stream the file and raise UnsafeDumpError if it isn't a plain data dump."""
    state = 'normal'        # normal | sq | dq | dollar | block
    dollar_tag = ''
    block_depth = 0
    stmt_has_text = False   # non-comment text seen since the last ';'
    in_copy = False
    line_no = 0

    with open(path, 'rb') as handle:
        # Split on b'\n' only (psql does too); text mode would also split on a bare \r.
        for raw in handle:
            line_no += 1

            if in_copy:
                if raw.rstrip(b'\r\n') == b'\\.':
                    in_copy = False
                elif b'\\' in raw and b'\\' in _VALID_COPY_ESCAPE.sub(b'', raw):
                    _fail(line_no, 'backslash command inside COPY data')
                continue

            if b'\\' in raw and not _RESTRICT_LINE.match(raw.rstrip(b'\n')):
                _fail(line_no, 'backslash (psql meta-command) outside COPY data')

            if state == 'normal' and not stmt_has_text and _COPY_START.match(raw.rstrip(b'\n')):
                in_copy = True
                continue

            # latin-1 maps every byte 1:1, so this can never raise.
            line = raw.decode('latin-1')
            i, n = 0, len(line)
            while i < n:
                if state == 'sq':
                    j = line.find("'", i)
                    if j < 0:
                        break
                    state, i = 'normal', j + 1
                elif state == 'dq':
                    j = line.find('"', i)
                    if j < 0:
                        break
                    state, i = 'normal', j + 1
                elif state == 'dollar':
                    j = line.find(dollar_tag, i)
                    if j < 0:
                        break
                    state, i = 'normal', j + len(dollar_tag)
                elif state == 'block':
                    m = _BLOCK_TOKEN.search(line, i)
                    if not m:
                        break
                    if m.group() == '/*':
                        block_depth += 1
                    else:
                        block_depth -= 1
                        if block_depth == 0:
                            state = 'normal'
                    i = m.end()
                else:
                    m = _TOKEN.search(line, i)
                    if not m:
                        if line[i:].strip():
                            stmt_has_text = True
                        break
                    if line[i:m.start()].strip():
                        stmt_has_text = True
                    token = m.group()
                    i = m.end()
                    if token == '--':
                        break  # rest of the line is a comment
                    if token == '/*':
                        state, block_depth = 'block', 1
                    elif token == "'":
                        state, stmt_has_text = 'sq', True
                    elif token == '"':
                        state, stmt_has_text = 'dq', True
                    elif token == ';':
                        stmt_has_text = False
                    elif token == '*/':
                        stmt_has_text = True
                    else:  # $tag$
                        state, dollar_tag, stmt_has_text = 'dollar', token, True

    if in_copy:
        _fail(line_no, 'file ends inside a COPY block (truncated dump?)')
    if state != 'normal':
        _fail(line_no, 'file ends inside an unterminated string or comment (truncated dump?)')
