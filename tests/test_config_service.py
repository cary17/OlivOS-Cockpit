"""配置驱动服务边界测试；不依赖 aiohttp，使用最小请求桩。"""

import asyncio
import concurrent.futures
import errno
import json
import ntpath
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OlivOSCockpit import config, protocol, redaction, service  # noqa: E402
from OlivOSCockpit.contracts import (  # noqa: E402
    CALL_TIMEOUT,
    Context,
    Outcome,
    ToolSpec,
    object_schema,
)

CONTEXT = Context(None, '/unused', '/unused/data')
KEY = 'OlivOS-' + 'A' * 16 + 'b' * 8 + '1' * 8
NEW_KEY = 'OlivOS-' + 'B' * 16 + 'c' * 8 + '2' * 8


class ControlPathTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(config, 'os', SimpleNamespace(path=ntpath, sep=ntpath.sep)))
        self.enterContext(patch.object(config.fs, 'os', SimpleNamespace(path=ntpath, sep=ntpath.sep)))
        self.enterContext(patch.object(config.fs, '_WINDOWS', True))

    def test_windows_control_roots_require_qualified_absolute_paths(self):
        for root in (None, '', '.', 'C:', r'C:plugin\data', r'\plugin\data', '/plugin/data',
                     r'C:\plugin\..\data', 'C:/plugin/../data', r'C:\plugin/../data',
                     r'\\server\share\plugin/../data', 'C:/plugin/\x00data'):
            with self.subTest(root=root):
                self.assertIsNone(config.control_dir(root))
                self.assertTrue(config.is_protected(root, 'Other/config.json'))

    def test_windows_drive_and_unc_roots_keep_native_path_semantics(self):
        for root in (r'C:\插件 数据', 'C:/插件 数据', r'\\server\share\插件 数据'):
            with self.subTest(root=root):
                control = ntpath.join(ntpath.normpath(root), config.NAMESPACE_DIR, config.CONTROL_DIR)
                self.assertEqual(config.control_dir(root), control)
                self.assertTrue(config.is_protected(root, control + r'\config.json'))
                self.assertTrue(config.is_protected(root, control.swapcase() + r'\config.json'))
                self.assertFalse(config.is_protected(root, 'Other/config.json'))
                self.assertFalse(config.is_protected(root, ntpath.join(root, 'Other', 'config.json')))
                self.assertFalse(config.is_protected(root, 'OlivOSCockpit/control-other/config.json'))

    def test_windows_protected_paths_reject_raw_parent_components(self):
        root = r'C:\plugin\data'
        for path in (None, '', 'Other/../Other/config.json', r'Other\..\Other\config.json',
                     r'Other/..\Other\config.json', 'C:/plugin/data/Other/../Other/config.json',
                     r'C:\plugin\data\Other/../Other\config.json',
                     '/unqualified/config.json', r'\unqualified\config.json', 'Other/\x00config.json'):
            with self.subTest(path=path):
                self.assertTrue(config.is_protected(root, path))


class SiteStub:
    """记录 start/stop 的最小 TCPSite 替身；实例进入共享列表供断言。"""

    registry = None

    def __init__(self, runner, host, port):
        self.runner, self.host, self.port = runner, host, port
        self.started = False
        self.stopped = False
        if SiteStub.registry is not None:
            SiteStub.registry.append(self)

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True


class RunnerStub:
    setup_gate = None

    def __init__(self, app, handle_signals=False):
        self.app = app

    async def setup(self):
        gate = RunnerStub.setup_gate
        if gate is not None:
            gate.entered.set()
            while not gate.released.is_set():
                await asyncio.sleep(0.005)

    async def cleanup(self):
        pass


def stub_web(sites, setup_gate=None):
    """构造 service.web 替身；setup_gate 提供 entered/released 两个 Event。"""
    SiteStub.registry = sites
    RunnerStub.setup_gate = setup_gate
    return SimpleNamespace(TCPSite=SiteStub, AppRunner=RunnerStub)


def gate():
    holder = SimpleNamespace(entered=threading.Event(),
                             released=threading.Event())
    return holder


class Manager:
    def __init__(self, **values):
        values.setdefault('api_key', KEY)
        values.setdefault('generation', 1)
        values.setdefault('listen_host', '127.0.0.1')
        values.setdefault('listen_port', 8767)
        values.setdefault('redaction_enabled', True)
        values.setdefault('redact_fields', [])
        values.setdefault('allow_fields', [])
        self.values = values
        self.snapshot_calls = 0
        self.permitted = True

    def snapshot(self):
        self.snapshot_calls += 1
        return SimpleNamespace(**self.values)

    def allowed(self, permission=None):
        return self.permitted

    def rotate(self, key, generation):
        self.values['api_key'] = key
        self.values['generation'] = generation


class Headers:
    def __init__(self, values):
        self.values = values

    def get(self, name, default=None):
        for key, value in self.values:
            if key.lower() == name.lower():
                return value
        return default

    def getall(self, name, default=None):
        found = [value for key, value in self.values if key.lower() == name.lower()]
        return found if found else ([] if default is None else default)


class Content:
    def __init__(self, data):
        self.data = data

    async def read(self, count):
        chunk, self.data = self.data[:count], self.data[count:]
        return chunk


class Request:
    method = 'POST'

    def __init__(self, body, headers):
        self.headers = headers
        self.content = Content(body)
        self.content_length = len(body)


def modern_body(tool=None, arguments=None):
    meta = {protocol.META_VERSION: protocol.MODERN_VERSION,
            protocol.META_CAPABILITIES: {}}
    params = {'_meta': meta}
    if tool is not None:
        params['name'] = tool
        params['arguments'] = arguments or {}
    return {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call' if tool else 'tools/list',
            'params': params}


def headers(token=None, session=None, tool='echo'):
    values = [('Content-Type', 'application/json'),
              ('MCP-Protocol-Version', protocol.MODERN_VERSION),
              ('Mcp-Method', 'tools/call'),
              ('Mcp-Name', tool)]
    if token is not None:
        values.append(('Authorization', 'Bearer ' + token))
    if session is not None:
        values.append(('Mcp-Session-Id', session))
    return Headers(values)


def make_service(manager, tools):
    return service._Service(CONTEXT, None, tools, CALL_TIMEOUT, manager)


class ConfigServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.proc = SimpleNamespace(log=lambda *args: None)
        self.tool = ToolSpec('echo', 'echo', object_schema({'value': {'type': 'string'}}),
                             self._echo)
        self.service = make_service(Manager(), (self.tool,))

    def tearDown(self):
        self.service.close()

    def _echo(self, ctx, args):
        self.calls.append(dict(args))
        return Outcome({'echo': args.get('value', 'ok')})

    async def post(self, body, request_headers, rotate=None):
        """rotate='dispatch' 在分派返回后、边界检查前切换代次；
        rotate='error' 在首个错误响应编码后切换代次。"""
        replies = []

        async def write(_request, reply):
            replies.append(reply)
            return 'sent'

        patches = [patch.object(self.service, '_write', write)]
        if rotate == 'dispatch':
            original = self.service._dispatch

            async def dispatch(req, policy, *rest):
                reply, task = await original(req, policy, *rest)
                self.service.manager.rotate(NEW_KEY, 2)
                return reply, task

            patches.append(patch.object(self.service, '_dispatch', dispatch))
        elif rotate == 'error':
            original = self.service._error_reply
            state = {'n': 0}

            def error_reply(*args, **kwargs):
                result = original(*args, **kwargs)
                state['n'] += 1
                if state['n'] == 1:
                    self.service.manager.rotate(NEW_KEY, 2)
                return result

            patches.append(patch.object(self.service, '_error_reply', error_reply))
        raw = json.dumps(body).encode()
        for item in patches:
            item.start()
        try:
            await self.service.handle(Request(raw, request_headers))
        finally:
            for item in patches:
                item.stop()
        return replies[0]

    async def test_missing_key_rejects_even_with_bearer(self):
        self.service.manager.values['api_key'] = ''
        reply = await self.post(modern_body(), headers(token=KEY))
        self.assertEqual(reply.status, 401)
        self.assertEqual(self.calls, [])

    async def test_key_rotation_invalidates_legacy_session(self):
        init = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': protocol.DEFAULT_LEGACY, 'capabilities': {},
            'clientInfo': {'name': 'client', 'version': '1.0'}}}
        legacy_headers = Headers([('Content-Type', 'application/json'),
                                  ('Authorization', 'Bearer ' + KEY)])
        reply = await self.post(init, legacy_headers)
        self.assertEqual(reply.status, 200)
        session = dict(reply.headers)['Mcp-Session-Id']

        self.service.manager.rotate(NEW_KEY, 2)
        listing = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
        stale = Headers([('Content-Type', 'application/json'),
                         ('Authorization', 'Bearer ' + NEW_KEY),
                         ('Mcp-Session-Id', session)])
        reply = await self.post(listing, stale)
        self.assertEqual(reply.status, 404)

    async def test_authorization_runs_before_handler_and_denies(self):
        self.service.manager.permitted = False
        reply = await self.post(modern_body('echo', {'value': 'x'}),
                                headers(token=KEY))
        payload = json.loads(reply.body)['result']
        self.assertTrue(payload['isError'])
        self.assertEqual(self.calls, [])

    async def test_authorization_allows_when_snapshot_permits(self):
        reply = await self.post(modern_body('echo', {'value': 'x'}), headers(token=KEY))
        payload = json.loads(reply.body)['result']
        self.assertFalse(payload['isError'])
        self.assertEqual(self.calls, [{'value': 'x'}])

    async def test_stale_generation_is_denied_in_worker(self):
        spec = self.tool
        self.service.manager.rotate(NEW_KEY, 2)
        self.assertFalse(self.service._authorized_now(spec, {}, 1))
        self.assertTrue(self.service._authorized_now(spec, {}, 2))

    async def test_rotated_key_blocks_after_send(self):
        fired = threading.Event()

        def handler(ctx, args):
            return Outcome({'ok': True}, after_send=fired.set)

        manager = Manager()
        svc = make_service(manager, (ToolSpec('reload', 'reload', object_schema(), handler),))

        async def write(_request, reply):
            manager.rotate(NEW_KEY, 2)
            return 'sent'

        raw = json.dumps(modern_body('reload', {})).encode()
        try:
            with patch.object(svc, '_write', write):
                await svc.handle(Request(raw, headers(token=KEY)))
            await asyncio.to_thread(fired.wait, 0.2)
            self.assertFalse(fired.is_set())
        finally:
            svc.close()

    async def test_redaction_disabled_returns_original_values(self):
        self.service.manager.values['redaction_enabled'] = False
        secret = 'password=raw-value'
        self.calls.clear()

        def echo(ctx, args):
            return Outcome({'message': secret, 'password': 'raw-password'})

        self.service.tools = (ToolSpec('echo', 'echo', object_schema(), echo),)
        self.service.by_name = {tool.name: tool for tool in self.service.tools}
        reply = await self.post(modern_body('echo', {}), headers(token=KEY))
        result = json.loads(reply.body)['result']
        self.assertEqual(result['structuredContent']['message'], secret)
        self.assertEqual(result['structuredContent']['password'], 'raw-password')
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])

    async def test_redaction_enabled_still_applies(self):
        reply = await self.post(modern_body('echo', {'value': 'password=raw'}), headers(token=KEY))
        result = json.loads(reply.body)['result']
        self.assertNotIn('password=raw', reply.body.decode())
        self.assertTrue(result['_meta']['redacted'])

    async def test_reconcile_binds_rebinds_and_stops_without_rebuilding_pool(self):
        sites = []

        class Site:
            def __init__(self, runner, host, port):
                self.host, self.port, self.started, self.stopped = host, port, False, False
                sites.append(self)

            async def start(self):
                self.started = True

            async def stop(self):
                self.stopped = True

        manager = Manager()
        svc = make_service(manager, ())
        logs = []
        svc.context = replace(svc.context, proc=SimpleNamespace(
            log=lambda level, text: logs.append((level, text))))
        svc.runner = object()
        pool = svc.pool
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=Site)):
                await svc._reconcile()
                self.assertEqual((sites[-1].host, sites[-1].port), ('127.0.0.1', 8767))
                manager.values['listen_port'] = 9000
                await svc._reconcile()
                self.assertTrue(sites[-2].stopped)
                self.assertEqual(sites[-1].port, 9000)
                session = svc.sessions.create()
                svc.sessions.create()
                manager.values['api_key'] = ''
                await svc._reconcile()
                await svc._reconcile()
                self.assertTrue(sites[-1].stopped)
                self.assertFalse(svc.sessions.valid(session))
                self.assertIs(svc.pool, pool)
                self.assertEqual([(level, text) for level, text in logs
                                  if 'client.legacy_invalidated:' in text], [
                    (2, '[OlivOSCockpit] client.legacy_invalidated: 2 MCP session(s); configuration no longer ready.'),
                ])
        finally:
            svc.close()

    def test_apply_config_without_http_dependency_reports_failure(self):
        # 缺少 aiohttp 时不得假装已启动，也不能抛异常到监督线程。
        with patch.object(service, 'web', None):
            self.assertFalse(service.apply_config(CONTEXT, self.service.manager))
            self.assertFalse(service.request_stop())

    def test_unready_snapshot_never_listens(self):
        manager = Manager()
        manager.values['api_key'] = ''
        with patch.object(service, 'web', SimpleNamespace()):
            self.assertTrue(service.apply_config(CONTEXT, manager))
        self.assertIsNone(service._ACTIVE)

    # ---- 交接：旧池未退尽不补新池，旧回调不能停掉新 owner ----------------

    def test_pool_drain_gate_blocks_second_pool_until_workers_exit(self):
        hold = threading.Event()
        pool = service._Pool(CONTEXT)

        def blocking(_ctx, _args):
            hold.wait(3)
            return Outcome({})

        spec = ToolSpec('block', 'block', object_schema(), blocking)
        loop = asyncio.new_event_loop()
        try:
            task = service._Task(spec, {}, loop, loop.create_future())
            self.assertTrue(pool.submit(task))
            # close 只发哨兵：阻塞中的 worker 仍在，池不能当作已回收。
            pool.close()
            self.assertFalse(pool.drained.is_set())
            with patch.object(service, '_RETIRED', SimpleNamespace(pool=pool)), \
                    patch.object(service, '_ACTIVE', None), \
                    patch.object(service, 'web', SimpleNamespace()):
                self.assertFalse(service.can_start())
            hold.set()
            self.assertTrue(pool.drained.wait(3))
            with patch.object(service, '_RETIRED', SimpleNamespace(pool=pool)), \
                    patch.object(service, '_ACTIVE', None), \
                    patch.object(service, 'web', SimpleNamespace()):
                self.assertTrue(service.can_start())
        finally:
            loop.close()

    def test_apply_config_never_stops_a_live_foreign_owner(self):
        class Foreign:
            context = CONTEXT
            manager = Manager()
            stopped = False

            def request_stop(self):
                self.stopped = True

            def schedule_reconcile(self):
                self.stopped = True

        owner = Foreign()
        with patch.object(service, '_ACTIVE', owner), \
                patch.object(service, 'web', SimpleNamespace()):
            # 别的 manager 仍存活：不能停掉当前 owner 的实例。
            self.assertFalse(service.apply_config(CONTEXT, Manager()))
            self.assertFalse(owner.stopped)
            owner.manager.stopped = True
            self.assertFalse(service.apply_config(CONTEXT, Manager()))
            self.assertTrue(owner.stopped)

    # ---- BUG-18：代次变化窗口保留已接受通知与既有错误状态 -----------------

    async def _legacy_session(self):
        init = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': protocol.DEFAULT_LEGACY, 'capabilities': {},
            'clientInfo': {'name': 'client', 'version': '1.0'}}}
        legacy_headers = Headers([('Content-Type', 'application/json'),
                                  ('Authorization', 'Bearer ' + KEY)])
        reply = await self.post(init, legacy_headers)
        self.assertEqual(reply.status, 200)
        return dict(reply.headers)['Mcp-Session-Id']

    async def test_generation_change_keeps_accepted_legacy_notification(self):
        session = await self._legacy_session()
        note = {'jsonrpc': '2.0', 'method': 'notifications/initialized'}
        reply = await self.post(note, Headers([
            ('Content-Type', 'application/json'),
            ('Authorization', 'Bearer ' + KEY),
            ('Mcp-Session-Id', session)]), rotate='dispatch')
        self.assertEqual(reply.status, 202)
        self.assertEqual(reply.body, b'')

    async def test_generation_change_replaces_tool_result_and_blocks_after_send(self):
        fired = threading.Event()

        def handler(ctx, args):
            return Outcome({'ok': True}, after_send=fired.set)

        self.service.tools = (ToolSpec('pingback', 'pingback', object_schema(), handler),)
        self.service.by_name = {tool.name: tool for tool in self.service.tools}
        reply = await self.post(modern_body('pingback', {}), headers(token=KEY, tool='pingback'),
                                rotate='dispatch')
        payload = json.loads(reply.body)['result']
        self.assertTrue(payload['isError'])
        self.assertEqual(payload['structuredContent'],
                         {'error': 'Outbound redaction failed safely', 'redacted': True})
        await asyncio.to_thread(fired.wait, 0.2)
        self.assertFalse(fired.is_set())

    async def test_generation_change_preserves_reject_status_and_code(self):
        cases = []
        # 未知 session：404
        cases.append((
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            Headers([('Content-Type', 'application/json'),
                     ('Authorization', 'Bearer ' + KEY),
                     ('Mcp-Session-Id', 'unknown')]), 404, protocol.INVALID_REQUEST))
        # 显式 id:null：非法请求 id
        cases.append((
            {'jsonrpc': '2.0', 'id': None, 'method': 'tools/list'},
            Headers([('Content-Type', 'application/json'),
                     ('Authorization', 'Bearer ' + KEY)]), 400, protocol.INVALID_REQUEST))
        # 缺 method
        cases.append((
            {'jsonrpc': '2.0', 'id': 1},
            Headers([('Content-Type', 'application/json'),
                     ('Authorization', 'Bearer ' + KEY)]), 400, protocol.INVALID_REQUEST))
        # 非法 params
        cases.append((
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': 'bad'},
            Headers([('Content-Type', 'application/json'),
                     ('Authorization', 'Bearer ' + KEY)]), 400, protocol.INVALID_PARAMS))
        # 无 id initialize
        cases.append((
            {'jsonrpc': '2.0', 'method': 'initialize', 'params': {
                'protocolVersion': protocol.DEFAULT_LEGACY, 'capabilities': {},
                'clientInfo': {'name': 'client', 'version': '1.0'}}},
            Headers([('Content-Type', 'application/json'),
                     ('Authorization', 'Bearer ' + KEY)]), 400, protocol.INVALID_REQUEST))
        for body, request_headers, status, code in cases:
            with self.subTest(code=code):
                self.service.manager.values['api_key'] = KEY
                self.service.manager.values['generation'] = 1
                reply = await self.post(body, request_headers, rotate='error')
                self.assertEqual(reply.status, status)
                payload = json.loads(reply.body)
                self.assertEqual(payload['error']['code'], code)
                self.assertNotEqual(reply.body, b'')

    # ---- BUG-19：会话单锁查询 ---------------------------------------------

    async def test_dispatch_queries_sessions_once(self):
        sessions = self.service.sessions
        session = await self._legacy_session()
        listing = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
        with patch.object(sessions, 'lookup', wraps=sessions.lookup) as lookup:
            reply = await self.post(listing, Headers([
                ('Content-Type', 'application/json'),
                ('Authorization', 'Bearer ' + KEY),
                ('Mcp-Session-Id', session)]))
        self.assertEqual(reply.status, 200)
        self.assertEqual(lookup.call_count, 1)

    # ---- OPT-03：启动/停止窗口与 reconcile 收敛 ----------------------------

    def _loop_service(self, manager):
        svc = make_service(manager, ())
        svc.app = object()
        return svc

    async def test_startup_reconcile_races_converge(self):
        sites = []
        manager = Manager()
        svc = self._loop_service(manager)
        pool = svc.pool
        original = svc._reconcile
        peak = {'current': 0, 'max': 0}

        async def reconcile():
            peak['current'] += 1
            peak['max'] = max(peak['max'], peak['current'])
            try:
                await original()
            finally:
                peak['current'] -= 1

        svc._reconcile = reconcile
        thread = threading.Thread(target=service._run_loop, args=(svc,), daemon=True)
        try:
            with patch.object(service, 'web', stub_web(sites)):
                thread.start()
                # setup/start 期间改端口、连续发布、撤 key；最终收敛到最新快照。
                for port in (9001, 9002):
                    manager.values['listen_port'] = port
                    svc.schedule_reconcile()
                manager.rotate(NEW_KEY, 2)
                svc.schedule_reconcile()
                manager.values['api_key'] = ''
                svc.schedule_reconcile()
                svc.request_stop()
                thread.join(5)
                self.assertFalse(thread.is_alive())
        finally:
            svc.close()
        self.assertLessEqual(peak['max'], 1)
        self.assertIs(svc.pool, pool)
        # 已启动的监听最终都已停止；快照未就绪后不再出现新监听。
        for site in sites:
            if site.started:
                self.assertTrue(site.stopped)

    async def test_stop_before_loop_publish_never_listens(self):
        sites = []
        manager = Manager()
        svc = self._loop_service(manager)
        setup_gate = gate()
        thread = threading.Thread(target=service._run_loop, args=(svc,), daemon=True)
        try:
            with patch.object(service, 'web', stub_web(sites, setup_gate)):
                thread.start()
                self.assertTrue(setup_gate.entered.wait(2))
                # loop 尚未发布：停止意图由 close/_closed 记住，不能丢弃。
                svc.request_stop()
                setup_gate.released.set()
                thread.join(5)
                self.assertFalse(thread.is_alive())
        finally:
            svc.close()
        self.assertEqual(sites, [])
        self.assertIsNone(svc.loop)

    def test_managed_publish_refused_after_manager_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            root = os.path.realpath(directory)
            data_root = os.path.join(root, 'data')
            os.makedirs(data_root)
            manager = config.ConfigManager(data_root, 'full')
            manager.refresh()  # 首次轮询生成两份模板
            control = Path(config.control_dir(data_root))
            template = json.loads((control / config.CONFIG_NAME).read_text('utf-8'))
            template['server']['api_key'] = KEY
            template['enabled'] = True
            (control / config.CONFIG_NAME).write_text(json.dumps(template), encoding='utf-8')
            manager.refresh()
            manager.refresh()
            self.assertTrue(manager.snapshot().ready)
            entered = threading.Event()
            released = threading.Event()
            holder = SimpleNamespace(entered=entered, released=released)

            def gated_build(svc):
                entered.set()
                released.wait(2)
                svc.app = object()
                return object()

            context = Context(self.proc, root, data_root)
            results = []

            def apply():
                with patch.object(service, 'web', stub_web([])):
                    with patch.object(service, '_build_app', gated_build):
                        results.append(service.apply_config(context, manager))
            thread = threading.Thread(target=apply, daemon=True)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                # 发布前 manager 停止：拒绝发布并关闭已建池，不留新监听。
                manager.stop()
                released.set()
                thread.join(5)
                self.assertFalse(thread.is_alive())
            finally:
                released.set()
                service.request_stop()
            self.assertEqual(results, [True])
            self.assertIsNone(service._ACTIVE)
            self.assertFalse(service.request_stop())

    def test_stop_blocks_late_config_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            root = os.path.realpath(directory)
            data_root = os.path.join(root, 'data')
            os.makedirs(data_root)
            manager = config.ConfigManager(data_root, 'full')
            manager.refresh()
            manager.refresh()
            template = json.loads(
                (Path(config.control_dir(data_root)) / config.CONFIG_NAME).read_text('utf-8'))
            template['server']['api_key'] = KEY
            template['enabled'] = True
            (Path(config.control_dir(data_root)) / config.CONFIG_NAME).write_text(
                json.dumps(template), encoding='utf-8')
            manager.refresh()
            manager.refresh()
            self.assertTrue(manager.snapshot().ready)
            generation = manager.snapshot().generation

            entered = threading.Event()
            released = threading.Event()
            original = config._read_file
            state = {'gated': False}

            def gated_read(dir_fd, name):
                result = original(dir_fd, name)
                if not state['gated']:
                    state['gated'] = True
                    entered.set()
                    released.wait(2)
                return result

            reader = threading.Thread(target=manager.refresh, daemon=True)
            try:
                with patch.object(config, '_read_file', gated_read):
                    reader.start()
                    self.assertTrue(entered.wait(2))
                    manager.stop()
                    released.set()
                    reader.join(5)
                    self.assertFalse(reader.is_alive())
                    # stop 后的迟到轮询不能恢复授权或发布新快照。
                    manager.refresh()
                    manager.refresh()
            finally:
                released.set()
            snapshot = manager.snapshot()
            self.assertFalse(snapshot.ready)
            self.assertFalse(snapshot.valid)
            self.assertGreater(snapshot.generation, generation)


class PluginManagePermissionTests(unittest.TestCase):
    """OPK 管理权限默认关闭；保留旧配置缺省行为。"""

    def test_truth_table(self):
        def snapshot(**values):
            base = dict(api_key=KEY, valid=True, enabled=True, full_real_account_write=True,
                        full_plugin_manage=True)
            base.update(values)
            return config.Snapshot(**base)

        self.assertTrue(snapshot().allows('plugin_manage', 'full'))
        self.assertFalse(snapshot(full_plugin_manage=False)
                         .allows('plugin_manage', 'full'))
        self.assertFalse(snapshot(full_real_account_write=False)
                         .allows('plugin_manage', 'full'))
        self.assertFalse(snapshot(valid=False).allows('plugin_manage', 'full'))
        self.assertFalse(snapshot(api_key='').allows('plugin_manage', 'full'))
        self.assertFalse(snapshot().allows('plugin_manage', 'lite'))
        self.assertFalse(snapshot().allows('plugin_manage', 'bogus'))
        # 其他权限不因新开关放宽。
        self.assertFalse(snapshot(full_plugin_manage=False, full_real_account_write=False)
                         .allows('low_level_access', 'full'))

    def test_template_and_old_config_omission(self):
        default = config.config_template()['permissions']['full']['real_account_write']
        self.assertIs(default['plugin_manage'], False)
        with tempfile.TemporaryDirectory() as directory:
            root = os.path.realpath(directory)
            data_root = os.path.join(root, 'data')
            os.makedirs(data_root)
            manager = config.ConfigManager(data_root, 'full')
            try:
                manager.refresh()
                manager.refresh()
                path = Path(config.control_dir(data_root)) / config.CONFIG_NAME
                path.write_text(json.dumps({'api_key': KEY, 'full_real_account_write': True}),
                                encoding='utf-8')
                for _ in range(4):
                    manager.refresh()
                data = json.loads(path.read_text('utf-8'))
                data['enabled'] = True
                path.write_text(json.dumps(data), encoding='utf-8')
                for _ in range(4):
                    manager.refresh()
                data = json.loads(path.read_text('utf-8'))
                write = data['permissions']['full']['real_account_write']
                self.assertNotIn('plugin_manage', write)
                snapshot = manager.snapshot()
                self.assertTrue(snapshot.valid and snapshot.ready)
                self.assertIs(snapshot.full_plugin_manage, False)
                self.assertFalse(snapshot.allows('plugin_manage', 'full'))
                write['plugin_manage'] = True
                path.write_text(json.dumps(data), encoding='utf-8')
                manager.refresh()
                manager.refresh()
                self.assertTrue(manager.snapshot().allows('plugin_manage', 'full'))
                write['plugin_manage'] = 'yes'
                path.write_text(json.dumps(data), encoding='utf-8')
                manager.refresh()
                manager.refresh()
                self.assertFalse(manager.snapshot().valid)
            finally:
                manager.stop()


class ConfigMigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cockpit-migration-')
        self.addCleanup(temp.cleanup)
        self.data_root = os.path.realpath(temp.name)
        self.control = Path(config.control_dir(self.data_root))
        self.control.mkdir(parents=True)
        self.path = self.control / config.CONFIG_NAME
        self.rules = self.control / config.REDACTION_NAME
        self.rules.write_text('{\n  "redact_fields": ["私密"], "allow_fields": []\n}', encoding='utf-8')
        self.manager = config.ConfigManager(self.data_root, 'lite')
        self.addCleanup(self.manager.stop)

    def test_startup_migrates_once_without_activating_disabled_permissions(self):
        paths = ['Demo/内部', 'Demo/内部', 'Other/private']
        legacy = dict(api_key=KEY, listen_host='localhost', listen_port=8973,
                      redaction_enabled=False, denied_paths=paths, lite_real_account_read=True,
                      full_real_account_write=False, full_low_level_access=True,
                      full_plugin_install=True, full_plugin_delete=True)
        self.path.write_text(json.dumps(legacy), encoding='utf-8')
        before = self.path.read_bytes()
        rules = self.rules.read_bytes()
        self.manager.refresh()
        self.assertEqual(self.path.read_bytes(), before)
        with patch.object(config.fs, 'preserve_permissions', wraps=config.fs.preserve_permissions) as preserve:
            self.manager.refresh()
        preserve.assert_called_once()
        migrated = self.path.read_bytes()
        self.assertEqual(json.loads(migrated), {
            'version': 3,
            'enabled': False,
            'server': {'api_key': KEY, 'listen_host': 'localhost', 'listen_port': 8973},
            'privacy': {'redaction_enabled': False, 'denied_paths': paths},
            'permissions': {'lite': {'real_account_read': True}, 'full': {'real_account_write': {
                'enabled': False, 'low_level_access': True, 'plugin_manage': True}}},
        })
        self.assertEqual(self.rules.read_bytes(), rules)
        self.assertFalse(self.manager.snapshot().ready)
        self.manager.refresh()
        self.assertFalse(self.manager.snapshot().ready)
        self.manager.refresh()
        self.assertFalse(self.manager.snapshot().ready)
        # 迁移只补齐缺省值，不自动启用；显式开启后原有权限判定不变。
        data = json.loads(self.path.read_text('utf-8'))
        data['enabled'] = True
        self.path.write_text(json.dumps(data), encoding='utf-8')
        for _ in range(4):
            self.manager.refresh()
        snapshot = self.manager.snapshot()
        self.assertTrue(snapshot.ready)
        self.assertFalse(snapshot.redaction_enabled)
        self.assertEqual(snapshot.denied_paths, (paths[0], paths[-1]))
        for mode in ('lite', 'full'):
            self.assertTrue(snapshot.allows('real_account_read', mode))
            for permission in ('real_account_write', 'low_level_access', 'plugin_manage'):
                self.assertFalse(snapshot.allows(permission, mode))
        identity = self.path.stat()
        enabled_bytes = self.path.read_bytes()
        self.manager.refresh()
        self.assertEqual(self.path.read_bytes(), enabled_bytes)
        self.assertTrue(os.path.samestat(self.path.stat(), identity))

    def test_old_opk_switches_merge_without_granting_new_access(self):
        cases = (({}, False, False), ({'plugin_install': True}, False, True),
                 ({'plugin_delete': True}, False, True),
                 ({'plugin_install': True, 'plugin_delete': False}, False, True),
                 ({'plugin_install': False, 'plugin_delete': False}, False, False),
                 ({'plugin_install': True, 'plugin_delete': True}, True, False))
        logs = []
        self.manager.set_log(lambda msg, level: logs.append((msg, level)))
        for version in (None, 2):
            for flags, allowed, warning in cases:
                with self.subTest(version=version, flags=flags):
                    if version is None:
                        source = {'api_key': KEY, 'full_real_account_write': True,
                                  **{'full_' + name: value for name, value in flags.items()}}
                    else:
                        source = {'version': 2, 'server': {'api_key': KEY}, 'privacy': {},
                                  'permissions': {'full': {'real_account_write': {'enabled': True, **flags}}}}
                    logs.clear()
                    self.path.write_text(json.dumps(source), encoding='utf-8')
                    for _ in range(4):
                        self.manager.refresh()
                    # 迁移/默认关闭不启用：显式开启后再验证权限合并结果。
                    document = json.loads(self.path.read_text('utf-8'))
                    self.assertIs(document['enabled'], False)
                    document['enabled'] = True
                    self.path.write_text(json.dumps(document), encoding='utf-8')
                    for _ in range(4):
                        self.manager.refresh()
                    snapshot = self.manager.snapshot()
                    self.assertTrue(snapshot.ready)
                    self.assertIs(snapshot.allows('plugin_manage', 'full'), allowed)
                    self.assertFalse(snapshot.allows('plugin_manage', 'lite'))
                    document = json.loads(self.path.read_bytes())
                    write = document['permissions']['full']['real_account_write']
                    self.assertEqual(document['version'], 3)
                    self.assertEqual(write, {'enabled': True, **({'plugin_manage': True} if allowed else {})})
                    if version == 2:
                        self.assertEqual(document['privacy'], {})
                    alerts = [level for msg, level in logs if msg.startswith('config.opk_permission_reduced:')]
                    self.assertEqual(alerts, [3] if warning else [])

    def test_migrates_legacy_at_size_limit_without_a_key(self):
        paths = [str(i).zfill(3) + '界' * 1018 + '\ud800' for i in range(21)]
        paths.append('界' * 376 + 'x')
        raw = json.dumps({'denied_paths': paths}, ensure_ascii=False, separators=(',', ':'))
        payload = raw.encode('utf-8', 'backslashreplace')
        self.assertEqual(len(payload), config.MAX_FILE)
        self.path.write_bytes(payload)
        for _ in range(4):
            self.manager.refresh()
        self.assertGreater(self.path.stat().st_size, config.MAX_FILE)
        self.assertEqual(json.loads(self.path.read_bytes())['privacy']['denied_paths'], paths)
        snapshot = self.manager.snapshot()
        self.assertTrue(snapshot.valid)
        self.assertFalse(snapshot.ready)

    def test_config_limits_remain_bounded_by_format(self):
        for document, size in ((b'{}', config.MAX_FILE), (b'{"version":2}', config.MAX_CONFIG_FILE)):
            self.path.write_bytes(document.ljust(size + 1, b' '))
            for _ in range(2):
                self.manager.refresh()
            self.assertIn('exceeds', self.manager.snapshot().error)
            self.assertEqual(self.path.stat().st_size, size + 1)

    def test_invalid_rules_or_config_never_trigger_a_rewrite(self):
        for raw in (
                b'{"api_key":"","denied_paths":[],"privacy":{}}',
                b'{"version":4}', b'{"version":2.0}',
                b'{"version":2,"server":{"api_key":"","api_key":""}}',
                b'{"version":2,"privacy":false}',
                json.dumps({'version': 2, 'enabled': True, 'server': {'api_key': KEY}}).encode(),
                b'{"version":2,"permissions":{"full":{"real_account_write":{"unexpected":true}}}}',
                b'{"version":2,"listen_port":8767}',
                b'{"full_plugin_install":true,"full_plugin_delete":1}',
                b'{"full_plugin_install":true,"full_plugin_manage":true}',
                b'{"version":2,"permissions":{"full":{"real_account_write":{"plugin_manage":true}}}}',
                b'{"version":3,"permissions":{"full":{"real_account_write":{"plugin_delete":true}}}}'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                for _ in range(4):
                    self.manager.refresh()
                self.assertFalse(self.manager.snapshot().valid)
                self.assertEqual(self.path.read_bytes(), raw)
        self.path.write_bytes(b'{ "api_key": "" }')
        before = self.path.read_bytes()
        self.rules.write_bytes(b'{"unknown":true}')
        for _ in range(4):
            self.manager.refresh()
        self.assertFalse(self.manager.snapshot().valid)
        self.assertEqual(self.path.read_bytes(), before)

    def test_edit_during_staging_aborts_stale_migration(self):
        self.path.write_bytes(b'{ "listen_port": 8999 }')
        before = self.path.read_bytes()
        self.manager.refresh()
        original = config._write_temp

        def edit_rules(*args):
            staged = original(*args)
            self.rules.write_bytes(b'{"allow_fields":["updated"]}')
            return staged

        with patch.object(config, '_write_temp', side_effect=edit_rules):
            self.manager.refresh()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.manager.snapshot().ready)
        self.assertEqual(sorted(path.name for path in self.control.iterdir()), ['config.json', 'redaction.json'])
        for _ in range(4):
            self.manager.refresh()
        self.assertEqual(self.manager.snapshot().allow_fields, ('updated',))
        self.assertEqual(json.loads(self.path.read_bytes())['server']['listen_port'], 8999)

    def test_rewrite_failure_is_stable_and_recovers(self):
        raw = b'{"version":3}'
        self.path.write_bytes(raw)
        logs, notes = [], []
        self.manager.set_log(lambda msg, level: logs.append(msg))
        self.manager.set_notify(notes.append)
        with patch.object(config.fs, 'replace', side_effect=PermissionError()) as replace:
            for _ in range(3 + config.REWRITE_RETRY_POLLS):
                self.manager.refresh()
            self.assertEqual(replace.call_count, 2)
        self.assertEqual(len(logs), 1)
        self.assertEqual(len(notes), 2)  # VERIFYING 后只发布一次错误。
        self.assertFalse(self.manager.snapshot().valid)
        self.assertEqual(self.path.read_bytes(), raw)
        for _ in range(config.REWRITE_RETRY_POLLS + 3):
            self.manager.refresh()
        self.assertTrue(self.manager.snapshot().valid)
        self.assertFalse(self.manager.snapshot().ready)
        self.assertTrue(json.loads(self.path.read_bytes())['server']['api_key'])

    def test_rewrite_over_limit_recovers_on_edit_without_waiting(self):
        raw = json.dumps({'version': 3, 'privacy': {'denied_paths': ['a' * 1024] * 64}},
                         separators=(',', ':')).encode()
        self.assertLessEqual(len(raw), config.MAX_CONFIG_FILE)
        self.path.write_bytes(raw)
        self.manager.refresh()
        self.manager.refresh()
        self.assertIn('reduce configured entries', self.manager.snapshot().error)
        self.assertEqual(self.path.read_bytes(), raw)
        self.path.write_bytes(b'{"version":3}')
        for _ in range(4):
            self.manager.refresh()
        self.assertTrue(self.manager.snapshot().valid)
        self.assertFalse(self.manager.snapshot().ready)

    def test_stop_or_replace_error_does_not_publish_a_migration(self):
        before = b'{"listen_port":8999}'
        self.path.write_bytes(before)
        self.manager.refresh()
        with patch.object(config.fs, 'replace', side_effect=OSError(errno.EACCES, 'denied')):
            self.manager.refresh()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.manager.snapshot().valid)
        # 失败后的限频窗口内不重试；消费窗口让下一步真正进入暂存。
        for _ in range(config.REWRITE_RETRY_POLLS):
            self.manager.refresh()
        original = config._write_temp

        def stop_during_stage(*args):
            staged = original(*args)
            self.manager.stop()
            return staged

        with patch.object(config, '_write_temp', side_effect=stop_during_stage):
            self.manager.refresh()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.manager.snapshot().error, config.STOPPED)
        self.assertFalse(list(self.control.glob('*.tmp')))

    def test_published_examples_match_first_start_templates(self):
        root = Path(__file__).resolve().parents[1] / 'docs' / 'examples'
        for name, template in (('config', config.config_template), ('redaction', config.redaction_template)):
            self.assertEqual(json.loads((root / (name + '.example.json')).read_bytes()), template())


class FirstStartKeyTests(unittest.TestCase):
    """新建补 key 且默认停用；已有空 key 补 key 但保持停用；合法 key 不轮换。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cockpit-first-key-')
        self.addCleanup(temp.cleanup)
        self.data_root = os.path.realpath(temp.name)
        self.control = Path(config.control_dir(self.data_root))
        self.path = self.control / config.CONFIG_NAME
        self.rules = self.control / config.REDACTION_NAME

    def read(self):
        return json.loads(self.path.read_text('utf-8'))

    def read_key(self):
        return self.read().get('server', {}).get('api_key', '')

    def start(self, cycles=2):
        manager = config.ConfigManager(self.data_root, 'full')
        self.addCleanup(manager.stop)
        for _ in range(cycles):
            manager.refresh()
        return manager

    def test_generated_key_format_uniqueness_and_retry(self):
        first, second = config._new_api_key(), config._new_api_key()
        self.assertNotEqual(first, second)
        for key in (first, second):
            self.assertRegex(key, r'\AOlivOS-[A-Za-z0-9]{48}\Z')
            suffix = key[len(config.KEY_PREFIX):]
            self.assertTrue(any('A' <= char <= 'Z' for char in suffix))
            self.assertTrue(any('a' <= char <= 'z' for char in suffix))
            self.assertTrue(any('0' <= char <= '9' for char in suffix))

        choices = ['a'] * 48 + ['A', 'a', '0'] + ['x'] * 45
        with patch.object(config.secrets, 'choice', side_effect=choices):
            key = config._new_api_key()
        self.assertEqual(key, config.KEY_PREFIX + 'Aa0' + 'x' * 45)

    def test_only_published_pairs_skip_parsing_after_both_files_are_read(self):
        manager = self.start()
        stable = manager.snapshot()
        with patch.object(config, '_read_file', wraps=config._read_file) as read, \
                patch.object(config, '_json', wraps=config._json) as parse:
            manager.refresh()
            self.assertEqual([call.args[1] for call in read.call_args_list],
                             [config.CONFIG_NAME, config.REDACTION_NAME])
            parse.assert_not_called()
            self.assertIs(manager.snapshot(), stable)
            info = self.rules.stat()
            self.rules.write_bytes(self.rules.read_bytes().replace(b'{', b'!', 1))
            os.utime(self.rules, ns=(info.st_atime_ns, info.st_mtime_ns))
            manager.refresh()
            self.assertFalse(manager.snapshot().valid)
            self.assertTrue(parse.called)
        self.rules.write_text('{}', encoding='utf-8')
        manager.refresh()
        self.assertEqual(manager.snapshot().error, config.VERIFYING)
        manager.refresh()
        self.assertTrue(manager.snapshot().valid)

    def test_fresh_seed_is_disabled_with_key_and_never_rotates(self):
        manager = self.start()
        self.assertFalse(manager.snapshot().ready)
        self.assertFalse(manager.snapshot().enabled)
        self.assertIs(self.read()['enabled'], False)
        key = self.read_key()
        self.assertTrue(key)
        manager.refresh()
        self.assertEqual(self.read_key(), key)
        manager.stop()
        other = self.start()
        self.assertEqual(self.read_key(), key)
        self.assertFalse(other.snapshot().ready)
        self.assertIs(self.read()['enabled'], False)

    def test_existing_empty_key_is_filled_but_disabled(self):
        cases = (
            {'version': 3, 'server': {'api_key': ''}},
            {'version': 3, 'server': {}},
            config.config_template(),
            {'version': 3, 'enabled': True, 'server': {'api_key': ''}},
            {'version': 3, 'enabled': False, 'server': {'api_key': ''}},
        )
        for document in cases:
            with self.subTest(document=document):
                self.control.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(document), encoding='utf-8')
                if not self.rules.exists():
                    self.rules.write_text(json.dumps(config.redaction_template()), encoding='utf-8')
                manager = self.start(cycles=1)
                self.assertFalse(manager.snapshot().ready)
                self.assertEqual(self.read_key(), '')
                for _ in range(3):
                    manager.refresh()
                self.assertIs(self.read()['enabled'], False)
                filled = self.read_key()
                self.assertTrue(filled)
                self.assertFalse(manager.snapshot().ready)
                self.assertFalse(manager.snapshot().enabled)
                for _ in range(3):
                    manager.refresh()
                self.assertEqual(self.read_key(), filled)
                self.assertFalse(manager.snapshot().ready)

    def test_enabled_flag_default_and_explicit_values(self):
        # 默认快照不会因 valid/key 单独放行。
        self.assertFalse(config.Snapshot(valid=True, api_key=KEY).ready)
        self.assertFalse(config.Snapshot(valid=True, api_key=KEY).allows(None, 'full'))
        self.control.mkdir(parents=True, exist_ok=True)
        self.rules.write_text(json.dumps(config.redaction_template()), encoding='utf-8')
        for extra, expected in (({}, False), ({'enabled': True}, True), ({'enabled': False}, False)):
            with self.subTest(extra=extra):
                document = {'version': 3, 'server': {'api_key': KEY}, **extra}
                self.path.write_text(json.dumps(document), encoding='utf-8')
                manager = self.start(cycles=4)
                self.assertEqual(self.read_key(), KEY)
                self.assertIs(self.read()['enabled'], expected)
                snapshot = manager.snapshot()
                self.assertTrue(snapshot.valid)
                self.assertIs(snapshot.enabled, expected)
                self.assertIs(snapshot.ready, expected)
                self.assertIs(snapshot.allows('real_account_read', 'full'), expected)
                before = self.path.read_bytes()
                manager.refresh()
                self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_enabled_is_rejected_without_rewrite(self):
        self.control.mkdir(parents=True, exist_ok=True)
        self.rules.write_text(json.dumps(config.redaction_template()), encoding='utf-8')
        for value in ('yes', 0, 1, None, []):
            with self.subTest(value=value):
                raw = json.dumps({'version': 3, 'enabled': value,
                                  'server': {'api_key': KEY}}).encode()
                self.path.write_bytes(raw)
                manager = self.start(cycles=3)
                self.assertFalse(manager.snapshot().valid)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_failed_persist_never_publishes_enabled(self):
        self.control.mkdir(parents=True, exist_ok=True)
        self.rules.write_text(json.dumps(config.redaction_template()), encoding='utf-8')
        raw = json.dumps({'version': 3, 'server': {}}).encode()
        self.path.write_bytes(raw)
        manager = self.start(cycles=1)
        with patch.object(config, '_replace_file', return_value=None):
            for _ in range(3):
                manager.refresh()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(manager.snapshot().ready)
        # 恢复后：先重写，再 2 次稳定观测才发布；发布时仍是停用。
        for _ in range(2):
            manager.refresh()
        self.assertIs(self.read()['enabled'], False)
        self.assertTrue(self.read_key())
        self.assertFalse(manager.snapshot().ready)
        for _ in range(2):
            manager.refresh()
        self.assertFalse(manager.snapshot().ready)
        self.assertFalse(manager.snapshot().enabled)
        self.assertEqual(self.read_key(), json.loads(self.path.read_bytes())['server']['api_key'])

    def test_rules_untouched_when_key_is_filled(self):
        self.control.mkdir(parents=True, exist_ok=True)
        rules = b'{\n  "redact_fields": ["private"], "allow_fields": []\n}'
        self.rules.write_bytes(rules)
        self.path.write_text(json.dumps({'version': 3, 'server': {}}), encoding='utf-8')
        manager = self.start(cycles=4)
        self.assertEqual(self.rules.read_bytes(), rules)
        self.assertTrue(self.read_key())
        self.assertFalse(manager.snapshot().ready)

    def test_missing_rules_do_not_rotate_existing_key(self):
        self.start()
        key = self.read_key()
        data = self.read()
        data['enabled'] = True
        self.path.write_text(json.dumps(data), encoding='utf-8')
        manager = self.start(cycles=4)
        self.assertTrue(manager.snapshot().ready)
        self.rules.unlink()
        manager = self.start()
        self.assertEqual(self.read_key(), key)
        self.assertTrue(self.rules.exists())
        self.assertTrue(manager.snapshot().ready)


class PortPersistenceTests(unittest.TestCase):
    """端口写回只改 listen_port，来源变化/停止/失败都不覆盖。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cockpit-port-')
        self.addCleanup(self.temp.cleanup)
        self.data_root = os.path.join(os.path.realpath(self.temp.name), 'data')
        os.makedirs(self.data_root)
        self.manager = config.ConfigManager(self.data_root, 'full')
        self.addCleanup(self.manager.stop)
        self.manager.refresh()
        self.manager.refresh()
        self.control = Path(config.control_dir(self.data_root))
        self.path = self.control / config.CONFIG_NAME

    def ready(self, **updates):
        data = json.loads(self.path.read_text('utf-8'))
        data['enabled'] = True
        data['server'].update({'api_key': KEY, 'listen_port': 8710}, **updates)
        self.path.write_text(json.dumps(data), encoding='utf-8')
        self.manager.refresh()
        self.manager.refresh()
        snapshot = self.manager.snapshot()
        self.assertTrue(snapshot.ready)
        return data, snapshot

    def cycle(self):
        self.manager.refresh()
        self.manager._process_write_request()

    def test_writeback_changes_only_port_and_keeps_missing_fields(self):
        data = json.loads(self.path.read_text('utf-8'))
        data['privacy'].pop('denied_paths')
        data['enabled'] = True
        data['server'].update(listen_port=8710, api_key=KEY)
        data['permissions']['full']['real_account_write']['enabled'] = True
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding='utf-8')
        self.manager.refresh()
        self.manager.refresh()
        snapshot = self.manager.snapshot()
        self.assertTrue(snapshot.ready)
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        self.assertIsNotNone(future)
        self.cycle()
        self.assertFalse(future.done())
        self.cycle()  # 第一次观测：撤权
        self.assertFalse(future.done())
        self.assertFalse(self.manager.snapshot().valid)
        self.cycle()  # 第二次一致观测：发布并确认
        self.assertTrue(future.result(0))
        written = json.loads(self.path.read_text('utf-8'))
        data['server']['listen_port'] = 8711
        self.assertEqual(written, data)
        self.assertNotIn('denied_paths', written['privacy'])
        published = self.manager.snapshot()
        self.assertTrue(published.ready)
        self.assertEqual(published.listen_port, 8711)

    def test_source_change_aborts_without_overwrite(self):
        data, snapshot = self.ready(listen_port=8710)
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        data['server']['api_key'] = NEW_KEY
        changed = data
        self.path.write_text(json.dumps(changed), encoding='utf-8')
        self.cycle()
        self.assertFalse(future.result(0))
        self.assertEqual(json.loads(self.path.read_text('utf-8')), changed)

    def test_redaction_change_aborts_without_overwrite(self):
        data, snapshot = self.ready(listen_port=8710)
        before = self.path.read_bytes()
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        redaction = self.control / config.REDACTION_NAME
        rules = json.loads(redaction.read_text('utf-8'))
        rules['allow_fields'] = ['some_field']
        redaction.write_text(json.dumps(rules), encoding='utf-8')
        self.cycle()
        self.assertFalse(future.result(0))
        self.assertEqual(self.path.read_bytes(), before)

    def test_stop_fails_pending_request_and_late_poll_never_writes(self):
        data, snapshot = self.ready(listen_port=8710)
        before = self.path.read_bytes()
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        self.manager.stop()
        self.assertFalse(future.result(0))
        self.cycle()
        self.cycle()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.manager.snapshot().valid)

    def test_replace_failure_reports_false_and_cleans_temp(self):
        data, snapshot = self.ready(listen_port=8710)
        before = self.path.read_bytes()
        identity = self.path.stat()
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        with patch.object(config.fs, 'replace', side_effect=OSError(errno.EACCES, 'denied')) as replace_file:
            self.cycle()
        replace_file.assert_called_once()
        self.assertTrue(future.done())
        self.assertFalse(future.result(0))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(os.path.samestat(self.path.stat(), identity))
        self.assertEqual([item.name for item in self.control.iterdir()
                          if item.name.endswith('.tmp')], [])

    def test_missing_config_is_not_recreated(self):
        data, snapshot = self.ready(listen_port=8710)
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        self.path.unlink()
        self.cycle()
        self.assertFalse(future.result(0))
        self.assertFalse(self.path.exists())

    def test_cancelled_request_is_cleared_without_write(self):
        data, snapshot = self.ready(listen_port=8710)
        before = self.path.read_bytes()
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        future.cancel()
        self.cycle()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIsNone(self.manager._write_request)

    def test_single_pending_request(self):
        data, snapshot = self.ready(listen_port=8710)
        first = self.manager.request_listen_port(8711, snapshot.fingerprint)
        self.assertIsNotNone(first)
        self.assertIsNone(self.manager.request_listen_port(8712, snapshot.fingerprint))
        self.manager.stop()
        self.assertFalse(first.result(0))

    def test_request_requires_current_ready_snapshot(self):
        data, snapshot = self.ready(listen_port=8710)
        self.assertIsNone(self.manager.request_listen_port(8711, 'stale'))
        self.assertIsNone(self.manager.request_listen_port(0, snapshot.fingerprint))
        self.assertIsNone(self.manager.request_listen_port(65536, snapshot.fingerprint))


def site_factory(behavior):
    """构造可编排 start 行为的 TCPSite 替身；记录每个构造的站点。"""
    made = []

    class Site:
        def __init__(self, runner, host, port):
            self.host, self.port = host, port
            self.started = False
            self.stopped = False
            made.append(self)

        async def start(self):
            action = behavior(self.port)
            if isinstance(action, BaseException):
                raise action
            if action == 'inuse':
                raise OSError(errno.EADDRINUSE, 'in use')
            self.started = True

        async def stop(self):
            self.stopped = True

    return Site, made


class PersistManager(Manager):
    """带写回请求桩的 Manager；事件用于等待服务侧发出请求。"""

    def __init__(self, **values):
        values.setdefault('fingerprint', 'fingerprint-1')
        super().__init__(**values)
        self.requests = []
        self.requested = threading.Event()
        self.future = None

    def request_listen_port(self, port, expected):
        self.requests.append((port, expected))
        self.future = concurrent.futures.Future()
        self.requested.set()
        return self.future


class ReconcileFallbackTests(unittest.IsolatedAsyncioTestCase):
    """端口回退：仅 EADDRINUSE、有界、双栈同端口、临时候选不放行。"""

    def make(self, manager):
        svc = make_service(manager, ())
        svc.app = object()
        svc.runner = object()
        return svc

    async def test_configured_port_never_requests_writeback(self):
        manager = PersistManager()
        svc = self.make(manager)
        Site, made = site_factory(lambda port: 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=Site)):
                await svc._reconcile()
                await svc._reconcile()
            self.assertEqual(manager.requests, [])
            self.assertEqual(len(made), 1)
            self.assertEqual(svc.bound, ('127.0.0.1', 8767))
            self.assertTrue(svc._serving)
        finally:
            svc.close()

    async def test_non_address_in_use_fails_closed_without_fallback(self):
        manager = PersistManager()
        svc = self.make(manager)
        site, made = site_factory(lambda port: OSError(errno.EACCES, 'denied'))
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertEqual(len(made), 1)
            self.assertTrue(made[0].stopped)
            self.assertIsNone(svc.site)
            self.assertIsNone(svc.bound)
            self.assertEqual(manager.requests, [])
        finally:
            svc.close()

    async def test_bounded_exhaustion_wraps_after_65535(self):
        manager = PersistManager(listen_port=65530)
        svc = self.make(manager)
        site, made = site_factory(lambda port: 'inuse')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            ports = [item.port for item in made]
            self.assertEqual(len(ports), 1 + service.PORT_FALLBACK_ATTEMPTS)
            self.assertEqual(ports[:7], [65530, 65531, 65532, 65533, 65534, 65535, 1024])
            self.assertTrue(all(1024 <= port <= 65535 for port in ports[1:]))
            self.assertTrue(all(item.stopped for item in made))
            self.assertIsNone(svc.site)
            self.assertEqual(manager.requests, [])
        finally:
            svc.close()

    async def test_fallback_is_gated_until_published_then_no_rebind(self):
        calls = []
        manager = PersistManager()
        spec = ToolSpec('echo', 'echo', object_schema(), lambda ctx, args: (
            calls.append(args), Outcome({'ok': True}))[1])
        svc = make_service(manager, (spec,))
        svc.app = object()
        svc.runner = object()
        pool = svc.pool
        busy = {8767}
        site, made = site_factory(lambda port: 'inuse' if port in busy else 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                task = asyncio.ensure_future(svc._reconcile())
                self.assertTrue(await asyncio.to_thread(manager.requested.wait, 2))
                self.assertEqual(manager.requests[0][0], 8768)
                self.assertFalse(svc._serving)
                replies = []

                async def write(_request, reply):
                    replies.append(reply)
                    return 'sent'

                with patch.object(svc, '_write', write):
                    await svc.handle(Request(json.dumps(modern_body()).encode(),
                                             headers(token=KEY)))
                self.assertEqual(replies[0].status, 503)
                self.assertEqual(calls, [])
                manager.values['listen_port'] = 8768
                manager.future.set_result(True)
                await asyncio.wait_for(task, 2)
            self.assertTrue(made[0].stopped)
            self.assertTrue(made[1].started)
            self.assertEqual(svc.bound, ('127.0.0.1', 8768))
            self.assertTrue(svc._serving)
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertEqual(len(made), 2)
            self.assertIs(svc.pool, pool)
        finally:
            svc.close()

    async def _reconcile_candidate_close(self, cancelled):
        manager = PersistManager()
        svc = self.make(manager)
        busy = {8767}
        site, made = site_factory(lambda port: 'inuse' if port in busy else 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                task = asyncio.ensure_future(svc._reconcile())
                self.assertTrue(await asyncio.to_thread(manager.requested.wait, 2))
                if cancelled:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    manager.future.set_result(False)
                    await asyncio.wait_for(task, 2)
            self.assertTrue(all(item.stopped for item in made))
            self.assertIsNone(svc.site)
            if cancelled:
                self.assertTrue(manager.future.cancelled())
            else:
                self.assertIsNone(svc.bound)
            self.assertTrue(svc._serving)
        finally:
            svc.close()

    async def test_failed_writeback_closes_candidate(self):
        await self._reconcile_candidate_close(cancelled=False)

    async def test_cancelled_confirmation_closes_candidate(self):
        await self._reconcile_candidate_close(cancelled=True)

    async def test_inconsistent_family_ports_fail_closed(self):
        manager = PersistManager()
        svc = self.make(manager)
        svc.runner = SimpleNamespace(addresses=[
            ('127.0.0.1', 8767), ('::1', 8768)])

        class Factory:
            def __init__(self, runner, host, port):
                self.port = port
                self.stopped = False
                made.append(self)

            async def start(self):
                pass

            async def stop(self):
                self.stopped = True

        made = []
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=Factory)):
                await svc._reconcile()
            self.assertEqual(len(made), 1)
            self.assertTrue(made[0].stopped)
            self.assertIsNone(svc.site)
            self.assertEqual(manager.requests, [])
        finally:
            svc.close()

    async def test_invalid_address_fails_closed_without_binding(self):
        manager = PersistManager(listen_host='')
        svc = self.make(manager)
        site, made = site_factory(lambda port: 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertEqual(made, [])
            self.assertIsNone(svc.site)
        finally:
            svc.close()


class ServiceLogSeverityTests(unittest.IsolatedAsyncioTestCase):
    """服务日志分级：上游 diagnoseAPI 2=INFO、3=WARN；绑定成功为 INFO，失败路径保持 WARN。"""

    def make(self, manager):
        logs = []

        def log(level, message):
            logs.append((level, message))

        proc = SimpleNamespace(log=log)
        svc = service._Service(
            Context(proc, '/unused', '/unused/data'), None, (), CALL_TIMEOUT, manager)
        svc.app = object()
        svc.runner = object()
        return svc, logs

    async def test_normal_binding_success_logs_info(self):
        manager = PersistManager()
        svc, logs = self.make(manager)
        site, made = site_factory(lambda port: 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertEqual(svc.bound, ('127.0.0.1', 8767))
            self.assertEqual(logs, [(2, '[OlivOSCockpit] Service listening on 127.0.0.1:8767.')])
        finally:
            svc.close()

    async def test_fallback_binding_success_logs_info(self):
        manager = PersistManager()
        svc, logs = self.make(manager)
        busy = {8767}
        site, made = site_factory(lambda port: 'inuse' if port in busy else 'ok')
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                task = asyncio.ensure_future(svc._reconcile())
                self.assertTrue(await asyncio.to_thread(manager.requested.wait, 2))
                manager.values['listen_port'] = 8768
                manager.future.set_result(True)
                await asyncio.wait_for(task, 2)
            self.assertEqual(svc.bound, ('127.0.0.1', 8768))
            self.assertEqual(logs, [(2, '[OlivOSCockpit] Service listening on 127.0.0.1:8768.')])
        finally:
            svc.close()

    async def test_non_address_in_use_failure_stays_warn(self):
        manager = PersistManager()
        svc, logs = self.make(manager)
        site, made = site_factory(lambda port: OSError(errno.EACCES, 'denied'))
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertIsNone(svc.bound)
            self.assertEqual(len(logs), 1)
            level, message = logs[0]
            self.assertEqual(level, 3)
            self.assertIn('service.bind_permission: Permission denied', message)
        finally:
            svc.close()

    async def test_unexpected_bind_error_is_safe(self):
        svc, logs = self.make(PersistManager())
        site, _ = site_factory(lambda port: RuntimeError('host-secret'))
        try:
            with patch.object(service, 'web', SimpleNamespace(TCPSite=site)):
                await svc._reconcile()
            self.assertIsNone(svc.bound)
            self.assertEqual([level for level, _ in logs], [4])
            self.assertIn('service.bind_failed:', logs[0][1])
            self.assertNotIn('host-secret', logs[0][1])
        finally:
            svc.close()


if __name__ == '__main__':
    unittest.main()
