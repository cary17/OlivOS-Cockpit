"""Cockpit 自身的内存活动摘要。只收固定事件，不接收日志、请求正文或 SDK 对象。"""

import hashlib
import threading
import time
from collections import deque

from .contracts import MODE_FULL

_LIMIT = 256
_CLIENT = {
    'legacy_open': ('session', '建立 MCP 会话'),
    'legacy_closed': ('session', '关闭 MCP 会话'),
    'legacy_invalidated': ('session', '撤销失效会话'),
    'modern': ('session', '收到无状态客户端请求'),
    'discover': ('session', '查询服务能力'),
    'list': ('tool', '查询工具列表'),
    'ping': ('session', '检查服务连通性'),
    'after_send': ('tool', '处理回执后操作'),
}
_SYSTEM = {
    'listen': ('listen', '启动监听'), 'fallback': ('listen', '端口被占用，自动顺延'),
    'bind_error': ('listen', '启动监听失败'), 'stopped': ('listen', '停止监听'),
}
_OUTCOMES = {
    'success': 'ok', 'ok': 'ok', 'denied': 'denied', 'invalid': 'denied', 'error': 'error',
    'timeout_unknown': 'uncertain', 'unknown': 'uncertain', 'attempted': 'uncertain',
    'skipped': 'warn', 'failed': 'error', 'completed': 'ok',
}
# 名称只从本包静态注册表取；没有单独译名时保留已注册的工具名，绝不显示请求自报名称。
_TOOL_TITLES = {
    'status': '查询 Cockpit 运行状态', 'bots': '查询配置账号', 'log': '读取日志',
    'log_search': '检索日志', 'data': '读取插件数据', 'meta': '查询插件包信息',
    'plugins': '查询已安装插件', 'plugin_loaded_list': '查询已加载插件',
    'plugin_diagnose': '诊断插件状态', 'plugin_schedule': '查询调度任务',
    'capabilities': '检查宿主能力', 'plugin_config_get': '读取插件配置',
    'plugin_config_set': '修改插件配置', 'plugin_file_update': '更新插件配置文件',
    'plugin_install': '处理插件安装请求', 'plugin_delete': '请求删除插件',
    'plugin_priority_update': '调整插件优先级', 'terminal_input': '提交虚拟终端输入',
    'test_result': '查询终端测试结果', 'accounts_config': '读取账号配置',
    'accounts_update': '更新账号存档', 'accounts_validate': '校验账号配置',
    'raw_events': '读取原始事件', 'intercept_rules': '访问入站拦截规则',
    'proc_get': '读取加载器属性', 'send': '提交消息发送请求', 'reload': '请求重载插件加载器',
    'self_update': '请求 Cockpit 自更新', 'release_info': '查询发行信息',
}
_SWITCHES = {'enabled': ' Cockpit', 'redaction_enabled': '输出脱敏'}
_FULL = {'full_real_account_write': '真实账号写入', 'full_low_level_access': '底层访问',
         'full_plugin_manage': '插件管理'}
_LITE = {'lite_real_account_read': '真实账号读取'}
_CHANGES = {'listen_host': ('listen', '修改监听地址'), 'listen_port': ('listen', '修改监听端口'),
            'api_key': ('key', '更新访问密钥'), 'denied_paths': ('config', '修改禁止访问的路径规则'),
            'redact_fields': ('config', '修改脱敏字段规则'), 'allow_fields': ('config', '修改保留字段规则')}
_VERSION = {
    'versions': '查询可用版本', 'upgrade': '请求升级 Cockpit', 'rollback': '请求回退 Cockpit',
    'switch': '请求同版跨档', 'upgrade_switch': '请求升级并跨档', 'rollback_switch': '请求回退并跨档',
    'restart': '请求重启插件加载器',
}


def _tool_title(name):
    from .registry import TOOLS  # main 已提前导入；config 与 registry 在导入期相互依赖。
    if type(name) is not str or len(name) > 128 or not any(t.name == name for t in TOOLS):
        return '调用未注册工具'
    short = name.removeprefix('cockpit_')
    if '_send_' in short:
        return '提交消息发送请求 · ' + short.split('_send_', 1)[0]
    return _TOOL_TITLES.get(short, '调用 ' + name)


def client(context, code, outcome='ok', tool=None):
    """只观察已分类的请求与监听结果。诊断失败不能影响 MCP。"""
    try:
        history = getattr(context.config, 'activity', None)
        if history is None:
            return
        if code == 'tool':
            category, event = 'tool', _tool_title(tool)
        else:
            item = _SYSTEM.get(code) or _CLIENT.get(code)
            if item is None:
                return
            category, event = item
        source = 'system' if code in _SYSTEM or code == 'legacy_invalidated' else 'client'
        status = 'error' if code == 'bind_error' else _OUTCOMES.get(outcome, 'uncertain')
        history._add(source, category, event, status)
    except BaseException:
        return


class Activity:
    """一个配置监督器一个环形队列，随 owner 一起释放，不写磁盘。"""

    def __init__(self, mode):
        self._lock = threading.Lock()
        self._records = deque(maxlen=_LIMIT)
        self._sequence = 0
        self._switches = _SWITCHES | (_FULL if mode == MODE_FULL else _LITE)
        self._last = None
        self._invalid = False

    def _add(self, source, category, event, status):
        with self._lock:
            self._sequence += 1
            self._records.appendleft({'id': self._sequence, 'time': time.time_ns() // 1_000_000,
                                      'source': source, 'cat': category, 'event': event, 'status': status})

    def snapshot(self):
        with self._lock:
            return [dict(row) for row in self._records]

    def web(self, operation, result):
        labels = {'reset': ('key', '重置访问密钥'), 'update': ('config', '提交设置变更'),
                  'refresh': ('service', '刷新运行状态')}
        if operation in labels and result in ('ok', 'denied', 'error', 'uncertain'):
            self._add('web', *labels[operation], result)
        elif operation in _VERSION and result in ('ok', 'saved', 'denied', 'error', 'uncertain'):
            self._add('web', 'version', _VERSION[operation], result)

    def config(self, snapshot, source):
        """由监督线程顺序调用。只留非敏感开关和字段摘要，跨验证窗口比较。"""
        if source not in ('file', 'web', 'system'):
            source = 'unknown'
        if not snapshot.valid:
            if not self._invalid:
                self._add(source, 'config', '配置校验未通过', 'error')
            self._invalid = True
            return
        current = {name: getattr(snapshot, name) for name in self._switches}
        for name in _CHANGES:
            current[name] = hashlib.sha256(repr(getattr(snapshot, name)).encode('utf-8')).digest()
        old, self._last = self._last, current
        if old is None or self._invalid:
            self._add('system', 'config', '恢复有效配置' if self._invalid else '加载本地配置', 'ok')
        self._invalid = False
        if old is None:
            return
        for name, value in current.items():
            if old[name] == value:
                continue
            if name in self._switches:
                category = 'service' if name == 'enabled' else 'config'
                event = ('开启' if value else '关闭') + self._switches[name]
            else:
                category, event = _CHANGES[name]
                if name == 'api_key' and source == 'web':
                    event = '重置访问密钥'
                if name == 'listen_port' and source == 'system':
                    event = '写回实际监听端口'
            self._add(source, category, event, 'saved' if category == 'listen' else 'applied')
