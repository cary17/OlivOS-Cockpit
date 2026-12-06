"""QQ 官方 Bot 富文本发送；纯正文/模板路径，零上传、零本地资源管线。"""

from urllib.parse import urlparse

from . import host
from .contracts import ToolError, ToolSpec, object_schema, validate_arguments
from .qqguild_read import ID, _call, _id, _prepare, _result, _text

WRITE = host.REAL_ACCOUNT_WRITE
CONTENT_BYTES = 64 * 1024
PARAM_ITEMS = 32
PARAM_VALUES = 8
PARAM_BYTES = 64 * 1024
CHATS = ('qq_group', 'qq_private', 'guild_channel', 'guild_private')
CARD_CHATS = ('qq_group', 'qq_private')


def _display(value, limit):
    value = _text(value, limit)
    # 卡片字段进入平台 JSON 正文；控制字符不提供任何展示语义，只带来注入面。
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ToolError('QQ card text must not contain control characters')
    return value


def _https_url(value):
    value = _text(value, 1024, 1024)
    if any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ToolError('QQ card URL must not contain control characters or spaces')
    try:
        parsed = urlparse(value)
        # 访问 hostname/port 迫使坏 IPv6、坏端口在提交前转成 ToolError。
        hostname = parsed.hostname
        _ = parsed.port  # 校验端口范围；链接仅交给平台，不在宿主访问。
    except ValueError:
        raise ToolError('QQ card URL must be a plain https URL') from None
    if (parsed.scheme.lower() != 'https' or not hostname or not hostname.strip('.')
            or '@' in parsed.netloc):
        raise ToolError('QQ card URL must be a plain https URL')
    return value


def _params(items):
    if type(items) is not list or len(items) > PARAM_ITEMS:
        raise ToolError('QQ markdown params accept at most %d entries' % PARAM_ITEMS)
    built = []
    seen = set()
    size = 0
    for item in items:
        # 只构造白名单字段的新列表；不透传用户 dict，避免任意 markdown 字段注入。
        if type(item) is not dict or len(item) != 2 or 'key' not in item or 'values' not in item:
            raise ToolError('QQ markdown params entries need exactly key and values')
        key = _text(item['key'], 64, 256)
        values = item['values']
        if type(values) is not list or len(values) > PARAM_VALUES:
            raise ToolError('QQ markdown params values accept at most %d strings' % PARAM_VALUES)
        if key in seen:
            raise ToolError('QQ markdown params keys must be unique')
        seen.add(key)
        clean = []
        for value in values:
            value = _text(value, 1024, 4096)
            size += len(value.encode('utf-8', 'strict'))
            clean.append(value)
        size += len(key.encode('utf-8', 'strict'))
        if size > PARAM_BYTES:
            raise ToolError('QQ markdown params exceed the total byte budget')
        built.append({'key': key, 'values': clean})
    return built


def _send_result(ctx, raw):
    result = _result(ctx, raw)
    if not result.is_error:
        result.data['data']['delivery'] = 'unknown'
    return result


def cockpit_qqguild_send_markdown(ctx, args):
    validate_arguments(TOOLS[0], args)
    chat_type = args['chat_type']
    content = args.get('content')
    template_id = args.get('template_id')
    params = args.get('params')
    if (content is None) == (template_id is None):
        raise ToolError('Provide either markdown content or a template id, not both')
    if content is not None:
        if params is not None or 'template_id' in args:
            raise ToolError('Template arguments are only valid with template_id')
        markdown = {'content': _text(content, CONTENT_BYTES, CONTENT_BYTES)}
    else:
        if 'template_id' not in args:
            raise ToolError('Missing required argument')
        markdown = {'custom_template_id': _text(template_id, 256, 1024)}
        if params is not None:
            markdown['params'] = _params(params)
    built = _prepare(ctx, args['bot_hash'], WRITE)
    raw = _call(ctx, built, 'create_markdown_message',
                (chat_type, _id(args['chat_id']), markdown),
                {'force_active': True}, permission=WRITE)
    return _send_result(ctx, raw)


def cockpit_qqguild_send_card(ctx, args):
    validate_arguments(TOOLS[1], args)
    # 原生 tuwen 校验要求四字段齐备；缺字段会让 schema 合法的请求必然被 SDK 拒绝。
    content = {
        'title': _display(args['title'], 50),
        'description': _display(args['description'], 200),
        'url': _https_url(args['url']),
        'pic_url': _https_url(args['pic_url']),
    }
    card = {'type': 'tuwen', 'content': content}
    built = _prepare(ctx, args['bot_hash'], WRITE)
    raw = _call(ctx, built, 'create_card_message',
                (args['chat_type'], _id(args['chat_id']), card),
                {'force_active': True}, permission=WRITE)
    return _send_result(ctx, raw)


TOOLS = (
    ToolSpec(
        'cockpit_qqguild_send_markdown',
        'Send one QQ Guild v2 markdown message as the given configured account: plain content or '
        'template_id with whitelisted params. Content uses only these fields; no local_images, '
        'image_sizes, keyboard, force_verify, msg_id/event_id/quote, or raw payload. Pure text or '
        'template path with zero upload, no local path input and no resource download. guild_private '
        'chat_id is an existing DM session id. Requires real_account_write and QQ Guild v2; each '
        'call is a user-authorized send. Success only means the platform accepted the submission; '
        'delivery stays unknown and nothing is replayed automatically.',
        object_schema({
            'bot_hash': ID,
            'chat_type': {'type': 'string', 'enum': list(CHATS)},
            'chat_id': ID,
            'content': {'type': 'string', 'minLength': 1, 'maxLength': CONTENT_BYTES},
            'template_id': {'type': 'string', 'minLength': 1, 'maxLength': 256},
            'params': {'type': 'array', 'maxItems': PARAM_ITEMS,
                       'description': 'Unique keys; total UTF-8 key/value text at most 64 KiB.',
                       'items': object_schema({
                           'key': {'type': 'string', 'minLength': 1, 'maxLength': 64},
                           'values': {'type': 'array', 'maxItems': PARAM_VALUES,
                                      'items': {'type': 'string', 'minLength': 1, 'maxLength': 1024}},
                       }, ('key', 'values'))},
        }, ('bot_hash', 'chat_type', 'chat_id')),
        cockpit_qqguild_send_markdown, read_only=False, required_permission=WRITE,
    ),
    ToolSpec(
        'cockpit_qqguild_send_card',
        'Send one QQ Guild v2 tuwen card (title 1-50 chars, description 1-200 chars, plain https '
        'url and pic_url, all four required) to a qq_group or qq_private chat as the given '
        'configured account. No arbitrary card, keyboard, credential URLs, control characters, or '
        'local paths; nothing is downloaded or uploaded. Requires real_account_write and QQ Guild '
        'v2; each call is a user-authorized send. Success only means the platform accepted the '
        'submission and delivery is unknown, not proof of delivery; nothing is replayed '
        'automatically.',
        object_schema({
            'bot_hash': ID,
            'chat_type': {'type': 'string', 'enum': list(CARD_CHATS)},
            'chat_id': ID,
            'title': {'type': 'string', 'minLength': 1, 'maxLength': 50},
            'description': {'type': 'string', 'minLength': 1, 'maxLength': 200},
            'url': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
            'pic_url': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
        }, ('bot_hash', 'chat_type', 'chat_id', 'title', 'description', 'url', 'pic_url')),
        cockpit_qqguild_send_card, read_only=False, required_permission=WRITE,
    ),
)
