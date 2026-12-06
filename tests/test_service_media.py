"""512 KiB 素材在两代协议、权限和清洗边界中的端到端假件验证。"""

import base64
import hashlib
import importlib.util
import json
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import test_service as http
from qqguild_support import Result, make
from test_qqguild_media import PNG
from OlivOSCockpit import protocol, qqguild_media, registry, service
from OlivOSCockpit.contracts import CALL_TIMEOUT, MAX_MEDIA_BYTES, MAX_RESPONSE

DOWNLOAD = 'cockpit_qqguild_markdown_image_download'
UPLOAD = 'cockpit_qqguild_markdown_image_upload'
DELETE = 'cockpit_qqguild_markdown_image_delete'


@unittest.skipUnless(http.web is not None, 'aiohttp unavailable')
class MediaServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_encoder_without_binary_support_never_emits_unchecked_payload(self):
        from test_binary_result import image_outcome
        ctx, bot, sdk, manager = make()
        svc = service._Service(ctx, None, (), CALL_TIMEOUT, manager)
        self.addCleanup(svc.close)
        request = protocol.Request('tools/call', {}, 1, False, True, protocol.MODERN_VERSION)
        def old_encoder(body, modern, status=200, headers=(), known=()):
            self.fail('binary results must fail closed before using an old encoder')
        with patch.object(protocol, 'encode_reply', old_encoder):
            reply = svc._result_reply(request, None, image_outcome())
        self.assertTrue(reply.failed)
        result = json.loads(reply.body)['result']
        self.assertTrue(result['isError'])
        self.assertFalse(any(item['type'] == 'image' for item in result['content']))

    async def test_complete_binary_once_and_permissions_in_both_eras(self):
        spec = importlib.util.spec_from_file_location('OlivOSCockpit._media_lite_test',
                    Path(__file__).resolve().parents[1] / 'profiles/lite_registry.py')
        lite = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lite)
        raw = PNG + b'\x00' * (MAX_MEDIA_BYTES - len(PNG))
        encoded = base64.b64encode(raw).decode('ascii')
        for mode, tools in (('full', registry.TOOLS), ('lite', lite.TOOLS)):
            ctx, bot, sdk, manager = make(mode=mode)
            manager.value = replace(manager.value, api_key=http.TOKEN)
            svc = service._Service(ctx, None, tools, CALL_TIMEOUT, manager)
            self.addCleanup(svc.close)
            app = http.web.Application()
            app.router.add_route('*', '/mcp', svc.handle)
            with patch.object(qqguild_media, '_fetch_preview', return_value=raw) as fetch:
                async with http.TestClient(http.TestServer(app)) as client:
                    async def post(request):
                        body, headers = request
                        async with client.post('/mcp', data=json.dumps(body), headers=headers) as response:
                            self.assertEqual(response.status, 200)
                            data = await response.read()
                            self.assertLessEqual(len(data), MAX_RESPONSE)
                            return dict(response.headers), json.loads(data), data

                    headers, _, _ = await post(http.legacy('initialize', http.INIT_PARAMS))
                    session = headers['Mcp-Session-Id']
                    def requests(name, args):
                        return (http.modern('tools/call', {'arguments': args}, tool=name),
                                http.legacy('tools/call', {'name': name, 'arguments': args}, session=session))
                    for request in (http.modern('tools/list'), http.legacy('tools/list', session=session)):
                        _, body, _ = await post(request)
                        names = {tool['name'] for tool in body['result']['tools']}
                        self.assertIn(DOWNLOAD, names)
                        self.assertEqual({UPLOAD, DELETE} & names, {UPLOAD, DELETE} if mode == 'full' else set())
                    args = {'bot_hash': bot.hash, 'image_id': 'image-one'}
                    sdk.native_result = Result(active=True, data={'images': [{
                        'image_id': 'image-one', 'preview_url': 'https://preview.example/image'}]})
                    for request in requests(DOWNLOAD, args):
                        _, body, wire = await post(request)
                        result = body['result']
                        self.assertFalse(result['isError'], result)
                        self.assertEqual(result['content'][1]['data'], encoded)
                        self.assertEqual(wire.count(encoded.encode()), 1)
                        metadata = result['structuredContent']
                        self.assertEqual(metadata['size'], MAX_MEDIA_BYTES)
                        self.assertEqual(metadata['sha256'], hashlib.sha256(raw).hexdigest())
                        self.assertNotIn('data', metadata)
                        self.assertEqual(json.loads(result['content'][0]['text']), metadata)
                    manager.value = replace(manager.value, redact_fields=('data',))
                    for request in requests(DOWNLOAD, args):
                        _, body, wire = await post(request)
                        self.assertTrue(body['result']['isError'])
                        self.assertNotIn(encoded.encode(), wire)
                        self.assertFalse(any(item['type'] == 'image' for item in body['result']['content']))
                    manager.value = replace(manager.value, redact_fields=())
                    if mode == 'full':
                        for name, values in ((UPLOAD, {'bot_hash': bot.hash, 'data': encoded}),
                                              (DELETE, {**args, 'confirm': True})):
                            sdk.native_result = Result(active=True, data={'image_id': 'image-one',
                                'url': 'qqbot-media://image/v1/opaque', 'width': 1, 'height': 1})
                            for request in requests(name, values):
                                _, body, _ = await post(request)
                                self.assertFalse(body['result']['isError'], body)
                        manager.value = replace(manager.value, full_real_account_write=False)
                        denied_name, denied_args = DELETE, {**args, 'confirm': True}
                    else:
                        manager.value = replace(manager.value, lite_real_account_read=False)
                        denied_name, denied_args = DOWNLOAD, args
                    calls_before, fetch_before = len(sdk.native_calls), fetch.call_count
                    for request in requests(denied_name, denied_args):
                        _, body, _ = await post(request)
                        self.assertTrue(body['result']['isError'])
                    self.assertEqual(len(sdk.native_calls), calls_before)
                    self.assertEqual(fetch.call_count, fetch_before)


if __name__ == '__main__':
    unittest.main()
