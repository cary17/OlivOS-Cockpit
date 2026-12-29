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
                'bot': SimpleNamespace(hash='bot', platform={'sdk': 'onebot', 'platform': 'qq', 'model': 'napcat'})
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

    def test_support_matching_requires_one_entry_and_platform_event_callback(self):
        self.package('Demo')
        self.runtime(support=[{'sdk': 'onebot', 'platform': 'wrong', 'model': 'wrong'},
                              {'sdk': 'wrong', 'platform': 'qq', 'model': 'default'}])
        route = self.diagnose(bot_hash='bot').data['route']
        self.assertFalse(route['match'])
        self.assertEqual(route['matched_fields'], ['platform', 'model'])
        self.assertFalse(route['execution_confirmed'])
        self.assertEqual(route['call_order'], ['Earlier', 'Demo'])
        self.assertEqual(route['target_position'], 1)
        self.models['Demo']['support'] = [{'sdk': 'onebot', 'platform': 'qq', 'model': 'default'}]
        self.assertTrue(self.diagnose(bot_hash='bot').data['route']['match'])
        self.models['Demo']['support'] = [{'sdk': 'onebot', 'platform': 'qq', 'model': 'v12'}]
        self.assertFalse(self.diagnose(bot_hash='bot').data['route']['match'])
        self.models['Demo']['support'] = [{'sdk': 'all'}]
        self.assertIsNone(self.diagnose(bot_hash='bot').data['route']['match'])
        # OneBot 原生事件固定 model='default'；配置账号 napcat 时按 default 判断，
        # 不把配置 model 当作事件 model。
        self.models['Demo']['support'] = [{'sdk': 'onebot', 'platform': 'qq', 'model': 'napcat'}]
        self.assertFalse(self.diagnose(bot_hash='bot').data['route']['match'])
        self.models['Demo']['support'] = [{'sdk': 'onebot', 'platform': 'qq', 'model': 'default'}]
        self.assertTrue(self.diagnose(bot_hash='bot').data['route']['match'])
        self.proc.Proc_data['bot_info_dict']['unknown'] = SimpleNamespace(
            hash='unknown', platform={'sdk': 'custom_sdk', 'platform': 'custom', 'model': 'm'})
        self.models['Demo']['support'] = [{'sdk': 'custom_sdk', 'platform': 'custom', 'model': 'm'}]
        self.assertIsNone(self.diagnose(bot_hash='unknown').data['route']['match'])
        self.assertIn('unknown', self.diagnose(bot_hash='unknown').data['route']['reason'])
        class PlatformEvent:
            @staticmethod
            def platform_event(*args):
                raise AssertionError('Diagnostic must not execute callbacks')
        self.models['Demo']['model'].main.Event = PlatformEvent
        self.assertIn('platform_event', self.diagnose().data['declared_callbacks'])

    def test_qqguildv2_support_accepts_configured_model_for_default_event(self):
        self.package('Demo')
        self.runtime(support=[{'sdk': 'qqGuildv2_link', 'platform': 'qqGuild', 'model': 'default'}])
        self.proc.Proc_data['bot_info_dict']['qg'] = SimpleNamespace(
            hash='qg', platform={'sdk': 'qqGuildv2_link', 'platform': 'qqGuild', 'model': 'public'})
        route = self.diagnose(bot_hash='qg').data['route']
        self.assertTrue(route['match'])
        self.models['Demo']['support'] = [{'sdk': 'qqGuildv2_link', 'platform': 'qqGuild', 'model': 'public'}]
        self.assertTrue(self.diagnose(bot_hash='qg').data['route']['match'])
        self.models['Demo']['support'] = [{'sdk': 'qqGuildv2_link', 'platform': 'qqGuild', 'model': 'private'}]
        self.assertFalse(self.diagnose(bot_hash='qg').data['route']['match'])

    def test_disabled_account_reported_without_inventing_state(self):
        self.package('Demo')
        self.runtime(support=[{'sdk': 'onebot', 'platform': 'qq', 'model': 'default'}])
        self.assertIsNone(self.diagnose(bot_hash='bot').data['route']['disabled_for_account'])
        self.proc.plugin_disabled_accounts = {'Demo': {'bot'}, 'Other': set()}
        route = self.diagnose(bot_hash='bot').data['route']
        self.assertTrue(route['disabled_for_account'])
        self.assertIn('menu', route['disabled_note'])
        self.proc.plugin_disabled_accounts = {'Demo': {'other-bot'}}
        self.assertFalse(self.diagnose(bot_hash='bot').data['route']['disabled_for_account'])
        for bad in ('bad', {'Demo': 'bad'}, {'Demo': {1}}, {'Demo': [None] * 501}):
            self.proc.plugin_disabled_accounts = bad
            self.assertIsNone(self.diagnose(bot_hash='bot').data['route']['disabled_for_account'])
            self.assertIn('unavailable', self.diagnose(bot_hash='bot').data['route']['disabled_note'])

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

    def test_init_health_requires_trusted_failure_flag(self):
        self.package('Demo')
        for value, expected in ((True, 'failed'), (False, 'unknown'), (1, 'unknown'),
                                ('true', 'unknown'), (None, 'unknown')):
            with self.subTest(value=value):
                self.runtime(schedule_init_failed=value)
                result = self.diagnose().data
                self.assertEqual(result['init_health'], expected)
                if expected == 'failed':
                    self.assertIn('init_after', result['health_note'])
        self.models['Demo'] = object()
        self.assertEqual(self.diagnose().data['init_health'], 'unknown')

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

    def shadowed(self, *entries, missing=False, source=True):
        self.models.setdefault('Demo', {'namespace': 'Demo'})
        if source:
            self.models['Demo']['source'] = {'is_opk': False, 'path': 'Two/Demo'}
        if not missing:
            self.proc.plugin_shadowed_list = list(entries)
        return self.diagnose().data['loader_selection']

    def test_loader_selection_reports_shadowed_and_elected_sources(self):
        self.package('One/Demo')
        self.package('Two/Demo')
        result = self.shadowed(
            {'is_opk': False, 'path': 'One/Demo', 'namespace': 'Demo'},
            {'is_opk': True, 'path': 'Other/Ns', 'namespace': 'Other'},
            'garbage', {'is_opk': False, 'path': '../outside', 'namespace': 'Demo'},
            {'is_opk': False, 'path': '/etc/passwd', 'namespace': 'Demo'},
            {'is_opk': False, 'path': '', 'namespace': 'Demo'})
        self.assertTrue(result['supported'])
        # 落选包只报同 namespace 且能通过包根路径校验的条目；畸形与越界不透传。
        self.assertEqual(result['shadowed'],
                         [{'is_opk': False, 'path': 'One/Demo'}])
        self.assertEqual(result['elected_source'], {'is_opk': False, 'path': 'Two/Demo'})
        # 畸形条目被拒绝后视图不完整，响应按截断报告而不是当作无重复。
        self.assertTrue(result['truncated'])
        self.assertTrue(self.diagnose().truncated)
        # 宿主输入未变异。
        self.assertEqual(self.proc.plugin_shadowed_list[2], 'garbage')
        self.assertEqual(self.proc.plugin_shadowed_list[3]['path'], '../outside')

    def test_loader_selection_without_host_field_is_not_reported_as_clean(self):
        result = self.shadowed(missing=True)
        self.assertFalse(result['supported'])
        self.assertEqual(result['shadowed'], [])
        self.assertIn('reason', result)
        # 形状异常的值也不当能力支持处理。
        self.proc.plugin_shadowed_list = 'legacy'
        result = self.shadowed(missing=True)
        self.assertFalse(result['supported'])
        del self.proc.plugin_shadowed_list
        self.assertFalse(self.shadowed(missing=True)['supported'])

    def test_loader_selection_malformed_and_absent_sources_mark_incomplete(self):
        # 无已加载 source 或拒绝路径把视图标为不完整，不当作无重复。
        result = self.shadowed(missing=False, source=False)
        self.assertTrue(result['truncated'])
        self.assertIsNone(result['elected_source'])
        self.package('One/Demo')
        result = self.shadowed({'is_opk': False, 'path': '../outside', 'namespace': 'Demo'},
                               {'is_opk': False, 'path': 'One/Demo', 'namespace': 'Demo'})
        self.assertTrue(result['truncated'])
        self.assertEqual(result['shadowed'], [{'is_opk': False, 'path': 'One/Demo'}])
        self.assertTrue(self.diagnose().truncated)

    def test_loader_selection_truncates_overbudget_entries(self):
        from OlivOSCockpit import plugin_diagnostics as diag
        entries = [{'is_opk': False, 'path': f'G{n}/Demo', 'namespace': 'Demo'}
                   for n in range(diag._MAX_SHADOWED + 8)]
        result = self.shadowed(*entries)
        self.assertTrue(result['truncated'])
        self.assertEqual(len(result['shadowed']), diag._MAX_SHADOWED)
        clean = self.shadowed(*entries[:diag._MAX_SHADOWED])
        self.assertFalse(clean['truncated'])
        self.assertFalse(self.diagnose().truncated)

    def scoped(self, denied_paths):
        class Snap:
            def __init__(self):
                self.denied_paths = denied_paths; self.valid = True; self.generation = 1
            def allows(self, permission, mode):
                return permission == 'real_account_read'
        class Manager:
            def snapshot(self): return Snap()
        return replace(self.ctx, config=Manager())

    def test_loader_selection_denied_package_root_fails_closed(self):
        self.package('Demo')
        # 包根被 privacy.denied_paths 覆盖时整个诊断 fail-closed，不回退部分结果。
        with self.assertRaisesRegex(ToolError, 'not accessible'):
            plugin_diagnostics.cockpit_plugin_diagnose(
                self.scoped(('plugin/app',)), {'namespace': 'Demo'})

    def test_loader_selection_denied_leaf_and_subdirectory_is_hidden(self):
        self.package('One/Demo')
        self.package('Two/Demo')
        entries = ({'is_opk': False, 'path': 'One/Demo', 'namespace': 'Demo'},
                   {'is_opk': False, 'path': 'Two/Demo', 'namespace': 'Demo'})
        self.proc.plugin_shadowed_list = list(entries)
        self.models.setdefault('Demo', {'namespace': 'Demo'})
        self.models['Demo']['source'] = {'is_opk': False, 'path': 'Two/Demo'}
        # 子目录 deny 隐藏该来源，另一来源仍可见；视图标为不完整。
        outcome = plugin_diagnostics.cockpit_plugin_diagnose(
            self.scoped(('plugin/app/Two',)), {'namespace': 'Demo'})
        selection = outcome.data['loader_selection']
        self.assertTrue(outcome.truncated)
        self.assertTrue(selection['supported'])
        self.assertEqual(selection['shadowed'], [{'is_opk': False, 'path': 'One/Demo'}])
        self.assertIsNone(selection['elected_source'])
        # 未加 deny 时两个来源都可见。
        clean = self.shadowed(*entries)
        self.assertFalse(clean['truncated'])
        self.assertEqual(clean['elected_source'], {'is_opk': False, 'path': 'Two/Demo'})


if __name__ == '__main__':
    unittest.main()
