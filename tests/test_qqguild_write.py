"""QQ 单成员群管理与入群审批的调用路由与安全边界，不加载真实宿主。"""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import qqguild_read, qqguild_write
from OlivOSCockpit.contracts import ToolError
from qqguild_support import Result, make


def member_page(fail=(), removed=None, blacklist_fail=(), active=True):
    """原生黑名单/移除聚合形态：失败清单在 data 层，成功清单与 response 同层。"""
    data = {'response': {}}
    if fail:
        data['fail_openids'] = list(fail)
    if blacklist_fail:
        data['add_to_member_blacklist_fail_openids'] = list(blacklist_fail)
    if removed is not None:
        data['removed_openids'] = list(removed)
    return Result(active=active, data=data)


def raw_page(fail=(), active=True):
    """原始 API 结果形态：失败清单只可能在 response.fail。"""
    response = {}
    if fail:
        response['fail'] = list(fail)
    return Result(active=active, data={'response': response})


class QQGuildWriteTests(unittest.TestCase):
    def setUp(self):
        self.ctx, self.bot, self.sdk, self.manager = make()
        self.base = {'bot_hash': self.bot.hash, 'group_openid': 'group-openid',
                     'member_openid': 'member-openid', 'confirm': True}

    def manage(self, **fields):
        return qqguild_write.cockpit_qqguild_group_manage(self.ctx, {**self.base, **fields})

    def handle(self, **fields):
        return qqguild_write.cockpit_qqguild_join_request_handle(self.ctx, {**self.base, **fields})

    def test_mute_routes_duration_and_reports_unconfirmed_without_evidence(self):
        self.sdk.native_result = Result(active=True, data={'response': {}})
        result = self.manage(operation='mute', duration_seconds=3600)
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'unconfirmed')
        self.assertEqual(result.data['data']['target_openid'], 'member-openid')
        name, _, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'set_qq_group_member_mute')
        self.assertEqual(values, ('group-openid', 'member-openid', 3600))
        self.assertEqual(kwargs, {})
        self.assertEqual(len(self.sdk.native_calls), 1)

    def test_unmute_routes_zero_duration(self):
        self.manage(operation='unmute')
        name, _, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'set_qq_group_member_mute')
        self.assertEqual(values, ('group-openid', 'member-openid', 0))

    def test_blacklist_and_remove_route_single_member_lists(self):
        self.manage(operation='blacklist_add')
        self.assertEqual(self.sdk.native_calls[0][0], 'set_qq_group_member_blacklist')
        self.assertEqual(self.sdk.native_calls[0][2], ('group-openid', ['member-openid']))
        self.assertEqual(self.sdk.native_calls[0][3], {'op': 'add'})
        self.sdk.native_calls.clear()
        self.manage(operation='blacklist_remove')
        self.assertEqual(self.sdk.native_calls[0][3], {'op': 'del'})
        self.sdk.native_calls.clear()
        self.manage(operation='remove')
        name, _, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'set_qq_group_batch_remove_members')
        self.assertEqual(values, ('group-openid', ['member-openid']))
        self.assertEqual(kwargs, {'add_to_member_blacklist': False})

    def test_join_request_routes_exact_fields_and_never_blacklists(self):
        self.sdk.native_result = raw_page()
        result = self.handle(operation='decline', join_request_id='request-1',
                             reject_reason='later')
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'unconfirmed')
        name, _, values, kwargs = self.sdk.native_calls[0]
        self.assertEqual(name, 'approve_qq_group_join_request')
        self.assertEqual(values, ('group-openid', 'member-openid', 'decline'))
        self.assertEqual(kwargs, {'join_request_id': 'request-1', 'reject_reason': 'later',
                                  'add_to_member_blacklist': False})

    def test_approve_sends_null_reason_by_default(self):
        self.sdk.native_result = raw_page()
        self.handle(operation='approve', join_request_id='request-1')
        self.assertEqual(self.sdk.native_calls[0][2], ('group-openid', 'member-openid', 'approve'))
        self.assertEqual(self.sdk.native_calls[0][3]['reject_reason'], None)

    def test_request_id_passes_opaque_body_value_verbatim(self):
        opaque = 'req/id+==?fragment'
        self.sdk.native_result = raw_page()
        self.handle(operation='decline', join_request_id=opaque)
        self.assertEqual(self.sdk.native_calls[0][3]['join_request_id'], opaque)
        with self.assertRaises(ToolError):
            self.handle(operation='decline', join_request_id='')
        with self.assertRaises(ToolError):
            self.handle(operation='decline', join_request_id='x' * 257)
        self.assertEqual(len(self.sdk.native_calls), 1)

    def test_missing_confirm_or_false_rejected_before_sdk(self):
        for fields in ({'confirm': False}, {'confirm': None}):
            with self.subTest(fields=fields):
                del self.base['confirm']
                self.base.update(fields)
                with self.assertRaises(ToolError):
                    self.manage(operation='unmute')
                with self.assertRaises(ToolError):
                    self.handle(operation='approve', join_request_id='r1')
        self.assertEqual(self.sdk.native_calls, [])

    def test_mute_duration_required_and_bounded_other_ops_forbid(self):
        self.sdk.native_result = Result(active=True, data={'response': {}})
        for fields in ({'operation': 'mute'},
                       {'operation': 'mute', 'duration_seconds': 0},
                       {'operation': 'mute', 'duration_seconds': 2592001},
                       {'operation': 'mute', 'duration_seconds': 1.5},
                       {'operation': 'mute', 'duration_seconds': True},
                       {'operation': 'unmute', 'duration_seconds': 60},
                       {'operation': 'remove', 'duration_seconds': 60}):
            with self.subTest(fields=fields), self.assertRaises(ToolError):
                self.manage(**fields)
        self.assertEqual(self.sdk.native_calls, [])
        self.manage(operation='mute', duration_seconds=2592000)
        self.assertEqual(self.sdk.native_calls[0][2][2], 2592000)

    def test_reject_reason_only_for_decline(self):
        for fields in ({'operation': 'approve', 'join_request_id': 'r1', 'reject_reason': 'x'},):
            with self.subTest(fields=fields), self.assertRaises(ToolError):
                self.handle(**fields)
        self.assertEqual(self.sdk.native_calls, [])

    def test_unknown_operation_and_arguments_rejected(self):
        with self.assertRaises(ToolError):
            self.manage(operation='batch_remove', duration_seconds=60)
        with self.assertRaises(ToolError):
            self.manage(operation='mute', duration_seconds=60, cursor='x')
        self.assertEqual(self.sdk.native_calls, [])

    def test_blacklist_fail_list_marks_failed(self):
        self.sdk.native_result = member_page(fail=['member-openid'])
        result = self.manage(operation='blacklist_add')
        self.assertTrue(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'failed')

    def test_remove_blacklist_fail_marks_failed(self):
        self.sdk.native_result = member_page(removed=['member-openid'],
                                             blacklist_fail=['member-openid'])
        result = self.manage(operation='remove')
        self.assertTrue(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'failed')

    def test_remove_acceptance_requires_native_target_receipt(self):
        self.sdk.native_result = member_page(removed=['member-openid'])
        result = self.manage(operation='remove')
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'accepted')
        self.assertEqual(len(self.sdk.native_calls), 1)
        self.sdk.native_result = member_page(removed=['other-member'])
        result = self.manage(operation='remove')
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'unconfirmed')
        self.sdk.native_result = member_page()
        result = self.manage(operation='remove')
        self.assertEqual(result.data['data']['target_status'], 'unconfirmed')

    def test_empty_success_receipt_is_unconfirmed_not_confirmed(self):
        self.sdk.native_result = Result(active=True, data={'response': {}})
        for call in (lambda: self.manage(operation='mute', duration_seconds=60),
                     lambda: self.manage(operation='unmute'),
                     lambda: self.manage(operation='blacklist_add'),
                     lambda: self.manage(operation='blacklist_remove'),
                     lambda: self.manage(operation='remove'),
                     lambda: self.handle(operation='approve', join_request_id='r1')):
            with self.subTest(call=call):
                result = call()
                self.assertFalse(result.is_error)
                self.assertEqual(result.data['data']['target_status'], 'unconfirmed')

    def test_inactive_native_result_is_error_without_target_claims(self):
        self.sdk.native_result = raw_page(active=False)
        result = self.manage(operation='mute', duration_seconds=60)
        self.assertTrue(result.is_error)
        self.sdk.native_result = member_page(active=False)
        result = self.manage(operation='remove')
        self.assertTrue(result.is_error)

    def test_nonempty_failure_list_prevents_success_even_without_target_id(self):
        self.sdk.native_result = raw_page(fail=[{'message': 'operation incomplete'}])
        result = self.manage(operation='mute', duration_seconds=60)
        self.assertTrue(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'failed')

    def test_response_fail_object_entries_mark_failed(self):
        self.sdk.native_result = raw_page(fail=[{'member_openid': 'member-openid'}])
        result = self.manage(operation='mute', duration_seconds=60)
        self.assertTrue(result.is_error)
        self.assertEqual(result.data['data']['target_status'], 'failed')

    def test_missing_effect_fields_report_unconfirmed_not_success(self):
        self.sdk.native_result = Result(active=True, data={'http_status': 200})
        for result in (self.manage(operation='remove'),
                       self.handle(operation='approve', join_request_id='r1')):
            with self.subTest(result=result):
                self.assertFalse(result.is_error)
                self.assertEqual(result.data['data']['target_status'], 'unconfirmed')

    def test_lite_mode_and_missing_write_permission_rejected(self):
        for ctx in (make(mode='lite', write=False, read=True)[0],
                    make(mode='full', write=False, read=True)[0],
                    replace(self.ctx, config=None)):
            with self.subTest(mode=ctx.permission_mode), self.assertRaises(ToolError):
                qqguild_write.cockpit_qqguild_group_manage(
                    ctx, {**self.base, 'operation': 'unmute'})
        self.assertEqual(self.sdk.native_calls, [])

    def test_shared_call_boundaries_cover_read_and_write_arguments(self):
        # SDK 异常/取消在共享读边界已有覆盖；这里只验证两种授权的提交窗口。
        for permission in ('real_account_read', 'real_account_write'):
            ctx, bot, sdk, manager = make()
            ctx = replace(ctx, request_generation=1)
            built = qqguild_read._prepare(ctx, bot.hash, permission)
            manager.value = replace(manager.value, generation=2)
            with self.subTest(permission=permission, stage='before'), self.assertRaises(ToolError):
                qqguild_read._call(ctx, built, 'get_qq_group_bot_state', ('group-openid',),
                                  permission=permission)
            self.assertEqual(sdk.native_calls, [])
            manager.value = replace(manager.value, generation=1)
            sdk.on_native = lambda event: setattr(manager, 'value', replace(manager.value, generation=2))
            with self.subTest(permission=permission, stage='after'), self.assertRaisesRegex(ToolError, 'unknown'):
                qqguild_read._call(ctx, built, 'get_qq_group_bot_state', ('group-openid',),
                                  permission=permission)
            self.assertEqual(len(sdk.native_calls), 1)
        ctx, bot, sdk, manager = make()
        sdk.on_native = lambda event: ctx.proc.Proc_data['bot_info_dict'].clear()
        with self.assertRaises(ToolError):
            qqguild_read.cockpit_qqguild_join_requests(ctx, {'bot_hash': bot.hash, 'group_openid': 'group-openid'})


if __name__ == '__main__':
    unittest.main()
