"""QQ 官方 Bot 的单页管理查询；账号绑定和有界结果边界供专用工具复用。"""

from . import host, read_tools
from .contracts import Outcome, ToolError, ToolSpec, object_schema, validate_arguments

READ = host.REAL_ACCOUNT_READ
ID = {'type': 'string', 'minLength': 1, 'maxLength': 256}
CURSOR = {'type': 'string', 'maxLength': 1024}
PAGE = {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 20}


def _text(value, limit=256, byte_limit=None):
    if type(value) is not str or not value or len(value) > limit:
        raise ToolError('Invalid QQ text argument')
    try:
        size = len(value.encode('utf-8', 'strict'))
    except UnicodeError:
        raise ToolError('Invalid QQ text encoding') from None
    if size > (byte_limit if byte_limit is not None else limit * 4):
        raise ToolError('QQ text argument exceeds its byte budget')
    return value


def _id(value):
    value = _text(value)
    # SDK 把目标嵌入固定 API 路径；拒绝改变路径或查询语义的分隔符。
    if value in ('.', '..', '[REDACTED]') or any(
            char in '/\\?#%' or char.isspace() or ord(char) < 33 or ord(char) == 127
            for char in value):
        raise ToolError('Invalid QQ target identifier')
    return value


def _prepare(ctx, bot_hash, permission):
    if not host.allowed(ctx, permission) or not read_tools._policy_ready(ctx):
        raise ToolError('The requested QQ account operation is not permitted')
    built = host.safe(lambda: read_tools._make_event(ctx, _text(bot_hash)))
    if built is None or built is host.MISSING:
        raise ToolError('Configured QQ account event is unavailable')
    if built[2][2][:2] != ('qqGuildv2_link', 'qqGuild'):
        raise ToolError('This operation requires a QQ Guild v2 account')
    return built


def _call(ctx, built, method_name, values=(), kwargs=None, *, permission):
    """方法名仅由模块内固定路由提供；提交前后都复核账号与当前授权。"""
    event, bot, identity = built
    method = host.safe(lambda: getattr(ctx.olivos.qqGuildv2SDK.event_action, method_name, None))
    if not callable(method):
        raise ToolError('The native QQ capability is unavailable')
    if (host.safe(lambda: read_tools._bound(ctx, event, bot, identity)) is not True
            or not host.allowed(ctx, permission) or not host.unchanged(ctx)):
        raise ToolError('QQ account binding or authorization changed before submission')
    raw = host.safe(lambda: method(event, *values, **(kwargs or {})))
    if raw is None or raw is host.MISSING:
        raise ToolError('Native QQ operation failed; its outcome may be unknown')
    if (host.safe(lambda: read_tools._bound(ctx, event, bot, identity)) is not True
            or not host.allowed(ctx, permission) or not host.unchanged(ctx)):
        raise ToolError('QQ account or authorization changed; the operation outcome is unknown')
    return raw


def _result(ctx, raw, data_fields=None):
    types = read_tools._dict_types(ctx)
    if type(raw) is not dict and type(raw) not in types:
        raise ToolError('Native QQ result is not bounded JSON; the operation outcome may be unknown')
    data = dict.get(raw, 'data')
    if type(data) is not dict:
        raise ToolError('Native QQ result has an invalid shape; the operation outcome may be unknown')
    response = dict.get(data, 'response')
    nested = dict.get(response, 'data') if type(response) is dict else None
    for page in (data, response, nested):
        if type(page) is dict:
            cursor = dict.get(page, 'next_cursor')
            if cursor is not None and type(cursor) is not str:
                raise ToolError('Native QQ cursor has an invalid shape')
            if type(cursor) is str and cursor:
                _text(cursor, 1024, 4096)
    if data_fields is not None:
        data = {key: dict.get(data, key) for key in data_fields if key in data}
    projected = {'active': dict.get(raw, 'active'), 'data': data}
    # 不截断单页后再交出指向下一页的游标，避免静默跳过未返回的记录。
    copier = read_tools._JSONCopy(types, truncate_lists=False)
    clean = host.safe(lambda: copier.value(projected))
    if clean is host.MISSING:
        raise ToolError('Native QQ result exceeds the bounded JSON budget; the operation outcome may be unknown')
    return Outcome(clean, is_error=clean.get('active') is not True)


def _cursor(args):
    cursor = args.get('cursor')
    if cursor in (None, ''):
        return None
    return _text(cursor, 1024, 4096)


def cockpit_qqguild_group_query(ctx, args):
    validate_arguments(TOOLS[0], args)
    built = _prepare(ctx, args['bot_hash'], READ)
    group = _id(args['group_openid'])
    operation = args['operation']
    if operation == 'blacklist':
        raw = _call(ctx, built, '_request_qq_group_member_blacklist_page', (group,),
                    {'cursor': _cursor(args), 'limit': args.get('limit', 20)}, permission=READ)
    else:
        if 'cursor' in args or 'limit' in args:
            raise ToolError('Pagination arguments are only valid for blacklist queries')
        method = ('get_qq_group_bot_state' if operation == 'bot_state'
                  else 'get_qq_group_restrict_chat_setting')
        raw = _call(ctx, built, method, (group,), permission=READ)
    return _result(ctx, raw)


def cockpit_qqguild_join_requests(ctx, args):
    validate_arguments(TOOLS[1], args)
    built = _prepare(ctx, args['bot_hash'], READ)
    raw = _call(ctx, built, 'get_qq_group_join_request_list', (_id(args['group_openid']),),
                {'cursor': _cursor(args), 'limit': args.get('limit', 20)}, permission=READ)
    return _result(ctx, raw)


def cockpit_qqguild_markdown_images(ctx, args):
    validate_arguments(TOOLS[2], args)
    built = _prepare(ctx, args['bot_hash'], READ)
    raw = _call(ctx, built, 'get_markdown_images', kwargs={'cursor': _cursor(args)}, permission=READ)
    return _result(ctx, raw, ('images', 'next_cursor', 'total', 'http_status', 'error_code', 'error'))


TOOLS = (
    ToolSpec(
        'cockpit_qqguild_group_query',
        'Read one QQ group bot-state, mute-state, or blacklist page. Blacklist pagination is explicit; '
        'requires real_account_read and QQ Guild v2. No automatic page traversal.',
        object_schema({'bot_hash': ID, 'group_openid': ID,
                       'operation': {'type': 'string', 'enum': ['bot_state', 'mute_state', 'blacklist']},
                       'cursor': CURSOR, 'limit': PAGE}, ('bot_hash', 'group_openid', 'operation')),
        cockpit_qqguild_group_query, required_permission=READ,
    ),
    ToolSpec(
        'cockpit_qqguild_join_requests',
        'Read one page of QQ group join requests and their request IDs. Never approves or rejects; '
        'requires real_account_read and QQ Guild v2.',
        object_schema({'bot_hash': ID, 'group_openid': ID, 'cursor': CURSOR, 'limit': PAGE},
                      ('bot_hash', 'group_openid')),
        cockpit_qqguild_join_requests, required_permission=READ,
    ),
    ToolSpec(
        'cockpit_qqguild_markdown_images',
        'Read one native page of uploaded QQ Markdown-image metadata and its cursor. No media download, '
        'upload, deletion, or local path input; requires real_account_read and QQ Guild v2.',
        object_schema({'bot_hash': ID, 'cursor': CURSOR}, ('bot_hash',)),
        cockpit_qqguild_markdown_images, required_permission=READ,
    ),
)
