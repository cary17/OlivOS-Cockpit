"""隔离的原生调度诊断测试：不启动宿主，不触发任何任务。"""

import asyncio
import hashlib
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import config, schedule_tools
from OlivOSCockpit.contracts import Context, ToolError


def snapshot(**kwargs):
    return config.Snapshot(valid=True, enabled=True, api_key='OlivOS-' + 'a' * 40, **kwargs)


def make_ctx(proc, root, snapshot_value=None):
    manager = SimpleNamespace(snapshot=lambda: snapshot_value)
    return Context(proc=proc, root=str(root), data_root=str(root / 'data'),
                   config=manager, permission_mode='full')


def FakeSchedule(tasks, running=None, generation='gen-1', epoch=0, accepting=True):
    # 模拟宿主 PluginSchedule 实例：状态是实例字段，不模拟 running_tasks 方法。
    return SimpleNamespace(_tasks=tasks, _running={} if running is None else dict(running),
                           _accepting=accepting, generation=generation, epoch=epoch)


def make_proc(schedule):
    return SimpleNamespace(_schedule=schedule)


class PermissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.schedule = FakeSchedule({('Demo', 'tick'): object()})
        self.proc = make_proc(self.schedule)

    def test_full_default_read_allowed(self):
        ctx = make_ctx(self.proc, self.root, snapshot())
        result = schedule_tools.cockpit_plugin_schedule(ctx, {})
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['task_count'], 1)

    def test_lite_default_read_denied(self):
        ctx = make_ctx(self.proc, self.root, snapshot())
        ctx = replace(ctx, permission_mode='lite')
        result = schedule_tools.cockpit_plugin_schedule(ctx, {})
        self.assertTrue(result.is_error)
        self.assertIn('not permitted', result.data['error'])

    def test_lite_enabled_read_allowed(self):
        ctx = make_ctx(self.proc, self.root, snapshot(lite_real_account_read=True))
        ctx = replace(ctx, permission_mode='lite')
        result = schedule_tools.cockpit_plugin_schedule(ctx, {})
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['task_count'], 1)

    def test_generation_change_denied(self):
        ctx = make_ctx(self.proc, self.root, snapshot())
        ctx = replace(ctx, request_generation=41)
        result = schedule_tools.cockpit_plugin_schedule(ctx, {})
        self.assertTrue(result.is_error)


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_missing_schedule_is_structured_failure(self):
        ctx = make_ctx(SimpleNamespace(), self.root, snapshot())
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(ctx, {})

    def test_none_proc_is_structured_failure(self):
        ctx = Context(proc=None, root=str(self.root), data_root=str(self.root / 'data'),
                      config=SimpleNamespace(snapshot=lambda: snapshot()))
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(ctx, {})

    def test_schedule_without_dict_state_is_structured_failure(self):
        ctx = make_ctx(SimpleNamespace(_schedule=object()), self.root, snapshot())
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(ctx, {})


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.snapshot_value = snapshot()

    def make(self, schedule, permission_mode='full'):
        ctx = make_ctx(make_proc(schedule), self.root, self.snapshot_value)
        return replace(ctx, permission_mode=permission_mode)

    def test_task_list_and_running_state(self):
        schedule = FakeSchedule({('Demo', 'tick'): object(), ('Demo', 'cron'): object(),
                                 ('Other', 'tick'): object()},
                                running={('Demo', 'tick'): object()})
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertEqual(result.data['task_count'], 3)
        self.assertEqual(result.data['tasks'][0], {'namespace': 'Demo', 'task_id': 'cron'})
        self.assertEqual(result.data['running'], [{'namespace': 'Demo', 'task_id': 'tick'}])
        self.assertTrue(result.data['accepting'])
        self.assertEqual(result.data['epoch'], 0)
        self.assertTrue(result.data['available'])
        self.assertEqual(result.data['lifecycle'], {'state': 'unknown', 'operation': None})

    def test_loader_lifecycle_mapping(self):
        ctx = self.make(FakeSchedule({}))
        restart = {'operation': 'restart', 'private': 'not for projection'}
        for ready, raw, state, operation in (
                (False, None, 'idle', None), (True, None, 'closing', None),
                (False, (None, None), 'recovering', None),
                (False, (restart, 1.0), 'draining', 'restart'),
                (False, ({'operation': 'update'}, 1), 'draining', 'update'),
                (False, ({'operation': 'stop'}, 1.0), 'draining', 'stop'),
                (1, None, 'unknown', None), (False, (None, 1), 'unknown', None),
                (False, (restart,), 'unknown', None), (False, (restart, float('nan')), 'unknown', None),
                (False, ({'operation': 'other'}, 1.0), 'unknown', None)):
            with self.subTest(ready=ready, raw=raw):
                ctx.proc.Proc_config = {'ready_for_restart': ready}
                ctx.proc._schedule_lifecycle = raw
                result = schedule_tools.cockpit_plugin_schedule(ctx, {'namespace': 'Demo'})
                self.assertEqual(result.data['lifecycle'], {'state': state, 'operation': operation})

    def test_loader_lifecycle_does_not_read_properties(self):
        class Proc:
            @property
            def _schedule_lifecycle(self):
                raise AssertionError('must not invoke host descriptors')

        proc = Proc()
        proc.Proc_config = {'ready_for_restart': False}
        proc._schedule = FakeSchedule({})
        result = schedule_tools.cockpit_plugin_schedule(make_ctx(proc, self.root, self.snapshot_value), {})
        self.assertEqual(result.data['lifecycle'], {'state': 'unknown', 'operation': None})

    def test_namespace_filter(self):
        schedule = FakeSchedule({('Demo', 'tick'): object(), ('Other', 'tick'): object()})
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {'namespace': 'Other'})
        self.assertEqual(result.data['tasks'], [{'namespace': 'Other', 'task_id': 'tick'}])
        self.assertEqual(result.data['task_count'], 1)
        self.assertEqual(result.data['running'], [])

    def test_over_task_limit_rejected(self):
        tasks = {(f'ns{n}', 'tick'): object() for n in range(schedule_tools.MAX_TASK_LIMIT + 1)}
        schedule = FakeSchedule(tasks)
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})

    def test_exactly_limit_accepted(self):
        tasks = {(f'ns{n}', 'tick'): object() for n in range(schedule_tools.MAX_TASK_LIMIT)}
        schedule = FakeSchedule(tasks)
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertEqual(len(result.data['tasks']), schedule_tools.MAX_TASK_LIMIT)
        self.assertFalse(result.is_error)

    def test_malformed_task_keys_rejected(self):
        for bad in ({'bad': object()}, {('Solo',): object()},
                    {('Demo', 'tick tick'): object()}, {('Demo', 7): object()},
                    {(1, 'tick'): object()}, {('Demo', 'x' * 65): object()},
                    {('Demo/../etc', 'tick'): object()}):
            schedule = FakeSchedule(bad)
            with self.assertRaises(ToolError):
                schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})

    def test_malformed_tasks_shape_rejected(self):
        schedule = FakeSchedule(None)
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})

    def test_malformed_running_shape_rejected(self):
        schedule = FakeSchedule({('Demo', 'tick'): object()})
        schedule._running = [tuple()]
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})

    def test_running_absent_is_unavailable(self):
        schedule = FakeSchedule({('Demo', 'tick'): object()})
        del schedule._running
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertIsNone(result.data['running'])
        self.assertFalse(result.is_error)

    def test_running_key_malformed_is_rejected(self):
        schedule = FakeSchedule({('Demo', 'tick'): object()}, running={('Solo',): object()})
        with self.assertRaises(ToolError):
            schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})

    def test_no_callbacks_or_trigger_attributes_read(self):
        calls = []

        class Original:
            def __call__(self):
                calls.append(1)

        schedule = FakeSchedule({('Demo', 'tick'): Original()})
        schedule.trigger = SimpleNamespace(get_next_fire_time=lambda *a: 1)
        schedule.callback = lambda *a: calls.append(1)
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertEqual(calls, [])
        self.assertEqual(result.data['task_count'], 1)

    def test_no_writes_to_host_state(self):
        tasks = {('Demo', 'tick'): object()}
        schedule = FakeSchedule(tasks)
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertFalse(result.is_error)
        self.assertEqual(schedule._tasks, tasks)
        self.assertEqual(schedule.generation, 'gen-1')
        self.assertEqual(schedule.epoch, 0)
        self.assertTrue(schedule._accepting)

    def test_auto_restart_projection(self):
        ctx = self.make(FakeSchedule({('Demo', 'tick'): object()}))
        ctx.proc.Proc_config = {'ready_for_restart': False, 'enable_auto_restart': True,
                                'restart_at': {'23:05', '01:00'}, 'restart_interval': 3600}
        ctx.proc.Proc_data = {'restart_at_last': '2026-12-29 01:00', 'restart_interval_base': 123.5}
        data = schedule_tools.cockpit_plugin_schedule(ctx, {}).data['auto_restart']
        self.assertEqual(data, {
            'enabled': True, 'restart_at': ['01:00', '23:05'],
            'restart_interval_seconds': 3600, 'restart_at_last': '2026-12-29 01:00',
        })
        ctx.proc.Proc_config = {'enable_auto_restart': True, 'restart_at': {'bad', '24:00'},
                                'restart_interval': True}
        ctx.proc.Proc_data = {'restart_at_last': 'x' * 33, 'restart_interval_base': float('nan')}
        data = schedule_tools.cockpit_plugin_schedule(ctx, {}).data['auto_restart']
        self.assertEqual(data, {
            'enabled': True, 'restart_at': None, 'restart_interval_seconds': None,
            'restart_at_last': None,
        })

    def test_scalars_hidden_when_shape_unexpected(self):
        schedule = FakeSchedule({('Demo', 'x'): object()}, generation=7, epoch=object(),
                                accepting='yes')
        result = schedule_tools.cockpit_plugin_schedule(self.make(schedule), {})
        self.assertIsNone(result.data['generation'])
        self.assertIsNone(result.data['epoch'])
        self.assertIsNone(result.data['accepting'])


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        os.mkdir(self.root / 'conf')
        self.ctx = make_ctx(make_proc(FakeSchedule({('Demo', 'tick'): object()})),
                            self.root, snapshot())

    def write(self, content):
        (self.root / 'conf' / 'plugin_schedule.json').write_bytes(content)

    def native_file(self, zone='Asia/Shanghai'):
        # 宿主 save_settings 的原生格式：只有 version 与 timezone。
        return ('{{"version": 1, "timezone": "{}"}}'.format(zone)).encode('utf-8')

    def test_native_file_saved_with_sha_revision(self):
        raw = self.native_file()
        self.write(raw)
        result = schedule_tools.cockpit_plugin_schedule(self.ctx, {})
        self.assertEqual(result.data['settings']['status'], 'saved')
        self.assertEqual(result.data['settings']['saved_timezone'], 'Asia/Shanghai')
        self.assertEqual(result.data['settings']['revision'], hashlib.sha256(raw).hexdigest())

    def test_missing_file_is_unavailable(self):
        result = schedule_tools.cockpit_plugin_schedule(self.ctx, {})
        self.assertEqual(result.data['settings']['status'], 'unavailable')

    def test_invalid_settings_rejected(self):
        for raw in (b'{invalid', b'{"version": 2, "timezone": "UTC"}', self.native_file('')):
            with self.subTest(raw=raw):
                self.write(raw)
                result = schedule_tools.cockpit_plugin_schedule(self.ctx, {})
                self.assertEqual(result.data['settings']['status'], 'invalid_format')

    def test_too_large_rejected(self):
        self.write(self.native_file() + b' ' * (schedule_tools.SETTINGS_BYTES + 10))
        result = schedule_tools.cockpit_plugin_schedule(self.ctx, {})
        self.assertEqual(result.data['settings']['status'], 'too_large')

    def test_denied_path_rejected(self):
        ctx = replace(self.ctx, config=SimpleNamespace(snapshot=lambda: replace(
            self.ctx.config.snapshot(), denied_paths=('conf',))))
        result = schedule_tools.cockpit_plugin_schedule(ctx, {})
        self.assertEqual(result.data['settings']['status'], 'unavailable')

    def test_symlink_target_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside).resolve() / 'settings.json'
            target.write_bytes(self.native_file())
            try:
                os.symlink(target, self.root / 'conf' / 'plugin_schedule.json')
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')
            result = schedule_tools.cockpit_plugin_schedule(self.ctx, {})
            self.assertEqual(result.data['settings']['status'], 'unavailable')

    def test_read_cancellation_propagates_after_handle_cleanup(self):
        opened = schedule_tools.fs.open_root(self.ctx.root, context=self.ctx)
        with patch.object(schedule_tools.fs, 'open_root', return_value=opened), \
             patch.object(schedule_tools.fs, 'read_at', side_effect=asyncio.CancelledError), \
             patch.object(schedule_tools.fs, 'close', wraps=schedule_tools.fs.close) as close:
            with self.assertRaises(asyncio.CancelledError):
                schedule_tools.cockpit_plugin_schedule(self.ctx, {})
            close.assert_called_once_with(opened)


if __name__ == '__main__':
    unittest.main()
