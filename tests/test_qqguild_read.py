"""QQ 单页查询与共享原生调用边界，不加载真实宿主。"""

import asyncio
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import qqguild_read
from OlivOSCockpit.contracts import ToolError
from qqguild_support import Result, make


class QQGuildReadTests(unittest.TestCase):
    def setUp(self):
        self.ctx, self.bot, self.sdk, self.manager = make()
        self.base = {'bot_hash': self.bot.hash, 'group_openid': 'group-openid'}

    def group(self, **fields):
        return qqguild_read.cockpit_qqguild_group_query(self.ctx, {**self.base, **fields})

    def test_fixed_group_routes_and_one_blacklist_page(self):
        for operation, name in (
                ('bot_state', 'get_qq_group_bot_state'),
                ('mute_state', 'get_qq_group_restrict_chat_setting'),
                ('blacklist', '_request_qq_group_member_blacklist_page')):
            with self.subTest(operation=operation):
                self.sdk.native_calls.clear()
                self.sdk.native_result = Result(active=True, data={'response': {'next_cursor': 'more'}})
                self.assertFalse(self.group(operation=operation).is_error)
                self.assertEqual(len(self.sdk.native_calls), 1)
                called, event, values, kwargs = self.sdk.native_calls[0]
                self.assertEqual(called, name)
                self.assertIs(event.bot_info, self.bot)
                self.assertEqual(values, ('group-openid',))
                self.assertEqual(kwargs, {'cursor': None, 'limit': 20} if operation == 'blacklist' else {})

    def test_join_request_cursor_and_limit_are_explicit(self):
        result = qqguild_read.cockpit_qqguild_join_requests(
            self.ctx, {**self.base, 'cursor': 'opaque+/=', 'limit': 50})
        self.assertFalse(result.is_error)
        name, _, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'get_qq_group_join_request_list')
        self.assertEqual(values, ('group-openid',))
        self.assertEqual(kwargs, {'cursor': 'opaque+/=', 'limit': 50})

    def test_media_projection_omits_duplicate_raw_response(self):
        self.sdk.native_result = Result(active=True, data={
            'images': [{'image_id': 'image-one'}], 'next_cursor': 'next', 'total': 2,
            'response': {'internal': 'must not be forwarded twice'}, 'http_status': 200})
        result = qqguild_read.cockpit_qqguild_markdown_images(self.ctx, {'bot_hash': self.bot.hash})
        self.assertFalse(result.is_error)
        self.assertNotIn('response', result.data['data'])
        self.assertEqual(result.data['data']['images'], [{'image_id': 'image-one'}])
        self.assertEqual(len(self.sdk.native_calls), 1)
        self.assertEqual(self.sdk.native_calls[0][0], 'get_markdown_images')

    def test_default_lite_permission_and_missing_snapshot(self):
        for ctx in (make(mode='lite', read=False)[0], replace(self.ctx, config=None)):
            with self.subTest(mode=ctx.permission_mode), self.assertRaises(ToolError):
                qqguild_read.cockpit_qqguild_markdown_images(ctx, {'bot_hash': self.bot.hash})
        self.assertEqual(self.sdk.native_calls, [])

    def test_enabled_lite_read(self):
        ctx, bot, sdk, _ = make(mode='lite', read=True, write=False)
        result = qqguild_read.cockpit_qqguild_markdown_images(ctx, {'bot_hash': bot.hash})
        self.assertFalse(result.is_error)
        self.assertEqual(len(sdk.native_calls), 1)

    def test_non_qq_account_rejected(self):
        self.bot.platform['sdk'] = 'onebot'
        self.bot.hash = self.sdk.API.getBotHash(bot_id=self.bot.id, platform_sdk='onebot',
                                               platform_platform='qqGuild')
        self.ctx.proc.Proc_data['bot_info_dict'] = {self.bot.hash: self.bot}
        with self.assertRaises(ToolError):
            qqguild_read.cockpit_qqguild_markdown_images(self.ctx, {'bot_hash': self.bot.hash})
        self.assertEqual(self.sdk.native_calls, [])

    def test_invalid_arguments_never_submit(self):
        for fields in ({'operation': 'auto'}, {'operation': 'bot_state', 'cursor': 'x'},
                       {'operation': 'blacklist', 'limit': True},
                       {'operation': 'blacklist', 'limit': 51},
                       {'operation': 'blacklist', 'cursor': 'x' * 1025},
                       {'operation': 'mute_state', 'group_openid': '../group'},
                       {'operation': 'mute_state', 'group_openid': '[REDACTED]'},
                       {'operation': 'mute_state', 'group_openid': 'x?path=other'},
                       {'operation': 'mute_state', 'group_openid': 'x%2fother'},
                       {'operation': 'mute_state', 'group_openid': 'x y'},
                       {'operation': 'mute_state', 'group_openid': 'x\u00a0y'},
                       {'operation': 'mute_state', 'group_openid': '\ud800'}):
            with self.subTest(fields=repr(fields)), self.assertRaises(ToolError):
                self.group(**fields)
        self.assertEqual(self.sdk.native_calls, [])

    def test_missing_native_capability_is_not_empty_data(self):
        del self.sdk.qqGuildv2SDK.event_action.get_qq_group_bot_state
        with self.assertRaises(ToolError):
            self.group(operation='bot_state')
        self.assertEqual(self.sdk.native_calls, [])

    def test_native_false_is_tool_error(self):
        self.sdk.native_result = Result(active=False, data={'http_status': 403})
        self.assertTrue(self.group(operation='bot_state').is_error)

    def test_sdk_exceptions_are_safe_and_cancel_propagates(self):
        self.sdk.native_error = SystemExit('do not disclose this')
        with self.assertRaisesRegex(ToolError, 'outcome may be unknown'):
            self.group(operation='bot_state')
        self.sdk.native_error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            self.group(operation='bot_state')

    def test_oversized_page_is_rejected_without_usable_cursor(self):
        self.sdk.native_result = Result(active=True, data={'response': {
            'users': [{}] * 501, 'next_cursor': 'must-not-skip-unseen-records'}})
        with self.assertRaisesRegex(ToolError, 'budget'):
            self.group(operation='blacklist')
        self.assertEqual(len(self.sdk.native_calls), 1)

    def test_cursor_result_must_fit_next_request(self):
        self.sdk.native_result = Result(active=True, data={'images': [], 'next_cursor': 'x' * 1025})
        with self.assertRaises(ToolError):
            qqguild_read.cockpit_qqguild_markdown_images(self.ctx, {'bot_hash': self.bot.hash})

    def test_cursor_objects_are_rejected_without_comparison_callbacks(self):
        calls = []
        class Cursor:
            def __eq__(self, other):
                calls.append(other)
                return False
        with self.assertRaises(ToolError):
            qqguild_read._result(self.ctx, Result(active=True, data={'next_cursor': Cursor()}))
        self.assertEqual(calls, [])

    def test_unknown_python_objects_are_never_serialized(self):
        self.sdk.native_result = Result(active=True, data={'response': SimpleNamespace(secret='x')})
        with self.assertRaises(ToolError):
            self.group(operation='bot_state')


if __name__ == '__main__':
    unittest.main()
