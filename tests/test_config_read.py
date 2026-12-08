"""配置缓存查询只使用精确已缓存键，不调用数据库或解码载荷。"""

import asyncio
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from OlivOSCockpit import config_read, fs, redaction
from OlivOSCockpit.config import Snapshot
from OlivOSCockpit.contracts import Context, ToolError


def get_hash(*data):
    return hashlib.sha1('-'.join(map(str, data)).encode()).hexdigest()


class ConfigReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        db = root / 'plugin/conf/UserConfAll.db'
        db.parent.mkdir(parents=True)
        db.write_bytes(b'not opened by this tool')
        self.cache = {}
        database = SimpleNamespace(cache=self.cache,
                                   get_config=lambda *a, **k: self.fail('must not read whole values'))
        self.policy = Snapshot(api_key='test', valid=True, enabled=True)
        manager = SimpleNamespace(snapshot=lambda: self.policy)
        api = SimpleNamespace(get_namespace_hash=get_hash, get_hash=get_hash)
        self.ctx = Context(SimpleNamespace(database=database), str(root), str(root / 'plugin/data'),
                           olivos=SimpleNamespace(userModule=SimpleNamespace(UserConfDB=api)),
                           config=manager)
        self.args = {'namespace': 'Demo', 'key': 'answer'}
        self.digest = get_hash(get_hash('Demo'), '--NONEED--', 'answer')

    def read(self, **changes):
        return config_read.cockpit_plugin_config_get(self.ctx, {**self.args, **changes})

    def test_only_returns_precise_cached_scalar_and_preserves_cache(self):
        for value in (None, False, 42, 1.25, 'hello'):
            with self.subTest(value=value):
                self.cache[self.digest] = value
                result = self.read()
                self.assertFalse(result.is_error)
                self.assertEqual(result.data['entry'], {'answer': value})
                self.assertTrue(result.data['value_available'])
                self.assertEqual(result.data['persistence'], 'unknown')
                self.assertEqual(result.data['source'], 'host_cache')
                self.assertIs(self.cache[self.digest], value)
        self.cache['unrelated'] = 'SECRET'
        self.assertNotIn('SECRET', json.dumps(self.read().data))

    def test_cache_miss_does_not_claim_missing_database_key(self):
        result = self.read()
        self.assertFalse(result.is_error)
        self.assertEqual(result.data['reason'], 'not_cached')
        self.assertFalse(result.data['cache_hit'])
        self.assertFalse(result.data['value_available'])
        self.assertNotIn('entry', result.data)

    def test_binary_and_oversized_values_never_copied_or_decoded(self):
        for value in (b'pickle payload', {'unsafe': 'object'}, 's' * (config_read.MAX_VALUE + 1),
                      '中' * config_read.MAX_VALUE, 1 << 1000, float('inf')):
            with self.subTest(kind=type(value)):
                self.cache[self.digest] = value
                result = self.read()
                self.assertTrue(result.data['cache_hit'])
                self.assertFalse(result.data['value_available'])
                self.assertNotIn('entry', result.data)

    def test_forbidden_namespace_scope_and_denied_database_path(self):
        for namespace in ('OlivOSCockpit', 'olivoscockpit', '.', '..', 'Demo/sub', 'Demo\\sub', 'Demo\x00'):
            with self.subTest(namespace=namespace), self.assertRaises(ToolError):
                self.read(namespace=namespace)
        with self.assertRaises(ToolError):
            self.read(scope='user')
        with self.assertRaises(ToolError):
            self.read(key='bad\x00key')
        with patch.object(fs, 'authorize_path', side_effect=ToolError('denied')):
            with self.assertRaises(ToolError):
                self.read()

    def test_symlinked_root_is_still_rejected(self):
        alias = Path(self.ctx.root) / 'alias'
        try:
            alias.symlink_to(self.ctx.root, target_is_directory=True)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.ctx = replace(self.ctx, root=str(alias))
        with self.assertRaises(ToolError):
            self.read()

    def test_lite_requires_read_permission_and_generation_rechecked(self):
        self.ctx = replace(self.ctx, permission_mode='lite')
        self.assertTrue(self.read().is_error)
        self.policy = replace(self.policy, lite_real_account_read=True)
        self.assertFalse(self.read().is_error)
        with patch.object(config_read.host, 'unchanged', return_value=False):
            self.assertTrue(self.read().is_error)

    def test_host_helpers_fail_safely_and_cancellation_propagates(self):
        def boom(*args):
            raise SystemExit('secret')
        self.ctx.olivos.userModule.UserConfDB.get_hash = boom
        self.assertTrue(self.read().is_error)
        def cancel(*args):
            raise asyncio.CancelledError
        self.ctx.olivos.userModule.UserConfDB.get_hash = cancel
        with self.assertRaises(asyncio.CancelledError):
            self.read()

    def test_original_key_reaches_the_final_redaction_boundary(self):
        self.cache[get_hash(get_hash('Demo'), '--NONEED--', 'password')] = 'PLUGIN-SECRET'
        result = self.read(key='password')
        self.assertEqual(result.data['entry'], {'password': 'PLUGIN-SECRET'})
        cleaned = redaction.Cleaner().value(result.data)
        self.assertEqual(cleaned['entry'], {'password': '[REDACTED]'})
        self.assertEqual(self.cache[get_hash(get_hash('Demo'), '--NONEED--', 'password')], 'PLUGIN-SECRET')

    def test_native_dict_cache_required(self):
        class Surprise(dict):
            def get(self, *args):
                raise AssertionError('not called')
        self.ctx.proc.database.cache = Surprise()
        self.assertTrue(self.read().is_error)


if __name__ == '__main__':
    unittest.main()
