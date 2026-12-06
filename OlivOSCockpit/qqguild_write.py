"""QQ 官方 Bot 的单成员群管理与入群审批；复用共享账号绑定与有界结果边界。

每次调用只针对一个成员，提交一次 SDK 操作（mute 内部可能 GET+POST）；不提供批量与自动策略。
"""

from . import host
from .contracts import ToolError, ToolSpec, object_schema, validate_arguments
from .qqguild_read import ID, _call, _id, _prepare, _result, _text

WRITE = host.REAL_ACCOUNT_WRITE
MUTE_MAX = 2592000


def _fail_hit(clean, keys):
    # 请求只含一个成员，任何非空失败清单都不能给出完整成功回执。
    return any(type(clean.get(key)) is list and clean[key] for key in keys)


def _target(ctx, raw, member, *, present_key=None):
    """单目标核对基于 _result 的有界纯 JSON 副本，不再读原始结果。

    SDK 回执清单精确包含该成员时标 accepted，仅确认原生回执，不证明实际群态；
    active 但缺少该目标回执时标 unconfirmed（API 已接受、效果未知）；
    任何非空已知失败清单都明确失败，不声称成功。
    """
    outcome = _result(ctx, raw)
    if outcome.is_error:
        return outcome
    data = outcome.data.get('data')
    fail_keys = ('fail_openids', 'add_to_member_blacklist_fail_openids')
    failed = _fail_hit(data, fail_keys)
    response = data.get('response')
    if isinstance(response, dict):
        failed = failed or _fail_hit(response, ('fail',) + fail_keys)
    accepted = (present_key is not None and isinstance(data.get(present_key), list)
                 and member in data[present_key])
    status = 'failed' if failed else ('accepted' if accepted else 'unconfirmed')
    clean_data = dict(data)
    clean_data['target_openid'] = member
    clean_data['target_status'] = status
    outcome.data = dict(outcome.data)
    outcome.data['data'] = clean_data
    if failed:
        outcome.is_error = True
    return outcome


def cockpit_qqguild_group_manage(ctx, args):
    validate_arguments(TOOLS[0], args)
    if args['confirm'] is not True:
        raise ToolError('Explicit confirm is required for QQ group member management')
    operation = args['operation']
    duration = args.get('duration_seconds')
    if operation == 'mute':
        if duration is None:
            raise ToolError('duration_seconds is required for mute')
    elif duration is not None:
        raise ToolError('duration_seconds is only valid for mute')
    built = _prepare(ctx, args['bot_hash'], WRITE)
    group = _id(args['group_openid'])
    member = _id(args['member_openid'])
    if operation == 'mute':
        raw = _call(ctx, built, 'set_qq_group_member_mute', (group, member, duration),
                    permission=WRITE)
    elif operation == 'unmute':
        # 原生静音解除走同一入口：duration<=0 生成 op=del 的空到期时间。
        raw = _call(ctx, built, 'set_qq_group_member_mute', (group, member, 0),
                    permission=WRITE)
    elif operation == 'blacklist_add':
        raw = _call(ctx, built, 'set_qq_group_member_blacklist', (group, [member]),
                    {'op': 'add'}, permission=WRITE)
    elif operation == 'blacklist_remove':
        raw = _call(ctx, built, 'set_qq_group_member_blacklist', (group, [member]),
                    {'op': 'del'}, permission=WRITE)
    else:
        raw = _call(ctx, built, 'set_qq_group_batch_remove_members', (group, [member]),
                    {'add_to_member_blacklist': False}, permission=WRITE)
    if operation == 'remove':
        return _target(ctx, raw, member, present_key='removed_openids')
    return _target(ctx, raw, member)


def cockpit_qqguild_join_request_handle(ctx, args):
    validate_arguments(TOOLS[1], args)
    if args['confirm'] is not True:
        raise ToolError('Explicit confirm is required for QQ join request handling')
    operation = args['operation']
    reason = args.get('reject_reason')
    if reason is not None and operation != 'decline':
        raise ToolError('reject_reason is only valid for decline')
    built = _prepare(ctx, args['bot_hash'], WRITE)
    group = _id(args['group_openid'])
    member = _id(args['member_openid'])
    # join_request_id 是 JSON 正文中的不透明标识，不进入 URL 路径；仅限长与字节预算。
    request_id = _text(args['join_request_id'], 256)
    if request_id == '[REDACTED]':
        raise ToolError('A redacted value is not a usable join request identifier')
    kwargs = {'join_request_id': request_id, 'add_to_member_blacklist': False,
              'reject_reason': None if reason is None else _text(reason)}
    raw = _call(ctx, built, 'approve_qq_group_join_request', (group, member, operation),
                kwargs, permission=WRITE)
    return _target(ctx, raw, member)


TOOLS = (
    ToolSpec(
        'cockpit_qqguild_group_manage',
        'Manage exactly one QQ group member: mute, unmute, blacklist add/remove, or remove '
        'from the group. One SDK operation per invocation, never batch; mute may query current state '
        'before updating it and requires '
        'duration_seconds 1..2592000 and other operations reject it; removal never adds the '
        'member to the blacklist. Explicit confirm required; requires real_account_write and '
        'QQ Guild v2. target_status is accepted, failed, or unconfirmed: unconfirmed means '
        'the API accepted the call but the per-member effect could not be verified.',
        object_schema({'bot_hash': ID, 'group_openid': ID, 'member_openid': ID,
                       'operation': {'type': 'string', 'enum': ['mute', 'unmute',
                                                                'blacklist_add',
                                                                'blacklist_remove', 'remove']},
                       'duration_seconds': {'type': 'integer', 'minimum': 1,
                                            'maximum': MUTE_MAX},
                       'confirm': {'type': 'boolean'}},
                      ('bot_hash', 'group_openid', 'member_openid', 'operation', 'confirm')),
        cockpit_qqguild_group_manage, read_only=False, required_permission=WRITE,
    ),
    ToolSpec(
        'cockpit_qqguild_join_request_handle',
        'Approve or decline exactly one QQ group join request by its exact join_request_id. '
        'Never batch or automatic policy; decline accepts an optional reject_reason and never '
        'blacklists the member. Explicit confirm required; requires real_account_write and '
        'QQ Guild v2. target_status is accepted, failed, or unconfirmed; unconfirmed means '
        'the API accepted the call but the effect could not be verified.',
        object_schema({'bot_hash': ID, 'group_openid': ID, 'member_openid': ID,
                       'join_request_id': ID,
                       'operation': {'type': 'string', 'enum': ['approve', 'decline']},
                       'reject_reason': {'type': 'string', 'minLength': 1, 'maxLength': 256},
                       'confirm': {'type': 'boolean'}},
                      ('bot_hash', 'group_openid', 'member_openid', 'join_request_id',
                       'operation', 'confirm')),
        cockpit_qqguild_join_request_handle, read_only=False, required_permission=WRITE,
    ),
)
