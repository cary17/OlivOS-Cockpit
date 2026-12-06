"""QQ 专用工具在两代 MCP、Full/Lite 和统一响应清洗下的集成。"""

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
import unittest

import test_service as http
from qqguild_support import Result, make
from OlivOSCockpit import registry, service
from OlivOSCockpit.contracts import CALL_TIMEOUT

READ_NAMES = {'cockpit_qqguild_group_query', 'cockpit_qqguild_join_requests',
              'cockpit_qqguild_markdown_images'}
WRITE_NAMES = {'cockpit_qqguild_group_manage', 'cockpit_qqguild_join_request_handle',
               'cockpit_qqguild_send_markdown', 'cockpit_qqguild_send_card'}


@unittest.skipUnless(http.web is not None, 'aiohttp unavailable')
class QQGuildServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_eras_use_same_profile_permissions_and_redaction(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('OlivOSCockpit._qq_lite_test',
                                                     root / 'profiles/lite_registry.py')
        lite = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lite)
        for mode, tools in (('full', registry.TOOLS), ('lite', lite.TOOLS)):
            with self.subTest(mode=mode):
                ctx, bot, sdk, manager = make(mode=mode)
                manager.value = replace(manager.value, api_key=http.TOKEN, redact_fields=('verify_info',))
                sdk.native_result = Result(active=True, data={
                    'http_status': 200, 'images': [{'image_id': 'image-id'}], 'next_cursor': '',
                    'response': {'password': 'fixture-password', 'verify_info': 'fixture-verify'}})
                svc = service._Service(ctx, None, tools, CALL_TIMEOUT, manager)
                self.addCleanup(svc.close)
                app = http.web.Application()
                app.router.add_route('*', '/mcp', svc.handle)
                async with http.TestClient(http.TestServer(app)) as client:
                    async def post(request):
                        body, headers = request
                        async with client.post('/mcp', data=json.dumps(body), headers=headers) as response:
                            self.assertEqual(response.status, 200)
                            return dict(response.headers), await response.json()

                    headers, _ = await post(http.legacy('initialize', http.INIT_PARAMS))
                    session = headers['Mcp-Session-Id']
                    for request in (http.modern('tools/list'), http.legacy('tools/list', session=session)):
                        _, body = await post(request)
                        names = {tool['name'] for tool in body['result']['tools']}
                        self.assertLessEqual(READ_NAMES, names)
                        self.assertEqual(WRITE_NAMES & names, WRITE_NAMES if mode == 'full' else set())
                    group = {'bot_hash': bot.hash, 'group_openid': 'group-one'}
                    arguments = {
                        'cockpit_qqguild_group_query': {**group, 'operation': 'blacklist'},
                        'cockpit_qqguild_join_requests': group,
                        'cockpit_qqguild_markdown_images': {'bot_hash': bot.hash},
                        'cockpit_qqguild_group_manage': {**group, 'member_openid': 'member-one',
                            'operation': 'mute', 'duration_seconds': 60, 'confirm': True},
                        'cockpit_qqguild_join_request_handle': {**group, 'member_openid': 'member-one',
                            'join_request_id': 'request-one', 'operation': 'approve', 'confirm': True},
                        'cockpit_qqguild_send_markdown': {'bot_hash': bot.hash, 'chat_type': 'qq_group',
                            'chat_id': 'group-one', 'content': '**fixture**'},
                        'cockpit_qqguild_send_card': {'bot_hash': bot.hash, 'chat_type': 'qq_private',
                            'chat_id': 'member-one', 'title': 'fixture', 'description': 'description',
                            'url': 'https://example.com/card', 'pic_url': 'https://example.com/image.png'},
                    }

                    def requests(name):
                        args = arguments[name]
                        return (http.modern('tools/call', {'arguments': args}, tool=name),
                                http.legacy('tools/call', {'name': name, 'arguments': args}, session=session))

                    for name in sorted(READ_NAMES | (WRITE_NAMES if mode == 'full' else set())):
                        for request in requests(name):
                            _, body = await post(request)
                            result = body['result']
                            self.assertFalse(result['isError'], (name, result))
                            self.assertNotIn('fixture-password', json.dumps(result))
                            self.assertNotIn('fixture-verify', json.dumps(result))
                            self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
                    before = len(sdk.native_calls)
                    manager.value = replace(manager.value, full_real_account_write=False,
                                            lite_real_account_read=False)
                    denied = WRITE_NAMES if mode == 'full' else READ_NAMES
                    for name in denied:
                        for request in requests(name):
                            _, body = await post(request)
                            self.assertTrue(body['result']['isError'])
                    self.assertEqual(len(sdk.native_calls), before)


if __name__ == '__main__':
    unittest.main()
