"""官方 WebUI 菜单桥；不提供独立 HTTP 路由，不接触其他插件的代码。"""

import base64
import binascii
import hashlib
import re
import secrets
import threading
from collections import namedtuple
from copy import copy
from time import monotonic
from weakref import ref

from . import config, self_update, service
from .contracts import MAX_ENTRIES, MODE_FULL, MODE_LITE, NAMESPACE, VERSION, ToolError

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
        'profile': manager.mode, 'version': VERSION, 'generation': snapshot.generation,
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
        return event.send('webui', rid, result) is True
    except BaseException:
        # 宿主队列不可用时没有第二条回包通道，不重试写入或记录响应内容。
        return False


# 查询与安装共享一个无排队名额；阻塞的下载即使超时也不补开线程。
_VERSION_SLOT = threading.Lock()
_Receipt = namedtuple('_Receipt', 'context owner generation token expires profile version digest')
_pending_restart = None


def _version_request(payload, mode):
    op = payload['op']
    if op == 'versions':
        page = payload.get('page')
        if set(payload) == {'op', 'page'} and type(page) is int and 1 <= page <= 1000:
            return op
        return None
    if payload.get('confirm') is not True:
        return None
    if op == 'restart':
        token = payload.get('receipt')
        if (set(payload) == {'op', 'generation', 'receipt', 'confirm'}
                and type(token) is str and _ID.fullmatch(token)):
            return op
        return None
    if set(payload) != {'op', 'generation', 'version', 'target_profile', 'sha256', 'confirm'}:
        return None
    profile, digest = payload['target_profile'], payload['sha256']
    if (profile not in (MODE_FULL, MODE_LITE) or type(digest) is not str
            or not re.fullmatch('[a-f0-9]{64}', digest)):
        return None
    try:
        direction = self_update.direction(payload['version'])
    except ToolError:
        return None
    if direction == 'same':
        return 'switch' if mode != profile else 'same'
    return direction + ('_switch' if mode != profile else '')


def _versions(context, route, rid, payload, generation, authorized, deadline):
    manager = context.config
    action = _version_request(payload, manager.mode)
    op = payload['op']
    if action is None:
        _reply(route, rid, {'ok': False, 'error': 'rejected'})
        return
    if action == 'same':
        _reply(route, rid, {'ok': True, 'updated': False})
        return
    # 菜单事件会传给后续插件；已校验字段均为标量，只复制这份有界请求。
    payload = dict(payload)
    if not _VERSION_SLOT.acquire(blocking=False):
        _reply(route, rid, {'ok': False, 'error': 'busy'})
        return

    def guard():
        if not authorized():
            raise ToolError('WebUI authorization unavailable')
        current = manager.peek_snapshot()
        if not current.valid or current.generation != generation:
            raise ToolError('WebUI authorization changed')

    def record(status):
        try:
            manager.activity.web(action, status)
        except BaseException:
            # 诊断失败不得中断回执或改变已写入的结果。
            return

    def run():
        global _pending_restart
        error = {'versions': 'lookup_failed', 'install': 'update_failed', 'restart': 'restart_failed'}[op]
        try:
            guard()
            owner = hashlib.sha256(route.data.webui['session'].encode('ascii')).digest()
            if op == 'versions':
                result = self_update.release_page(payload['page'], deadline)
                guard()
            elif op == 'install':
                args = {key: payload[key] for key in ('version', 'target_profile', 'confirm')}
                result = self_update._install(context, args, deadline, guard, expected_sha256=payload['sha256']).data
                error = 'unknown'
                guard()
                if result['updated']:
                    # send 只表示回包入队：浏览器收到并核对后才能携带一次性回执请求重载。
                    token = secrets.token_hex(16)
                    _pending_restart = _Receipt(ref(context), owner, generation, token, monotonic() + 30,
                                                result['profile'], result['version'], result['sha256'])
                    result['receipt'] = token
            else:
                pending = _pending_restart
                if (pending is None or pending.context() is not context or pending.owner != owner
                        or pending.generation != generation or monotonic() >= pending.expires
                        or not secrets.compare_digest(pending.token, payload['receipt'])):
                    error = 'rejected'
                    raise ToolError('No matching WebUI update receipt')
                _pending_restart = None
                self_update.restart_verified(context, pending.profile, pending.version, pending.digest,
                                             min(deadline, pending.expires), guard)
                result = {'restart': 'requested'}
            record('saved' if op == 'install' else 'ok')
            if not _reply(route, rid, {'ok': True, **result}) and op == 'install':
                _pending_restart = None
        except BaseException as exc:
            if isinstance(exc, self_update.UpdateUncertain) or (op == 'install' and not isinstance(exc, ToolError)):
                error = 'unknown'
            if error != 'unknown' and monotonic() < deadline:
                if not authorized():
                    error = 'unavailable'
                elif manager.peek_snapshot().generation != generation:
                    error = 'conflict'
            record('uncertain' if error == 'unknown' else 'error')
            _reply(route, rid, {'ok': False, 'error': error})
        finally:
            _VERSION_SLOT.release()

    try:
        threading.Thread(target=run, daemon=True, name='OlivOSCockpit-version').start()
    except BaseException:
        _VERSION_SLOT.release()
        _reply(route, rid, {'ok': False, 'error': 'busy'})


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
    op = payload.get('op') if type(payload) is dict and len(payload) <= 6 else None
    if type(op) is not str or op not in ('status', 'update', 'reset', 'versions', 'install', 'restart'):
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

    generation = snapshot.generation if op == 'versions' else payload.get('generation')
    if type(generation) is not int or generation != snapshot.generation:
        fail('conflict')
        return
    if op in ('versions', 'install', 'restart'):
        _versions(context, route, rid, payload, generation, authorized, end)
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
