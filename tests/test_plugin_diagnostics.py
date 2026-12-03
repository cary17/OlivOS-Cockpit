"""隔离的插件发现与加载诊断，不导入待测源码或启动宿主。"""

import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import files, plugin_diagnostics
from OlivOSCockpit.contracts import Context, ToolError


class PluginDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.app = self.root / 'plugin' / 'app'
        self.app.mkdir(parents=True)
        self.models = {}
        self.proc = SimpleNamespace(
            get_plugin_list=lambda: list(self.models), plugin_models_dict=self.models,
            plugin_models_call_list=['Earlier', 'Demo'],
            Proc_data={'bot_info_dict': {
                'bot': SimpleNamespace(hash='bot', platform={'sdk': 'onebot', 'platform': 'qq', 'model': 'v11'})
            }},
        )
        self.ctx = Context(self.proc, str(self.root), str(self.root / 'plugin' / 'data'),
                           olivos=SimpleNamespace(
                               pluginAPI=SimpleNamespace(plugin_path='./plugin/app'),
                               infoAPI=SimpleNamespace(OlivOS_SVN_Compatible=190,
                                                       OlivOS_SVN_OldCompatible=-1,
                                                       OlivOS_compatible_svn_default=0)))

    def package(self, path, **fields):
        target = self.app / path
        target.mkdir(parents=True, exist_ok=True)
        manifest = {'namespace': 'Demo', 'name': 'Demo', 'version': '2.0', 'priority': 100,
                    'support': [{'sdk': 'all', 'platform': 'all', 'model': 'all'}], **fields}
        (target / 'app.json').write_text(json.dumps(manifest), encoding='utf-8')
        return target

    def runtime(self, **fields):
        class Event:
            @staticmethod
            def group_message(*args):
                raise AssertionError('Diagnostic must not execute callbacks')
        self.models['Demo'] = {
            'namespace': 'Demo', 'name': 'Demo', 'version': '1.0', 'priority': 100,
            'support': [{'sdk': 'all', 'platform': 'all', 'model': 'all'}],
            'message_mode': 'olivos_para',
            'model': SimpleNamespace(main=SimpleNamespace(Event=Event)), **fields,
        }

    def diagnose(self, **args):
        return plugin_diagnostics.cockpit_plugin_diagnose(self.ctx, {'namespace': 'Demo', **args})

    def test_nested_discovery_metadata_and_version_comparison(self):
        target = self.package('Group/Demo', menu_config=[{'title': 'Settings', 'event': 'settings'}],
                              webui_config=[{'title': 'UI', 'type': 'iframe', 'path': 'webui/index.html'}])
        (target / '__init__.py').write_text("raise RuntimeError('do not import')", encoding='utf-8')
        self.runtime()
        result = self.diagnose().data
        self.assertTrue(result['loaded'])
        self.assertFalse(result['version_match'])
        self.assertEqual(result['init_health'], 'unknown')
        self.assertEqual(result['declared_callbacks'], ['group_message'])
        self.assertTrue(result['installed']['scan_complete'])
        package = result['installed']['packages'][0]
        self.assertEqual(package['package_path'], 'Group/Demo')
        self.assertEqual(package['manifest']['menu_config'][0]['event'], 'settings')
        exact = files.cockpit_meta(self.ctx, {'package_path': package['package_path']}).data
        self.assertEqual(exact['manifest']['version'], '2.0')
        self.assertEqual(files.cockpit_meta(self.ctx, {'namespace': 'Demo'}).data, exact)

    def test_support_matching_preserves_host_accumulation_across_rules(self):
        self.package('Demo')
        self.runtime(support=[{'sdk': 'onebot', 'platform': 'wrong', 'model': 'wrong'},
                              {'sdk': 'wrong', 'platform': 'qq', 'model': 'v11'}])
        route = self.diagnose(bot_hash='bot').data['route']
        self.assertTrue(route['match'])
        self.assertFalse(route['execution_confirmed'])
        self.assertEqual(route['call_order'], ['Earlier', 'Demo'])
        self.assertEqual(route['target_position'], 1)
        self.models['Demo']['support'] = [{'sdk': 'onebot', 'platform': 'qq', 'model': 'v12'}]
        self.assertFalse(self.diagnose(bot_hash='bot').data['route']['match'])
        self.models['Demo']['support'] = [{'sdk': 'all'}]
        self.assertIsNone(self.diagnose(bot_hash='bot').data['route']['match'])

    def test_compatibility_uses_host_thresholds_including_old_boundary(self):
        for value, expected in ((190, 'accepted'), (999, 'accepted'), (0, 'warning'),
                                (-1, 'warning'), (-2, 'rejected'), ('190', 'unknown')):
            with self.subTest(value=value):
                self.package('Demo', compatible_svn=value)
                self.assertEqual(self.diagnose().data['compatibility'][0]['decision'], expected)

    def test_duplicate_namespaces_across_groups_and_runtime_registration_not_health(self):
        self.package('One/Demo')
        self.package('Two/Demo')
        self.runtime()
        result = self.diagnose().data
        self.assertTrue(result['duplicate_namespace'])
        self.assertIsNone(result['version_match'])
        self.assertTrue(result['loaded'])
        self.assertEqual(result['init_health'], 'unknown')
        with self.assertRaisesRegex(ToolError, 'Multiple packages'):
            files.cockpit_meta(self.ctx, {'namespace': 'Demo'})

    def test_global_entry_budget_does_not_claim_unique_or_absent(self):
        self.package('One', namespace='One')
        self.package('Two', namespace='Two')
        with patch.object(files, 'MAX_ENTRIES', 3):
            outcome = self.diagnose()
            self.assertTrue(outcome.truncated)
            self.assertFalse(outcome.data['installed']['scan_complete'])
            self.assertIsNone(outcome.data['duplicate_namespace'])
            with self.assertRaisesRegex(ToolError, 'uniqueness is unknown'):
                files.cockpit_meta(self.ctx, {'namespace': 'Demo'})

    def test_depth_budget_and_hidden_groups(self):
        self.package('/'.join(['group'] * 11), namespace='Deep')
        self.package('.hidden/Demo')
        outcome = files.cockpit_plugins(self.ctx, {})
        self.assertTrue(outcome.truncated)
        self.assertEqual(outcome.data['plugins'], [])

    def test_manifest_projection_drops_unknown_and_overbudget_declarations(self):
        self.package('Demo', message_mode='olivos_para',
                     menu_config=[{'title': 'Settings', 'event': 'settings', 'secret': 'do not expose'}],
                     webui_config=[{'title': 'Too long', 'path': 'x' * 1025}],
                     support=[{'sdk': 'all', 'platform': 'all', 'model': 'all'}] * 65)
        data = files.cockpit_meta(self.ctx, {'filename': 'Demo'}).data['manifest']
        self.assertEqual(data['message_mode'], 'olivos_para')
        self.assertNotIn('secret', data['menu_config'][0])
        self.assertNotIn('webui_config', data)
        self.assertNotIn('support', data)

    def test_path_traversal_and_multiple_selectors_rejected(self):
        self.package('Demo')
        for args in ({'package_path': '../Demo'}, {'package_path': '/Demo'},
                     {'package_path': 'Group\\Demo'},
                     {'package_path': 'Demo', 'filename': 'Demo'}, {'filename': 'Group/Demo'}):
            with self.subTest(args=args), self.assertRaises(ToolError):
                files.cockpit_meta(self.ctx, args)

    def test_lite_permission_and_unavailable_runtime(self):
        self.package('Demo')
        denied = plugin_diagnostics.cockpit_plugin_diagnose(
            replace(self.ctx, permission_mode='lite'), {'namespace': 'Demo'})
        self.assertTrue(denied.is_error)
        result = plugin_diagnostics.cockpit_plugin_diagnose(
            replace(self.ctx, proc=None), {'namespace': 'Demo'}).data
        self.assertIsNone(result['loaded'])
        self.assertIsNone(result['declared_callbacks'])

    def test_missing_account_fails_without_invoking_any_plugin(self):
        self.package('Demo')
        with self.assertRaisesRegex(ToolError, 'account was not found'):
            self.diagnose(bot_hash='missing')


if __name__ == '__main__':
    unittest.main()
