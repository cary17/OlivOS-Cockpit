"""走菜单入口与真实配置监督步骤，不接入宿主或真实账号。"""

import base64
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from OlivOSCockpit import activity, config, main, service
from OlivOSCockpit.contracts import Context, NAMESPACE


class Packet:
    action = 'send'


class Menu:
    bot_info = None

    def __init__(self, payload):
        self.replies = []
        self.plugin_info = {'namespace': NAMESPACE, 'func_type': 'menu'}
        web = {'request_id': secrets.token_hex(16), 'session': secrets.token_urlsafe(32), 'payload': payload}
        self.data = NS(namespace=NAMESPACE, event='cockpit.control', webui=web, payload=payload)
        self.sdk_event = Packet()
        self.sdk_event.key = {'target': {'type': 'plugin', 'fliter': 'rx_only'}, 'data': {
            'namespace': NAMESPACE, 'event': self.data.event, 'action': 'plugin_menu', 'webui': web}}

    def send(self, kind, rid, payload):
        if (kind == 'webui' and self.plugin_info['namespace'] == self.data.namespace == NAMESPACE
                and self.data.webui['request_id'] == rid):
            self.replies.append(payload)
            return True


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.api = NS(API=NS(Event=Menu, Control=NS(packet=Packet)))
        self.plugin = {'namespace': 'OlivaDiceWebUI', 'source': {'is_opk': True}, 'model': object(),
                       'webui_config': [{'type': 'iframe', 'path': 'webui/olivadice.html'}]}
        self.models = {'OlivaDiceWebUI': self.plugin}
        self.proc = NS(get_plugin_list=lambda: list(self.models), plugin_models_dict=self.models)
        self.manager = config.ConfigManager(str(self.root))
        self.ctx = Context(self.proc, str(self.root), str(self.root), self.api, config=self.manager)
        self.addCleanup(self.manager.stop)
        self.enterContext(patch.multiple(main, _context=self.ctx, _target=(self.ctx, self.manager)))
        self.pump()
        self.start = self.manager.snapshot()
        self.assertTrue(self.start.valid)
        self.assertFalse(self.start.enabled)

    def pump(self):
        for _ in range(4):
            self.manager.refresh()
            self.manager._process_webui_request()

    def request(self, **payload):
        event = Menu(payload)
        main.Event.menu(event, self.proc)
        return event

    def change(self, **changes):
        return self.request(op='update', generation=self.manager.snapshot().generation, changes=changes)

    def test_official_opk_and_native_route_are_both_required(self):
        for change in ({'source': {'is_opk': False}}, {'namespace': 'OlivaDiceWebUIStandalone'},
                       {'model': None}, {'webui_config': []}, {'schedule_init_failed': True}):
            with self.subTest(change=change), patch.dict(self.plugin, change):
                self.assertEqual(self.request(op='status').replies, [{'ok': False, 'error': 'unavailable'}])
        with patch.dict(self.models, {'OlivaDiceWebUIStandalone': self.plugin}, clear=True):
            self.assertEqual(self.change(enabled=True).replies, [{'ok': False, 'error': 'unavailable'}])
        for field, value in (('session', 'invalid'), ('request_id', ''), ('session', None)):
            event = Menu({'op': 'status'})
            event.data.webui[field] = value
            main.Event.menu(event, self.proc)
            self.assertFalse(event.replies)
        event = Menu({'op': 'status'})
        event.sdk_event.key['target']['type'] = 'webUI'
        main.Event.menu(event, self.proc)
        self.assertFalse(event.replies)
        main.Event.menu(NS(), self.proc)
        with patch.object(self.proc, 'get_plugin_list', side_effect=SystemExit):
            self.assertEqual(self.request(op='status').replies[0]['error'], 'unavailable')
        self.pump()
        self.assertIs(self.manager.snapshot(), self.start)

    def test_disabled_settings_async_route_and_actual_endpoint(self):
        reply = self.request(op='status').replies[0]
        self.assertNotIn(self.start.api_key, json.dumps(reply))
        self.assertNotIn('lite_real_account_read', reply['state'])
        self.assertIsNone(reply['state']['bound'])
        event = self.change(enabled=True)
        self.assertFalse(event.replies)
        # 加载器后续还会修改同一事件的 plugin_info、data。
        event.plugin_info['namespace'] = 'AnotherPlugin'
        event.data.webui['request_id'] = 'late'
        self.pump()
        self.assertTrue(event.replies[0]['state']['enabled'])
        self.assertIsNone(event.replies[0]['state']['bound'])
        with patch.object(service, 'webui_bound', return_value=('127.0.0.1', 8768)):
            status = self.request(op='status', manual=True).replies[0]['state']
        self.assertEqual(status['bound']['port'], 8768)
        self.assertEqual(status['activities'][0]['source'], 'web')
        self.assertTrue(any(r['event'] == '开启 Cockpit' for r in status['activities']))
        old = self.request(op='update', generation=self.start.generation, changes={'enabled': False})
        self.assertEqual(old.replies[0]['error'], 'conflict')

    def test_recheck_official_before_commit_and_reply(self):
        pending = self.change(enabled=True)
        with patch.dict(self.models, {}, clear=True):
            self.pump()
        self.assertFalse(pending.replies[0]['ok'])
        self.assertIs(self.manager.snapshot(), self.start)
        pending = self.change(enabled=True)
        self.manager._process_webui_request()
        with patch.object(main, '_target', None):
            self.pump()
        self.assertEqual(pending.replies, [{'ok': False, 'error': 'unknown'}])

    def test_no_key_read_or_unconfirmed_replacement(self):
        for bad in ({'reset_key': True}, {'api_key': 'never'}, {'enabled': 1}, {'lite_real_account_read': True},
                    {'listen_host': 'localhost', 'listen_port': 0}, {'full_plugin_manage': True}):
            self.assertEqual(self.change(**bad).replies[0]['error'], 'rejected')
        for bad in ({'confirm': False}, {'confirm': 1}, {'pad': 'a' * 76}, {'session': 'spoof'}):
            body = {'generation': self.start.generation, 'confirm': True,
                    'pad': base64.b64encode(secrets.token_bytes(55)).decode()}
            self.assertEqual(self.request(op='reset', **(body | bad)).replies[0]['error'], 'rejected')
        self.pump()
        self.assertIs(self.manager.snapshot(), self.start)

    def test_reset_one_receipt_not_recoverable_from_status_or_replay(self):
        pad = secrets.token_bytes(55)
        request = dict(op='reset', generation=self.start.generation, confirm=True,
                       pad=base64.b64encode(pad).decode())
        reset = self.request(**request)
        self.assertFalse(reset.replies)
        self.assertFalse(self.request(**request).replies[0]['ok'])
        self.pump()
        after = self.manager.snapshot()
        self.assertFalse(after.enabled)
        self.assertNotEqual(after.api_key, self.start.api_key)
        receipt, = reset.replies
        masked = base64.b64decode(receipt['masked'], validate=True)
        self.assertEqual(bytes(a ^ b for a, b in zip(masked, pad, strict=True)).decode(), after.api_key)
        status = self.request(op='status').replies[0]
        self.assertNotIn('masked', status)
        self.assertFalse(self.request(**request).replies[0]['ok'])
        for secret in (self.start.api_key, after.api_key, request['pad']):
            self.assertNotIn(secret, json.dumps([receipt, status]))
        self.assertIn('重置访问密钥', [item['event'] for item in status['state']['activities']])

    def test_verifying_and_invalid_states_do_not_return_stale_controls(self):
        event = self.change(enabled=True)
        self.manager._process_webui_request()
        self.assertEqual(self.request(op='status').replies, [{'ok': False, 'error': 'verifying'}])
        self.assertFalse(event.replies)
        self.pump()
        self.assertTrue(event.replies[0]['ok'])
        control = Path(config.control_dir(str(self.root))) / config.CONFIG_NAME
        control.write_text('{', encoding='utf-8')
        self.manager.refresh()
        self.assertEqual(self.request(op='status').replies, [{'ok': False, 'error': 'invalid_config'}])
        self.assertFalse(self.manager.snapshot().ready)

    def test_reset_loses_authorization_after_publication(self):
        event = self.request(op='reset', generation=self.start.generation, confirm=True,
                             pad=base64.b64encode(secrets.token_bytes(55)).decode())
        self.manager._process_webui_request()
        self.manager.refresh()
        self.assertNotEqual(self.manager.snapshot().api_key, self.start.api_key)
        with patch.dict(self.models, {}, clear=True):
            self.manager._process_webui_request()
        self.assertEqual(event.replies, [{'ok': False, 'error': 'unknown'}])
        self.assertNotIn('masked', self.request(op='status').replies[0])

    def test_safe_activity_ring_and_local_changes(self):
        control = Path(config.control_dir(str(self.root))) / config.CONFIG_NAME
        document = json.loads(control.read_bytes())
        document['server']['listen_host'] = '192.0.2.99'
        document['privacy']['denied_paths'] = ['private-file']
        control.write_text(json.dumps(document), encoding='utf-8')
        self.pump()
        activity.client(self.ctx, 'tool', 'timeout_unknown', tool='cockpit_status')
        activity.client(self.ctx, 'tool', 'invalid', tool='untrusted-text')
        rows = self.manager.activity.snapshot()
        self.assertEqual(rows[0]['event'], '调用未注册工具')
        self.assertEqual(rows[1]['status'], 'uncertain')
        self.assertEqual(rows[2]['source'], 'file')
        for value in ('private-file', '192.0.2.99', 'untrusted-text', self.start.api_key):
            self.assertNotIn(value, json.dumps(rows))
        for _ in range(300):
            activity.client(self.ctx, 'list')
        rows = self.manager.activity.snapshot()
        self.assertEqual(len(rows), 256)
        self.assertGreater(rows[0]['id'], rows[-1]['id'])
        rows[0].clear()
        self.assertTrue(self.manager.activity.snapshot()[0])
