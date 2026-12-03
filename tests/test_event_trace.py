"""只用模拟宿主验证终端测试证据，不运行插件或真实适配器。"""

import asyncio
import json
import pickle
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OlivOSCockpit import event_trace, raw, terminal
from OlivOSCockpit.contracts import Context, ToolError


TRIPLE = {'sdk': 'terminal_link', 'platform': 'terminal', 'model': 'default'}


def fixture(mode='full'):
    bot = SimpleNamespace(id=42, hash='terminal', platform=dict(TRIPLE), enable=True)
    calls = []

    def run(event):
        calls.append(event)
        return 'host result'

    proc = SimpleNamespace(Proc_data={'bot_info_dict': {'terminal': bot}}, run_plugin=run)
    context = Context(proc, '/unused', '/unused/data', permission_mode=mode)
    context.terminal.update(bot=bot, hash='terminal', checked=True)
    return context, bot, calls


def prepared(context, bot):
    event = SimpleNamespace(platform=dict(TRIPLE), base_info={'self_id': 42},
                            payload='SECRET MESSAGE')
    store, test_id = event_trace.begin(context, event, bot, 'terminal')
    store.queued(test_id)
    return event, store, test_id


def read(context, test_id=None):
    return event_trace.TOOLS[0].handler(context, {'test_id': test_id} if test_id else {}).data


class EventTraceTests(unittest.TestCase):
    def test_loader_entry_return_and_no_content_or_reply_claim(self):
        context, bot, calls = fixture()
        raw.install(context)
        event, store, test_id = prepared(context, bot)
        self.assertEqual(len(test_id), 32)
        before = read(context, test_id)['records'][0]
        self.assertEqual(before['state'], 'queued')
        self.assertFalse(before['entered_loader'])
        # multiprocessing.Queue 对 SDK 对象的复制不会丢失服务端关联标记。
        copied = pickle.loads(pickle.dumps(event))
        self.assertEqual(context.proc.run_plugin(copied), 'host result')
        self.assertEqual(len(calls), 1)
        after = read(context, test_id)['records'][0]
        self.assertEqual(after['state'], 'loader_returned')
        self.assertTrue(after['entered_loader'])
        self.assertTrue(after['loader_returned'])
        self.assertEqual(after['callback_success'], 'unknown')
        self.assertEqual(after['output_correlation'], 'unsupported')
        self.assertEqual(after['per_plugin_trace'], 'unavailable')
        self.assertIsInstance(after['duration_ms'], int)
        self.assertNotIn('SECRET', json.dumps(read(context)))
        raw.uninstall(context)

    def test_original_base_exception_and_cancellation_are_preserved(self):
        for exception in (SystemExit, asyncio.CancelledError):
            with self.subTest(exception=exception):
                context, bot, calls = fixture()

                def fail(event):
                    calls.append(event)
                    raise exception('host exception')

                context.proc.run_plugin = fail
                raw.install(context)
                event, store, test_id = prepared(context, bot)
                with self.assertRaises(exception):
                    context.proc.run_plugin(event)
                self.assertEqual(len(calls), 1)
                record = read(context, test_id)['records'][0]
                self.assertEqual(record['state'], 'loader_raised')
                self.assertFalse(record['loader_returned'])
                self.assertEqual(record['callback_success'], 'unknown')
                self.assertNotIn('host exception', json.dumps(record))
                raw.uninstall(context)

    def test_trace_failure_never_skips_or_repeats_host_call(self):
        context, bot, calls = fixture()
        raw.install(context)
        event, store, _ = prepared(context, bot)
        with patch.object(store, 'enter', side_effect=asyncio.CancelledError), \
                patch.object(store, 'finish', side_effect=SystemExit):
            self.assertEqual(context.proc.run_plugin(event), 'host result')
        self.assertEqual(calls, [event])
        raw.uninstall(context)

    def test_unrelated_events_cannot_use_existing_marker(self):
        context, bot, calls = fixture()
        raw.install(context)
        event, store, test_id = prepared(context, bot)
        event.base_info['self_id'] = 43
        self.assertEqual(context.proc.run_plugin(event), 'host result')
        self.assertFalse(read(context, test_id)['records'][0]['entered_loader'])
        event.base_info['self_id'] = 42
        event.platform['model'] = 'postapi'
        context.proc.run_plugin(event)
        self.assertFalse(read(context, test_id)['records'][0]['entered_loader'])
        self.assertEqual(len(calls), 2)
        raw.uninstall(context)

    def test_account_replacement_id_change_and_selection_change_revoke(self):
        for change in ('replace', 'id', 'selection'):
            with self.subTest(change=change):
                context, bot, _ = fixture()
                _, _, test_id = prepared(context, bot)
                if change == 'replace':
                    context.proc.Proc_data['bot_info_dict']['terminal'] = SimpleNamespace(**vars(bot))
                elif change == 'id':
                    bot.id = 43
                else:
                    context.terminal['hash'] = 'other'
                with self.assertRaises(ToolError):
                    read(context, test_id)
                self.assertEqual(read(context)['count'], 0)

    def test_generation_change_revokes_and_new_requests_can_register(self):
        context, bot, _ = fixture()
        state = SimpleNamespace(generation=1)
        context = replace(context, config=SimpleNamespace(snapshot=lambda: state),
                          request_generation=1)
        _, _, test_id = prepared(context, bot)
        state = SimpleNamespace(generation=2)
        fresh = replace(context, request_generation=2)
        with self.assertRaises(ToolError):
            read(fresh, test_id)
        _, _, newer = prepared(fresh, bot)
        self.assertEqual(read(fresh, newer)['records'][0]['state'], 'queued')
        with self.assertRaises(ToolError):
            read(context, newer)

    def test_limits_expiry_copies_and_lite_without_real_read(self):
        context, bot, _ = fixture(mode='lite')
        with patch.object(event_trace.time, 'monotonic', return_value=10):
            ids = [prepared(context, bot)[2] for _ in range(40)]
            result = read(context)
            self.assertEqual(result['count'], 8)
            self.assertTrue(result['truncated'])
            with self.assertRaises(ToolError):
                read(context, ids[0])
            saved = read(context, ids[-1])
            saved['records'][0]['state'] = 'mutated'
            self.assertEqual(read(context, ids[-1])['records'][0]['state'], 'queued')
            store = event_trace.recorder(context)
            self.assertEqual(len(store._items), 32)
            size = len(json.dumps([store._public(item) for item in store._items.values()]).encode())
            self.assertLess(size, event_trace.MAX_BYTES)
        with patch.object(event_trace.time, 'monotonic', return_value=311):
            self.assertEqual(read(context)['count'], 0)
            with self.assertRaises(ToolError):
                read(context, ids[-1])

    def test_uninstall_clears_records_even_if_another_wrapper_owns_entry(self):
        context, bot, _ = fixture()
        observer = raw.install(context)
        _, store, test_id = prepared(context, bot)
        wrapped = context.proc.run_plugin
        context.proc.run_plugin = lambda event: wrapped(event)
        self.assertFalse(observer.uninstall())
        self.assertFalse(store.active)
        self.assertEqual(read(context)['count'], 0)
        with self.assertRaises(ToolError):
            read(context, test_id)

    def test_full_intercept_wrapper_identity_is_not_changed(self):
        context, bot, calls = fixture()
        router = lambda *args: None
        context.proc.plugin_event_router = router
        original = context.proc.run_plugin
        intercept_calls = []

        def intercept(event):
            intercept_calls.append(event)
            return original(event)

        context.proc.run_plugin = intercept
        raw.install(context)
        event, _, test_id = prepared(context, bot)
        context.proc.run_plugin(event)
        self.assertIs(context.proc.plugin_event_router, router)
        self.assertEqual(calls, [event])
        self.assertEqual(intercept_calls, [event])
        self.assertEqual(read(context, test_id)['records'][0]['state'], 'loader_returned')
        self.assertTrue(raw.uninstall(context))
        self.assertIs(context.proc.run_plugin, intercept)

    def test_arguments_are_bounded_and_read_side_cancel_propagates(self):
        context, _, _ = fixture()
        for args in ({'test_id': 'bad'}, {'limit': 9}, {'limit': True}):
            with self.assertRaises(ToolError):
                event_trace.TOOLS[0].handler(context, args)
        with patch.object(event_trace, '_generation', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                read(context)


if __name__ == '__main__':
    unittest.main()
