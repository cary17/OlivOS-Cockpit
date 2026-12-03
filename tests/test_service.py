"""HTTP/MCP 服务测试；需要 aiohttp（集成镜像内运行）。"""

import asyncio
import hashlib
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OlivOSCockpit import (  # noqa: E402
    config, files, plugin_delete, plugin_install, plugin_priority, protocol, redaction, self_update, service,
)
from OlivOSCockpit.contracts import (  # noqa: E402
    CALL_TIMEOUT,
    MAX_RESPONSE,
    MODE_FULL,
    MODE_LITE,
    Context,
    Outcome,
    ToolSpec,
    object_schema,
)

try:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from multidict import CIMultiDict
except BaseException:  # pragma: no cover - 本机无 aiohttp 时跳过
    web = None

TOKEN = 'test-token'
VALID_KEY = 'OlivOS-' + 'A' * 16 + 'b' * 8 + '1' * 8
CONTEXT = Context(None, '/unused', '/unused/data')
INIT_PARAMS = {'protocolVersion': '2025-06-18', 'capabilities': {},
               'clientInfo': {'name': 'client', 'version': '1.0'}}


def wait_until(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.02)
    return False


def http_json(port, body, extra=None, token=TOKEN):
    headers = {'Authorization': 'Bearer ' + token,
               'Content-Type': 'application/json',
               'Accept': 'application/json, text/event-stream'}
    headers.update(extra or {})
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        connection.request('POST', '/mcp', body=json.dumps(body), headers=headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def gate_tools(entered=None, release=None):
    entered = entered if entered is not None else threading.Event()
    release = release if release is not None else threading.Event()

    def handler(ctx, args):
        entered.set()
        release.wait(5)
        return Outcome({'done': True})

    def echo(ctx, args):
        return Outcome({'echo': args.get('value', 'ok')})

    return (
        ToolSpec('gate', 'gate', object_schema(), handler),
        ToolSpec('echo', 'echo', object_schema({'value': {'type': 'string'}}), echo),
    ), entered, release


def auth(headers=None):
    merged = {'Authorization': 'Bearer ' + TOKEN}
    merged.update(headers or {})
    return merged


def legacy(method, params=None, ident=1, session=None, version=None, notification=False):
    body = {'jsonrpc': '2.0', 'method': method}
    if not notification:
        body['id'] = ident
    if params is not None:
        body['params'] = params
    headers = auth({'Content-Type': 'application/json'})
    if session:
        headers['Mcp-Session-Id'] = session
    if version:
        headers['MCP-Protocol-Version'] = version
    return body, headers


def modern(method, params=None, ident=1, version=protocol.MODERN_VERSION, tool=None):
    merged = {'_meta': {
        protocol.META_VERSION: version,
        protocol.META_CAPABILITIES: {},
        protocol.META_CLIENT: {'name': 'client', 'version': '1.0'},
    }}
    merged.update(params or {})
    headers = auth({'Content-Type': 'application/json',
                    'MCP-Protocol-Version': version, 'Mcp-Method': method})
    if tool is not None:
        merged['name'] = tool
        headers['Mcp-Name'] = tool
    return {'jsonrpc': '2.0', 'id': ident, 'method': method, 'params': merged}, headers


class Content:
    def __init__(self, data):
        self.data = data

    async def read(self, count):
        chunk, self.data = self.data[:count], self.data[count:]
        return chunk


class FakeRequest:
    method = 'POST'

    def __init__(self, body, extra=None, content_length=None):
        self.headers = CIMultiDict(auth({'Content-Type': 'application/json'}))
        for name, value in (extra or {}).items():
            self.headers.add(name, value)
        self.content = Content(body)
        self.content_length = len(body) if content_length is None else content_length


def make_service(tools, timeout=CALL_TIMEOUT):
    return service._Service(CONTEXT, TOKEN, tools, timeout)


AUDIT_EVENT = '[OlivOSCockpit] audit.tool_call:'
AUDIT_FIELDS = ('tool', 'access', 'client', 'client_version', 'protocol_version',
                'outcome', 'operation_id', 'duration_ms')


def logging_context():
    logs = []
    return (replace(CONTEXT, proc=SimpleNamespace(
        log=lambda level, text: logs.append((level, text)))), logs)


def audit_records(logs):
    return [text for _level, text in logs if AUDIT_EVENT in text]


def audit_fields(record):
    body = record.split(AUDIT_EVENT, 1)[1].lstrip(': ')
    fields = {}
    for part in body.split(';'):
        key, sep, value = part.partition('=')
        if sep:
            fields[key.strip()] = value
    return fields


def assert_audit_record(testcase, record, **expected):
    testcase.assertNotIn('\n', record)
    fields = audit_fields(record)
    for name in AUDIT_FIELDS:
        testcase.assertIn(name, fields)
    testcase.assertGreaterEqual(int(fields['duration_ms'].rstrip('.')), 0)
    for name, value in expected.items():
        testcase.assertEqual(fields[name], value)
    return fields


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tools, self.entered, self.release = gate_tools()
        self.service = make_service(self.tools)
        self.app = web.Application(handler_args={'auto_decompress': False})
        self.app.router.add_route('*', '/mcp', self.service.handle)
        self.server = TestServer(self.app)
        self.client = TestClient(self.server)
        await self.client.start_server()

    async def asyncTearDown(self):
        self.release.set()
        await self.client.close()
        self.service.pool.close()

    async def post(self, body, headers=None, path='/mcp'):
        return await self.client.post(path, data=json.dumps(body), headers=headers or auth())

    async def _wait_full(self):
        """等到 8 个 HTTP 请求都已进入 worker；不用 sleep。"""
        for _ in range(500):
            if self.service.pool.slots._value == 0:
                return
            await asyncio.sleep(0.002)
        self.fail('pool never filled')

    async def test_auth_origin_and_method_guards(self):
        body, headers = modern('tools/list')
        for bad in (None, auth({'Authorization': ''}),
                    auth({'Authorization': 'Bearer wrong'}),
                    {'Authorization': TOKEN}):
            headers_bad = dict(headers)
            headers_bad.pop('Authorization')
            headers_bad.update(bad or {})
            response = await self.post(body, headers_bad)
            self.assertEqual(response.status, 401)
        response = await self.client.post('/mcp', data=json.dumps(body),
                                          headers={**headers, 'Origin': 'http://localhost.evil'})
        self.assertEqual(response.status, 403)
        response = await self.client.get('/mcp', headers=auth())
        self.assertEqual(response.status, 405)
        self.assertEqual(response.headers['Allow'], 'POST, DELETE')

    async def test_body_and_json_limits(self):
        body, headers = modern('tools/list')
        response = await self.client.post('/mcp', data=json.dumps(body),
                                          headers={**headers, 'Content-Type': 'text/plain'})
        self.assertEqual(response.status, 415)
        response = await self.client.post('/mcp', data=json.dumps(body),
                                          headers={**headers,
                                                   'Content-Encoding': 'gzip'})
        self.assertEqual(response.status, 415)
        response = await self.client.post('/mcp', data=b'[]', headers=headers)
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(await response.text())['error']['code'],
                         protocol.INVALID_REQUEST)
        response = await self.client.post('/mcp', data=b'{"jsonrpc":"2.0","id":1,"method":"ping"}',
                                          headers=headers)
        self.assertEqual(response.status, 400)
        response = await self.client.post('/mcp', data=b'{"a":1,"a":2}', headers=headers)
        self.assertEqual(response.status, 400)
        huge = b'{"jsonrpc":"2.0","id":1,"method":"x","pad":"' + b'a' * (1024 * 1024) + b'"}'
        response = await self.client.post('/mcp', data=huge, headers=headers)
        self.assertEqual(response.status, 413)

    async def test_modern_call_needs_no_discover(self):
        body, headers = modern('tools/call', {'arguments': {'value': 'hi'}}, tool='echo')
        response = await self.post(body, headers)
        self.assertEqual(response.status, 200)
        payload = json.loads(await response.text())
        result = payload['result']
        self.assertEqual(result['resultType'], 'complete')
        self.assertEqual(result['structuredContent'], {'echo': 'hi'})
        self.assertFalse(result['isError'])
        self.assertEqual(result['_meta'][protocol.META_SERVER]['name'], 'OlivOS-Cockpit')
        self.assertEqual(json.loads(result['content'][0]['text']), {'echo': 'hi'})
        self.assertEqual(response.headers['MCP-Protocol-Version'], protocol.MODERN_VERSION)

    async def test_echo_redacts_json_body_without_changing_request(self):
        value = json.dumps({'message': 'body ' + TOKEN, 'user_id': 42, 'password': 'echo-secret'})
        body, headers = modern('tools/call', {'arguments': {'value': value}}, tool='echo')
        response = await self.post(body, headers)
        payload = json.loads(await response.text())['result']
        data = payload['structuredContent']
        self.assertEqual(json.loads(payload['content'][0]['text']), data)
        nested = json.loads(data['echo'])
        self.assertEqual(nested['user_id'], 42)
        self.assertEqual(nested['password'], '[REDACTED]')
        self.assertEqual(nested['message'], 'body [REDACTED]')
        self.assertTrue(payload['_meta']['redacted'])
        self.assertEqual(body['params']['arguments']['value'], value)

    async def test_error_headers_are_limited_to_required_protocol_headers(self):
        body, headers = modern('tools/list')
        rejected = protocol.Reject(400, protocol.INVALID_PARAMS, 'token=echo-secret', headers=(
            ('X-Debug', TOKEN), ('Set-Cookie', TOKEN), ('WWW-Authenticate', 'Bearer'),
            ('MCP-Protocol-Version', 'bogus'), ('Connection', 'close')))
        with patch.object(self.service, '_dispatch', AsyncMock(side_effect=rejected)):
            response = await self.post(body, headers)
            payload = json.loads(await response.text())
        self.assertNotIn('X-Debug', response.headers)
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertEqual(response.headers['WWW-Authenticate'], 'Bearer')
        self.assertEqual(response.headers['MCP-Protocol-Version'], protocol.MODERN_VERSION)
        self.assertEqual(response.headers['Connection'], 'close')
        self.assertNotIn('echo-secret', json.dumps(payload))
        self.assertEqual(payload['error']['code'], protocol.INVALID_PARAMS)

    async def test_modern_discover_and_list_are_static(self):
        body, headers = modern('server/discover')
        payload = json.loads(await (await self.post(body, headers)).text())
        result = payload['result']
        self.assertEqual(result['supportedVersions'], list(protocol.SUPPORTED))
        self.assertEqual((result['ttlMs'], result['cacheScope']), (0, 'private'))
        self.assertEqual(result['resultType'], 'complete')
        body, headers = modern('tools/list')
        first = json.loads(await (await self.post(body, headers)).text())['result']
        second = json.loads(await (await self.post(body, headers)).text())['result']
        self.assertEqual([tool['name'] for tool in first['tools']],
                         [tool['name'] for tool in second['tools']])
        self.assertEqual([tool['name'] for tool in first['tools']], ['gate', 'echo'])
        self.assertEqual((first['ttlMs'], first['cacheScope']), (0, 'private'))

    async def test_static_methods_survive_overbudget_host_snapshot_both_eras(self):
        # 宿主账号携带超预算凭据；应用查询关闭，静态方法照常发布。
        credential = 'x' * (redaction.MAX_SECRET + 1)
        self.service.context = replace(CONTEXT, proc=SimpleNamespace(Proc_data={
            'bot_info_dict': {'fixture': SimpleNamespace(password=credential)}}))
        body, headers = modern('tools/call', {'arguments': {}}, tool='echo')
        response = await self.post(body, headers)
        self.assertEqual(response.status, 200)
        wire = await response.text()
        result = json.loads(wire)['result']
        self.assertTrue(result['isError'])
        self.assertIn('Host credential snapshot', result['structuredContent']['error'])
        self.assertNotIn(credential, wire)
        payload = json.loads(await (await self.post(*modern('server/discover'))).text())
        self.assertEqual(payload['result']['supportedVersions'], list(protocol.SUPPORTED))
        response = await self.post(*modern('tools/list'))
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(await response.text())['result']['resultType'], 'complete')
        init, init_headers = legacy('initialize', INIT_PARAMS)
        response = await self.post(init, init_headers)
        self.assertEqual(response.status, 200)
        session = response.headers['Mcp-Session-Id']
        self.assertEqual(json.loads(await response.text())['result']['protocolVersion'], '2025-06-18')
        response = await self.post(*legacy('ping', session=session))
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(await response.text())['result'], {})
        response = await self.post(*legacy('tools/list', session=session))
        self.assertEqual(response.status, 200)
        self.assertEqual([tool['name'] for tool in json.loads(await response.text())['result']['tools']],
                         ['gate', 'echo'])

    async def test_modern_header_and_version_errors(self):
        body, headers = modern('tools/call', {'arguments': {}}, tool='echo')
        headers.pop('Mcp-Name')
        payload = json.loads(await (await self.post(body, headers)).text())
        self.assertEqual(payload['error']['code'], protocol.HEADER_MISMATCH)
        body, headers = modern('tools/list', version='2026-01-01')
        response = await self.post(body, headers)
        self.assertEqual(response.status, 400)
        payload = json.loads(await response.text())
        self.assertEqual(payload['error']['code'], protocol.UNSUPPORTED_VERSION)
        self.assertEqual(payload['error']['data'], {
            'supported': [protocol.MODERN_VERSION], 'requested': '2026-01-01'})

    async def test_modern_version_error_supports_schema_and_redacts_requested(self):
        secret = TOKEN + '-version'
        body, headers = modern('tools/list', version=secret)
        response = await self.post(body, headers)
        self.assertEqual(response.status, 400)
        payload = json.loads(await response.text())
        self.assertEqual(payload['error']['code'], protocol.UNSUPPORTED_VERSION)
        self.assertEqual(payload['error']['data']['supported'], [protocol.MODERN_VERSION])
        self.assertNotIn(secret.encode(), await response.read())

    async def test_generation_change_keeps_notification_202_over_http(self):
        # 真实 HTTP：代次在请求开始与响应写出之间变化，已接受通知仍 202 无 body。
        for modern_era in (False, True):
            with self.subTest(modern_era=modern_era):
                if modern_era:
                    meta = {'_meta': {
                        protocol.META_VERSION: protocol.MODERN_VERSION,
                        protocol.META_CAPABILITIES: {}}}
                    body = {'jsonrpc': '2.0', 'method': 'notifications/initialized',
                            'params': meta}
                    headers = auth({'Content-Type': 'application/json',
                                    'MCP-Protocol-Version': protocol.MODERN_VERSION,
                                    'Mcp-Method': 'notifications/initialized'})
                else:
                    # 传统通知需要有效会话：先 initialize。
                    init, init_headers = legacy('initialize', INIT_PARAMS)
                    response = await self.post(init, init_headers)
                    session = response.headers['Mcp-Session-Id']
                    body = {'jsonrpc': '2.0', 'method': 'notifications/custom'}
                    headers = auth({'Content-Type': 'application/json',
                                    'Mcp-Session-Id': session})
                original_dispatch = self.service._dispatch
                original_policy = self.service._policy
                state = {'rotated': False}

                async def dispatch(req, policy_arg, *rest):
                    reply, task = await original_dispatch(req, policy_arg, *rest)
                    state['rotated'] = True
                    return reply, task

                def policy():
                    result = original_policy()
                    if state['rotated']:
                        # 无 manager 的服务代次为 None；统一按 0 起步递增。
                        result = replace(result, generation=(result.generation or 0) + 1)
                    return result

                with patch.object(self.service, '_dispatch', dispatch), \
                        patch.object(self.service, '_policy', policy):
                    response = await self.post(body, headers)
                self.assertEqual(response.status, 202)
                self.assertEqual(await response.read(), b'')

    async def test_modern_activity_uses_safe_labels_and_sliding_window(self):
        logs = []
        self.service.context = replace(CONTEXT, proc=SimpleNamespace(
            log=lambda level, text: logs.append((level, text))))
        body, headers = modern('tools/list')
        claimed = body['params']['_meta'][protocol.META_CLIENT]
        claimed.update(name='Claude Code', version=VALID_KEY)
        response = await self.post(body, {**headers, 'Authorization': 'Bearer wrong'})
        self.assertEqual(response.status, 401)
        response = await self.post(body, {**headers, 'Mcp-Method': 'ping'})
        self.assertEqual(response.status, 400)
        self.assertEqual(logs, [])

        with patch.object(service, 'monotonic', return_value=100.0) as clock:
            for moment in (100, 399, 698, 998):
                clock.return_value = moment
                response = await self.post(body, headers)
                self.assertEqual(response.status, 200)
                await response.read()
            self.assertEqual(len(logs), 2)
            self.assertTrue(all(level == 2 and 'client.modern_activity:' in text
                                and 'client=Claude Code' in text for level, text in logs))
            claimed['name'] = VALID_KEY + '\nclient=spoofed'
            response = await self.post(body, {**headers, 'User-Agent': 'codex/1.2'})
            self.assertEqual(response.status, 200)
            self.assertIn('client=Codex', logs[-1][1])
            response = await self.post(body, {**headers, 'User-Agent': VALID_KEY})
            self.assertEqual(response.status, 200)
            self.assertIn('client=unknown', logs[-1][1])
        self.assertNotIn(VALID_KEY, str(logs))
        self.assertNotIn('spoofed', str(logs))
        self.assertEqual(self.service.sessions._items, {})

    async def test_legacy_lifecycle(self):
        logs = []
        self.service.context = replace(CONTEXT, proc=SimpleNamespace(
            log=lambda level, text: logs.append((level, text))))
        body, headers = legacy('initialize', {**INIT_PARAMS,
                               'clientInfo': {'name': 'cursor', 'version': VALID_KEY}})
        response = await self.post(body, headers)
        self.assertEqual(response.status, 200)
        session = response.headers['Mcp-Session-Id']
        result = json.loads(await response.text())['result']
        self.assertEqual(result['protocolVersion'], '2025-06-18')
        self.assertEqual(result['capabilities'], {'tools': {}})
        self.assertIn('serverInfo', result)

        note, note_headers = legacy('notifications/initialized', session=session,
                                    notification=True)
        response = await self.post(note, note_headers)
        self.assertEqual(response.status, 202)
        self.assertEqual(await response.read(), b'')

        body, headers = legacy('tools/list', session=session)
        payload = json.loads(await (await self.post(body, headers)).text())
        self.assertEqual([tool['name'] for tool in payload['result']['tools']],
                         ['gate', 'echo'])
        self.assertNotIn('resultType', payload['result'])

        body, headers = legacy('ping', session=session, version='2025-06-18')
        self.assertEqual(json.loads(await (await self.post(body, headers)).text())['result'], {})
        # DELETE 显式终止：204 空 body；旧 ID 404；重复 404。
        response = await self.client.delete('/mcp', headers=headers)
        self.assertEqual(response.status, 204)
        self.assertEqual(await response.read(), b'')
        self.assertEqual((await self.post(body, headers)).status, 404)
        self.assertEqual((await self.client.delete('/mcp', headers=headers)).status, 404)
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0][0], 2)
        self.assertIn('client.legacy_established:', logs[0][1])
        self.assertIn('client=Cursor', logs[0][1])
        self.assertIn('client.legacy_closed:', logs[1][1])
        self.assertIn('client=Cursor', logs[1][1])
        # 会话已删：TTL 之后查询仍按未知 404，且不再有 invalidated 事件。
        with patch.object(service, 'monotonic', return_value=time.monotonic() + service.SESSION_TTL):
            self.assertEqual((await self.post(body, headers)).status, 404)
        self.assertEqual(len(logs), 2)
        self.assertNotIn(session, str(logs))
        self.assertNotIn(VALID_KEY, str(logs))

    async def test_running_edition_in_legacy_and_modern_results(self):
        for mode, title in ((MODE_FULL, 'OlivOS Cockpit Full'),
                            (MODE_LITE, 'OlivOS Cockpit Lite')):
            with self.subTest(mode=mode):
                self.service.context = replace(CONTEXT, permission_mode=mode)
                expected = dict(protocol.SERVER_INFO, title=title)
                body, headers = legacy('initialize', INIT_PARAMS)
                response = await self.post(body, headers)
                self.assertEqual((await response.json())['result']['serverInfo'], expected)
                for method in ('server/discover', 'tools/list', 'tools/call'):
                    body, headers = modern(method, tool='echo' if method == 'tools/call' else None)
                    response = await self.post(body, headers)
                    result = (await response.json())['result']
                    self.assertEqual(result['_meta'][protocol.META_SERVER], expected)

    async def test_legacy_errors(self):
        body, headers = legacy('initialize', {'capabilities': {}})
        self.assertEqual((await self.post(body, headers)).status, 400)
        body, headers = legacy('tools/list', session='unknown')
        response = await self.post(body, headers)
        self.assertEqual(response.status, 404)
        body, headers = legacy('tools/list', session='unknown', version='1999-01-01')
        self.assertEqual((await self.post(body, headers)).status, 404)
        body, headers = legacy('tools/list')
        self.assertEqual((await self.post(body, headers)).status, 400)
        body, headers = modern('tools/list')
        response = await self.post(body, {**headers, 'Mcp-Method': 'tools/call'})
        self.assertEqual(json.loads(await response.text())['error']['code'],
                         protocol.HEADER_MISMATCH)

    async def test_unknown_tool_and_invalid_arguments_stay_200(self):
        body, headers = modern('tools/call', {'arguments': {}}, tool='nope')
        response = await self.post(body, headers)
        self.assertEqual(response.status, 400)
        body, headers = modern('tools/call', {'arguments': {'bogus': 1}}, tool='echo')
        payload = json.loads(await (await self.post(body, headers)).text())
        self.assertTrue(payload['result']['isError'])

    async def test_oversized_result_is_structured_truncation(self):
        def huge(ctx, args):
            return Outcome({'x': 'a' * (1024 * 1024)})

        tools = (ToolSpec('huge', 'huge', object_schema(), huge),)
        self.service.tools = tools
        self.service.by_name = {tool.name: tool for tool in tools}
        body, headers = modern('tools/call', {'arguments': {}}, tool='huge')
        response = await self.post(body, headers)
        payload = json.loads(await response.text())
        result = payload['result']
        self.assertTrue(result['isError'])
        self.assertTrue(result['structuredContent']['truncated'])
        self.assertEqual(result['_meta'][protocol.META_SERVER], protocol.server_info(MODE_FULL))
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])

    async def test_eight_slots_then_503(self):
        body, headers = modern('tools/call', {'arguments': {}}, tool='gate')
        pending = [asyncio.create_task(self.post(body, headers)) for _ in range(8)]
        await asyncio.to_thread(self.entered.wait, 2)
        response = await self.post(body, headers)
        self.assertEqual(response.status, 503)
        self.release.set()
        responses = await asyncio.gather(*pending)
        self.assertEqual({item.status for item in responses}, {200})
        self.assertEqual(self.entered.is_set(), True)

    async def test_timeout_releases_response_but_keeps_slot(self):
        self.service.timeout = 0.05
        fired = threading.Event()
        finished = threading.Event()

        def gated(ctx, args):
            self.entered.set()
            self.release.wait(5)
            finished.set()
            return Outcome({'late': True}, after_send=fired.set)

        tools = (ToolSpec('gate', 'gate', object_schema(), gated),)
        self.service.tools = tools
        self.service.by_name = {'gate': tools[0]}
        body, headers = modern('tools/call', {'arguments': {}}, tool='gate')
        pending = [asyncio.create_task(self.post(body, headers)) for _ in range(8)]
        await self._wait_full()
        response = await self.post(body, headers)
        self.assertEqual(response.status, 503)
        responses = await asyncio.gather(*pending)
        for item in responses:
            payload = json.loads(await item.text())
            self.assertTrue(payload['result']['isError'])
        self.release.set()
        await asyncio.to_thread(finished.wait, 2)
        await asyncio.sleep(0.05)
        self.assertFalse(fired.is_set())  # 超时后的迟到结果不执行 after_send

    async def test_slot_frees_after_handler_returns(self):
        self.service.timeout = 0.05
        body, headers = modern('tools/call', {'arguments': {}}, tool='gate')
        response = await self.post(body, headers)
        self.assertTrue(json.loads(await response.text())['result']['isError'])
        self.release.set()
        body, headers = modern('tools/call', {'arguments': {'value': 'x'}}, tool='echo')
        for _ in range(100):
            response = await self.post(body, headers)
            if response.status == 200:
                break
            await asyncio.sleep(0.01)
        self.assertFalse(json.loads(await response.text())['result']['isError'])


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class AuditLogTests(unittest.IsolatedAsyncioTestCase):
    """已认证 tools/call 逐条 audit.tool_call 宿主日志（经 Proc.log fake 出口验证）。

    契约固定事件、字段键与 outcome 字面量；字段按键值断言，不依赖顺序。
    """

    async def asyncSetUp(self):
        self.context, self.logs = logging_context()
        tools, self.entered, self.release = gate_tools()
        self.service = service._Service(self.context, TOKEN, tools, CALL_TIMEOUT)
        app = web.Application(handler_args={'auto_decompress': False})
        app.router.add_route('*', '/mcp', self.service.handle)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        self.release.set()
        await self.client.close()
        self.service.pool.close()

    async def post(self, body, headers=None):
        response = await self.client.post('/mcp', data=json.dumps(body),
                                          headers=headers or auth())
        return response.status, json.loads(await response.read())

    async def call(self, tool='echo', arguments=None, headers=None, era='modern',
                   session=None):
        if era == 'modern':
            body, merged = modern('tools/call',
                                  {'arguments': arguments if arguments is not None
                                   else {'value': 'hi'}}, tool=tool)
            return await self.post(body, {**merged, **(headers or {})})
        body, merged = legacy('tools/call', {'name': tool,
                                             'arguments': arguments if arguments is not None
                                             else {'value': 'hi'}}, session=session)
        return await self.post(body, merged)

    def records(self):
        return audit_records(self.logs)

    def expect_fields(self, record, **expected):
        return assert_audit_record(self, record, **expected)

    async def test_success_denied_invalid_and_unknown_each_recorded(self):
        # 每个已认证可识别的 tools/call 一条审计：成功、权限拒绝、参数错误、未知工具。
        specs = (
            ToolSpec('echo', 'echo', object_schema({'value': {'type': 'string'}},
                                                   required=('value',)),
                     lambda ctx, args: Outcome({'echo': args['value']})),
            ToolSpec('reader', 'reader', object_schema(),
                     lambda ctx, args: Outcome({'read': True}),
                     required_permission='real_account_read'),
            ToolSpec('writer', 'writer', object_schema(),
                     lambda ctx, args: Outcome({'written': True}),
                     read_only=False, required_permission='real_account_write'),
        )
        self.service.tools = specs
        self.service.by_name = {spec.name: spec for spec in specs}
        snapshot = config.Snapshot(api_key=TOKEN, valid=True,
                                   full_real_account_write=True, generation=1)
        self.service.manager = SimpleNamespace(snapshot=lambda: snapshot)

        for tool, arguments, want_error in (
                ('reader', {}, False),
                ('writer', {}, False),
                ('echo', {}, True),        # 缺 required value：参数错误
        ):
            status, payload = await self.call(tool, arguments)
            self.assertEqual(status, 200)
            self.assertEqual(payload['result']['isError'], want_error,
                             (tool, arguments, payload['result']))
        snapshot = replace(snapshot, full_real_account_write=False, generation=2)
        status, payload = await self.call('writer', {})
        self.assertEqual(status, 200)
        self.assertTrue(payload['result']['isError'])
        status, _ = await self.call('unknown_tool_xyz', {})
        self.assertEqual(status, 400)

        records = self.records()
        self.assertEqual(len(records), 5, records)
        self.assertNotIn('hi', str(records))
        self.assertNotIn(TOKEN, str(records))
        # 未知工具名不回显原文，固定记 'unknown'。
        self.assertNotIn('unknown_tool_xyz', str(records))
        fields = [self.expect_fields(record, protocol_version=protocol.MODERN_VERSION)
                  for record in records]
        self.assertEqual([item['tool'] for item in fields],
                         ['reader', 'writer', 'echo', 'writer', 'unknown'])
        self.assertEqual([item['access'] for item in fields],
                         ['read', 'write', 'read', 'write', 'unknown'])
        self.assertEqual([item['client'] for item in fields], ['unknown'] * 5)
        self.assertEqual([item['client_version'] for item in fields], ['1.0'] * 5)
        self.assertEqual(fields[0]['outcome'], 'success')
        self.assertEqual(fields[1]['outcome'], 'success')
        self.assertEqual(fields[2]['outcome'], 'invalid')
        self.assertEqual(fields[3]['outcome'], 'denied')
        self.assertEqual(fields[4]['outcome'], 'invalid')
        status, _ = await self.call('echo', [])
        self.assertEqual(status, 400)
        self.assertEqual(len(self.records()), 6)
        self.expect_fields(self.records()[-1], tool='echo', access='read', outcome='invalid')

    async def test_legacy_call_audited_with_negotiated_version(self):
        init, init_headers = legacy('initialize', INIT_PARAMS)
        response = await self.client.post('/mcp', data=json.dumps(init),
                                          headers=init_headers)
        self.assertEqual(response.status, 200)
        session = response.headers['Mcp-Session-Id']
        status, payload = await self.call(era='legacy', session=session)
        self.assertEqual(status, 200)
        self.assertFalse(payload['result']['isError'])
        records = self.records()
        self.assertEqual(len(records), 1, records)
        self.expect_fields(records[0], tool='echo', access='read',
                           protocol_version='2025-06-18',
                           client='unknown', client_version='1.0',
                           outcome='success')
        self.assertNotIn(session, records[0])

    async def test_audit_not_rate_limited_like_client_activity(self):
        # 逐条记录，不受客户端活动日志的 12 条/分钟滚动限流。
        for _ in range(15):
            status, payload = await self.call()
            self.assertEqual(status, 200)
            self.assertFalse(payload['result']['isError'])
        self.assertGreaterEqual(len(self.records()), 15)

    async def test_write_timeout_outcome_unknown(self):
        self.service.by_name['gate'] = replace(self.service.by_name['gate'], read_only=False)
        self.service.timeout = 0.05
        status, payload = await self.call('gate', {})
        self.assertEqual(status, 200)
        self.assertTrue(payload['result']['isError'])
        self.assertEqual(len(self.records()), 1)
        self.expect_fields(self.records()[0], tool='gate', access='write',
                           protocol_version=protocol.MODERN_VERSION, outcome='timeout_unknown')

    async def test_no_audit_for_unauthenticated(self):
        body, headers = modern('tools/call', {'arguments': {'value': 'hi'}}, tool='echo')
        status, _ = await self.post(body, {**headers, 'Authorization': 'Bearer wrong'})
        self.assertEqual(status, 401)
        status, _ = await self.post(body, {**headers, 'Origin': 'http://localhost.evil'})
        self.assertEqual(status, 403)
        self.assertEqual(self.records(), [])

    async def test_audit_marks_response_revoked_after_generation_change(self):
        snapshot = config.Snapshot(api_key=TOKEN, valid=True, generation=1)
        self.service.manager = SimpleNamespace(snapshot=lambda: snapshot)
        dispatch = self.service._dispatch

        async def rotate(*args):
            nonlocal snapshot
            reply, task = await dispatch(*args)
            snapshot = replace(snapshot, generation=2)
            return reply, task

        with patch.object(self.service, '_dispatch', rotate):
            status, payload = await self.call()
        self.assertEqual(status, 200)
        self.assertTrue(payload['result']['isError'])
        self.assertTrue(any('phase=response; outcome=revoked' in message for _, message in self.logs))

    async def test_self_reported_client_and_version_sanitized(self):
        # 客户端自报有限校验：产品名走白名单标签；伪版本不符合数字点分模式记 unknown。
        claimed = {'name': 'Claude Code', 'version': VALID_KEY}
        body, headers = modern('tools/call', {'arguments': {'value': 'hi'}}, tool='echo')
        body['params']['_meta'][protocol.META_CLIENT] = claimed
        status, _ = await self.post(body, {**headers, 'User-Agent': 'Codex/' + VALID_KEY})
        self.assertEqual(status, 200)
        records = self.records()
        self.assertEqual(len(records), 1, records)
        fields = self.expect_fields(records[0], client='Claude Code',
                                    client_version='unknown')
        self.assertNotIn(VALID_KEY, records[0])
        for char in ('\n', '\r', '\x00'):
            self.assertNotIn(char, records[0])
        # 未知/超长客户端名不回显原文，也不允许换行破坏记录边界
        claimed.update(name=VALID_KEY + '\\nclient=spoofed', version='9.9')
        status, _ = await self.post(body, headers)
        self.assertEqual(status, 200)
        fields = self.expect_fields(self.records()[-1], client='unknown')
        self.assertNotIn(VALID_KEY, self.records()[-1])
        self.assertNotIn('spoofed', self.records()[-1])
        self.assertNotIn('\n', self.records()[-1])

    async def test_audit_excludes_params_response_session_and_key(self):
        # 原始参数、响应、任意工具名、会话 ID、Key、头、来源不写。
        init, init_headers = legacy('initialize', INIT_PARAMS)
        response = await self.client.post('/mcp', data=json.dumps(init),
                                          headers=init_headers)
        self.assertEqual(response.status, 200)
        session = response.headers['Mcp-Session-Id']
        status, payload = await self.call('echo', {'value': VALID_KEY})
        self.assertEqual(status, 200)
        status, _ = await self.call('unknown_tool_xyz', {'value': 'leak'},
                                    era='legacy', session=session)
        self.assertEqual(status, 400)
        records = self.records()
        self.assertGreaterEqual(len(records), 2, records)
        joined = '\n'.join(records)
        self.assertNotIn(VALID_KEY, joined)
        self.assertNotIn(session, joined)
        self.assertNotIn('unknown_tool_xyz', joined)
        self.assertNotIn('leak', joined)
        for record in records:
            self.assertNotIn('\n', record)
            self.assertNotIn('\r', record)
            self.assertNotIn('\x00', record)

    async def legacy_session(self, client_info):
        init = {**INIT_PARAMS, 'clientInfo': client_info}
        body, headers = legacy('initialize', init)
        response = await self.client.post('/mcp', data=json.dumps(body), headers=headers)
        self.assertEqual(response.status, 200)
        return response.headers['Mcp-Session-Id']

    async def test_legacy_label_persists_after_client_info_less_call(self):
        # initialize 的 cursor/2.3 快照保留：后续无 clientInfo、不同 UA 的
        # 传统调用仍审计 Cursor/2.3，不退化为 unknown/请求头 UA。
        session = await self.legacy_session({'name': 'cursor', 'version': '2.3'})
        body, headers = legacy('tools/call', {'name': 'echo', 'arguments': {'value': 'hi'}},
                               session=session)
        status, payload = await self.post(body, {**headers, 'User-Agent': 'Codex/9.9'})
        self.assertEqual(status, 200)
        self.assertFalse(payload['result']['isError'])
        records = self.records()
        self.assertEqual(len(records), 1, records)
        self.expect_fields(records[0], tool='echo', client='Cursor',
                           client_version='2.3', protocol_version='2025-06-18',
                           outcome='success')

    async def test_confusable_self_reported_version_rejected_without_redaction(self):
        secret = '42.123.456'
        self.context.proc.Proc_data = {'bot_info_dict': {'bot': {'password': secret}}}
        snapshot = config.Snapshot(api_key=TOKEN, valid=True, redaction_enabled=False,
                                   generation=1)
        self.service.manager = SimpleNamespace(snapshot=lambda: snapshot)
        version = '1.' + secret + '-alpha.9'
        session = await self.legacy_session({'name': 'cursor', 'version': version})
        self.assertEqual((await self.call(era='legacy', session=session))[0], 200)
        body, headers = modern('tools/call', tool='echo')
        body['params']['_meta'][protocol.META_CLIENT] = {'name': 'codex', 'version': version}
        self.assertEqual((await self.post(body, headers))[0], 200)
        self.assertEqual(len(self.records()), 2)
        for record in self.records():
            self.expect_fields(record, client_version='unknown', outcome='success')
        for _, message in self.logs:
            self.assertNotIn(secret, message)
            if 'audit.tool_call:' in message or 'client.' in message:
                self.assertIn('client_version=unknown', message)

    async def test_delete_with_mismatched_protocol_version_does_not_remove(self):
        # DELETE 带与协商值不一致的版本头：400 版本不匹配，会话保留可用。
        session = await self.legacy_session(INIT_PARAMS['clientInfo'])
        body, headers = legacy('ping', session=session)
        response = await self.client.delete(
            '/mcp', headers={**headers, 'MCP-Protocol-Version': '2025-03-26'})
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(await response.read())['error']['code'],
                         protocol.INVALID_REQUEST)
        self.assertEqual((await self.post(body, headers))[0], 200)
        self.assertFalse(any('client.legacy_closed:' in message for _, message in self.logs))


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class DeleteSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.context, self.logs = logging_context()
        tools, self.entered, self.release = gate_tools()
        self.service = service._Service(self.context, TOKEN, tools, CALL_TIMEOUT)
        app = web.Application(handler_args={'auto_decompress': False})
        app.router.add_route('*', '/mcp', self.service.handle)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        init, init_headers = legacy('initialize', INIT_PARAMS)
        response = await self.client.post('/mcp', data=json.dumps(init),
                                          headers=init_headers)
        self.assertEqual(response.status, 200)
        self.session = response.headers['Mcp-Session-Id']
        _body, headers = legacy('', session=self.session)
        self.delete_headers = headers

    async def asyncTearDown(self):
        self.release.set()
        await self.client.close()
        self.service.pool.close()

    def delete(self, headers):
        return self.client.delete('/mcp', headers=headers)

    async def test_delete_invalidates_then_unknown_and_get_stays_405(self):
        response = await self.delete(self.delete_headers)
        self.assertEqual(response.status, 204)
        self.assertEqual(await response.read(), b'')
        closed = [message for _, message in self.logs if 'client.legacy_closed:' in message]
        self.assertEqual(len(closed), 1)
        self.assertIn('client_version=1.0; version=2025-06-18.', closed[0])
        self.assertNotIn(self.session, closed[0])
        body, headers = legacy('tools/list', session=self.session)
        response = await self.post(body, headers)
        self.assertEqual(response.status, 404)
        response = await self.delete(headers)
        # 重复删除：未知会话 404 + JSON-RPC INVALID_REQUEST 错误体。
        self.assertEqual(response.status, 404)
        self.assertEqual(json.loads(await response.read())['error']['code'],
                         protocol.INVALID_REQUEST)
        response = await self.client.get('/mcp', headers=headers)
        self.assertEqual(response.status, 405)
        self.assertEqual(response.headers['Allow'], 'POST, DELETE')

    async def post(self, body, headers=None):
        return await self.client.post('/mcp', data=json.dumps(body),
                                      headers=headers or auth())

    async def test_delete_requires_auth_and_origin(self):
        body, headers = legacy('ping', session=self.session)
        for bad in ({'Authorization': 'Bearer wrong'},
                    {'Origin': 'http://localhost.evil'}):
            response = await self.delete({**headers, **bad})
            self.assertIn(response.status, (401, 403), bad)
            await response.read()
        # 未授权 DELETE 不得删除会话；之后同一会话仍可用。
        self.assertEqual((await self.post(body, headers)).status, 200)



def modern_request(tool='echo'):
    body, _headers = modern('tools/call', {'arguments': {'value': 'x'}}, tool=tool)
    return FakeRequest(json.dumps(body).encode(), {
        'MCP-Protocol-Version': protocol.MODERN_VERSION,
        'Mcp-Method': 'tools/call', 'Mcp-Name': tool,
    })


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class HttpLimitTests(unittest.IsolatedAsyncioTestCase):
    def make(self, *tools, timeout=CALL_TIMEOUT):
        return make_service(tools, timeout=timeout)

    async def test_full_http_slots_answer_503_without_queueing(self):
        entered = threading.Event()

        def handler(ctx, args):
            entered.set()
            return Outcome({'ok': True})

        svc = self.make(ToolSpec('echo', 'echo', object_schema(), handler))
        replies = []

        async def write(_request, reply):
            replies.append(reply)
            return 'sent'

        try:
            for _ in range(8):
                self.assertTrue(svc.http_slots.acquire(blocking=False))
            with patch.object(svc, '_write', write):
                await svc.handle(modern_request())
            self.assertEqual(replies[0].status, 503)
            self.assertIn(('Connection', 'close'), replies[0].headers)
            # 名额满时立即返回，不排入任务队列，也不补开线程。
            self.assertFalse(entered.is_set())
            self.assertTrue(svc.pool.tasks.empty())
        finally:
            for _ in range(8):
                svc.http_slots.release()
            svc.pool.close()

    async def test_body_timeout_returns_408(self):
        class Slow:
            async def read(self, count):
                await asyncio.sleep(5)
                return b''

        svc = self.make(ToolSpec('echo', 'echo', object_schema(),
                                 lambda ctx, args: Outcome({})), timeout=0.01)
        request = modern_request()
        request.content = Slow()
        request.content_length = 100
        replies = []

        async def write(_request, reply):
            replies.append(reply)
            return 'sent'

        try:
            with patch.object(svc, '_write', write):
                await svc.handle(request)
            self.assertEqual(replies[0].status, 408)
            self.assertEqual(json.loads(replies[0].body)['error']['code'],
                             protocol.INVALID_REQUEST)
            self.assertIn(('Connection', 'close'), replies[0].headers)
        finally:
            svc.pool.close()

    async def test_http_cancel_only_stops_waiting_and_keeps_slot(self):
        entered = threading.Event()
        finished = threading.Event()
        release = threading.Event()
        state = []

        def handler(ctx, args):
            state.append((ctx.request_deadline, ctx.request_abandoned()))
            entered.set()
            try:
                release.wait(5)
            finally:
                state.append(ctx.request_abandoned())
                finished.set()
            return Outcome({'late': True})

        svc = self.make(ToolSpec('gate', 'gate', object_schema({'value': {'type': 'string'}}), handler))
        try:
            with patch.object(svc, '_write', AsyncMock(return_value='response')):
                started = time.monotonic()
                task = asyncio.create_task(svc.handle(modern_request('gate')))
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                deadline, initially_abandoned = state[0]
                self.assertGreaterEqual(deadline, started)
                self.assertLessEqual(deadline, time.monotonic() + svc.timeout)
                self.assertFalse(initially_abandoned)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertEqual(svc.pool.slots._value, 7)  # 未结束的调用仍占名额
                release.set()
                self.assertTrue(await asyncio.to_thread(finished.wait, 2))
                self.assertTrue(state[-1])
                for _ in range(200):
                    if svc.pool.slots._value == 8:
                        break
                    await asyncio.sleep(0.005)
                self.assertEqual(svc.pool.slots._value, 8)
        finally:
            release.set()
            svc.pool.close()

    async def test_worker_cancellation_propagates_and_worker_survives(self):
        def cancelled(ctx, args):
            raise asyncio.CancelledError()

        schema = object_schema({'value': {'type': 'string'}})
        tools = (ToolSpec('cancel', 'cancel', schema, cancelled),
                 ToolSpec('echo', 'echo', schema,
                          lambda ctx, args: Outcome({'ok': True})))
        svc = self.make(*tools)
        sent = AsyncMock(return_value='response')
        try:
            with patch.object(svc, '_write', sent):
                with self.assertRaises(asyncio.CancelledError):
                    await svc.handle(modern_request('cancel'))
            # worker 未退出，名额由 finally 归还。
            for _ in range(200):
                if svc.pool.slots._value == 8:
                    break
                await asyncio.sleep(0.005)
            self.assertEqual(svc.pool.slots._value, 8)
            with patch.object(svc, '_write', sent):
                self.assertEqual(await svc.handle(modern_request('echo')), 'response')
        finally:
            svc.pool.close()


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class SessionTests(unittest.TestCase):
    def test_ttl_and_eviction(self):
        sessions = service._Sessions()
        clock = [1000.0]
        with patch.object(service, 'monotonic', lambda: clock[0]):
            with patch.object(service, 'SESSION_TTL', 10):
                session = sessions.create('2025-06-18')
                self.assertTrue(sessions.valid(session))
                self.assertEqual(sessions.version(session), '2025-06-18')
                clock[0] += 11
                self.assertFalse(sessions.valid(session))
            with patch.object(service, 'MAX_SESSIONS', 2):
                first = sessions.create()
                second = sessions.create()
                third = sessions.create()
                self.assertFalse(sessions.valid(first))
                self.assertTrue(sessions.valid(second) and sessions.valid(third))

    def test_legacy_session_version_negotiated(self):
        sessions = service._Sessions()
        session = sessions.create('2025-03-26')
        self.assertEqual(sessions.version(session), '2025-03-26')


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_after_send_runs_only_after_write(self):
        fired = threading.Event()

        def handler(ctx, args):
            return Outcome({'ok': True}, after_send=fired.set)

        tool = ToolSpec('reload', 'reload', object_schema(), handler)
        svc = make_service((tool,))
        body, headers = modern('tools/call', {'arguments': {}}, tool='reload')
        request = FakeRequest(json.dumps(body).encode(),
                              {'MCP-Protocol-Version': protocol.MODERN_VERSION,
                               'Mcp-Method': 'tools/call',
                               'Mcp-Name': 'reload'})
        sent = AsyncMock(return_value='response')
        with patch.object(service._Service, '_write', sent):
            self.assertEqual(await svc.handle(request), 'response')
        await asyncio.to_thread(fired.wait, 2)
        self.assertTrue(fired.is_set())
        svc.pool.close()

    async def test_oversized_result_does_not_execute_after_send(self):
        fired = threading.Event()
        tool = ToolSpec(
            'reload', 'reload', object_schema(),
            lambda ctx, args: Outcome({'payload': 'x' * (1024 * 1024)}, after_send=fired.set),
        )
        svc = make_service((tool,))
        body, headers = modern('tools/call', {'arguments': {}}, tool='reload')
        request = FakeRequest(json.dumps(body).encode(), {
            'MCP-Protocol-Version': protocol.MODERN_VERSION,
            'Mcp-Method': 'tools/call', 'Mcp-Name': 'reload',
        })
        replies = []

        async def write(_request, reply):
            replies.append(reply)
            return 'response'

        try:
            with patch.object(svc, '_write', write):
                await svc.handle(request)
            for _ in range(100):
                if svc.pool.slots._value == 8:
                    break
                await asyncio.sleep(0.001)
            self.assertEqual(svc.pool.slots._value, 8)
            result = json.loads(replies[0].body)['result']
            self.assertTrue(result['isError'])
            self.assertTrue(result['structuredContent']['truncated'])
            self.assertFalse(fired.is_set())
        finally:
            svc.pool.close()

    async def test_socket_failure_aborts_after_send(self):
        fired = threading.Event()

        def handler(ctx, args):
            return Outcome({'ok': True}, after_send=fired.set)

        tool = ToolSpec('reload', 'reload', object_schema(), handler)
        svc = make_service((tool,))
        body, headers = modern('tools/call', {'arguments': {}}, tool='reload')
        request = FakeRequest(json.dumps(body).encode(),
                              {'MCP-Protocol-Version': protocol.MODERN_VERSION,
                               'Mcp-Method': 'tools/call',
                               'Mcp-Name': 'reload'})
        with patch.object(service._Service, '_write', AsyncMock(side_effect=ConnectionResetError)), \
                patch.object(svc, '_observe_client') as observe:
            self.assertIsNone(await svc.handle(request))
        observe.assert_not_called()
        self.assertFalse(fired.is_set())
        svc.pool.close()

    async def test_cancellation_propagates_and_frees_slot(self):
        entered = threading.Event()
        release = threading.Event()
        fired = threading.Event()

        def handler(ctx, args):
            entered.set()
            release.wait(5)
            return Outcome({'ok': True}, after_send=fired.set)

        tool = ToolSpec('reload', 'reload', object_schema(), handler)
        svc = make_service((tool,))
        body, headers = modern('tools/call', {'arguments': {}}, tool='reload')
        request = FakeRequest(json.dumps(body).encode(),
                              {'MCP-Protocol-Version': protocol.MODERN_VERSION,
                               'Mcp-Method': 'tools/call',
                               'Mcp-Name': 'reload'})
        with patch.object(service._Service, '_write', AsyncMock(return_value='response')):
            task = asyncio.create_task(svc.handle(request))
            await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            release.set()
            await asyncio.to_thread(entered.wait, 2)
        self.assertFalse(fired.is_set())
        svc.pool.close()


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class PluginManagePermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_eras_apply_the_same_permission_to_install_and_delete(self):
        calls = []

        def handle(ctx, args):
            calls.append(args)
            return Outcome({'ok': True})

        specs = tuple(replace(module.TOOLS[0], handler=handle) for module in (plugin_install, plugin_delete))
        snapshot = config.Snapshot(api_key=TOKEN, valid=True, full_real_account_write=True, generation=1)
        manager = SimpleNamespace(snapshot=lambda: snapshot)
        svc = service._Service(CONTEXT, None, specs, CALL_TIMEOUT, manager)
        self.addCleanup(svc.close)
        app = web.Application()
        app.router.add_route('*', '/mcp', svc.handle)
        install = {'operation': 'begin', 'filename': 'Demo.opk', 'namespace': 'Demo', 'size': 1}
        delete = {'filename': 'Demo.opk', 'namespace': 'Demo', 'expected_sha256': 'a' * 64}
        async with TestClient(TestServer(app)) as client:
            async def post(body, headers):
                async with client.post('/mcp', data=json.dumps(body), headers=headers) as response:
                    self.assertEqual(response.status, 200)
                    return dict(response.headers), (await response.json())['result']

            headers, _ = await post(*legacy('initialize', INIT_PARAMS))
            requests = [request for spec, args in zip(specs, (install, delete)) for request in (
                modern('tools/call', {'arguments': args}, tool=spec.name),
                legacy('tools/call', {'name': spec.name, 'arguments': args},
                       session=headers['Mcp-Session-Id']),
            )]
            for has_write, has_manage in ((True, False), (False, True), (True, True)):
                snapshot = replace(snapshot, full_real_account_write=has_write, full_plugin_manage=has_manage)
                for body, headers in requests:
                    _, result = await post(body, headers)
                    self.assertIs(result['isError'], not (has_write and has_manage))
            self.assertEqual(calls, [install, install, delete, delete])

    async def test_both_eras_gate_priority_on_existing_full_write_permission(self):
        calls = []
        tool = plugin_priority.FULL_TOOL
        spec = replace(tool, handler=lambda ctx, args: (
            calls.append(args), Outcome({'persisted': True}))[1])
        snapshot = config.Snapshot(api_key=TOKEN, valid=True, generation=1)
        manager = SimpleNamespace(snapshot=lambda: snapshot)
        svc = service._Service(CONTEXT, None, (spec,), CALL_TIMEOUT, manager)
        self.addCleanup(svc.close)
        app = web.Application()
        app.router.add_route('*', '/mcp', svc.handle)
        args = {'namespace': 'OlivOSCockpit', 'operation': 'set', 'priority': 0, 'confirm': True}
        async with TestClient(TestServer(app)) as client:
            async def post(body, headers):
                async with client.post('/mcp', data=json.dumps(body), headers=headers) as response:
                    self.assertEqual(response.status, 200)
                    return dict(response.headers), (await response.json())['result']

            headers, _ = await post(*legacy('initialize', INIT_PARAMS))
            requests = (
                modern('tools/call', {'arguments': args}, tool=spec.name),
                legacy('tools/call', {'name': spec.name, 'arguments': args},
                       session=headers['Mcp-Session-Id']),
            )
            for body, headers in requests:
                _, result = await post(body, headers)
                self.assertTrue(result['isError'])
            self.assertEqual(calls, [])
            snapshot = replace(snapshot, full_real_account_write=True)
            for body, headers in requests:
                _, result = await post(body, headers)
                self.assertFalse(result['isError'])
            self.assertEqual(calls, [args, args])

    async def test_both_eras_restrict_lite_priority_to_its_own_namespace(self):
        calls = []
        tool = plugin_priority.LITE_TOOL
        spec = replace(tool, handler=lambda ctx, args: (
            calls.append(args), Outcome({'persisted': True}))[1])
        snapshot = config.Snapshot(api_key=TOKEN, valid=True, generation=1)
        manager = SimpleNamespace(snapshot=lambda: snapshot)
        svc = service._Service(replace(CONTEXT, permission_mode=MODE_LITE), None, (spec,),
                               CALL_TIMEOUT, manager)
        self.addCleanup(svc.close)
        app = web.Application()
        app.router.add_route('*', '/mcp', svc.handle)
        async with TestClient(TestServer(app)) as client:
            init, init_headers = legacy('initialize', INIT_PARAMS)
            response = await client.post('/mcp', data=json.dumps(init), headers=init_headers)
            self.assertEqual(response.status, 200)
            session = response.headers['Mcp-Session-Id']
            await response.read()
            for namespace, denied in (('Demo', True), ('OlivOSCockpit', False)):
                args = {'namespace': namespace, 'operation': 'set', 'priority': 0, 'confirm': True}
                for body, headers in (modern('tools/call', {'arguments': args}, tool=spec.name),
                                      legacy('tools/call', {'name': spec.name, 'arguments': args},
                                             session=session)):
                    response = await client.post('/mcp', data=json.dumps(body), headers=headers)
                    self.assertEqual(response.status, 200)
                    self.assertEqual((await response.json())['result']['isError'], denied)
            self.assertEqual([args['namespace'] for args in calls], ['OlivOSCockpit'] * 2)


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class SelfUpdatePermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_editions_require_authenticated_explicit_update_without_write_flags(self):
        update = next(spec for spec in self_update.TOOLS if spec.name == 'cockpit_self_update')
        for mode in (MODE_FULL, MODE_LITE):
            with self.subTest(mode=mode):
                calls = []
                spec = replace(update, handler=lambda ctx, args: (
                    calls.append((ctx.permission_mode, args)), Outcome({'ok': True}))[1])
                snapshot = config.Snapshot(api_key=TOKEN, valid=True, generation=1)
                manager = SimpleNamespace(snapshot=lambda: snapshot)
                ctx = replace(CONTEXT, config=manager, permission_mode=mode)
                svc = service._Service(ctx, None, (spec,), CALL_TIMEOUT, manager)
                self.addCleanup(svc.close)
                app = web.Application()
                app.router.add_route('*', '/mcp', svc.handle)
                async with TestClient(TestServer(app)) as client:
                    body, headers = modern('tools/call', {'arguments': {'confirm': True}},
                                           tool=spec.name)
                    response = await client.post('/mcp', data=json.dumps(body),
                                                 headers={**headers, 'Authorization': 'Bearer wrong'})
                    self.assertEqual(response.status, 401)
                    target = MODE_FULL if mode == MODE_LITE else MODE_LITE
                    for args in ({}, {'confirm': False, 'target_profile': target},
                                 {'confirm': True, 'target_profile': 'unknown'}):
                        body['params']['arguments'] = args
                        response = await client.post('/mcp', data=json.dumps(body), headers=headers)
                        self.assertTrue((await response.json())['result']['isError'])
                    self.assertEqual(calls, [])
                    args = {'confirm': True, 'target_profile': target}
                    body['params']['arguments'] = args
                    response = await client.post('/mcp', data=json.dumps(body), headers=headers)
                    self.assertFalse((await response.json())['result']['isError'])
                    init_body, init_headers = legacy('initialize', INIT_PARAMS)
                    response = await client.post('/mcp', data=json.dumps(init_body), headers=init_headers)
                    session = response.headers['Mcp-Session-Id']
                    await response.read()
                    body, headers = legacy('tools/call', {'name': spec.name, 'arguments': args},
                                           session=session)
                    response = await client.post('/mcp', data=json.dumps(body), headers=headers)
                    self.assertFalse((await response.json())['result']['isError'])
                    self.assertEqual(calls, [(mode, args), (mode, args)])


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class DataPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cockpit-http-data-')
        self.root = Path(os.path.realpath(self.temp.name))
        self.data_root = self.root / 'plugin' / 'data'
        self.namespace = self.data_root / 'Demo'
        self.namespace.mkdir(parents=True)
        self.client = None
        self.service = None

    async def asyncTearDown(self):
        if self.client is not None:
            await self.client.close()
        if self.service is not None:
            self.service.pool.close()
        self.temp.cleanup()

    async def start(self, mode=MODE_FULL, modern_era=True):
        if self.client is not None:
            await self.client.close()
        if self.service is not None:
            self.service.pool.close()
        self.snapshot = config.Snapshot(api_key=TOKEN, valid=True, generation=1,
                                        lite_real_account_read=True)
        manager = SimpleNamespace(snapshot=lambda: self.snapshot)
        self.proc = SimpleNamespace(Proc_data={'bot_info_dict': {}})
        context = Context(self.proc, str(self.root), str(self.data_root),
                          config=manager, permission_mode=mode)
        self.service = service._Service(context, None, files.TOOLS, CALL_TIMEOUT, manager)
        app = web.Application(handler_args={'auto_decompress': False})
        app.router.add_route('*', '/mcp', self.service.handle)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.modern_era = modern_era
        self.session = None
        if not modern_era:
            body, headers = legacy('initialize', INIT_PARAMS)
            response = await self.client.post('/mcp', data=json.dumps(body), headers=headers)
            self.assertEqual(response.status, 200)
            self.session = response.headers['Mcp-Session-Id']
            await response.read()
            body, headers = legacy('notifications/initialized', session=self.session, notification=True)
            response = await self.client.post('/mcp', data=json.dumps(body), headers=headers)
            self.assertEqual(response.status, 202)
            await response.read()

    async def read(self, path, cursor=None):
        args = {'namespace': 'Demo', 'mode': 'read', 'path': path}
        if cursor is not None:
            args['cursor'] = cursor
        if self.modern_era:
            body, headers = modern('tools/call', {'arguments': args}, tool='cockpit_data')
        else:
            body, headers = legacy('tools/call', {'name': 'cockpit_data', 'arguments': args},
                                   session=self.session)
        response = await self.client.post('/mcp', data=json.dumps(body), headers=headers)
        self.assertEqual(response.status, 200)
        wire = await response.read()
        self.assertLessEqual(len(wire), MAX_RESPONSE)
        payload = json.loads(wire)
        self.assertEqual(payload['id'], body['id'])
        result = payload['result']
        if self.modern_era:
            self.assertEqual(result['resultType'], 'complete')
            self.assertEqual(result['_meta'][protocol.META_SERVER],
                             protocol.server_info(self.service.context.permission_mode))
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
        return result, wire

    async def collect(self, path, forbidden=()):
        chunks = []
        seen = set()
        cursor = None
        for _ in range(256):
            result, wire = await self.read(path, cursor)
            self.assertFalse(result['isError'], result['structuredContent'])
            for secret in forbidden:
                self.assertNotIn(secret.encode(), wire)
            data = result['structuredContent']
            if cursor or data.get('next_cursor'):
                self.assertTrue(data.get('paged'))
                self.assertNotIn('sha256', data)
            chunks.append(data['content'])
            cursor = data.get('next_cursor')
            if not cursor:
                return ''.join(chunks), len(chunks)
            self.assertNotIn(cursor, seen, 'continuation cursor did not advance')
            seen.add(cursor)
        self.fail('file pagination did not finish within the bounded test loop')

    async def test_pending_context_beyond_source_window_never_leaks(self):
        await self.start()
        for index, (prefix, tail, secret) in enumerate((
            ('"access_token"', ':"field-window-secret"', 'field-window-secret'),
            ('Bearer', 'auth-window-secret', 'auth-window-secret'),
        )):
            path = self.namespace / ('pending-%d.txt' % index)
            source = 'record\n' * 100 + prefix + '\n' * (1024 * 1024) + tail + '\n'
            path.write_text(source, encoding='utf-8')
            cursor = None
            chunks = []
            for _ in range(16):
                result, wire = await self.read(path.name, cursor)
                self.assertNotIn(secret.encode(), wire)
                data = result['structuredContent']
                if result['isError']:
                    self.assertNotIn('next_cursor', data)
                    break
                chunks.append(data['content'])
                cursor = data.get('next_cursor')
                if not cursor:
                    self.assertIn('[REDACTED]', ''.join(chunks))
                    break
            else:
                self.fail('unsafe context did not stop or complete within the bounded loop')

    async def test_cleaner_failure_never_returns_raw_file_or_cursor(self):
        original = 'unlabelled-sensitive-value ' * 25000
        path = self.namespace / 'failure.txt'
        path.write_text(original, encoding='utf-8')
        await self.start()
        with patch.object(protocol.redaction.Cleaner, 'text',
                          side_effect=MemoryError('RAW-SHOULD-NOT-BE-SENT')):
            result, wire = await self.read(path.name)
        self.assertTrue(result['isError'])
        self.assertNotIn(b'unlabelled-sensitive-value', wire)
        self.assertNotIn(b'RAW-SHOULD-NOT-BE-SENT', wire)
        self.assertNotIn('next_cursor', result['structuredContent'])
        text, count = await self.collect(path.name)
        self.assertGreater(count, 1)
        self.assertEqual(text, original)

    async def test_small_read_keeps_complete_read_revision(self):
        original = b'{"enabled":true}'
        path = self.namespace / 'small.json'
        path.write_bytes(original)
        await self.start()
        result, _ = await self.read(path.name)
        self.assertFalse(result['isError'], result['structuredContent'])
        data = result['structuredContent']
        self.assertEqual(data['content'], original.decode())
        self.assertEqual(data['sha256'], hashlib.sha256(original).hexdigest())
        self.assertFalse(data.get('next_cursor'))
        self.assertFalse(data.get('paged', False))

    async def test_complete_read_sha256_dropped_only_when_content_cleaned(self):
        for modern_era in (False, True):
            with self.subTest(modern_era=modern_era):
                dirty = b'{"password":"leak-secret"}'
                path = self.namespace / 'dirty.json'
                path.write_bytes(dirty)
                await self.start(modern_era=modern_era)
                result, wire = await self.read(path.name)
                self.assertFalse(result['isError'], result['structuredContent'])
                data = result['structuredContent']
                self.assertEqual(data['content'], '{"password":"[REDACTED]"}')
                self.assertNotIn('sha256', data)
                self.assertNotIn(hashlib.sha256(dirty).hexdigest().encode(), wire)
                self.assertFalse(data.get('paged', False))
                clean = b'{"enabled":true}'
                path.write_bytes(clean)
                result, _ = await self.read(path.name)
                data = result['structuredContent']
                self.assertEqual(data['content'], clean.decode())
                self.assertEqual(data['sha256'], hashlib.sha256(clean).hexdigest())

    async def test_clean_json_view_continues_in_both_profiles_and_eras(self):
        source = {'body': '界' * 100000, 'access_token': 'field-only-secret'}
        path = self.namespace / 'large.json'
        original = json.dumps(source, ensure_ascii=False).encode()
        path.write_bytes(original)
        for mode in (MODE_FULL, MODE_LITE):
            for modern_era in (False, True):
                with self.subTest(mode=mode, modern=modern_era):
                    await self.start(mode, modern_era)
                    text, count = await self.collect(path.name, ('field-only-secret',))
                    self.assertGreater(count, 1)
                    self.assertEqual(json.loads(text), {'body': source['body'], 'access_token': '[REDACTED]'})
                    self.assertEqual(path.read_bytes(), original)

    async def test_cursor_survives_field_rules_but_not_credential_rotation(self):
        source = {'body': 'x' * 600000, 'next_cursor': 'file-value-must-be-redacted'}
        path = self.namespace / 'short.json'
        path.write_text(json.dumps(source), encoding='utf-8')
        await self.start()
        self.snapshot = replace(self.snapshot, redact_fields=('next_cursor', 'size', 'file_size'), generation=2)
        bot = SimpleNamespace(password='a')
        self.proc.Proc_data['bot_info_dict']['synthetic'] = bot
        first, _ = await self.read(path.name)
        self.assertFalse(first['isError'], first['structuredContent'])
        cursor = first['structuredContent']['next_cursor']
        self.assertEqual(first['structuredContent']['size'], '[REDACTED]')
        self.assertEqual(first['structuredContent']['file_size'], '[REDACTED]')
        second, _ = await self.read(path.name, cursor)
        self.assertFalse(second['isError'], second['structuredContent'])
        bot.password = 'b'
        rejected, _ = await self.read(path.name, cursor)
        self.assertTrue(rejected['isError'])
        text, count = await self.collect(path.name, ('file-value-must-be-redacted',))
        self.assertGreater(count, 1)
        self.assertEqual(json.loads(text), {'body': source['body'], 'next_cursor': '[REDACTED]'})

    async def test_file_larger_than_read_budget_is_complete_over_http(self):
        original = ('row ' + '界' * 10000 + '\n') * 36
        path = self.namespace / 'large.txt'
        path.write_text(original, encoding='utf-8', newline='')
        self.assertGreater(path.stat().st_size, 1024 * 1024)
        await self.start()
        text, count = await self.collect(path.name)
        self.assertGreater(count, 1)
        self.assertEqual(text, original)

    async def test_cursor_replay_tampering_revision_and_revocation(self):
        path = self.namespace / 'pages.txt'
        path.write_text('x' * 600000, encoding='utf-8')
        await self.start(MODE_LITE)
        first, _ = await self.read(path.name)
        self.assertFalse(first['isError'], first['structuredContent'])
        cursor = first['structuredContent']['next_cursor']
        replay, _ = await self.read(path.name, cursor)
        repeated, _ = await self.read(path.name, cursor)
        self.assertFalse(replay['isError'], replay['structuredContent'])
        self.assertEqual(replay['structuredContent']['content'], repeated['structuredContent']['content'])
        middle = len(cursor) // 2
        forged = cursor[:middle] + ('A' if cursor[middle] != 'A' else 'B') + cursor[middle + 1:]
        rejected, _ = await self.read(path.name, forged)
        self.assertTrue(rejected['isError'])
        other = self.namespace / 'other.txt'
        other.write_bytes(path.read_bytes())
        rejected, _ = await self.read(other.name, cursor)
        self.assertTrue(rejected['isError'])
        self.snapshot = replace(self.snapshot, lite_real_account_read=False, generation=2)
        rejected, _ = await self.read(path.name, cursor)
        self.assertTrue(rejected['isError'])
        self.snapshot = replace(self.snapshot, lite_real_account_read=True, generation=3)
        rejected, _ = await self.read(path.name, cursor)
        self.assertTrue(rejected['isError'])
        fresh, _ = await self.read(path.name)
        self.assertFalse(fresh['isError'], fresh['structuredContent'])
        cursor = fresh['structuredContent']['next_cursor']
        before = path.stat()
        with path.open('r+b') as stream:
            stream.write(b'y')
            stream.flush()
            os.fsync(stream.fileno())
        after = path.stat()
        self.assertEqual((before.st_ino, before.st_size), (after.st_ino, after.st_size))
        rejected, _ = await self.read(path.name, cursor)
        self.assertTrue(rejected['isError'])


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class ManagedPortFallbackTests(unittest.TestCase):
    """真实监听：配置端口被占用→有界回退→写回配置→两时代 HTTP 可用。"""

    def test_occupied_port_falls_back_persists_and_serves_both_eras(self):
        temp = tempfile.TemporaryDirectory(prefix='cockpit-managed-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        data_root = os.path.join(root, 'data')
        os.makedirs(data_root)

        occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        occupied.bind(('127.0.0.1', 0))
        occupied.listen()
        self.addCleanup(occupied.close)
        configured = occupied.getsockname()[1]

        manager = config.ConfigManager(data_root, MODE_FULL)
        self.addCleanup(manager.stop)
        manager.refresh()
        manager.refresh()
        control = Path(config.control_dir(data_root))
        path = control / config.CONFIG_NAME
        source = json.loads(path.read_text('utf-8'))
        source['privacy'].pop('denied_paths')  # 缺失的可选字段写回后仍缺失
        source['server'].update(listen_port=configured, api_key=VALID_KEY)
        path.write_text(json.dumps(source), encoding='utf-8')
        manager.refresh()
        manager.refresh()
        self.assertTrue(manager.snapshot().ready)

        service.request_stop()
        self.assertTrue(wait_until(service.can_start, 5))

        class Proc:
            def __init__(self):
                self.messages = []

            def log(self, level, message):
                self.messages.append(message)

        proc = Proc()
        context = Context(proc, root, data_root)
        tool = ToolSpec('echo', 'echo', object_schema({'value': {'type': 'string'}}),
                        lambda ctx, args: Outcome({'echo': args.get('value', 'ok')}))
        manager.set_notify(lambda snapshot: service.apply_config(
            context, manager, snapshot, tools=(tool,)))
        errors = []

        def run_service():
            try:
                service.start_managed(context, manager, (tool,))
            except BaseException as exc:  # 线程顶层：交给断言报告
                errors.append(exc)

        manager_thread = threading.Thread(target=manager.run_forever, daemon=True)
        service_thread = threading.Thread(target=run_service, daemon=True)
        with patch.object(config, 'POLL_INTERVAL', 0.02):
            manager_thread.start()
            service_thread.start()
            try:
                def fallback_published():
                    # Windows 上轮询打开目标文件可能阻止配置管理器原子替换它。
                    snapshot = manager.snapshot()
                    return snapshot.ready and snapshot.listen_port != configured

                self.assertTrue(wait_until(fallback_published, 10),
                                f'Fallback port was not published: {proc.messages!r}')
                actual = manager.snapshot().listen_port
                self.assertNotEqual(actual, configured)
                self.assertGreaterEqual(actual, service.FALLBACK_MIN_PORT)
                init = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                        'params': dict(INIT_PARAMS)}
                self.assertTrue(wait_until(
                    lambda: http_json(actual, init, token=VALID_KEY)[0] == 200, 10),
                    f'Fallback port did not serve MCP: {proc.messages!r}')
                # 确认可服务后只记录一次实际端点；被占用的配置端口不得误报。
                self.assertEqual(
                    [message for message in proc.messages
                     if 'Service listening on' in message],
                    ['[OlivOSCockpit] Service listening on 127.0.0.1:%d.' % actual])

                status, headers, _raw = http_json(actual, init, token=VALID_KEY)
                self.assertEqual(status, 200)
                session = headers.get('Mcp-Session-Id')
                self.assertIsNotNone(session)

                legacy_list = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
                status, _, raw = http_json(actual, legacy_list,
                                           {'Mcp-Session-Id': session},
                                           token=VALID_KEY)
                self.assertEqual(status, 200)
                self.assertEqual([item['name'] for item in
                                  json.loads(raw)['result']['tools']], ['echo'])

                modern_list = {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list',
                               'params': {'_meta': {
                                   protocol.META_VERSION: protocol.MODERN_VERSION,
                                   protocol.META_CAPABILITIES: {}}}}
                status, _, raw = http_json(actual, modern_list, {
                    'MCP-Protocol-Version': protocol.MODERN_VERSION,
                    'Mcp-Method': 'tools/list'}, token=VALID_KEY)
                self.assertEqual(status, 200)
                self.assertEqual([item['name'] for item in
                                  json.loads(raw)['result']['tools']], ['echo'])

                written = json.loads(path.read_text('utf-8'))
                source['server']['listen_port'] = actual
                self.assertEqual(written, source)
                self.assertNotIn('denied_paths', written['privacy'])
                published = manager.snapshot()
                self.assertTrue(published.ready)
                self.assertEqual(published.listen_port, actual)
                # 被占用的端口仍由测试监听器持有，没有被探测/释放/复用。
                self.assertEqual(occupied.getsockname()[1], configured)
            finally:
                service.request_stop()
                manager.stop()
                service_thread.join(10)
                manager_thread.join(10)
                self.assertTrue(wait_until(service.can_start, 5))
        self.assertEqual(errors, [])
        self.assertFalse(service_thread.is_alive())
        self.assertFalse(manager_thread.is_alive())


@unittest.skipUnless(web is not None, 'aiohttp unavailable')
class LocalhostFamilyTests(unittest.IsolatedAsyncioTestCase):
    """localhost 正端口必须让 IPv4/IPv6 监听在同一个端口。"""

    @staticmethod
    def free_dual_family_port():
        for _ in range(200):
            v4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            v6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            try:
                v4.bind(('127.0.0.1', 0))
                port = v4.getsockname()[1]
                if port < 1024:
                    continue
                v6.bind(('::1', port))
                return port
            except OSError:
                continue
            finally:
                v4.close()
                v6.close()
        return None

    async def test_localhost_binds_both_families_on_one_positive_port(self):
        families = {info[0] for info in socket.getaddrinfo(
            'localhost', 0, type=socket.SOCK_STREAM)}
        if socket.AF_INET not in families or socket.AF_INET6 not in families:
            self.skipTest('localhost has no dual-family loopback')
        port = self.free_dual_family_port()
        if port is None:
            self.skipTest('no dual-family loopback port available')

        manager = SimpleNamespace(
            snapshot=lambda: SimpleNamespace(
                valid=True, ready=True, api_key=TOKEN, listen_host='localhost',
                listen_port=port, fingerprint='fingerprint', redaction_enabled=True),
            allowed=lambda permission=None: True)
        tool = ToolSpec('echo', 'echo', object_schema(),
                        lambda ctx, args: Outcome({}))
        svc = service._Service(CONTEXT, None, (tool,), CALL_TIMEOUT, manager)
        service._build_app(svc)
        runner = web.AppRunner(svc.app, handle_signals=False)
        svc.runner = runner
        try:
            await runner.setup()
            await svc._reconcile()
            self.assertIsNotNone(svc.site)
            addresses = runner.addresses
            self.assertEqual({address[1] for address in addresses}, {port})
            bound = set()
            for address in addresses:
                bound.add(socket.AF_INET6 if ':' in address[0] else socket.AF_INET)
            self.assertIn(socket.AF_INET, bound)
            self.assertIn(socket.AF_INET6, bound)
            for host in ('127.0.0.1', '::1'):
                reader, writer = await asyncio.open_connection(host, port)
                writer.close()
                await writer.wait_closed()
                del reader
        finally:
            await svc._stop_site()
            await runner.cleanup()
            svc.close()


if __name__ == '__main__':
    unittest.main()
