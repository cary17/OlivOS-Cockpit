"""发布版本、晋升门禁和撤版边界；GitHub API 使用替身。"""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
_spec = importlib.util.spec_from_file_location('release_workflow', ROOT / 'scripts' / 'release.py')
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

VERSION = 'v0.1.0'
COMMIT = 'a' * 40
REPO = 'example/cockpit'
SOURCES = {
    'OlivOSCockpit/app.json': b'{\r\n    "version": "v0.1.0",\r\n    "svn": 2\r\n}\r\n',
    'OlivOSCockpit/contracts.py': b"VERSION = 'v0.1.0'\n",
    'skills/olivos-cockpit/SKILL.md': b'---\nmetadata:\n  version: v0.1.0\n---\nv0.1.0\n',
}


def version_sources(root):
    for relative, data in SOURCES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def row(tag, published='2026-11-01T00:00:00Z', *, draft=False, ident=1):
    return {'id': ident, 'tag_name': tag, 'draft': draft, 'published_at': published,
            'target_commitish': COMMIT}


class ReleaseTests(unittest.TestCase):
    def test_previous_release_uses_publication_time_and_includes_prereleases(self):
        rows = [row('v0.1.0', ident=1),
                row('v0.2.0-beta.1', '2026-11-02T00:00:00Z', ident=2),
                row('v0.3.0', '2026-11-03T00:00:00Z', draft=True, ident=3),
                row(VERSION, '2026-11-04T00:00:00Z', ident=4)]
        self.assertEqual(release.previous_release(rows, VERSION)['tag_name'], 'v0.2.0-beta.1')
        self.assertIsNone(release.previous_release([row(VERSION)], VERSION))

    def test_notes_only_include_explicit_plugin_and_skill_features(self):
        body = release.render_notes([
            'feat(plugin): 支持数据续读', 'fix(plugin): 修复游标校验',
            'perf(plugin): 减少日志扫描', 'feat(skill): 增加排障路由',
            'fix(skill): 修正权限提示', 'perf(skill): 精简工具指引',
            'feat(plugin)!: 调整终端输入契约', 'feat(api): 错误 scope',
            'fix(ui): 错误 scope', 'feat: 无 scope 功能', 'fix: 无 scope 修复',
            'docs(plugin): 更新插件说明', 'docs(skill): 更新 skill 说明',
            'chore(plugin): 插件维护', 'chore(skill): skill 维护',
            'ci(plugin): 更新 Actions', 'build(plugin): 调整构建',
            'test(plugin): 补充回归', 'release(plugin): v0.2.0',
            'license(plugin): 调整许可', 'refactor(plugin): 拆分 helper',
            'style(plugin): 格式调整', '版本整理', '修正账号选择',
            'feat(plugin): 支持数据续读',
        ])
        self.assertIn('**新增**\n\n- 支持数据续读\n- 增加排障路由\n- 调整终端输入契约', body)
        self.assertIn('**优化**\n\n- 减少日志扫描\n- 精简工具指引', body)
        self.assertIn('**修复**\n\n- 修复游标校验\n- 修正权限提示', body)
        self.assertEqual(body.count('支持数据续读'), 1)
        for excluded in ('错误 scope', '无 scope', '更新插件说明', '更新 skill 说明',
                         '插件维护', 'skill 维护', 'Actions', '调整构建', '补充回归',
                         'v0.2.0', '调整许可', '拆分 helper', '格式调整',
                         '版本整理', '修正账号选择'):
            self.assertNotIn(excluded, body)
        self.assertEqual(release.render_notes([]), '')

    def test_first_release_describes_features_without_commit_dump(self):
        with patch.object(release, 'releases', return_value=[]), patch.object(release, 'git') as git:
            self.assertEqual(release.notes(REPO, VERSION, COMMIT), release.FIRST_RELEASE)
            git.assert_not_called()

    def test_deleted_release_tag_does_not_hide_its_changes_from_next_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args):
                return subprocess.check_output(
                    ['git', '-C', str(root), *args], text=True, encoding='utf-8').strip()
            git('init', '--quiet')
            git('config', 'user.name', 'Release Test')
            git('config', 'user.email', 'release@example.invalid')
            git('commit', '--quiet', '--allow-empty', '-m', 'feat(plugin): 首次功能')
            git('tag', 'v0.0.1')
            git('commit', '--quiet', '--allow-empty', '-m', 'feat(plugin): 撤回版本里的新功能')
            git('tag', 'v0.0.2')  # Release 已撤回，tag 仍保留。
            git('commit', '--quiet', '--allow-empty', '-m', 'fix(plugin): 后续修复')
            with patch.object(release, 'ROOT', root), patch.object(
                    release, 'releases', return_value=[row('v0.0.1'), row('v9.0.0', draft=True)]):
                head = git('rev-parse', 'HEAD')
                body = release.notes(REPO, VERSION, head)
            self.assertIn('撤回版本里的新功能', body)
            self.assertIn('后续修复', body)
            self.assertNotIn('首次功能', body)

    def test_automatic_version_uses_testing_version_and_changes_since_that_version(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'ROOT', Path(directory) / 'work'):
            release.ROOT.mkdir()
            root = release.ROOT
            git = release.git
            git('init', '--quiet')
            git('config', 'user.name', 'Release Test')
            git('config', 'user.email', 'release@example.invalid')
            version_sources(root)
            current = 'v0.8.1'
            for relative, data in SOURCES.items():
                (root / relative).write_bytes(data.replace(VERSION.encode(), current.encode(), 1))
            git('add', '.')
            git('commit', '--quiet', '-m', 'chore(release): v0.8.1')
            git('tag', 'v0.8.0')
            baseline_head = git('rev-parse', 'HEAD')
            git('commit', '--quiet', '--allow-empty', '-m', 'ci: 仅内部维护')
            none_head = git('rev-parse', 'HEAD')
            with patch.object(release, 'releases', return_value=[row('v0.8.0')]):
                self.assertEqual(release.next_release_version(REPO, none_head), None)
            git('commit', '--quiet', '--allow-empty', '-m', 'fix(plugin): 适配宿主更新')
            fix_head = git('rev-parse', 'HEAD')
            with patch.object(release, 'releases', return_value=[row('v0.8.0')]):
                self.assertEqual(release.next_release_version(REPO, fix_head), 'v0.8.2')
            git('commit', '--quiet', '--allow-empty', '-m', 'feat(plugin): 新功能')
            feat_head = git('rev-parse', 'HEAD')
            self.assertEqual(release.next_release_version(REPO, feat_head), 'v0.9.0')
            git('commit', '--quiet', '--allow-empty', '-m', 'chore(release)!: 升级主版本')
            major_head = git('rev-parse', 'HEAD')
            self.assertEqual(release.next_release_version(REPO, major_head), 'v1.0.0')
            with patch.object(release, 'release_version', return_value='v0.9.0-beta.1'):
                with self.assertRaisesRegex(ValueError, 'manual release flow'):
                    release.next_release_version(REPO, baseline_head)

    def test_notes_fail_with_recovery_guidance_for_invalid_previous_tag(self):
        with patch.object(release, 'releases', return_value=[row('v0.0.1')]), patch.object(
                release, 'git', side_effect=subprocess.CalledProcessError(1, 'git')) as git, patch.object(
                release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as git_run:
            with self.assertRaisesRegex(ValueError, r"v0\.0\.1.*restore"):
                release.notes(REPO, VERSION, COMMIT)
            git_run.assert_not_called()
            git.side_effect = None
            git.return_value = 'b' * 40
            with self.assertRaisesRegex(ValueError, r"v0\.0\.1.*ancestor.*history"):
                release.notes(REPO, VERSION, COMMIT)
            self.assertEqual(git.call_count, 2)  # 两次都未进入 git log。

    def test_automatic_version_uses_explicit_feature_and_fix_subjects(self):
        cases = (
            (['fix(skill): 修复'], 'v0.5.4'),
            (['fix(plugin): 修复', 'feat(skill)!: 删除旧功能'], 'v0.6.0'),
            (['feat(plugin): 功能', 'chore(release)!: 显式升级主版本'], 'v1.0.0'),
            (['perf(plugin): 优化', 'fix(ci): 修复', 'chore(release): v0.5.3'], None),
        )
        with patch.object(release, 'release_version', return_value='v0.5.3'), patch.object(
                release, 'version_baseline', return_value=COMMIT) as baseline, patch.object(
                release, 'subjects_since') as subjects:
            for titles, version in cases:
                with self.subTest(titles=titles):
                    subjects.return_value = titles
                    self.assertEqual(release.next_release_version(REPO, COMMIT), version)
            baseline.assert_called_with('v0.5.3', COMMIT)
            subjects.assert_called_with(COMMIT, COMMIT)
        with patch.object(release, 'release_version', return_value='v0.5.3-beta.1'), self.assertRaisesRegex(
                ValueError, 'manual release flow'):
            release.next_release_version(REPO, COMMIT)

    def test_testing_ci_must_be_successful_manual_dispatch_of_exact_commit(self):
        good = {'head_sha': COMMIT, 'head_branch': 'testing', 'event': 'workflow_dispatch',
                'status': 'completed', 'conclusion': 'success', 'head_repository': {'full_name': REPO}}
        with patch.object(release, 'api', return_value={'workflow_runs': [good]}) as api:
            release.require_testing_ci(REPO, COMMIT)
            api.assert_called_once_with(f'repos/{REPO}/actions/workflows/test.yml/runs?'
                                        f'head_sha={COMMIT}&branch=testing&per_page=10')
            api.return_value = {'workflow_runs': [dict(good, event='push'), good]}
            release.require_testing_ci(REPO, COMMIT)
            api.return_value = {'workflow_runs': [dict(good, event='push')]}
            with self.assertRaisesRegex(ValueError, COMMIT):
                release.require_testing_ci(REPO, COMMIT)
            for key, value in [('head_sha', 'b' * 40), ('head_branch', 'main'), ('status', 'in_progress'),
                               ('conclusion', 'failure'), ('head_repository', None)]:
                with self.subTest(key=key):
                    api.return_value = {'workflow_runs': [dict(good, **{key: value}), good]}
                    with self.assertRaisesRegex(ValueError, COMMIT):
                        release.require_testing_ci(REPO, COMMIT)

    def test_version_key_orders_stable_and_prerelease_versions(self):
        ordered = ['v0.8.0', 'v0.9.0-alpha', 'v0.9.0-alpha.1', 'v0.9.0-beta.1', 'v0.9.0']
        keys = [release.version_key(version) for version in ordered]
        self.assertEqual(sorted(keys), keys)
        self.assertEqual(len(set(keys)), len(keys))
        for invalid in ('0.9.0', 'V0.9.0', 'v01.2.3', 'v1.2.3-', 'v1.2.3.4'):
            with self.assertRaises(ValueError):
                release.version_key(invalid)

    def test_manual_bump_uses_explicit_version_and_keeps_same_version_as_noop(self):
        with patch.object(release, 'git', return_value=COMMIT), patch.object(
                release, 'release_version', return_value='v0.8.0'), patch.object(
                release, 'next_release_version') as auto, patch.object(
                release, 'create_version_commit', return_value='c' * 40) as create, patch.object(
                release, 'push_testing') as push:
            self.assertEqual(release.bump(REPO, 'v0.9.0-beta.1'), 'v0.9.0-beta.1')
            auto.assert_not_called()
            create.assert_called_once_with(COMMIT, 'v0.9.0-beta.1')
            push.assert_called_once_with(COMMIT, 'c' * 40)
            create.reset_mock(); push.reset_mock()
            self.assertIsNone(release.bump(REPO, 'v0.8.0'))
            create.assert_not_called(); push.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'non-increasing'):
                release.bump(REPO, 'v0.7.9')
            with self.assertRaisesRegex(ValueError, 'Invalid release version'):
                release.bump(REPO, '0.9.0')
            create.assert_not_called(); push.assert_not_called()
            create.reset_mock(); push.reset_mock()
            auto.return_value = 'v0.9.0'
            self.assertEqual(release.bump(REPO), 'v0.9.0')
            auto.assert_called_once_with(REPO, COMMIT)
            create.assert_called_once_with(COMMIT, 'v0.9.0')
            push.assert_called_once_with(COMMIT, 'c' * 40)
            create.reset_mock(); push.reset_mock()
            auto.reset_mock()
            auto.return_value = 'v0.8.0'
            self.assertIsNone(release.bump(REPO))
            create.assert_not_called(); push.assert_not_called()

    def test_promotion_accepts_manual_non_auto_version_child(self):
        before = 'b' * 40
        with patch.object(release, 'git', side_effect=[COMMIT, before]), patch.object(
                release, 'next_release_version', side_effect=ValueError('manual flow')), patch.object(
                release, 'release_version', return_value='v0.9.0-rc.1'), patch.object(
                release, 'version_only_parent', return_value=COMMIT), patch.object(
                release, 'releases', return_value=[row('v0.8.0')]), patch.object(
                release, 'require_testing_ci') as ci:
            self.assertEqual(release.verify_promotion(REPO, before), 'v0.9.0-rc.1')
            ci.assert_called_once_with(REPO, COMMIT)

    def test_promotion_verifies_candidate_and_requires_matching_bumped_version(self):
        before = 'b' * 40
        with patch.object(release, 'git', side_effect=[COMMIT, before]) as git, patch.object(
                release, 'next_release_version', return_value=None) as next_version, patch.object(
                release, 'release_version', return_value='v0.1.0'), patch.object(
                release, 'version_only_parent', return_value=None) as parent, patch.object(
                release, 'require_testing_ci', side_effect=ValueError('no green CI')) as ci:
            self.assertIsNone(release.verify_promotion(REPO, before))
            parent.assert_called_once_with(COMMIT, 'v0.1.0')
            ci.assert_not_called()
            git.side_effect = [COMMIT, 'c' * 40]
            next_version.return_value = 'v0.1.1'
            with self.assertRaisesRegex(ValueError, 'fast-forward'):
                release.verify_promotion(REPO, before)
            for current in ('v0.1.0', 'v0.2.0'):
                with patch.object(release, 'git', side_effect=[COMMIT, before]), patch.object(
                        release, 'release_version', return_value=current), patch.object(
                        release, 'version_only_parent', return_value=None) as parent:
                    with self.assertRaisesRegex(ValueError, 'bump on testing'):
                        release.verify_promotion(REPO, before)
                    parent.assert_called_once_with(COMMIT, current)
            ci.side_effect = None
            with patch.object(release, 'git', side_effect=[COMMIT, before]), patch.object(
                    release, 'release_version', return_value='v0.1.1'), patch.object(
                    release, 'version_only_parent', return_value=None):
                self.assertEqual(release.verify_promotion(REPO, before), 'v0.1.1')
                ci.assert_called_once_with(REPO, COMMIT)

    def test_version_only_child_resolves_tested_parent_and_rejects_forgery(self):
        version = 'v0.1.1'
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'ROOT', Path(directory) / 'work'), patch.object(
                release, 'releases', return_value=[row(VERSION)]), patch.object(
                release, 'require_testing_ci') as ci:
            release.ROOT.mkdir()
            origin = Path(directory) / 'origin.git'
            git = release.git
            git('init', '--quiet', '--initial-branch=testing')
            git('init', '--quiet', '--bare', '--initial-branch=testing', str(origin))
            git('config', 'user.name', 'Release Test')
            git('config', 'user.email', 'release@example.invalid')
            git('config', 'core.autocrlf', 'false')
            version_sources(release.ROOT)
            git('add', '.')
            git('commit', '--quiet', '-m', 'old release')
            before = git('rev-parse', 'HEAD')
            git('tag', VERSION)
            git('commit', '--quiet', '--allow-empty', '-m', 'fix(plugin): test release')
            commit = git('rev-parse', 'HEAD')
            git('remote', 'add', 'origin', str(origin))
            git('push', '--quiet', 'origin', 'testing')

            for _ in range(2):
                git('checkout', '--quiet', '--detach', commit)
                self.assertEqual(release.bump(REPO), version)
                self.assertEqual(git('rev-parse', 'HEAD^'), commit)
                self.assertEqual(git('status', '--porcelain'), '')
                for relative, data in SOURCES.items():
                    self.assertEqual((release.ROOT / relative).read_bytes(),
                                     data.replace(VERSION.encode(), version.encode(), 1))
                release_commit = git('rev-parse', 'HEAD')
                self.assertEqual(git('ls-remote', 'origin', release.TESTING_REF).split()[0], release_commit)
            self.assertEqual(release.version_only_parent(release_commit, version), commit)

            with patch.object(release, 'release_version', return_value='v0.1.1'):
                git('checkout', '--quiet', '--detach', release_commit)
                self.assertEqual(release.verify_promotion(REPO, before), version)
            ci.assert_called_once_with(REPO, commit)

            git('checkout', '--quiet', '--detach', release_commit)
            self.assertIsNone(release.bump(REPO))  # 已到候选版本，不重复升版。

            manifest = release.ROOT / 'OlivOSCockpit' / 'app.json'
            manifest.write_bytes(manifest.read_bytes().replace(b'"svn": 2', b'"svn": 3'))
            git('add', 'OlivOSCockpit/app.json')
            extra = git('commit-tree', git('write-tree'), '-p', release_commit, '-m', 'svn only')
            self.assertIsNone(release.version_only_parent(extra, version))
            git('checkout', '--quiet', '--', '.')
            for relative, data in SOURCES.items():
                (release.ROOT / relative).write_bytes(data)
            git('add', '.')
            forged = git('commit-tree', git('write-tree'), '-p', release_commit, '-m', 'downgrade')
            with self.assertRaisesRegex(ValueError, 'Unexpected changes in version file'):
                release.version_only_parent(forged, 'v0.1.2')
            wrong = git('commit-tree', git('rev-parse', f'{release_commit}^{{tree}}'),
                        '-p', commit, '-m', 'wrong version')
            with self.assertRaisesRegex(ValueError, 'Unexpected changes in version file'):
                release.version_only_parent(wrong, 'v0.1.2')

            older = git('commit-tree', git('write-tree'), '-p', commit, '-m', 'testing moved')
            git('push', '--quiet', '--force', 'origin', f'{older}:{release.TESTING_REF}')
            git('checkout', '--quiet', '--detach', commit)
            git('reset', '--quiet', '--soft', commit)
            with self.assertRaisesRegex(ValueError, 'testing moved'):
                release.bump(REPO)
            with patch.object(release, 'git', side_effect=lambda *args, **kw: (
                    f'{commit}\t{release.TESTING_REF}' if 'ls-remote' in args else git(*args, **kw))):
                with self.assertRaises(subprocess.CalledProcessError):
                    release.push_testing(commit, release_commit)
            self.assertEqual(git('ls-remote', 'origin', release.TESTING_REF).split()[0], older)

    def test_prepare_rejects_version_mismatch_before_network_or_state_write(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'release_version', return_value=VERSION), patch.object(release, 'api') as api:
            state = Path(directory) / 'state.json'
            with self.assertRaisesRegex(ValueError, 'version'):
                release.prepare(REPO, 'v9.0.0', state)
            api.assert_not_called()
            self.assertFalse(state.exists())

    def test_rerun_does_not_recreate_a_withdrawn_draft(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'release_version', return_value=VERSION), patch.object(
                release, 'git', return_value=COMMIT), patch.object(
                release, 'check_tag'), patch.object(release, 'releases', return_value=[]), patch.object(
                release, 'api') as api, patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}):
            with self.assertRaisesRegex(ValueError, 'withdrawn'):
                release.prepare(REPO, VERSION, Path(directory) / 'state.json')
            api.assert_not_called()

    def test_automatic_draft_targets_the_promoted_commit_directly(self):
        draft = row(VERSION, None, draft=True, ident=42)
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'release_version', return_value=VERSION), patch.object(
                release, 'git', return_value=COMMIT), patch.object(release, 'check_tag'), patch.object(
                release, 'releases', return_value=[]), patch.object(
                release, 'api', return_value=draft) as api, patch.dict(
                os.environ, {'GITHUB_RUN_ATTEMPT': '1'}):
            path = Path(directory) / 'state.json'
            release.prepare(REPO, VERSION, path)
            self.assertEqual(api.call_args.kwargs['body']['target_commitish'], COMMIT)
            self.assertEqual(json.loads(path.read_text())['release_id'], 42)

    def test_first_manual_run_reserves_a_draft_for_the_exact_commit(self):
        draft = row(VERSION, None, draft=True, ident=42)
        with tempfile.TemporaryDirectory() as directory, patch.object(
                release, 'release_version', return_value=VERSION), patch.object(
                release, 'git', return_value=COMMIT), patch.object(release, 'check_tag'), patch.object(
                release, 'releases', return_value=[]), patch.object(
                release, 'api', return_value=draft) as api, patch.dict(
                os.environ, {'GITHUB_RUN_ATTEMPT': '1'}):
            path = Path(directory) / 'state.json'
            release.prepare(REPO, VERSION, path)
            self.assertTrue(api.call_args.kwargs['body']['draft'])
            self.assertEqual(api.call_args.kwargs['body']['target_commitish'], COMMIT)
            self.assertEqual(json.loads(path.read_text())['release_id'], 42)

    def test_tag_check_accepts_lightweight_and_annotated_tags_and_rejects_moved_tag(self):
        with patch.object(release, 'api', return_value={'object': {'type': 'commit', 'sha': COMMIT}}):
            release.check_tag(REPO, VERSION, COMMIT)
            with self.assertRaises(ValueError):
                release.check_tag(REPO, VERSION, 'b' * 40)
        with patch.object(release, 'api', side_effect=[
                {'object': {'type': 'tag', 'sha': 'b' * 40}},
                {'object': {'type': 'commit', 'sha': COMMIT}}]):
            release.check_tag(REPO, VERSION, COMMIT)

    def test_publish_never_recreates_deleted_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state.json'
            state.write_text(json.dumps({'repo': REPO, 'version': VERSION,
                                         'commit': COMMIT, 'release_id': 42}))
            with patch.object(release, 'release_version', return_value=VERSION), patch.object(
                    release, 'git', return_value=COMMIT), patch.object(
                    release, 'api', side_effect=RuntimeError('HTTP 404')) as api, patch.object(
                    release.subprocess, 'run') as upload:
                with self.assertRaisesRegex(RuntimeError, '404'):
                    release.publish(REPO, state, root)
                api.assert_called_once_with(f'repos/{REPO}/releases/42')
                upload.assert_not_called()

    def test_publish_uses_reserved_id_and_rechecks_notes_after_upload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, assets = root / 'state.json', root / 'assets'
            assets.mkdir()
            for name in ('OlivOSCockpit.opk', 'OlivOSCockpitLite.opk',
                         'olivos-cockpit-skill.zip'):
                (assets / name).write_bytes(b'tested archive')
            state.write_text(json.dumps({'repo': REPO, 'version': VERSION,
                                         'commit': COMMIT, 'release_id': 42}))
            draft = row(VERSION, None, draft=True, ident=42)
            with patch.object(release, 'release_version', return_value=VERSION), patch.object(
                    release, 'git', return_value=COMMIT), patch.object(release, 'check_tag'), patch.object(
                    release, 'api', side_effect=[draft, draft, {'html_url': 'release-url'}]) as api, patch.object(
                    release.subprocess, 'run') as upload, patch.object(
                    release, 'notes', return_value='Updated after withdrawal\n') as notes:
                release.publish(REPO, state, assets)
                self.assertEqual(api.call_args.args, (f'repos/{REPO}/releases/42', '--method', 'PATCH'))
                self.assertFalse(api.call_args.kwargs['body']['draft'])
                self.assertEqual(api.call_args.kwargs['body']['body'], 'Updated after withdrawal\n')
                upload.assert_called_once()
                notes.assert_called_once_with(REPO, VERSION, COMMIT)
                self.assertTrue(all(call.args[0].endswith('/42') for call in api.call_args_list))
                # 构建后仍可能撤回；即使附件上传完，也不得重新建版或继续发布。
                with patch.object(release, 'api', side_effect=[draft, RuntimeError('HTTP 404')]) as gone:
                    with self.assertRaisesRegex(RuntimeError, '404'):
                        release.publish(REPO, state, assets)
                    self.assertEqual(len(gone.call_args_list), 2)
                    self.assertTrue(all(not call.kwargs for call in gone.call_args_list))
                self.assertEqual(upload.call_count, 2)
                (assets / 'extra.zip').write_bytes(b'not a release asset')
                with patch.object(release, 'api', return_value=draft), self.assertRaisesRegex(
                        ValueError, 'exactly'):
                    release.publish(REPO, state, assets)
                self.assertEqual(upload.call_count, 2)

    def test_missing_ok_only_tolerates_not_found(self):
        failed = subprocess.CompletedProcess([], 1, '', 'gh: Not Found (HTTP 404)')
        with patch.object(release.subprocess, 'run', return_value=failed):
            self.assertIsNone(release.api('test', missing_ok=True))
            with self.assertRaises(RuntimeError):
                release.api('test')
        failed.stderr = 'gh: Forbidden (HTTP 403)'
        with patch.object(release.subprocess, 'run', return_value=failed), self.assertRaises(RuntimeError):
            release.api('test', missing_ok=True)


if __name__ == '__main__':
    unittest.main()
