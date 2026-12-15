"""版本管理：模拟宿主的会话路由和 GitHub，实际校验、替换临时目录中的 OPK。"""

import hashlib
import json
import secrets
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from time import monotonic
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from test_self_update import NEW, OLD, opk, release  # noqa: E402
from test_webui_bridge import Menu, Packet  # noqa: E402

from OlivOSCockpit import config, fs, main, self_update, webui_bridge  # noqa: E402
from OlivOSCockpit.contracts import VERSION, Context, ToolError  # noqa: E402
from scripts import build_opk  # noqa: E402


class VersionBridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.api = NS(API=NS(Event=Menu, Control=NS(packet=Packet)), pluginAPI=NS(plugin_path='plugin/app'),
                      infoAPI=NS(OlivOS_SVN_Compatible=190, OlivOS_SVN_OldCompatible=-1))
        plugin = {'namespace': 'OlivaDiceWebUI', 'source': {'is_opk': True}, 'model': object(),
                  'webui_config': [{'type': 'iframe', 'path': 'webui/olivadice.html'}]}
        self.proc = NS(plugin_models_dict={'OlivaDiceWebUI': plugin}, set_restart=Mock())
        self.proc.get_plugin_list = lambda: list(self.proc.plugin_models_dict)
        self.session = secrets.token_urlsafe(32)
        self.enterContext(patch.object(webui_bridge, '_pending_restart', None))
        self.fetch = self.enterContext(patch.object(self_update, '_fetch', side_effect=AssertionError('network')))
        self.packages = self.root / 'plugin' / 'app'
        self.packages.mkdir(parents=True)
        self.load('full')

    def load(self, mode):
        data = self.root / 'plugin' / 'data'
        data.mkdir(exist_ok=True)
        self.manager = config.ConfigManager(str(data), mode)
        self.addCleanup(self.manager.stop)
        self.manager.refresh()
        self.manager.refresh()
        self.ctx = Context(self.proc, str(self.root), str(data), self.api, config=self.manager, permission_mode=mode)
        self.enterContext(patch.multiple(main, _context=self.ctx, _target=(self.ctx, self.manager)))
        self.generation = self.manager.snapshot().generation
        self.assertFalse(self.manager.snapshot().enabled)
        self.filename = self.packages / (self_update._EDITION[mode][1] + '.opk')
        self.filename.write_bytes(opk(mode, VERSION))

    def call(self, payload, *, session=None, wait=True):
        event = Menu(payload)
        event.data.webui['session'] = session or self.session
        main.Event.menu(event, self.proc)
        if wait:
            self.assertTrue(webui_bridge._VERSION_SLOT.acquire(timeout=3))
            webui_bridge._VERSION_SLOT.release()
        self.assertEqual(len(event.replies), 1)
        return event.replies[0]

    def select(self, profile, tag, package):
        metadata, _ = release(profile, tag, package)
        self.fetch.side_effect = [metadata, package]
        return {'op': 'install', 'version': tag, 'target_profile': profile, 'confirm': True,
                'sha256': hashlib.sha256(package).hexdigest(), 'generation': self.generation}

    def ack(self, result, **kwargs):
        return self.call({'op': 'restart', 'receipt': result['receipt'], 'generation': self.generation,
                          'confirm': True}, **kwargs)

    def test_query_is_explicit_disabled_and_does_not_download(self):
        self.assertEqual(self.call({'op': 'status'})['state']['version'], VERSION)
        self.fetch.assert_not_called()
        metadata, _ = release('lite', OLD, b'data')
        self.fetch.side_effect = [b'[' + metadata + b']']
        result = self.call({'op': 'versions', 'page': 1})
        self.assertEqual(result['releases'][0]['direction'], 'rollback')
        self.assertEqual(self.fetch.call_count, 1)
        self.proc.set_restart.assert_not_called()
        with self.assertRaises(ToolError):
            self_update.cockpit_self_update(self.ctx, {'confirm': True, 'version': OLD})
        self.assertEqual(self.fetch.call_count, 1)

    def test_no_download_on_unconfirmed_stale_unknown_or_same_target(self):
        selected = self.select('full', VERSION, b'data')
        for change in ({'confirm': 1}, {'confirm': False}, {'version': '../bad'}, {'target_profile': 'other'},
                       {'generation': self.generation + 1}, {'url': 'https://invalid'}, {'sha256': None}):
            with self.subTest(change=change):
                self.assertFalse(self.call(selected | change)['ok'])
        self.assertEqual(self.call(selected), {'ok': True, 'updated': False})
        self.proc.plugin_models_dict.clear()
        self.assertEqual(self.call(selected | {'version': NEW})['error'], 'unavailable')
        self.fetch.assert_not_called()

    def test_activity_failure_does_not_break_version_response(self):
        self.fetch.side_effect = [b'[]']
        with patch.object(self.manager.activity, 'web', side_effect=SystemExit):
            result = self.call({'op': 'versions', 'page': 1})
        self.assertEqual(result, {'ok': True, 'page': 1, 'more': False, 'releases': []})

    def test_single_worker_refuses_parallel_jobs(self):
        entered, resume = threading.Event(), threading.Event()

        def fetch(*args):
            entered.set()
            resume.wait(3)
            return b'[]'

        self.fetch.side_effect = fetch
        first = Menu({'op': 'versions', 'page': 1})
        main.Event.menu(first, self.proc)
        try:
            self.assertTrue(entered.wait(1))
            self.assertEqual(self.call({'op': 'versions', 'page': 2}, wait=False)['error'], 'busy')
            self.assertTrue(self.call({'op': 'status'}, wait=False)['ok'])
        finally:
            resume.set()
            self.assertTrue(webui_bridge._VERSION_SLOT.acquire(timeout=4))
            webui_bridge._VERSION_SLOT.release()
        self.assertTrue(first.replies[0]['ok'])
        self.fetch.assert_called_once()

    @unittest.skipUnless(fs.updates_supported(), 'secure replacement unavailable')
    def test_switch_to_built_lite_then_restart_once_only_after_session_ack(self):
        full, lite = build_opk.build(self.root / 'out')
        for mode, path in (('full', full), ('lite', lite)):
            self_update._validate_opk(path.read_bytes(), self.ctx, self_update._EDITION[mode][0],
                                      VERSION, monotonic() + 5)
        result = self.call(self.select('lite', VERSION, lite.read_bytes()))
        self.assertTrue(result['updated'])
        self.assertEqual(result['profile'], 'lite')
        self.assertEqual(self.filename.read_bytes(), lite.read_bytes())
        self.assertEqual(list(self.packages.iterdir()), [self.filename])
        self.assertFalse(self.ack(result, session=secrets.token_urlsafe(32))['ok'])
        self.assertFalse(self.ack({'receipt': secrets.token_hex(16)})['ok'])
        self.proc.set_restart.assert_not_called()
        self.assertEqual(self.ack(result), {'ok': True, 'restart': 'requested'})
        self.assertFalse(self.ack(result)['ok'])
        self.proc.set_restart.assert_called_once_with()
        self.assertNotIn(result['receipt'], json.dumps(self.manager.activity.snapshot()))
        self.assertNotIn('receipt', self.call({'op': 'status'}))

    @unittest.skipUnless(fs.updates_supported(), 'secure replacement unavailable')
    def test_lite_rollback_to_full_refuses_changed_package_at_restart(self):
        self.filename.unlink()
        self.load('lite')
        data = opk('full', OLD)
        result = self.call(self.select('full', OLD, data))
        self.assertTrue(result['updated'])
        self.assertEqual(self.filename.read_bytes(), data)
        self.filename.write_bytes(opk('full', OLD, extra='changed.py'))
        self.assertEqual(self.ack(result)['error'], 'restart_failed')
        self.assertFalse(self.ack(result)['ok'])
        self.proc.set_restart.assert_not_called()

    @unittest.skipUnless(fs.updates_supported(), 'secure replacement unavailable')
    def test_upgrade_expired_receipt_and_failed_delivery_do_not_restart(self):
        for lost in (False, True):
            self.filename.write_bytes(opk('full', VERSION))
            selected = self.select('full', NEW, opk('full', NEW))
            if lost:
                with patch.object(Menu, 'send', return_value=False) as send:
                    main.Event.menu(Menu(selected), self.proc)
                    self.assertTrue(webui_bridge._VERSION_SLOT.acquire(timeout=3))
                    webui_bridge._VERSION_SLOT.release()
                    send.assert_called_once()
                    self.assertTrue(send.call_args.args[2]['updated'])
                self.assertIsNone(webui_bridge._pending_restart)
            else:
                result = self.call(selected)
                with patch.object(webui_bridge, 'monotonic', return_value=monotonic() + 31):
                    self.assertEqual(self.ack(result)['error'], 'rejected')
            self.proc.set_restart.assert_not_called()

    @unittest.skipUnless(fs.updates_supported(), 'secure replacement unavailable')
    def test_changed_release_or_revoked_guard_cannot_publish(self):
        original = self.filename.read_bytes()
        data = opk('full', NEW)
        selected = self.select('full', NEW, data)
        self.assertFalse(self.call(selected | {'sha256': '0' * 64})['ok'])
        self.fetch.assert_called_once()
        selected = self.select('full', NEW, data)
        stage = fs.preserve_permissions

        def revoke(*args):
            stage(*args)
            self.proc.plugin_models_dict.clear()

        with patch.object(fs, 'preserve_permissions', side_effect=revoke):
            self.assertFalse(self.call(selected)['ok'])
        self.assertEqual(self.filename.read_bytes(), original)
        self.proc.set_restart.assert_not_called()

    def test_undeclared_page_and_other_nested_members_rejected(self):
        for name in ('webui/index.html', 'webui/main.js', 'webui/INDEX.html', 'extra/index.html'):
            with self.subTest(name=name), self.assertRaises(ToolError):
                self_update._validate_opk(opk('lite', NEW, extra=name), self.ctx, 'OlivOS Cockpit Lite',
                                          NEW, monotonic() + 5)
