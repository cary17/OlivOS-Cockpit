"""QQ 专用工具的隔离宿主假件，不导入 OlivOS 或发送网络请求。"""

import copy
import hashlib
from types import SimpleNamespace

from OlivOSCockpit.config import Snapshot
from OlivOSCockpit.contracts import Context


class Result(dict):
    pass


NATIVE_NAMES = (
    'get_qq_group_bot_state', 'get_qq_group_restrict_chat_setting',
    '_request_qq_group_member_blacklist_page', 'get_qq_group_join_request_list',
    'get_markdown_images', 'set_qq_group_member_mute', 'set_qq_group_member_blacklist',
    'set_qq_group_batch_remove_members', 'approve_qq_group_join_request',
    'create_markdown_message', 'create_card_message', 'upload_markdown_image', 'delete_markdown_image',
)


def make(mode='full', write=True, read=True):
    def digest(bot_id=None, platform_sdk=None, platform_platform=None, platform_model=None):
        return hashlib.md5((str(bot_id) + str(platform_sdk) + str(platform_platform)).encode()).hexdigest()

    bot = SimpleNamespace(id=42, platform={'sdk': 'qqGuildv2_link', 'platform': 'qqGuild', 'model': 'public'},
                          enable=True, password='fixture-password')
    bot.hash = digest(bot.id, 'qqGuildv2_link', 'qqGuild')
    manager = SimpleNamespace(value=Snapshot(valid=True, enabled=True, api_key='fixture-secret', generation=1,
                                            full_real_account_write=write, lite_real_account_read=read))
    manager.snapshot = lambda: manager.value
    sdk = SimpleNamespace(native_calls=[], native_error=None, on_native=None,
                          native_result=Result(active=True, data={'http_status': 200, 'response': {}}))

    def native(name):
        def call(event, *values, **kwargs):
            sdk.native_calls.append((name, event, values, kwargs))
            if sdk.native_error is not None:
                raise sdk.native_error
            if sdk.on_native is not None:
                sdk.on_native(event)
            return copy.deepcopy(sdk.native_result)
        return call

    sdk.qqGuildv2SDK = SimpleNamespace(event_action=SimpleNamespace(
        **{name: native(name) for name in NATIVE_NAMES}))
    sdk.contentAPI = SimpleNamespace(
        fake_sdk_event=lambda bot_info, fakename: SimpleNamespace(bot_info=bot_info),
        api_result_data_template=SimpleNamespace(universal_result=Result))
    sdk.API = SimpleNamespace(getBotHash=digest, Event=lambda fake, log: SimpleNamespace(
        active=True, bot_info=fake.bot_info, platform=dict(fake.bot_info.platform),
        data=SimpleNamespace(extend={})))
    proc = SimpleNamespace(Proc_data={'bot_info_dict': {bot.hash: bot}}, log=lambda *args: None)
    return Context(proc, '/unused', '/unused/data', sdk, config=manager, permission_mode=mode), bot, sdk, manager
