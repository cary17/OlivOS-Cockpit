"""官方 WebUI 菜单桥；不提供独立 HTTP 路由，不接触其他插件的代码。"""

import base64
import binascii
import re
from copy import copy
from time import monotonic

from . import config, service
from .contracts import MAX_ENTRIES, MODE_FULL, MODE_LITE, NAMESPACE

_REQUIRED = 'OlivaDiceWebUI'
_EVENT = 'cockpit.control'
_ID = re.compile(r'[a-f0-9]{32}')
_SESSION = re.compile(r'[A-Za-z0-9_-]{43}')


def _official(proc):
    """检查当前加载记录而非包名；同进程插件受信任，元数据不等于签名。"""
    names = proc.get_plugin_list()
    if type(names) is not list or len(names) > MAX_ENTRIES or _REQUIRED not in names:
        return False
    models = proc.plugin_models_dict
    plugin = models.get(_REQUIRED) if type(models) is dict else None
    if (type(plugin) is not dict or plugin.get('namespace') != _REQUIRED
            or plugin.get('model') is None or plugin.get('schedule_init_failed')):
        return False
    source, pages = plugin.get('source'), plugin.get('webui_config')
    return (type(source) is dict and source.get('is_opk') is True
            and type(pages) is list and len(pages) <= MAX_ENTRIES
            and any(type(page) is dict and page.get('type') == 'iframe'
                    and page.get('path') == 'webui/olivadice.html' for page in pages))


def _envelope(event, context):
    # 认证在宿主 /api/plugin_event 完成。只接受从原生控制包映射出的同一菜单上下文。
    api = context.olivos.API
    if (type(event) is not api.Event or event.bot_info is not None
            or type(event.sdk_event) is not api.Control.packet or event.sdk_event.action != 'send'
            or event.plugin_info.get('func_type') != 'menu' or event.plugin_info.get('namespace') != NAMESPACE
            or event.data.namespace != NAMESPACE or event.data.event != _EVENT):
        return None
    packet = event.sdk_event.key
    if type(packet) is not dict or packet.get('target') != {'type': 'plugin', 'fliter': 'rx_only'}:
        return None
    data = packet.get('data')
    if (type(data) is not dict or data.get('action') != 'plugin_menu'
            or data.get('namespace') != NAMESPACE or data.get('event') != _EVENT):
        return None
    web = data.get('webui')
    if type(web) is not dict or web is not getattr(event.data, 'webui', None):
        return None
    session, rid = web.get('session'), web.get('request_id')
    if (type(session) is not str or not _SESSION.fullmatch(session)
            or type(rid) is not str or not _ID.fullmatch(rid)):
        return None
    return web


def _state(manager, snapshot):
    bound = service.webui_bound(manager) if snapshot.ready else None
    fields = config.WEBUI_SWITCHES_FULL if manager.mode == MODE_FULL else config.WEBUI_SWITCHES_LITE
    return {
        'profile': manager.mode, 'generation': snapshot.generation,
        'listen_host': snapshot.listen_host, 'listen_port': snapshot.listen_port,
        'bound': {'host': bound[0], 'port': bound[1]} if bound else None,
        'activities': manager.activity.snapshot(),
        **{name: getattr(snapshot, name) for name in fields},
    }


def _pad(value):
    if type(value) is not str or len(value) != 76:
        return None
    try:
        pad = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return None
    return pad if len(pad) == 55 and len(set(pad)) >= 16 else None


def _reply(event, rid, result):
    try:
        event.send('webui', rid, result)
    except BaseException:
        # 宿主队列不可用时没有第二条回包通道，不重试写入或记录响应内容。
        return


def handle(event, context, current):
    web = _envelope(event, context)
    if web is None:
        return
    manager = context.config
    rid = web['request_id']
    payload = web.get('payload')
    end = monotonic() + 8

    def authorized():
        try:
            return (current(context, manager) and not manager.stopped and monotonic() < end
                    and manager.mode in (MODE_FULL, MODE_LITE) and manager.mode == context.permission_mode
                    and _official(context.proc))
        except BaseException:
            return False

    if not authorized():
        _reply(event, rid, {'ok': False, 'error': 'unavailable'})
        return
    # 宿主继续把同一事件派发给后续插件并覆写 plugin_info。异步回执固定本次路由，
    # 不保留原始控制包、请求正文或其他插件后续修改的 namespace。
    route = copy(event)
    route.plugin_info = dict(event.plugin_info)
    route.sdk_event = None
    route.data = copy(event.data)
    route.data.webui = {'session': web['session'], 'request_id': rid}
    route.data.payload = None
    op = payload.get('op') if type(payload) is dict and len(payload) <= 4 else None
    if type(op) is not str or op not in ('status', 'update', 'reset'):
        _reply(route, rid, {'ok': False, 'error': 'rejected'})
        return

    def fail(reason):
        if op != 'status':
            manager.activity.web(op, 'uncertain' if reason == 'unknown' else 'denied')
        _reply(route, rid, {'ok': False, 'error': reason})

    snapshot = manager.peek_snapshot()
    if not snapshot.valid:
        fail('verifying' if snapshot.error in (config.NOT_LOADED, config.VERIFYING) else 'invalid_config')
        return
    if op == 'status':
        if set(payload) != {'op'} and not (set(payload) == {'op', 'manual'} and payload['manual'] is True):
            fail('rejected')
            return
        if payload.get('manual'):
            manager.activity.web('refresh', 'ok')
        state = _state(manager, snapshot)
        if not authorized() or manager.peek_snapshot() is not snapshot:
            fail('conflict')
            return
        _reply(route, rid, {'ok': True, 'state': state})
        return

    generation = payload.get('generation')
    if type(generation) is not int or generation != snapshot.generation:
        fail('conflict')
        return
    pad = None
    if op == 'reset':
        pad = _pad(payload.get('pad'))
        if set(payload) != {'op', 'generation', 'confirm', 'pad'} or payload['confirm'] is not True or not pad:
            fail('rejected')
            return
        changes = {'reset_key': True}
    else:
        changes = payload.get('changes')
        if (set(payload) != {'op', 'generation', 'changes'} or type(changes) is not dict
                or not 1 <= len(changes) <= 2 or 'reset_key' in changes
                or config._webui_target(changes, manager.mode, snapshot) is None):
            fail('rejected')
            return

    def complete(future):
        try:
            published = future.result()
            if (published is None or not published.valid or manager.peek_snapshot() is not published
                    or not authorized()):
                fail('unknown')
                return
            reply = {'ok': True, 'state': _state(manager, published)}
            if pad is not None:
                # 宿主缓存回包；浏览器的一次性随机掩码只随请求送入，不能替代 TLS。
                if published.generation <= generation or len(published.api_key) != len(pad):
                    fail('unknown')
                    return
                masked = bytes(a ^ b for a, b in zip(published.api_key.encode('ascii'), pad, strict=True))
                reply['masked'] = base64.b64encode(masked).decode('ascii')
            if not authorized() or manager.peek_snapshot() is not published:
                fail('unknown')
                return
            _reply(route, rid, reply)
        except BaseException:
            _reply(route, rid, {'ok': False, 'error': 'unknown'})

    pending = manager.request_webui(changes, generation, authorized)
    if pending is None:
        fail('busy')
    else:
        pending.add_done_callback(complete)
