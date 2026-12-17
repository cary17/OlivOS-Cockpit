"""完整有界日志先清洗再检索；游标只保存干净视图位置，不缓存正文。"""

import base64
import hashlib
import hmac
import io
from itertools import islice
import json
import re
import secrets
import time

from . import files, fs, host, redaction
from .contracts import (MAX_ENTRIES, MAX_FILE, MAX_LOG_LINES, Outcome, ToolError,
                        ToolSpec, failure, object_schema)

_CURSOR_KEY = secrets.token_bytes(32)
_CURSOR_RE = re.compile(r'[A-Za-z0-9_-]{1,1024}\Z')
_CURSOR_TTL = 300
_MAX_LINE = 64 * 1024
_RETURN_BUDGET = MAX_FILE // 8


def _string(args, name, limit=256, required=False):
    value = args.get(name, '')
    if type(value) is not str or len(value) > limit or '\x00' in value or (required and not value):
        raise ToolError('Invalid log search argument')
    return value


def _binding(ctx, args, snapshot, known, rules):
    data = [ctx.root, ctx.request_generation, getattr(snapshot, 'generation', None),
            getattr(snapshot, 'fingerprint', None), getattr(snapshot, 'api_key', ''),
            files._context_tag(known, rules),
            [args[key] for key in ('filename', 'query', 'namespace', 'level', 'limit', 'context_lines')]]
    raw = json.dumps(data, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return hmac.new(_CURSOR_KEY, b'binding\0' + raw, hashlib.sha256).hexdigest()


def _issue(state):
    raw = json.dumps(state, ensure_ascii=True, separators=(',', ':'), sort_keys=True).encode('ascii')
    signature = hmac.new(_CURSOR_KEY, b'cursor\0' + raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + signature).rstrip(b'=').decode('ascii')


def _consume(token, binding):
    if type(token) is not str or not _CURSOR_RE.fullmatch(token):
        raise ToolError('Invalid or expired log cursor')
    try:
        packed = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
        if len(packed) <= 32 or base64.urlsafe_b64encode(packed).rstrip(b'=').decode('ascii') != token:
            raise ValueError
        raw, signature = packed[:-32], packed[-32:]
        expected = hmac.new(_CURSOR_KEY, b'cursor\0' + raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        state = json.loads(raw.decode('ascii'))
        revision = state.get('revision')
        if (state.get('v') != 1 or state.get('binding') != binding
                or type(state.get('index')) is not int or state['index'] < 0
                or type(state.get('exp')) is not int or state['exp'] <= time.time()
                or type(revision) is not list or len(revision) != 5
                or any(type(item) is not int for item in revision)):
            raise ValueError
        return state
    except (ValueError, TypeError, UnicodeError, AttributeError):
        raise ToolError('Invalid or expired log cursor') from None


def _open_logs(ctx):
    root = fs.open_root(ctx.root, context=ctx)
    try:
        fd, kind = fs.open_rel(root, 'logfile')
    finally:
        fs.close(root)
    if kind != 'dir':
        fs.close(fd)
        raise ToolError('Log directory is unavailable')
    return fd


def _search(logs, ctx, args):
    filename = _string(args, 'filename', required=True)
    fs._component(filename)
    if not filename.endswith('.log'):
        raise ToolError('A .log filename is required')
    query, namespace = _string(args, 'query'), _string(args, 'namespace')
    level = _string(args, 'level').casefold()
    limit, context = args.get('limit', 100), args.get('context_lines', 2)
    if type(limit) is not int or not 1 <= limit <= MAX_LOG_LINES:
        raise ToolError('Invalid log search limit')
    if type(context) is not int or not 0 <= context <= 5:
        raise ToolError('Invalid log context size')
    snapshot = host.snapshot(ctx)
    if snapshot is host.MISSING:
        raise ToolError('Configuration is unavailable')
    rules = redaction.policy(snapshot)
    try:
        known = redaction.credentials(getattr(snapshot, 'api_key', ''),
                                      host.bot_info_dict(ctx.proc), rules)
        normalized = dict(filename=filename, query=query, namespace=namespace, level=level,
                          limit=limit, context_lines=context)
        binding = _binding(ctx, normalized, snapshot, known, rules)
        state = _consume(args['cursor'], binding) if 'cursor' in args else None
        data, size, revision, more = fs.read_range(logs, filename, 0, MAX_FILE)
        if more or size > MAX_FILE:
            raise ToolError('Log search requires a complete file of at most 1 MiB; use bounded tail reading or offline search')
        if state is not None and state['revision'] != list(revision):
            raise ToolError('Log file changed; restart the search')
        # 必须保留完整源上下文清洗 PEM 和跨行已知凭据，不能先截取命中片段。
        clean = redaction.Cleaner(known, rules).value({'content': data.decode('utf-8', errors='replace')})['content']
        view_tag = files._view_tag(clean)
    except (redaction.RedactionError, OverflowError):
        raise ToolError('Log content could not be cleaned within its safety budget') from None
    if state is not None and state.get('view') != view_tag:
        raise ToolError('Log cleaning context changed; restart the search')
    # 先设行数上界；splitlines 额外识别的分隔符仍按原来的 CR/LF/CRLF 语义读。
    if ('\r' not in clean and clean.count('\n') <= 20000
            and not any(sep in clean for sep in '\v\f\x1c\x1d\x1e\x85')):
        lines = clean.splitlines(keepends=True)
    else:
        lines = list(islice(io.StringIO(clean, newline=''), 20001))
    if len(lines) > 20000:
        raise ToolError('Log line count exceeds the search budget')
    # 整份干净视图先统一核验，避免前一页成功、续读才暴露超长行。
    if any(len(line.encode('utf-8')) > _MAX_LINE for line in lines):
        raise ToolError('Log line exceeds the 64 KiB search limit')
    index = state['index'] if state is not None else 0
    if index > len(lines):
        raise ToolError('Invalid log cursor')
    matches, used = [], 0
    while index < len(lines):
        line = lines[index]
        if query in line and namespace in line and (not level or level in line.casefold()):
            start, end = max(0, index - context), min(len(lines), index + context + 1)
            record = {'line_number': index + 1, 'start_line': start + 1, 'end_line': end,
                      'content': ''.join(lines[start:end])}
            cost = len(json.dumps(record, ensure_ascii=True))
            if cost > _RETURN_BUDGET:
                record.update(start_line=index + 1, end_line=index + 1, content=line,
                              context_truncated=True)
                cost = len(json.dumps(record, ensure_ascii=True))
            if cost > _RETURN_BUDGET:
                raise ToolError('Matching log line exceeds the response budget')
            if used + cost > _RETURN_BUDGET:
                break
            used += cost
            matches.append(record)
        index += 1
        if len(matches) == limit:
            break
    if not host.unchanged(ctx):
        raise ToolError('Configuration changed before log search completed')
    result = {'filename': filename, 'size': size, 'bytes_scanned': len(data),
              'matches': matches, 'more': index < len(lines), 'scan_complete': index == len(lines),
              'line_number_source': 'redacted_view', 'decoding': 'utf-8-replace'}
    if result['more']:
        result['next_cursor'] = _issue({
            'v': 1, 'binding': binding, 'revision': list(revision), 'index': index, 'view': view_tag,
            'exp': state['exp'] if state else int(time.time()) + _CURSOR_TTL,
        })
    return Outcome(result, truncated=result['more'])


def cockpit_log_search(ctx, args):
    if not host.allowed(ctx, host.REAL_ACCOUNT_READ):
        return failure('Reading real file data is not permitted')
    operation = args.get('operation')
    if operation not in ('list', 'search'):
        raise ToolError('Invalid log search operation')
    logs = _open_logs(ctx)
    try:
        if operation == 'search':
            return _search(logs, ctx, args)
        if set(args) != {'operation'}:
            raise ToolError('Log listing does not accept search arguments')
        entries, more = fs.list_dir(logs, MAX_ENTRIES)
        items = [{'filename': item['name'], 'size': item['size'], 'mtime': item['mtime']}
                 for item in entries if item['type'] == 'file' and item['name'].endswith('.log')]
        items.sort(key=lambda item: item['filename'])
        return Outcome({'files': items, 'scan_truncated': more}, truncated=more)
    finally:
        fs.close(logs)


TOOLS = (ToolSpec(
    'cockpit_log_search',
    'List bounded host log files or search a complete .log file up to 1 MiB after cleaning. '
    'Every cleaned line must fit 64 KiB. Literal filters precede result limits; line numbers refer to the cleaned view. '
    'Signed cursors last five minutes and fail after file/configuration/cleaning changes. '
    'Larger logs require bounded tail reading or offline search. Missing records prove nothing.',
    object_schema({
        'operation': {'type': 'string', 'enum': ['list', 'search']},
        'filename': {'type': 'string', 'maxLength': 256},
        'query': {'type': 'string', 'maxLength': 256},
        'namespace': {'type': 'string', 'maxLength': 256},
        'level': {'type': 'string', 'maxLength': 256},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LOG_LINES},
        'context_lines': {'type': 'integer', 'minimum': 0, 'maximum': 5},
        'cursor': {'type': 'string', 'maxLength': 1024},
    }, required=('operation',)), cockpit_log_search,
    required_permission=host.REAL_ACCOUNT_READ,
),)
