"""只建立宿主上下文和 daemon 线程，不接管宿主的进程级设置。"""

import os
import threading

from . import config, raw, registry, service, terminal
from .contracts import MODE_FULL, MODE_LITE, Context, ToolError

try:
    import OlivOS
except BaseException:
    OlivOS = None

_context = None
_manager = None
_thread = None
# 唯一待监督目标（context, manager）；监督线程只追平它，不自己持有归属。
_target = None
# 唯一有限待接替目标：旧实例让出后再尝试一次启动。
_pending = None
_lock = threading.Lock()


def _log(proc, message, level=3):
    try:
        proc.log(level, '[OlivOSCockpit] ' + message)
    except BaseException:
        pass


def _unique(items):
    """按对象身份去重，保持出现顺序；不依赖 __eq__。"""
    result = []
    for item in items:
        if item is not None and not any(item is seen for seen in result):
            result.append(item)
    return result


def _stopped(manager):
    """探测管理器是否已停止；缺失属性视为未停止，探测失败按停止处理。"""
    if manager is None:
        return True
    try:
        state = manager.stopped
    except AttributeError:
        return False
    except BaseException:
        return True
    if callable(state):
        try:
            state = state()
        except BaseException:
            return True
    return state is True


def _teardown(proc, managers, contexts):
    """逐步拆除旧资源：撤权并停止 → 停服务 → 卸载观察 → 卸载拦截。

    每步独立兜底，某一步失败不阻止其他步骤；清引用不代表线程已结束。
    """
    def attempt(action, stage):
        try:
            action()
        except BaseException:
            _log(proc, 'host.cleanup_failed: Could not ' + stage + '.', 4)

    for manager in managers:
        attempt(manager.stop, 'stop configuration supervision')
    attempt(service.request_stop, 'stop the MCP service')
    for context in contexts:
        attempt(lambda: raw.uninstall(context), 'uninstall the raw event observer')
        detach = getattr(registry, 'detach', None)
        if callable(detach):
            attempt(lambda: detach(context), 'detach inbound interception rules')


def _mode():
    """Lite 产物可通过 registry.MODE 声明；缺失时按 Full 处理。"""
    return MODE_LITE if getattr(registry, 'MODE', MODE_FULL) == MODE_LITE else MODE_FULL


def _snapshot_of(manager):
    """只读当前快照；异常交给观察/读取各自的边界处理。"""
    if manager is None:
        return None
    for name in ('peek_snapshot', 'snapshot'):
        reader = getattr(manager, name, None)
        if callable(reader):
            return reader()
    return None


def _ready(manager):
    """监督目标是否已发布可用快照；enabled=false 与无效快照都不算就绪。"""
    try:
        return bool(getattr(_snapshot_of(manager), 'ready', False))
    except BaseException:
        return False


def _raw_policy(context):
    """采集时隔离 Lite 的真实账号原始包，只保留选中的虚拟终端。

    关闭（enabled=false）或配置失效时一律拒绝采集，且每次记录都重读当前
    快照；这样即使 raw.uninstall 失败或残留旧包装器，也不会继续接收数据。
    """
    def accept(record):
        manager = getattr(context, 'config', None)
        snapshot = None
        if manager is not None:
            snapshot = _snapshot_of(manager)
            if getattr(snapshot, 'ready', False) is not True:
                return False
        if context.permission_mode == MODE_FULL:
            return True
        allows = getattr(snapshot, 'allows', None)
        if callable(allows):
            try:
                if allows('real_account_read', MODE_LITE):
                    return True
            except BaseException:
                pass
        # 只认当前有效选择快照，并核对 default 终端三元组；不为 raw 读取做准备动作。
        selected = context.terminal.get('hash') if isinstance(context.terminal, dict) else None
        if type(selected) is not str or record.get('bot_hash') != selected:
            return False
        platform = record.get('platform')
        return (type(platform) is dict
                and platform.get('sdk') == terminal.SDK
                and platform.get('platform') == terminal.PLATFORM
                and platform.get('model') == terminal.MODEL)
    return accept


def _install_raw(context):
    attach = getattr(registry, 'attach', None)
    if callable(attach):
        try:
            attach(context)
        except BaseException:
            _log(context.proc, 'host.interception_unavailable: Could not attach inbound interception hooks.')
    try:
        raw.install(context, policy=_raw_policy(context))
    except BaseException:
        _log(context.proc, 'host.raw_observer_unavailable: Could not attach the raw event observer; other tools remain available.')


def _clear_terminal(context):
    """停用或关闭时清除终端选择与错误；重新就绪后由 prepare 再做有界发现。"""
    state = context.terminal
    if type(state) is not dict:
        return
    state.clear()


def _activate(context):
    """就绪时准备终端并幂等安装观察器与拦截规则。"""
    try:
        terminal.prepare(context)
    except BaseException:
        context.terminal.update(checked=True, error='Debug terminal preparation failed')
    _install_raw(context)
    if context.terminal.get('error'):
        _log(context.proc, 'host.terminal_unavailable: Check that an enabled terminal_link / terminal / default account is configured.')


def _deactivate(context):
    """关闭或失效：停服务、撤销观察与规则、清终端选择。每步独立兜底。

    即使 raw.uninstall 失败，也必须继续 registry.detach 与停服；采集侧的
    就绪门负责让残留包装器不再接收数据。
    """
    detach = getattr(registry, 'detach', None)
    attempts = (
        (service.request_stop, 'stop the MCP service'),
        (lambda: raw.uninstall(context), 'uninstall the raw event observer'),
        (lambda: detach(context) if callable(detach) else None, 'detach inbound interception rules'),
        (lambda: _clear_terminal(context), 'clear the debug terminal selection'),
    )
    for action, stage in attempts:
        try:
            action()
        except BaseException:
            _log(context.proc, 'host.cleanup_failed: Could not ' + stage + '.', 4)


def _current(context, manager):
    """回调归属门：只有当前目标可以发布、prepare 或撤销状态。"""
    target = _target
    return target is not None and target[0] is context and target[1] is manager


def _terminal_tick(context, manager):
    """监督循环的只读终端接缝：仅就绪时验证/重选，不改配置、不清会话、不改代次。"""
    if _stopped(manager) or not _current(context, manager):
        return
    if not _ready(manager):
        return
    try:
        terminal.tick(context)
    except BaseException:
        _log(context.proc, 'host.terminal_check_failed: Could not refresh debug terminal selection.')


def _can_start():
    """service 是否已有可用路径且无未退出尽的旧实例；探测失败按不可启动处理。"""
    probe = getattr(service, 'can_start', None)
    if not callable(probe):
        return True
    try:
        return bool(probe())
    except BaseException:
        return False


def _retry_start(context, manager):
    """只消费当前待接替目标；被其他启动占位时保留，成功后停止重试。"""
    global _pending
    pending = _pending
    if pending is None or pending[0] is not context or pending[1] is not manager:
        return
    if not _current(context, manager) or _stopped(manager) or not _can_start():
        return
    with _lock:
        if _pending is not pending or not _current(context, manager) or _stopped(manager):
            return
        _pending = None
    try:
        snapshot = manager.peek_snapshot()
        result = service.apply_config(context, manager, snapshot, tools=registry.TOOLS)
        if result is False and service.web is not None and not _can_start():
            with _lock:
                if _current(context, manager) and not _stopped(manager) and _pending is None:
                    _pending = pending
    except BaseException:
        _log(context.proc, 'service.retry_failed: Unexpected error while retrying MCP startup.', 4)


def _tool_tick(context, manager):
    """在现有监督线程清理过期或已撤权的工具暂存，不增加线程。"""
    if _stopped(manager) or not _current(context, manager):
        return
    tick = getattr(registry, 'tick', None)
    if callable(tick):
        try:
            tick(context)
        except BaseException:
            _log(context.proc, 'host.staging_cleanup_failed: Could not clear expired or revoked tool staging.', 4)


def _tick(context, manager):
    """每秒监督接缝：终端检查、工具暂存清理与有限接替；健康态不做 reconcile。"""
    _terminal_tick(context, manager)
    _tool_tick(context, manager)
    try:
        _retry_start(context, manager)
    except BaseException:
        _log(context.proc, 'service.handover_failed: Unexpected error while handing over the MCP service.', 4)


def _supervise(context, manager):
    """单监督线程：追平最新目标，宣称退出后才按身份清除 _thread。"""
    global _thread
    try:
        while True:
            _bind(context, manager)
            try:
                manager.run_forever()
            except BaseException:
                _log(context.proc, 'config.monitor_failed: The configuration supervision loop stopped unexpectedly.', 4)
            # 在 init_after 写 _target 的同一把锁内判定退出：
            # 先读目标再抢锁会让"判活后线程退出"的交接丢失。
            with _lock:
                target = _target
                if target is None or (target[0] is context and target[1] is manager):
                    # 仅线程自身清引用；失败路径或 init 不得清一个活线程的引用。
                    if _thread is threading.current_thread():
                        _thread = None
                    return
            context, manager = target
    except BaseException:
        _log(context.proc, 'config.supervision_failed: Could not continue configuration supervision.', 4)


def _bind(context, manager):
    """把监督回调接到给定 manager；回调内部另有归属门。"""
    def log(message, level=3):
        if _current(context, manager) and not _stopped(manager):
            _log(context.proc, message, level)

    manager.set_log(log)
    manager.set_notify(lambda snapshot: _on_config(context, manager, snapshot))
    set_tick = getattr(manager, 'set_tick', None)
    if callable(set_tick):
        set_tick(lambda: _tick(context, manager))



def _on_config(context, manager, snapshot):
    global _pending
    # 停止或已被接替的旧回调不再准备或发布；会话清理仍由服务私有 loop 负责。
    if _stopped(manager) or not _current(context, manager):
        return
    _tool_tick(context, manager)
    if snapshot.ready:
        _activate(context)
    else:
        _deactivate(context)
    try:
        result = service.apply_config(context, manager, snapshot, tools=registry.TOOLS)
    except BaseException:
        _log(context.proc, 'service.config_callback_failed: Unexpected error applying a configuration update.', 4)
        return
    # 无 HTTP 依赖不是暂态；只有旧实例占位才登记一次性接替。
    if result is False and service.web is not None and not _can_start():
        with _lock:
            if _current(context, manager) and not _stopped(manager):
                _pending = (context, manager)


def _apply_context(proc, context, manager):
    """发布新 owner：清旧接替目标，旧回调随即被归属门丢弃。"""
    global _context, _manager, _target, _pending
    if _ready(manager):
        _activate(context)
    else:
        _deactivate(context)
    if service.web is None:
        _log(proc, 'service.dependency_unavailable: Could not import aiohttp; MCP will not listen.', 4)
    with _lock:
        _context = context
        _manager = manager
        _target = (context, manager)
        _pending = None


class Event:
    def init(plugin_event, Proc):
        global _context, _manager, _thread, _target, _pending
        # 在第一个可能失败的操作前先捕获旧引用；失败时仍能按对象身份清理旧资源。
        previous = _context
        previous_manager = _manager
        previous_thread = _thread
        manager = None
        try:
            root = os.getcwd()
            info = getattr(OlivOS, 'infoAPI', None)
            data = getattr(info, 'OlivOS_plugin_data_path', None)
            if type(data) is not str or not data or '\x00' in data:
                raise ToolError('Invalid host data path')
            data_root = os.path.normpath(data if os.path.isabs(data) else os.path.join(root, data))
            # 同 manager 且上下文来源全同才复用原 Context 对象（frozen，不改字段）；
            # 任一来源变化都新建 manager/Context，并撤销旧 owner 的接替目标。
            live = (previous is not None and previous.proc is Proc
                    and not _stopped(previous_manager))
            same = (live and previous.root == root and previous.data_root == data_root
                    and previous.olivos is OlivOS and previous.config is previous_manager)
            if same:
                context = previous
                manager = previous_manager
                # 初始化阶段只保存默认快照，不做阻塞 I/O。
                manager.prepare()
                if _ready(manager):
                    _activate(context)
                else:
                    _deactivate(context)
            else:
                # 旧 manager 必须停止，旧的监督循环才可能返回并接替新目标。
                if previous_manager is not None and not _stopped(previous_manager):
                    try:
                        previous_manager.stop()
                    except BaseException:
                        _log(Proc, 'config.stop_failed: Could not stop the previous configuration supervisor.', 4)
                manager = config.ConfigManager(data_root, _mode())
                manager.prepare()
                _apply_context(Proc, Context(Proc, root, data_root, OlivOS,
                                             previous.terminal if live else {}, manager, _mode()),
                               manager)
        except BaseException:
            # 旧钩子、旧服务与监视线程不能因本次失败失去清理入口；
            # 新建候选尚未发布时也一并按对象身份清理。
            _teardown(Proc, _unique((previous_manager, manager)),
                      _unique((previous, _context)))
            with _lock:
                _context = None
                _manager = None
                _target = None
                _pending = None
                # 清引用不代表线程已结束：活监督器由自身按身份释放归属。
                if previous_thread is None or not previous_thread.is_alive():
                    _thread = None
            _log(Proc, 'host.context_unavailable: Could not prepare the host context; check the working directory and plugin data path.', 4)

    def init_after(plugin_event, Proc):
        global _thread, _manager, _target
        try:
            with _lock:
                if _context is None:
                    return
                manager = _manager if _manager is not None else _context.config
                if manager is None:
                    manager = config.ConfigManager(_context.data_root, _mode())
                    manager.prepare()
                    _manager = manager
                # 先登记目标再判线程：活线程下一轮追平，将死线程由这里接替。
                _target = (_context, manager)
                if _thread is not None and _thread.is_alive():
                    return
                _thread = threading.Thread(
                    target=_supervise, args=(_context, manager),
                    name='OlivOSCockpit-config', daemon=True,
                )
                _thread.start()
        except BaseException:
            _log(Proc, 'config.thread_start_failed: Could not start the configuration supervisor thread.', 4)

    def save(plugin_event, Proc):
        # 每步独立兜底；观察器先于内部拦截器还原，某步失败不妨碍后续清理。
        global _target, _pending
        with _lock:
            manager, context = _manager, _context
            _target = None
            _pending = None
        _teardown(Proc, _unique((manager,)), _unique((context,)))
