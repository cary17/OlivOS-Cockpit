"""入口测试：宿主上下文、配置监督与异常边界；不启动真实监听。"""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import config, main, raw  # noqa: E402
from OlivOSCockpit.contracts import Context  # noqa: E402

KEY = 'OlivOS-' + 'A' * 16 + 'b' * 8 + '1' * 8


def host_stub(data='./data'):
    return SimpleNamespace(infoAPI=SimpleNamespace(OlivOS_plugin_data_path=data))


def wire(ctx, manager):
    """把监督回调接到给定管理器；service 用记录器代替真实监听。"""
    applied = []

    def apply(context, mgr, snapshot=None, tools=None):
        applied.append(snapshot.ready if snapshot is not None else None)
        return True

    manager.set_notify(lambda snapshot: main._on_config(ctx, manager, snapshot))
    return applied, apply


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.messages = []
        self.proc = SimpleNamespace(log=lambda *args: self.messages.append(args))
        # entry fixture 必须同时隔离三个 main 全局引用，避免清理动作跨测试遗留。
        self.stack = ExitStack()
        for name in ('_context', '_manager', '_thread', '_target', '_pending'):
            self.stack.enter_context(patch.object(main, name, None))
        self.addCleanup(self.stack.close)

    @staticmethod
    def _wait(predicate, timeout=3.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def init(self, proc=None, data='./data'):
        with patch.object(main, 'OlivOS', host_stub(data)):
            main.Event.init(None, proc or self.proc)
        return main._context

    def test_root_is_host_cwd_and_data_path_is_host_relative(self):
        root = os.path.join(os.path.abspath(os.sep), 'instance with spaces', '中文')
        with patch.object(main.os, 'getcwd', return_value=root):
            context = self.init(data='./custom-data')
        self.assertEqual(context.root, root)
        self.assertEqual(context.data_root, os.path.join(root, 'custom-data'))
        self.assertEqual(context.terminal, {})
        self.assertFalse(context.config.peek_snapshot().ready)

    def test_missing_host_data_path_is_not_guessed(self):
        with patch.object(main, 'OlivOS', SimpleNamespace(infoAPI=SimpleNamespace())):
            main.Event.init(None, self.proc)
            self.assertIsNone(main._context)
            self.assertIsNone(main._manager)

    def test_supervisor_setup_failure_does_not_escape_thread(self):
        manager = SimpleNamespace(set_log=lambda callback: (_ for _ in ()).throw(SystemExit('secret')))
        main._supervise(Context(self.proc, '/unused', '/unused/data'), manager)
        self.assertNotIn('secret', str(self.messages))

    def test_save_attempts_every_cleanup_even_after_host_exception(self):
        calls = []

        def stop():
            calls.append('config')
            raise SystemExit('secret')

        context = Context(self.proc, '/unused', '/unused/data')
        with patch.object(main, '_manager', SimpleNamespace(stop=stop)), \
                patch.object(main, '_context', context), \
                patch.object(main.service, 'request_stop', lambda: calls.append('service')), \
                patch.object(main.raw, 'uninstall', lambda ctx: calls.append('raw')), \
                patch.object(main.registry, 'detach', lambda ctx: calls.append('intercept')):
            main.Event.save(None, self.proc)
        self.assertEqual(calls, ['config', 'service', 'raw', 'intercept'])
        self.assertNotIn('secret', str(self.messages))

    def test_cancelled_save_stays_fail_closed_across_health_ticks(self):
        with tempfile.TemporaryDirectory() as data, \
                patch.object(main, 'OlivOS', host_stub(data)), \
                patch.object(main.terminal, 'prepare'), patch.object(main, '_install_raw'):
            main.Event.init(None, self.proc)
            context, manager = main._context, main._manager
            applied, stops = [], []
            with patch.object(main.service, 'apply_config',
                              side_effect=lambda *a, **k: applied.append(True) or True), \
                    patch.object(main.service, 'request_stop',
                                 side_effect=lambda: stops.append('service')), \
                    patch.object(main.raw, 'uninstall'), patch.object(main.registry, 'detach'):
                main._on_config(context, manager,
                                config.Snapshot(valid=True, enabled=True, api_key=KEY))
                main.Event.save(None, self.proc)
                # 宿主取消但不发 init：旧引用上的健康 tick 与迟到通知都不得复活服务。
                main._tick(context, manager)
                main._on_config(context, manager,
                                config.Snapshot(valid=True, enabled=True, api_key=KEY))
        self.assertTrue(manager.stopped)
        self.assertIsNone(main._target)
        self.assertEqual(stops, ['service'])
        self.assertEqual(applied, [True])

    def test_explicit_reinit_after_save_recovers_a_new_manager_and_service(self):
        with tempfile.TemporaryDirectory() as data, \
                patch.object(main, 'OlivOS', host_stub(data)), \
                patch.object(main.terminal, 'prepare'), patch.object(main, '_install_raw'):
            main.Event.init(None, self.proc)
            old_manager = main._manager
            with patch.object(main.service, 'request_stop'), \
                    patch.object(main.raw, 'uninstall'), patch.object(main.registry, 'detach'):
                main.Event.save(None, self.proc)
            self.assertTrue(old_manager.stopped)
            self.assertIsNone(main._target)
            applied = []
            with patch.object(main.threading, 'Thread') as thread, \
                    patch.object(main.service, 'apply_config',
                                 side_effect=lambda *a, **k: applied.append(True) or True):
                thread.return_value.is_alive.return_value = False
                main.Event.init(None, self.proc)
                main.Event.init_after(None, self.proc)
                context, manager = main._context, main._manager
                self.assertIsNot(manager, old_manager)
                self.assertFalse(manager.stopped)
                main._on_config(context, manager,
                                config.Snapshot(valid=True, enabled=True, api_key=KEY))
            thread.return_value.start.assert_called_once()
        self.assertEqual(main._target, (context, manager))
        self.assertIs(main._thread, thread.return_value)
        self.assertEqual(applied, [True])

    def test_terminal_prepare_failure_keeps_context(self):
        context = self.init()
        with patch.object(main.terminal, 'prepare', side_effect=SystemExit('secret')), \
                patch.object(main.service, 'apply_config', return_value=True):
            main._on_config(context, context.config, config.Snapshot(valid=True, enabled=True, api_key=KEY))
            self.assertIsNotNone(main._context)
            self.assertEqual(context.terminal['error'],
                             'Debug terminal preparation failed')
        self.assertNotIn('secret', str(self.messages))

    def test_reinit_same_loader_keeps_terminal_state(self):
        proc = SimpleNamespace(Proc_data={'bot_info_dict': {}}, log=lambda *args: None)
        with patch.object(main, 'OlivOS', host_stub()):
            main.Event.init(None, proc)
            first = main._context.terminal
            main.Event.init(None, proc)
            self.assertIs(main._context.terminal, first)
        self.assertEqual(proc.Proc_data['bot_info_dict'], {})

    def _hooked_proc(self):
        """构造可同时安装 raw 与 intercept 的最小宿主桩。"""
        proc = SimpleNamespace(
            Proc_data={'bot_info_dict': {}}, log=lambda *args: None,
            run_plugin=lambda event: 'host', plugin_event_router=lambda event: 'host')
        context = Context(proc, '/unused', '/unused/data', host_stub(),
                          permission_mode='full')
        controller = main.registry.attach(context)
        observer = raw.install(context, policy=lambda record: True)
        return proc, context, controller, observer

    def test_init_failure_after_previous_setup_restores_previous_hooks(self):
        # 先成功 init 并安装真实 raw/intercept 桩，再让第二次 init 的 getcwd 失败。
        proc, _, controller, observer = self._hooked_proc()
        try:
            self.assertIsNotNone(controller)
            self.assertIsNotNone(observer)
            with patch.object(main, '_context', Context(proc, '/unused', '/unused/data')), \
                    patch.object(main, '_manager', config.ConfigManager('/unused/data')), \
                    patch.object(main.os, 'getcwd', side_effect=SystemExit('secret')):
                main.Event.init(None, proc)
            self.assertIsNone(main._context)
            self.assertIsNone(main._manager)
            # 观察器与拦截器都按所有权恢复原方法，规则清空且不再活动。
            self.assertFalse(observer._active)
            self.assertEqual(proc.run_plugin('event'), 'host')
            self.assertEqual(proc.plugin_event_router('event'), 'host')
            self.assertNotIn('secret', str(self.messages))
        finally:
            raw.uninstall(Context(proc, '/unused', '/unused/data'))
            main.registry.detach(Context(proc, '/unused', '/unused/data'))

    def test_init_failure_tries_every_cleanup_step_and_dedupes_candidates(self):
        calls = []

        def stop():
            calls.append('config')
            raise SystemExit('config-secret')

        def detach(context):
            calls.append('intercept')
            raise SystemExit('intercept-secret')

        previous = Context(self.proc, '/unused', '/unused/data')
        previous_manager = SimpleNamespace(stop=stop, stopped=False)
        with patch.object(main, '_context', previous), \
                patch.object(main, '_manager', previous_manager), \
                patch.object(main, '_thread', threading.Thread(target=lambda: None)), \
                patch.object(main.os, 'getcwd', lambda: (_ for _ in ()).throw(KeyboardInterrupt('init-secret'))), \
                patch.object(main.service, 'request_stop', lambda: calls.append('service')), \
                patch.object(main.raw, 'uninstall', lambda ctx: calls.append('raw')), \
                patch.object(main.registry, 'detach', detach):
            main.Event.init(None, self.proc)
        # 每步均被尝试；同一对象不重复清理；全局引用清空不代表线程已结束。
        self.assertEqual(calls, ['config', 'service', 'raw', 'intercept'])
        self.assertIsNone(main._context)
        self.assertIsNone(main._manager)
        self.assertIsNone(main._thread)
        for secret in ('config-secret', 'intercept-secret', 'init-secret'):
            self.assertNotIn(secret, str(self.messages))

    def test_stopped_manager_late_callback_is_ignored(self):
        manager = config.ConfigManager('/unused/data')
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        applied, apply = wire(context, manager)
        manager.stop()
        with patch.object(main.service, 'apply_config', apply):
            manager._notify(manager.snapshot())
        self.assertEqual(applied, [])
        self.assertFalse(manager.snapshot().ready)
        self.assertFalse(manager.snapshot().valid)

    def test_config_supervision_waits_for_key_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = os.path.realpath(directory)
            data_root = os.path.join(root, 'data')
            os.makedirs(data_root)
            manager = config.ConfigManager(data_root, 'full')
            # 首次加载前建立空上下文，模拟宿主 init 时的默认快照。
            context = Context(self.proc, root, data_root, host_stub(), config=manager)
            applied, apply = wire(context, manager)
            with patch.object(main.service, 'apply_config', apply), \
                    patch.object(main, '_target', (context, manager)), \
                    patch.object(main.terminal, 'prepare', lambda ctx: ctx.terminal):
                main._bind(context, manager)
                self.assertFalse(manager.snapshot().ready)
                manager.refresh()
                manager.refresh()
                self.assertEqual(self.messages, [])
                # 首次创建即生成合法随机 key，但默认停用，不请求监听。
                # 显式开启后两次稳定读取才请求监听。
                self.assertFalse(applied[-1])
                self.assertFalse(manager.snapshot().ready)

                control = Path(config.control_dir(data_root))
                template = json.loads((control / config.CONFIG_NAME).read_text('utf-8'))
                generated = template['server']['api_key']
                self.assertTrue(generated)
                template['enabled'] = True
                template['server']['api_key'] = KEY
                (control / config.CONFIG_NAME).write_text(
                    json.dumps(template), encoding='utf-8')
                # 内容变化先撤权，稳定确认后才发布可用快照。
                manager.refresh()
                self.assertFalse(manager.snapshot().ready)
                manager.refresh()
                self.assertTrue(manager.snapshot().ready)
                self.assertIs(applied[-1], True)
                self.assertEqual(self.messages, [])

                # 已有空 key：稳定补写随机 key 并关闭，即使原 enabled 为 true。
                template['server']['api_key'] = ''
                (control / config.CONFIG_NAME).write_text(
                    json.dumps(template), encoding='utf-8')
                for _ in range(4):
                    manager.refresh()
                self.assertTrue(manager.snapshot().valid)
                self.assertFalse(manager.snapshot().ready)
                self.assertIs(applied[-1], False)
                rewritten = json.loads((control / config.CONFIG_NAME).read_text('utf-8'))
                self.assertIs(rewritten['enabled'], False)
                self.assertRegex(rewritten['server']['api_key'], r'\AOlivOS-[A-Za-z0-9]{48}\Z')
                template['enabled'] = True
                template['server']['api_key'] = KEY
                (control / config.CONFIG_NAME).write_text(
                    json.dumps(template), encoding='utf-8')
                manager.refresh()
                manager.refresh()
                self.assertTrue(manager.snapshot().ready)

                (control / config.CONFIG_NAME).write_text('{', encoding='utf-8')
                manager.refresh()
                manager.refresh()
                self.assertFalse(manager.snapshot().ready)
                self.assertIs(applied[-1], False)
                self.assertEqual(len(self.messages), 1)
                self.assertEqual(self.messages[0][0], 3)
                self.assertIn('config.invalid_json: config.json is not valid JSON',
                              self.messages[0][1])

                template['enabled'] = True
                template['server']['api_key'] = KEY
                (control / config.CONFIG_NAME).write_text(
                    json.dumps(template), encoding='utf-8')
                manager.refresh()
                manager.refresh()
                self.assertTrue(manager.snapshot().ready)
                (control / config.CONFIG_NAME).write_text('{', encoding='utf-8')
                manager.refresh()
                self.assertEqual(self.messages[1], self.messages[0])
                # 已播种后再删除：不重建，按缺失安全失败。
                (control / config.CONFIG_NAME).unlink()
                manager.refresh()
                self.assertFalse(manager.snapshot().ready)
                self.assertIs(applied[-1], False)
                self.assertFalse((control / config.CONFIG_NAME).exists())
                self.assertIn('config.json is missing', self.messages[-1][1])
                self.assertNotIn(KEY, str(self.messages))
                self.assertNotIn(generated, str(self.messages))

    def test_enabled_switch_removes_and_restores_hooks_without_stopping_manager(self):
        proc = self._managed_proc()
        native = proc.run_plugin
        manager = config.ConfigManager('/unused/data')
        context = Context(proc, '/unused', '/unused/data', host_stub(), config=manager)
        enabled = config.Snapshot(valid=True, enabled=True, api_key=KEY)
        disabled = config.Snapshot(valid=True, api_key=KEY, enabled=False)
        try:
            with patch.object(main, '_target', (context, manager)), \
                    patch.object(main.service, 'apply_config', return_value=True), \
                    patch.object(main.service, 'request_stop') as stop, \
                    patch.object(main.terminal, 'prepare') as prepare, \
                    patch.object(main.terminal, 'tick') as tick:
                manager._snapshot = enabled
                main._on_config(context, manager, enabled)
                self.assertIsNot(proc.run_plugin, native)
                context.terminal['hash'] = 'selected'
                manager._snapshot = config.Snapshot(valid=False, error=config.VERIFYING)
                main._on_config(context, manager, manager._snapshot)
                stop.assert_not_called()
                self.assertFalse(main._raw_policy(context)({}))
                manager._snapshot = disabled
                main._on_config(context, manager, disabled)
                stop.assert_called_once_with()
                self.assertIs(proc.run_plugin, native)
                self.assertEqual(context.terminal, {})
                self.assertFalse(manager.stopped)
                main._terminal_tick(context, manager)
                tick.assert_not_called()
                manager._snapshot = enabled
                main._on_config(context, manager, enabled)
                self.assertIsNot(proc.run_plugin, native)
                self.assertEqual(prepare.call_count, 2)
        finally:
            raw.uninstall(context)
            main.registry.detach(context)
            manager.stop()

    def test_disabled_raw_policy_rejects_full_and_lite_terminal_fallback(self):
        manager = SimpleNamespace(peek_snapshot=lambda: state[0])
        state = [config.Snapshot(valid=True, enabled=True, api_key=KEY)]
        record = {'bot_hash': 'debug', 'platform': {
            'sdk': main.terminal.SDK, 'platform': main.terminal.PLATFORM,
            'model': main.terminal.MODEL}}
        for mode in ('full', 'lite'):
            with self.subTest(mode=mode):
                context = Context(self.proc, '/unused', '/unused/data',
                                  terminal={'hash': 'debug'}, config=manager, permission_mode=mode)
                policy = main._raw_policy(context)
                state[0] = config.Snapshot(valid=True, enabled=True, api_key=KEY)
                self.assertTrue(policy(record))
                state[0] = config.Snapshot(valid=True, api_key=KEY, enabled=False)
                self.assertFalse(policy(record))

    def test_raw_policy_preserves_snapshot_cancellation_for_its_caller(self):
        def cancelled():
            raise asyncio.CancelledError()

        manager = SimpleNamespace(peek_snapshot=cancelled)
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        with self.assertRaises(asyncio.CancelledError):
            main._raw_policy(context)({})
        self.assertFalse(main._ready(manager))

    def test_disable_attempts_all_cleanup_after_raw_failure(self):
        manager = config.ConfigManager('/unused/data')
        context = Context(self.proc, '/unused', '/unused/data',
                          terminal={'hash': 'selected'}, config=manager)
        calls = []

        def fail_raw(ctx):
            calls.append('raw')
            raise SystemExit('secret')

        with patch.object(main, '_target', (context, manager)), \
                patch.object(main.service, 'request_stop', side_effect=lambda: calls.append('service')), \
                patch.object(main.raw, 'uninstall', fail_raw), \
                patch.object(main.registry, 'detach', side_effect=lambda ctx: calls.append('intercept')), \
                patch.object(main.service, 'apply_config', side_effect=lambda *a, **k: calls.append('apply')):
            main._on_config(context, manager, config.Snapshot(valid=True, api_key=KEY, enabled=False))
        self.assertEqual(calls, ['service', 'raw', 'intercept', 'apply'])
        self.assertEqual(context.terminal, {})
        self.assertFalse(manager.stopped)
        self.assertNotIn('secret', str(self.messages))

    def test_init_after_only_starts_one_daemon_thread(self):
        context = Context(self.proc, '/unused', '/unused/data')
        with patch.object(main, '_context', context), patch.object(main, '_manager', None), \
                patch.object(main, '_thread', None), patch.object(main, '_target', None):
            with patch.object(main.threading, 'Thread') as thread:
                main.Event.init_after(None, self.proc)
                # 第二个 init_after 在假线程视为存活时不得再起线程；
                # 假线程不会清 _thread，这里显式模拟守护线程仍存活。
                thread.return_value.is_alive.return_value = True
                with patch.object(main, '_thread', thread.return_value):
                    main.Event.init_after(None, self.proc)
                thread.assert_called_once()
                self.assertIs(thread.call_args.kwargs['daemon'], True)
                thread.return_value.start.assert_called_once()

    def test_callback_boundary_catches_system_exit(self):
        with patch.object(main.os, 'getcwd', side_effect=SystemExit('secret')):
            with patch.object(main, '_context', None):
                main.Event.init(None, self.proc)
                self.assertIsNone(main._context)
        self.assertNotIn('secret', str(self.messages))

    # 监督器交接：旧线程退出后接替新 manager，不并行补开监督器。

    def _managed_proc(self):
        return SimpleNamespace(Proc_data={'bot_info_dict': {}},
                               log=lambda *args: None,
                               run_plugin=lambda event: 'host',
                               plugin_event_router=lambda event: 'host')

    def _scripted_manager(self, started, release):
        """run_forever 阻塞到 release；记录绑定与轮询次数。"""
        manager = SimpleNamespace(stopped=False, bound=[], polls=0,
                                  log_cb=None, notify_cb=None, tick_cb=None)
        manager.set_log = lambda cb: setattr(manager, 'log_cb', cb)
        manager.set_notify = lambda cb: setattr(manager, 'notify_cb', cb)
        manager.set_tick = lambda cb: setattr(manager, 'tick_cb', cb)
        manager.prepare = lambda: manager

        def run_forever():
            started.set()
            release.wait(5)

        manager.run_forever = run_forever
        return manager

    def _start_supervisor(self, context, manager):
        """在补丁仍生效时启动，模拟 init_after 登记目标后起线程。"""
        thread = threading.Thread(target=main._supervise, args=(context, manager),
                                  daemon=True)
        stack = ExitStack()
        stack.enter_context(patch.object(main, '_target', (context, manager)))
        stack.enter_context(patch.object(main, '_thread', thread))
        self.addCleanup(stack.close)
        thread.start()
        return thread

    def test_supervisor_takes_over_new_manager_after_old_thread_exits(self):
        context = Context(self.proc, '/unused', '/unused/data')
        started, release = threading.Event(), threading.Event()
        old = self._scripted_manager(started, release)
        thread = self._start_supervisor(context, old)
        self.assertTrue(started.wait(2))
        new_started, new_release = threading.Event(), threading.Event()
        new = self._scripted_manager(new_started, new_release)
        with patch.object(main, '_target', (context, new)):
            release.set()  # 旧 run_forever 在目标切换后才返回
            self.assertTrue(new_started.wait(2), 'new manager was never supervised')
            self.assertIsNotNone(new.log_cb)
            new_release.set()
            self.assertTrue(self._wait(lambda: not thread.is_alive()))
        # 线程自身退出后清引用，不需要宿主回调 join 或另开线程。
        self.assertIsNone(main._thread)

    def test_supervisor_reuses_live_thread_when_target_arrives_early(self):
        context = Context(self.proc, '/unused', '/unused/data')
        started, release = threading.Event(), threading.Event()
        old = self._scripted_manager(started, release)
        thread = self._start_supervisor(context, old)
        self.assertTrue(started.wait(2))
        new_started, new_release = threading.Event(), threading.Event()
        new = self._scripted_manager(new_started, new_release)
        # init_after 在旧线程仍存活时登记新目标：不得另起线程。
        with patch.object(main, '_target', (context, new)), \
                patch.object(main, '_thread', thread):
            main.Event.init_after(None, self._managed_proc())
            self.assertIs(main._thread, thread)
            release.set()
            self.assertTrue(new_started.wait(2))
            new_release.set()
            self.assertTrue(self._wait(lambda: not thread.is_alive()))

    def test_stale_manager_callbacks_are_discarded_after_handover(self):
        context = Context(self.proc, '/unused', '/unused/data')
        old_manager = config.ConfigManager('/unused/data')
        new_manager = config.ConfigManager('/unused/data')
        applied = []
        with patch.object(main, '_target', (context, new_manager)), \
                patch.object(main.terminal, 'prepare', lambda ctx: ctx.terminal), \
                patch.object(main.service, 'apply_config',
                             lambda *a, **k: applied.append(a) or True):
            # 旧 manager 的闭包在交接后仍可能被触发：归属门必须丢弃它。
            main._on_config(context, old_manager, old_manager.snapshot())
            main._on_config(context, new_manager, new_manager.snapshot())
        self.assertEqual(len(applied), 1)
        self.assertIs(applied[0][1], new_manager)

    def test_ready_during_same_owner_shutdown_retries_once_after_release(self):
        manager = config.ConfigManager('/unused/data')
        manager._snapshot = config.Snapshot(valid=True, enabled=True, api_key=KEY)
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        closing = SimpleNamespace(context=context, manager=manager, _closed=True)
        with patch.object(main, '_target', (context, manager)), patch.object(main, '_activate'), \
                patch.object(main.service, 'web', object()), patch.object(main.service, '_ACTIVE', closing), \
                patch.object(main.service, '_RETIRED', None), patch.object(main.service, '_STARTING', None):
            main._on_config(context, manager, manager.snapshot())
            self.assertIsNotNone(main._pending)
            with patch.object(main.service, 'apply_config', return_value=True) as apply:
                main._retry_start(context, manager)
                apply.assert_not_called()
                main.service._ACTIVE = None
                main._retry_start(context, manager)
                main._retry_start(context, manager)
                apply.assert_called_once_with(context, manager, manager.snapshot(), tools=main.registry.TOOLS)
        self.assertIsNone(main._pending)

    def test_healthy_tick_never_applies_and_retry_waits_for_owner_exit(self):
        context = Context(self.proc, '/unused', '/unused/data')
        manager = config.ConfigManager('/unused/data')
        calls = []
        with patch.object(main, '_target', (context, manager)), \
                patch.object(main, 'terminal') as terminal, \
                patch.object(main, 'service') as fake:
            fake.web = object()
            fake.apply_config = lambda *a, **k: calls.append(a) or False
            fake.can_start = lambda: False
            terminal.tick = lambda ctx: None
            main._pending = (context, manager)
            main._tick(context, manager)
            self.assertEqual(calls, [])  # 旧 owner 未退出：保持待处理，不补开
            fake.can_start = lambda: True
            main._tick(context, manager)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(main._pending)
            main._tick(context, manager)
            self.assertEqual(len(calls), 1)  # 健康态 tick 不再 apply

    def test_tool_staging_is_swept_on_revocation_and_supervisor_tick(self):
        manager = config.ConfigManager('/unused/data')
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        swept = []
        with patch.object(main, '_target', (context, manager)), \
                patch.object(main.registry, 'tick', swept.append, create=True), \
                patch.object(main.terminal, 'tick', lambda ctx: None), \
                patch.object(main.service, 'apply_config', return_value=True):
            main._on_config(context, manager, manager.snapshot())
            main._tick(context, manager)
        self.assertEqual(swept, [context, context])

    def test_stale_or_stopped_owner_cannot_sweep_new_tool_staging(self):
        old = config.ConfigManager('/unused/data')
        current = config.ConfigManager('/unused/data')
        context = Context(self.proc, '/unused', '/unused/data', config=current)
        swept = []
        with patch.object(main, '_target', (context, current)), \
                patch.object(main.registry, 'tick', swept.append, create=True):
            main._tool_tick(context, old)
            current.stop()
            main._tool_tick(context, current)
        self.assertEqual(swept, [])

    def test_tool_staging_failure_does_not_escape_or_block_config_change(self):
        manager = config.ConfigManager('/unused/data')
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        with patch.object(main, '_target', (context, manager)), \
                patch.object(main.registry, 'tick', side_effect=SystemExit('staging-secret'), create=True), \
                patch.object(main.service, 'apply_config', return_value=True) as apply:
            main._on_config(context, manager, manager.snapshot())
        apply.assert_called_once()
        self.assertNotIn('staging-secret', str(self.messages))

    def test_retry_keeps_pending_if_another_start_takes_the_slot(self):
        manager = config.ConfigManager('/unused/data')
        manager._snapshot = config.Snapshot(valid=True, enabled=True, api_key=KEY)
        context = Context(self.proc, '/unused', '/unused/data', config=manager)
        available, calls = [True], []

        def apply(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                available[0] = False
                return False
            return True

        with patch.object(main, '_target', (context, manager)), \
                patch.object(main, 'service') as fake:
            fake.web = object()
            fake.can_start = lambda: available[0]
            fake.apply_config = apply
            main._pending = (context, manager)
            main._retry_start(context, manager)
            self.assertIsNotNone(main._pending)
            available[0] = True
            main._retry_start(context, manager)
            main._retry_start(context, manager)
        self.assertIsNone(main._pending)
        self.assertEqual(len(calls), 2)

    def test_stale_apply_result_preserves_new_pending_owner(self):
        context = Context(self.proc, '/unused', '/unused/data')
        old = config.ConfigManager('/unused/data')
        new = config.ConfigManager('/unused/data')
        pending = (context, new)

        def apply(*args, **kwargs):
            with main._lock:
                main._target = pending
                main._pending = pending
            return False

        with patch.object(main, '_target', (context, old)), \
                patch.object(main, 'service') as fake:
            fake.web = object()
            fake.can_start = lambda: False
            fake.apply_config = apply
            main._on_config(context, old, old.snapshot())
            self.assertIs(main._pending, pending)

    def test_missing_http_dependency_is_not_a_retryable_handover(self):
        context = Context(self.proc, '/unused', '/unused/data')
        manager = config.ConfigManager('/unused/data')
        with patch.object(main, 'service') as fake:
            fake.web = None
            fake.apply_config = lambda *a, **k: False
            fake.can_start = lambda: False
            main._apply_context(self.proc, context, manager)
            for _ in range(2):
                main._on_config(context, manager, manager.snapshot())
        self.assertIsNone(main._pending)
        dependency = [(level, text) for level, text in self.messages if 'aiohttp' in text]
        self.assertEqual([level for level, _ in dependency], [4])
        self.assertIn('service.dependency_unavailable:', dependency[0][1])

    def test_reinit_with_identical_context_sources_reuses_context_object(self):
        proc = self._managed_proc()
        with patch.object(main, 'OlivOS', host_stub()):
            main.Event.init(None, proc)
            first = main._context
            manager = main._manager
            main.Event.init(None, proc)
            self.assertIs(main._context, first)
            self.assertIs(main._manager, manager)
            self.assertFalse(manager.stopped)
            self.assertEqual(first.proc, proc)

    def test_reinit_with_changed_sources_retires_old_manager(self):
        proc = self._managed_proc()
        with patch.object(main, 'OlivOS', host_stub()):
            main.Event.init(None, proc)
            first_context, first_manager = main._context, main._manager
            with patch.object(main.os, 'getcwd', return_value='/elsewhere'):
                main.Event.init(None, proc)
        self.assertIsNot(main._context, first_context)
        self.assertIsNot(main._manager, first_manager)
        self.assertTrue(first_manager.stopped)
        self.assertIsNot(main._context.config, first_manager)


if __name__ == '__main__':
    unittest.main()
