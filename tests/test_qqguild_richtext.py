"""富文本发送工具的定点测试；纯假件宿主，不导入 OlivOS 源码、无网络。"""

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from OlivOSCockpit import qqguild_richtext  # noqa: E402
from OlivOSCockpit.contracts import ToolError  # noqa: E402
from qqguild_support import make  # noqa: E402


CARD_FIELDS = {'title': 't', 'description': 'd', 'url': 'https://example.com/a',
               'pic_url': 'https://example.com/p.png'}


def run(ctx, tool, args):
    return tool.handler(ctx, args)


class SendMarkdownTests(unittest.TestCase):
    def test_four_chat_routes_template_and_content(self):
        for chat_type, kwargs in (
            ('qq_group', {'content': '# hello'}), ('qq_private', {'content': 'hi'}),
            ('guild_channel', {'template_id': 'tpl', 'params': [{'key': 'k', 'values': ['v']}]}),
            ('guild_private', {'template_id': 'tpl'}),
        ):
            with self.subTest(chat_type=chat_type):
                ctx, bot, sdk, manager = make(write=True)
                tool = qqguild_richtext.TOOLS[0]
                args = {'bot_hash': bot.hash, 'chat_type': chat_type, 'chat_id': 'CID123'}
                args.update(kwargs)
                result = run(ctx, tool, args)
                self.assertFalse(result.is_error)
                name, event, values, call_kwargs = sdk.native_calls[-1]
                self.assertEqual(name, 'create_markdown_message')
                self.assertEqual(values[0], chat_type)
                self.assertEqual(values[1], 'CID123')
                self.assertEqual(call_kwargs, {'force_active': True})
                markdown = values[2]
                if 'content' in kwargs:
                    self.assertEqual(markdown, {'content': kwargs['content']})
                else:
                    self.assertEqual(markdown['custom_template_id'], 'tpl')
                    self.assertEqual(markdown.get('params'), ([{'key': 'k', 'values': ['v']}]
                                                              if 'params' in kwargs else None))

    def test_content_and_template_are_mutually_exclusive(self):
        ctx, bot, sdk, _ = make()
        args = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
                'content': 'x', 'template_id': 't'}
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[0], args)
        args.pop('content')
        args.pop('template_id')
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[0], args)
        self.assertEqual(sdk.native_calls, [])
        for bad in ({'content': 'x', 'params': []}, {'content': 'x', 'template_id': None},
                    {'content': 'x', 'params': None, 'template_id': None}):
            args = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', **bad}
            with self.assertRaises(ToolError):
                run(ctx, qqguild_richtext.TOOLS[0], args)
            self.assertEqual(sdk.native_calls, [])

    def test_content_byte_budget(self):
        ctx, bot, sdk, _ = make()
        for content in ('', 'x' * (64 * 1024 + 1), '中' * (64 * 1024 // 3 + 1)):
            args = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': content}
            with self.assertRaises(ToolError):
                run(ctx, qqguild_richtext.TOOLS[0], args)
        self.assertEqual(sdk.native_calls, [])

    def test_params_are_whitelisted_and_bounded(self):
        ctx, bot, sdk, _ = make()
        tool = qqguild_richtext.TOOLS[0]
        base = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
                'template_id': 't'}
        bad_params = [
            [{'key': 'k', 'values': ['v'], 'extra': 1}],          # 白名单外字段
            [{'key': 'k'}],                                        # 缺 values
            [{'key': 'k', 'values': 'v'}],                         # values 非列表
            [{'key': 'k', 'values': [1]}],                         # 值非字符串
            [{'key': 'k', 'values': ['v']}, {'key': 'k', 'values': ['w']}],  # 重复 key
            [{'key': 'k', 'values': ['v' * 4097]}],                # 单值超预算
            [{'key': 'k' * 65, 'values': ['v']}],                  # key 过长
            [{'key': '', 'values': ['v']}],                        # 空 key
            [{'key': 'k', 'values': ['v'] * 9}],                   # 每项值数超限
            [{'key': 'k%d' % index, 'values': ['v']} for index in range(33)],  # 项数超限
            {'key': 'k', 'values': ['v']},                         # 非列表整体
        ]
        for params in bad_params:
            with self.assertRaises(ToolError):
                run(ctx, tool, {**base, 'params': params})
        # 累计字节预算
        big = [{'key': 'k', 'values': ['v' * 32000]} for _ in range(3)]
        with self.assertRaises(ToolError):
            run(ctx, tool, {**base, 'params': big})
        self.assertEqual(sdk.native_calls, [])
        # 合法满额通过并构造原生 list
        good = [{'key': 'k%d' % index, 'values': ['v']} for index in range(32)]
        result = run(ctx, tool, {**base, 'params': good})
        self.assertFalse(result.is_error)
        name, _event, values, _kwargs = sdk.native_calls[-1]
        self.assertEqual(values[2]['params'], good)

    def test_no_media_or_payload_fields_accepted(self):
        ctx, bot, sdk, _ = make()
        tool = qqguild_richtext.TOOLS[0]
        for extra in (
            {'local_images': {'img': '/tmp/a.png'}}, {'image_sizes': {'img': [10, 10]}},
            {'keyboard': {'key': 'rows'}}, {'force_verify': True},
            {'msg_id': 'm1'}, {'event_id': 'e1'}, {'quote': 'q'}, {'raw': {'markdown': {}}},
        ):
            args = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
                    'content': 'x', **extra}
            with self.assertRaises(ToolError):
                run(ctx, tool, args)
        self.assertEqual(sdk.native_calls, [])

    def test_chat_type_and_chat_id_validation(self):
        ctx, bot, sdk, _ = make()
        tool = qqguild_richtext.TOOLS[0]
        for chat_type in ('group', 'guild', 'c2c', ''):
            with self.assertRaises(ToolError):
                run(ctx, tool, {'bot_hash': bot.hash, 'chat_type': chat_type,
                                'chat_id': 'C', 'content': 'x'})
        for chat_id in ('..', 'a/b', 'a\\b', 'a?b', 'a#b', 'a%b', 'a b'):
            with self.assertRaises(ToolError):
                run(ctx, tool, {'bot_hash': bot.hash, 'chat_type': 'qq_group',
                                'chat_id': chat_id, 'content': 'x'})
        self.assertEqual(sdk.native_calls, [])


class SendCardTests(unittest.TestCase):
    def test_flat_card_builds_fixed_tuwen_dict(self):
        ctx, bot, sdk, _ = make(write=True)
        tool = qqguild_richtext.TOOLS[1]
        result = run(ctx, tool, {
            'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'GID',
            'title': '标题', 'description': '描述', 'url': 'https://example.com/a',
            'pic_url': 'https://example.com/p.png'})
        # URL 必填：缺 url 或 pic_url 在提交前被拒绝
        for missing in ('url', 'pic_url'):
            args = {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'GID',
                    'title': 't', 'description': 'd',
                    'url': 'https://example.com/a', 'pic_url': 'https://example.com/p.png'}
            args.pop(missing)
            with self.assertRaises(ToolError):
                run(ctx, tool, args)
        self.assertFalse(result.is_error)
        name, event, values, call_kwargs = sdk.native_calls[-1]
        self.assertEqual(name, 'create_card_message')
        self.assertEqual(values[0], 'qq_group')
        self.assertEqual(values[1], 'GID')
        self.assertEqual(values[2],
                         {'type': 'tuwen', 'content': {
                             'title': '标题', 'description': '描述',
                             'url': 'https://example.com/a', 'pic_url': 'https://example.com/p.png'}})
        self.assertEqual(call_kwargs, {'force_active': True})

    def test_card_only_supports_group_and_private(self):
        ctx, bot, sdk, _ = make()
        tool = qqguild_richtext.TOOLS[1]
        for chat_type in ('guild_channel', 'guild_private'):
            with self.assertRaises(ToolError):
                run(ctx, tool, {'bot_hash': bot.hash, 'chat_type': chat_type, 'chat_id': 'C',
                                **CARD_FIELDS})
        self.assertEqual(sdk.native_calls, [])

    def test_card_field_limits_and_url_rules(self):
        ctx, bot, sdk, _ = make()
        tool = qqguild_richtext.TOOLS[1]
        base = {'bot_hash': bot.hash, 'chat_type': 'qq_private', 'chat_id': 'C',
                'url': 'https://example.com/a', 'pic_url': 'https://example.com/p.png'}
        for bad in (
            {'title': 'x' * 51}, {'description': 'd' * 201},
            {'title': ''}, {'description': ''},
            {'title': 'a\tb'}, {'title': 'a\nb'}, {'title': 'a\x1bb'},
            {'url': 'http://example.com'}, {'url': 'ftp://example.com'},
            {'url': 'file:///tmp/a.png'}, {'url': '/tmp/a.png'},
            {'url': 'https://user:pass@example.com'}, {'url': 'https://u@example.com'},
            {'url': 'https://ex ample.com'}, {'url': 'https://a.example.com/\x1f'},
            {'url': 'https://:8443/x'}, {'url': 'https://[::gg]/x'}, {'url': 'https://a.example.com:65536/x'},
            {'pic_url': 'http://example.com/p'},
        ):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                run(ctx, tool, {**base, 'title': 't', 'description': 'd', **bad})
        self.assertEqual(sdk.native_calls, [])

    def test_card_accepts_boundary_lengths(self):
        ctx, bot, sdk, _ = make(write=True)
        tool = qqguild_richtext.TOOLS[1]
        result = run(ctx, tool, {
            'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
            'title': 't' * 50, 'description': 'd' * 200,
            'url': 'https://a.example.com/' + 'p' * 995,
            'pic_url': 'https://b.example.com/' + 'q' * 995})
        self.assertFalse(result.is_error)


    def test_valid_https_ports_and_ipv6_are_links_not_host_downloads(self):
        ctx, bot, sdk, _ = make()
        for url in ('https://example.com:8443/card', 'https://[2001:db8::1]:443/card'):
            result = run(ctx, qqguild_richtext.TOOLS[1], {
                'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
                'title': 't', 'description': 'd', 'url': url,
                'pic_url': 'https://example.com/image.png'})
            self.assertFalse(result.is_error)
            self.assertEqual(result.data['data']['delivery'], 'unknown')
        self.assertEqual([call[0] for call in sdk.native_calls], ['create_card_message'] * 2)


class PermissionAndFailureTests(unittest.TestCase):
    def test_write_permission_is_required_for_both_tools(self):
        ctx, bot, sdk, _ = make(write=False)
        for tool, args in (
            (qqguild_richtext.TOOLS[0], {'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'}),
            (qqguild_richtext.TOOLS[1], {'chat_type': 'qq_group', 'chat_id': 'C',
                                         **CARD_FIELDS}),
        ):
            with self.assertRaises(ToolError):
                run(ctx, tool, {'bot_hash': bot.hash, **args})
        self.assertEqual(sdk.native_calls, [])
        ctx, bot, sdk, _ = make(write=False, read=False)
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[0],
                {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'})

    def test_old_host_without_native_api_fails_safely(self):
        ctx, bot, sdk, _ = make(write=True)
        ctx.olivos.qqGuildv2SDK.event_action.create_markdown_message = None
        ctx.olivos.qqGuildv2SDK.event_action.create_card_message = None
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[0],
                {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'})
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[1],
                {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C',
                 **CARD_FIELDS})
        self.assertEqual(sdk.native_calls, [])

    def test_sdk_failure_marks_send_result_error(self):
        # _send_result 是富文本独立的结果 wrapper：inactive 原生结果保持 isError。
        ctx, bot, sdk, _ = make(write=True)
        sdk.native_error = RuntimeError('boom')
        with self.assertRaises(ToolError):
            run(ctx, qqguild_richtext.TOOLS[0],
                {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'})
        sdk.native_error = None
        sdk.native_result = {'active': False, 'data': {'error': 'rejected'}}
        result = run(ctx, qqguild_richtext.TOOLS[0],
                     {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'})
        self.assertTrue(result.is_error)

    def test_cancelled_error_propagates(self):
        ctx, bot, sdk, _ = make(write=True)
        sdk.native_error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            run(ctx, qqguild_richtext.TOOLS[0],
                {'bot_hash': bot.hash, 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'})

    def test_unknown_bot_hash_fails_before_call(self):
        ctx, bot, sdk, _ = make(write=True)
        for tool, args in (
            (qqguild_richtext.TOOLS[0],
             {'bot_hash': 'unknown', 'chat_type': 'qq_group', 'chat_id': 'C', 'content': 'x'}),
            (qqguild_richtext.TOOLS[1],
             {'bot_hash': 'unknown', 'chat_type': 'qq_group', 'chat_id': 'C', **CARD_FIELDS}),
        ):
            with self.assertRaises(ToolError):
                run(ctx, tool, args)
        self.assertEqual(sdk.native_calls, [])


if __name__ == '__main__':
    unittest.main()
