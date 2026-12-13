"""ConfigManager.request_webui 的 WebUI 写入边界；只做本地文件 I/O。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OlivOSCockpit import config  # noqa: E402

KEY = 'OlivOS-' + 'A' * 16 + 'b' * 8 + '1' * 8
NEW_KEY = 'OlivOS-' + 'B' * 16 + 'c' * 8 + '2' * 8


class WebUIHarness(unittest.TestCase):
    mode = 'full'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cockpit-webui-')
        self.addCleanup(self.temp.cleanup)
        self.data_root = os.path.join(os.path.realpath(self.temp.name), 'data')
        os.makedirs(self.data_root)
        self.manager = config.ConfigManager(self.data_root, self.mode)
        self.addCleanup(self.manager.stop)
        self.manager.refresh()
        self.manager.refresh()
        self.control = Path(config.control_dir(self.data_root))
        self.path = self.control / config.CONFIG_NAME
        self.rules = self.control / config.REDACTION_NAME

    def read(self):
        return json.loads(self.path.read_text('utf-8'))

    def write(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def configure(self, enabled=True, api_key=KEY, **server):
        data = self.read()
        data['enabled'] = enabled
        data['server']['api_key'] = api_key
        data['server'].update(server)
        self.write(data)
        self.manager.refresh()
        self.manager.refresh()
        snapshot = self.manager.snapshot()
        self.assertTrue(snapshot.valid)
        return data, snapshot

    def cycle(self):
        self.manager.refresh()
        self.manager._process_webui_request()

    def settle(self, future, limit=5):
        for _ in range(limit):
            if future.done():
                break
            self.cycle()
        self.assertTrue(future.done())
        return future.result()

    def request(self, changes, snapshot=None, guard=lambda: True):
        snapshot = snapshot or self.manager.snapshot()
        return self.manager.request_webui(changes, snapshot.generation, guard)


class CommonWebUITests:
    # ---- 入队校验 -------------------------------------------------------

    def test_rejects_invalid_updates_without_queueing(self):
        _, snapshot = self.configure()
        invalids = (
            None, [], {}, {'enabled': 1}, {'enabled': 'true'},
            {'enabled': True, 'redaction_enabled': False},
            {'listen_host': 'localhost'}, {'listen_port': 9000},
            {'listen_host': 'localhost', 'listen_port': True},
            {'listen_host': 'localhost', 'listen_port': '9000'},
            {'listen_host': 'fe80::1%eth0', 'listen_port': 9000},
            {'reset_key': False}, {'reset_key': True, 'enabled': True},
            {'unknown_switch': True},
        )
        for changes in invalids:
            with self.subTest(changes=changes):
                self.assertIsNone(
                    self.manager.request_webui(changes, snapshot.generation, lambda: True))
        self.assertIsNone(self.manager._webui_request)

    def test_rejects_stale_generation_and_non_callable_guard(self):
        _, snapshot = self.configure()
        for generation in (snapshot.generation - 1, snapshot.generation + 1,
                           str(snapshot.generation), True, None):
            with self.subTest(generation=generation):
                self.assertIsNone(
                    self.manager.request_webui({'enabled': False}, generation, lambda: True))
        self.assertIsNone(self.manager.request_webui({'enabled': False}, snapshot.generation, None))
        self.assertIsNone(self.manager._webui_request)

    # ---- 写入语义 -------------------------------------------------------

    def test_switch_changes_only_target_and_preserves_both_profiles(self):
        data, snapshot = self.configure()
        data['privacy']['denied_paths'] = ['/private']
        data['permissions']['lite']['real_account_read'] = True
        self.write(data)
        self.manager.refresh()
        self.manager.refresh()
        snapshot = self.manager.snapshot()
        before = self.read()
        future = self.request({'redaction_enabled': False}, snapshot)
        self.assertIsNotNone(future)
        self.assertFalse(future.done())
        self.assertEqual(self.read(), before)  # 入队不做 I/O
        result = self.settle(future)
        self.assertIsInstance(result, config.Snapshot)
        self.assertTrue(result.valid)
        self.assertFalse(result.redaction_enabled)
        self.assertEqual(result.denied_paths, ('/private',))
        self.assertTrue(result.lite_real_account_read)
        self.assertEqual(result.api_key, KEY)
        written = self.read()
        expected = json.loads(json.dumps(before))
        expected['privacy']['redaction_enabled'] = False
        self.assertEqual(written, expected)
        self.assertEqual(written['version'], config.CONFIG_VERSION)
        self.assertEqual(written['server']['api_key'], KEY)

    def test_management_works_while_disabled(self):
        snapshot = self.manager.snapshot()  # 首次模板：enabled false、随机 key
        self.assertTrue(snapshot.valid)
        self.assertFalse(snapshot.enabled)
        future = self.request({'redaction_enabled': False}, snapshot)
        self.assertIsNotNone(future)
        result = self.settle(future)
        self.assertTrue(result.valid)
        self.assertFalse(result.enabled)
        self.assertFalse(result.ready)
        self.assertFalse(result.redaction_enabled)

    def test_endpoint_changes_only_listener_fields(self):
        data, snapshot = self.configure()
        before = self.read()
        future = self.request({'listen_host': 'localhost', 'listen_port': 9000}, snapshot)
        self.assertIsNotNone(future)
        result = self.settle(future)
        self.assertEqual((result.listen_host, result.listen_port), ('localhost', 9000))
        written = self.read()
        expected = json.loads(json.dumps(before))
        expected['server'].update(listen_host='localhost', listen_port=9000)
        self.assertEqual(written, expected)
        self.assertEqual(written['server']['api_key'], KEY)
        self.assertEqual(written['permissions'], before['permissions'])

    def test_reset_key_changes_only_key(self):
        data, snapshot = self.configure()
        before = self.read()
        future = self.request({'reset_key': True}, snapshot)
        self.assertIsNotNone(future)
        result = self.settle(future)
        self.assertTrue(result.valid)
        self.assertNotEqual(result.api_key, KEY)
        self.assertTrue(result.api_key.startswith(config.KEY_PREFIX))
        written = self.read()
        expected = json.loads(json.dumps(before))
        expected['server']['api_key'] = result.api_key
        self.assertEqual(written, expected)
        self.assertTrue(result.enabled)

    def test_reset_key_aborts_if_replaced_before_confirm(self):
        _, snapshot = self.configure()
        future = self.request({'reset_key': True}, snapshot)
        self.assertIsNotNone(future)
        self.cycle()  # 提交新 key，进入第二次观测
        self.assertFalse(future.done())
        data = self.read()
        self.assertNotEqual(data['server']['api_key'], KEY)
        data['server']['api_key'] = NEW_KEY
        self.write(data)
        self.cycle()
        self.assertTrue(future.done())
        self.assertIsNone(future.result())  # 不把外部新 key 当成本次成功
        self.assertEqual(self.read()['server']['api_key'], NEW_KEY)

    def test_noop_resolves_current_snapshot(self):
        _, snapshot = self.configure()
        before = self.path.read_bytes()
        future = self.request({'listen_host': snapshot.listen_host,
                               'listen_port': snapshot.listen_port}, snapshot)
        self.assertIsNotNone(future)
        result = self.settle(future)
        self.assertEqual(result.generation, snapshot.generation)
        self.assertEqual(self.path.read_bytes(), before)

    # ---- 失败边界 -------------------------------------------------------

    def test_source_change_aborts_without_writing(self):
        data, snapshot = self.configure()
        future = self.request({'redaction_enabled': False}, snapshot)
        data['server']['api_key'] = NEW_KEY
        self.write(data)
        self.cycle()
        self.assertTrue(future.done())
        self.assertIsNone(future.result())
        written = self.read()
        self.assertEqual(written['server']['api_key'], NEW_KEY)
        self.assertTrue(written['privacy']['redaction_enabled'])
        self.assertIsNone(self.manager._webui_request)

    def test_guard_denies_commit_and_write(self):
        _, snapshot = self.configure()
        before = self.path.read_bytes()
        calls = []
        future = self.request({'redaction_enabled': False}, snapshot,
                              guard=lambda: calls.append(True) or False)
        self.assertIsNotNone(future)
        self.assertIsNone(self.settle(future))
        self.assertTrue(calls)
        self.assertEqual(self.path.read_bytes(), before)

    def test_guard_exception_fails_closed(self):
        _, snapshot = self.configure()
        before = self.path.read_bytes()

        def guard():
            raise RuntimeError('denied')

        future = self.request({'redaction_enabled': False}, snapshot, guard)
        self.assertIsNotNone(future)
        self.assertIsNone(self.settle(future))
        self.assertEqual(self.path.read_bytes(), before)

    def test_busy_and_stopped_return_none_and_stop_resolves(self):
        _, snapshot = self.configure()
        first = self.request({'redaction_enabled': False}, snapshot)
        self.assertIsNotNone(first)
        self.assertIsNone(self.request({'redaction_enabled': True}, snapshot))
        self.manager.stop()
        self.assertIsNone(first.result(0))
        self.assertIsNone(self.request({'redaction_enabled': True}, snapshot))
        self.assertIsNone(self.manager._webui_request)

    def test_future_callback_runs_outside_manager_lock(self):
        _, snapshot = self.configure()
        future = self.request({'redaction_enabled': False}, snapshot)
        acquired = []

        def callback(_future):
            got = self.manager._lock.acquire(timeout=1)
            acquired.append(got)
            if got:
                self.manager._lock.release()

        future.add_done_callback(callback)
        self.assertIsNotNone(self.settle(future))
        self.assertEqual(acquired, [True])

    # ---- 活动归因 -------------------------------------------------------

    def test_activity_attributes_web_and_file_changes(self):
        _, snapshot = self.configure()
        future = self.request({'redaction_enabled': False}, snapshot)
        self.assertIsNotNone(self.settle(future))
        rows = self.manager.activity.snapshot()
        self.assertTrue(any(row['source'] == 'web' and '输出脱敏' in row['event']
                            for row in rows), rows)

        before = len(rows)
        data = self.read()
        data['privacy']['redaction_enabled'] = True
        self.write(data)
        self.manager.refresh()  # 第一次观测：验证中，不能记录活动
        self.assertEqual(len(self.manager.activity.snapshot()), before)
        self.manager.refresh()  # 第二次稳定观测：归因为本地文件
        rows = self.manager.activity.snapshot()
        self.assertEqual(len(rows), before + 1)
        self.assertEqual(rows[0]['source'], 'file')
        self.assertIn('输出脱敏', rows[0]['event'])

    def test_activity_attributes_port_writeback_to_system(self):
        _, snapshot = self.configure(listen_port=8710)
        future = self.manager.request_listen_port(8711, snapshot.fingerprint)
        self.assertIsNotNone(future)
        for _ in range(5):
            if future.done():
                break
            self.manager.refresh()
            self.manager._process_write_request()
        self.assertTrue(future.result(0))
        rows = self.manager.activity.snapshot()
        self.assertTrue(any(row['source'] == 'system' and row['event'] == '写回实际监听端口'
                            for row in rows), rows)
        self.assertFalse(any(row['source'] == 'file' and row['event'] == '写回实际监听端口'
                             for row in rows), rows)


class FullWebUIConfigTests(CommonWebUITests, WebUIHarness):
    mode = 'full'

    def test_full_rejects_lite_switch(self):
        _, snapshot = self.configure()
        for value in (True, False):
            with self.subTest(value=value):
                self.assertIsNone(self.request({'lite_real_account_read': value}, snapshot))
        self.assertIsNone(self.manager._webui_request)

    def test_sub_switch_requires_master_enabled(self):
        data, snapshot = self.configure()
        data['permissions']['full']['real_account_write']['enabled'] = False
        self.write(data)
        self.manager.refresh()
        self.manager.refresh()
        snapshot = self.manager.snapshot()
        for name in ('full_low_level_access', 'full_plugin_manage'):
            with self.subTest(name=name):
                self.assertIsNone(self.request({name: True}, snapshot))
        future = self.request({'full_real_account_write': True}, snapshot)
        self.assertIsNotNone(future)
        self.assertIsNotNone(self.settle(future))
        self.assertIsNotNone(
            self.request({'full_low_level_access': True}, self.manager.snapshot()))


class LiteWebUIConfigTests(CommonWebUITests, WebUIHarness):
    mode = 'lite'

    def test_lite_rejects_full_switches(self):
        _, snapshot = self.configure()
        for name in ('full_real_account_write', 'full_low_level_access', 'full_plugin_manage'):
            with self.subTest(name=name):
                self.assertIsNone(self.request({name: True}, snapshot))
        self.assertIsNone(self.manager._webui_request)

    def test_lite_accepts_lite_switch(self):
        _, snapshot = self.configure()
        future = self.request({'lite_real_account_read': True}, snapshot)
        self.assertIsNotNone(future)
        result = self.settle(future)
        self.assertTrue(result.lite_real_account_read)


if __name__ == '__main__':
    unittest.main()
