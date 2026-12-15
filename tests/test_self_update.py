"""Cockpit release query and self-update with stubbed GitHub and loader."""

import errno
import hashlib
import io
import json
import os
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import urllib.error
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from OlivOSCockpit import config, fs, self_update as update  # noqa: E402
from OlivOSCockpit.contracts import Context, MODE_FULL, MODE_LITE, VERSION, ToolError  # noqa: E402

NEW = 'v99.0.0'
OLD = 'v0.1.0'


def opk(mode, tag, *, compatible=190, extra=None):
    title, _ = update._EDITION[mode]
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('app.json', json.dumps({
            'name': title, 'namespace': 'OlivOSCockpit', 'version': tag, 'priority': 30000,
            'compatible_svn': compatible, 'support': [{'sdk': 'all', 'platform': 'all', 'model': 'all'}],
        }))
        for name in ('__init__.py', 'main.py', 'registry.py'):
            archive.writestr(name, '# fixture; never imported')
        if extra:
            archive.writestr(extra, 'test data')
    return raw.getvalue()


def release(mode, tag, data=None):
    asset = None
    if data is not None:
        _, stem = update._EDITION[mode]
        name = f'{stem}-v0.1.0.opk' if tag == OLD else f'{stem}.opk'
        asset = f'{update._DOWNLOADS}/{tag}/{name}'
        assets = [{'name': name, 'state': 'uploaded', 'browser_download_url': asset,
                   'size': len(data), 'digest': 'sha256:' + hashlib.sha256(data).hexdigest()}]
    else:
        assets = []
    return json.dumps(dict(tag_name=tag, draft=False, prerelease=False, body='release notes',
                           published_at='2026-11-19T00:00:00Z', assets=assets)).encode(), asset


@unittest.skipUnless(fs.updates_supported(), 'secure replacement unavailable')
class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(os.path.realpath(directory.name))
        self.packages = self.root / 'plugin' / 'app'
        self.packages.mkdir(parents=True)
        self.proc = SimpleNamespace(set_restart=Mock(), log=Mock())
        self.snapshot = config.Snapshot(api_key='test bearer key', valid=True, enabled=True, generation=7)
        self.ctx = Context(self.proc, str(self.root), str(self.root / 'plugin' / 'data'),
                           SimpleNamespace(pluginAPI=SimpleNamespace(plugin_path='./plugin/app'),
                                           infoAPI=SimpleNamespace(OlivOS_SVN_Compatible=190,
                                                                   OlivOS_SVN_OldCompatible=-1)),
                           config=SimpleNamespace(snapshot=lambda: self.snapshot),
                           request_generation=7)

    def install(self, mode=MODE_FULL):
        self.ctx = replace(self.ctx, permission_mode=mode)
        self.filename = self.packages / (update._EDITION[mode][1] + '.opk')
        self.original = opk(mode, VERSION)
        self.filename.write_bytes(self.original)

    def mock_release(self, tag, data=None, *, on_download=None, profile=None):
        meta, asset = release(profile or self.ctx.permission_mode, tag, data)

        def fetch(url, limit, deadline, *, asset=False):
            if asset:
                if on_download is not None:
                    on_download()
                return data
            return meta

        return patch.object(update, '_fetch', side_effect=fetch), asset

    def test_read_only_notes_and_same_version_noop(self):
        self.install()
        with self.mock_release(VERSION)[0] as fetch:
            info = update.cockpit_release_info(self.ctx, {}).data
            self.assertEqual((info['current_version'], info['version'], info['release_notes']),
                             (VERSION, VERSION, 'release notes'))
            self.assertTrue(info['current_is_target'])
            self.assertFalse(info['update_available'])
            same = update.cockpit_self_update(self.ctx, {'confirm': True})
            self.assertEqual(same.data['reason'], 'already_running')
            self.assertIsNone(same.after_send)
            self.assertEqual([call.args[0] for call in fetch.call_args_list],
                             [update._RELEASES + '/latest'] * 2)
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_exact_matching_update_and_historical_rollback(self):
        for mode, tag in ((MODE_FULL, NEW), (MODE_LITE, OLD)):
            with self.subTest(mode=mode, tag=tag):
                self.install(mode)
                new = opk(mode, tag)
                args = {'confirm': True}
                if tag == OLD:
                    args['version'] = tag
                mocked, asset = self.mock_release(tag, new)
                self.proc.set_restart.reset_mock()
                with mocked as fetch:
                    result = update.cockpit_self_update(self.ctx, args)
                    expected_route = '/tags/' + OLD if tag == OLD else '/latest'
                    self.assertEqual([call.args[0] for call in fetch.call_args_list],
                                     [update._RELEASES + expected_route, asset])
                self.assertTrue(result.data['persisted'])
                self.assertEqual(result.data['restart'], 'attempt_after_response')
                self.assertEqual(result.data['profile'], mode)
                self.assertEqual(self.filename.read_bytes(), new)
                self.assertEqual(list(self.packages.iterdir()), [self.filename])
                self.proc.set_restart.assert_not_called()
                result.after_send()
                self.proc.set_restart.assert_called_once_with()
                self.filename.unlink()

    def test_same_version_bidirectional_switch_preserves_existing_filename(self):
        self.install(MODE_LITE)
        for source, target, kwargs in ((MODE_LITE, MODE_FULL, {}),
                                       (MODE_FULL, MODE_LITE, {'version': VERSION})):
            with self.subTest(source=source, target=target):
                self.ctx = replace(self.ctx, permission_mode=source)
                new = opk(target, VERSION)
                mocked, asset = self.mock_release(VERSION, new, profile=target)
                with mocked as fetch:
                    result = update.cockpit_self_update(
                        self.ctx, {'confirm': True, 'target_profile': target, **kwargs})
                self.assertTrue(result.data['updated'])
                self.assertEqual(result.data['previous_profile'], source)
                self.assertEqual(result.data['profile'], target)
                self.assertEqual(result.data['filename'], self.filename.name)
                self.assertEqual(fetch.call_args_list[-1].args[0], asset)
                self.assertEqual(self.filename.read_bytes(), new)
                self.assertEqual(list(self.packages.iterdir()), [self.filename])
                self.proc.set_restart.assert_not_called()
                result.after_send()
                self.proc.set_restart.assert_called_once_with()
                self.proc.set_restart.reset_mock()

    def test_cross_version_switch_then_default_update_uses_running_edition(self):
        self.install(MODE_FULL)
        lite_old = opk(MODE_LITE, OLD)
        with self.mock_release(OLD, lite_old, profile=MODE_LITE)[0]:
            result = update.cockpit_self_update(self.ctx, {
                'confirm': True, 'target_profile': MODE_LITE, 'version': OLD,
            })
        self.assertEqual((result.data['version'], result.data['profile']), (OLD, MODE_LITE))
        self.assertEqual(self.filename.read_bytes(), lite_old)
        self.ctx = replace(self.ctx, permission_mode=MODE_LITE)
        lite_new = opk(MODE_LITE, NEW)
        mocked, asset = self.mock_release(NEW, lite_new)
        with mocked as fetch, patch.object(update, 'VERSION', OLD):
            result = update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(result.data['profile'], MODE_LITE)
        self.assertEqual(fetch.call_args_list[-1].args[0], asset)
        self.assertEqual(self.filename.read_bytes(), lite_new)
        self.assertEqual(list(self.packages.iterdir()), [self.filename])

    def test_explicit_switch_to_newer_release_selects_target_asset(self):
        self.install(MODE_LITE)
        full_new = opk(MODE_FULL, NEW)
        mocked, asset = self.mock_release(NEW, full_new, profile=MODE_FULL)
        with mocked as fetch:
            result = update.cockpit_self_update(self.ctx, {'confirm': True, 'target_profile': MODE_FULL})
        self.assertEqual((result.data['version'], result.data['profile']), (NEW, MODE_FULL))
        self.assertEqual(fetch.call_args_list[-1].args[0], asset)
        self.assertEqual(self.filename.read_bytes(), full_new)

    def test_editions_must_be_explicit_valid_and_confirmed(self):
        self.install(MODE_LITE)
        with self.mock_release(NEW, opk(MODE_FULL, NEW), profile=MODE_FULL)[0] as fetch:
            for args in ({'target_profile': MODE_FULL}, {'confirm': False, 'target_profile': MODE_FULL},
                         {'confirm': True, 'target_profile': 'unknown'}):
                with self.subTest(args=args), self.assertRaises(ToolError):
                    update.cockpit_self_update(self.ctx, args)
            fetch.assert_not_called()
            with self.assertRaisesRegex(ToolError, 'No unique OPK attachment'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_second_official_filename_blocks_publish_even_when_it_appears_during_download(self):
        self.install(MODE_FULL)
        other = self.packages / 'OlivOSCockpitLite.opk'
        lite = opk(MODE_LITE, VERSION)
        args = {'confirm': True, 'target_profile': MODE_LITE}
        other.write_bytes(lite)
        with self.mock_release(VERSION, lite, profile=MODE_LITE)[0] as fetch:
            with self.assertRaisesRegex(ToolError, 'Expected exactly one'):
                update.cockpit_self_update(self.ctx, args)
            self.assertEqual(fetch.call_count, 1)
        other.unlink()
        for make_other in (lambda: other.write_bytes(lite), other.mkdir):
            with self.mock_release(VERSION, lite, profile=MODE_LITE, on_download=make_other)[0]:
                with self.assertRaisesRegex(ToolError, 'ambiguous'):
                    update.cockpit_self_update(self.ctx, args)
            if other.is_dir():
                other.rmdir()
            else:
                self.assertEqual(other.read_bytes(), lite)
                other.unlink()
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_package_root_with_app_json_entry_is_not_a_loader_package_root(self):
        self.install(MODE_LITE)
        (self.packages / 'app.json').mkdir()
        with self.mock_release(NEW, opk(MODE_FULL, NEW), profile=MODE_FULL)[0] as fetch:
            with self.assertRaisesRegex(ToolError, 'layout is ambiguous'):
                update.cockpit_self_update(self.ctx, {'confirm': True, 'target_profile': MODE_FULL})
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_validation_failures_do_not_replace_or_restart(self):
        self.install()
        cases = ((opk(MODE_LITE, NEW), 'edition'),
                 (opk(MODE_FULL, NEW, compatible=-2), 'incompatible'),
                 (opk(MODE_FULL, NEW, extra='nested/file.py'), 'flat archive'),
                 (opk(MODE_FULL, NEW, extra='APP.JSON'), 'flat archive'))
        for data, error in cases:
            with self.subTest(error=error), self.mock_release(NEW, data)[0]:
                with self.assertRaisesRegex(ToolError, error):
                    update.cockpit_self_update(self.ctx, {'confirm': True})
            self.assertEqual(self.filename.read_bytes(), self.original)
            self.assertEqual(list(self.packages.iterdir()), [self.filename])
        data = opk(MODE_FULL, NEW)
        meta, _ = release(MODE_FULL, NEW, data)
        with patch.object(update, '_fetch', side_effect=(meta, b'!' * len(data))):
            with self.assertRaisesRegex(ToolError, 'SHA-256'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_implicit_rollback_and_unconfirmed_call_do_not_download(self):
        self.install()
        with self.mock_release(OLD, opk(MODE_FULL, OLD))[0] as fetch:
            with self.assertRaises(ToolError):
                update.cockpit_self_update(self.ctx, {'confirm': False})
            fetch.assert_not_called()
            for args in ({'confirm': True}, {'confirm': True, 'target_profile': MODE_LITE}):
                with self.subTest(args=args), self.assertRaisesRegex(ToolError, 'explicit version'):
                    update.cockpit_self_update(self.ctx, args)
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(self.filename.read_bytes(), self.original)

    def test_nested_renamed_duplicate_and_denied_path_are_rejected(self):
        self.install()
        alt = self.packages / 'nested' / 'again'
        alt.mkdir(parents=True)
        other = alt / 'Renamed.opk'
        other.write_bytes(self.original)
        with self.mock_release(NEW, opk(MODE_FULL, NEW))[0] as fetch:
            with self.assertRaisesRegex(ToolError, 'Another candidate'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
            self.assertEqual(fetch.call_count, 1)
        other.unlink()
        other.parent.rmdir()
        alt.parent.rmdir()
        self.snapshot = replace(self.snapshot, denied_paths=(str(self.filename),))
        with self.mock_release(NEW, opk(MODE_FULL, NEW))[0] as fetch:
            with self.assertRaisesRegex(ToolError, 'not accessible'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.filename.read_bytes(), self.original)

    def test_abandoned_request_does_not_replace(self):
        self.install()
        revoked = False
        self.ctx = replace(self.ctx, request_abandoned=lambda: revoked)

        def abandon():
            nonlocal revoked
            revoked = True

        with self.mock_release(NEW, opk(MODE_FULL, NEW), on_download=abandon)[0]:
            with self.assertRaisesRegex(ToolError, 'abandoned'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.proc.set_restart.assert_not_called()

    def test_policy_revoked_during_staging_preserves_old_package(self):
        self.install()
        persist_stage = fs.preserve_permissions

        def stage_and_revoke(fd, original):
            persist_stage(fd, original)
            self.snapshot = replace(self.snapshot, generation=self.snapshot.generation + 1)

        with self.mock_release(NEW, opk(MODE_FULL, NEW))[0], \
                patch.object(fs, 'preserve_permissions', side_effect=stage_and_revoke):
            with self.assertRaisesRegex(ToolError, 'authorization changed'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(self.filename.read_bytes(), self.original)
        self.assertEqual(list(self.packages.iterdir()), [self.filename])
        self.proc.set_restart.assert_not_called()

    def test_failure_to_verify_published_package_leaves_status_uncertain(self):
        self.install()
        new = opk(MODE_FULL, NEW)
        verify = update._package
        reads = 0

        def unavailable(parent, name):
            nonlocal reads
            reads += 1
            if reads == 3:
                raise ToolError('Package is unavailable')
            return verify(parent, name)

        with self.mock_release(NEW, new)[0], patch.object(update, '_package', side_effect=unavailable):
            with self.assertRaisesRegex(ToolError, 'final state could not be verified'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(self.filename.read_bytes(), new)
        self.proc.set_restart.assert_not_called()
        self.assertEqual(list(self.packages.iterdir()), [self.filename])

    def test_post_replace_uncertainty_reports_error_and_does_not_restart(self):
        self.install()
        new = opk(MODE_FULL, NEW)
        commit = fs.replace

        def publish(*args, **kwargs):
            commit(*args, **kwargs)
            raise OSError(errno.EIO, 'simulated uncertain write')

        with self.mock_release(NEW, new)[0], patch.object(fs, 'replace', side_effect=publish):
            with self.assertRaisesRegex(ToolError, 'check its state before retrying'):
                update.cockpit_self_update(self.ctx, {'confirm': True})
        self.assertEqual(self.filename.read_bytes(), new)
        self.proc.set_restart.assert_not_called()
        self.assertEqual(list(self.packages.iterdir()), [self.filename])


class GitHubBoundaryTests(unittest.TestCase):
    def test_version_page_only_projects_public_releases_and_pinned_profiles(self):
        new = json.loads(release(MODE_FULL, NEW, b'full')[0])
        new['assets'].extend(json.loads(release(MODE_LITE, NEW, b'lite')[0])['assets'])
        old = json.loads(release(MODE_LITE, OLD, b'historical')[0])
        current = json.loads(release(MODE_FULL, VERSION, b'current')[0])
        bad = dict(old, assets=[dict(old['assets'][0], browser_download_url='https://example.invalid/bad')])
        pre = json.loads(release(MODE_FULL, 'v98.0.0-beta.1', b'pre')[0])
        pre['prerelease'] = True
        rows = [new, current, old, pre, bad, dict(new, draft=True), dict(old, published_at=None),
                dict(new, tag_name='../invalid'), dict(old, assets=[]), dict(new, assets=new['assets'] * 2)]
        with patch.object(update, '_fetch', return_value=json.dumps(rows).encode()) as fetch:
            page = update.release_page(2, monotonic() + 5)
        self.assertEqual(fetch.call_args.args[0], update._RELEASES + '?per_page=10&page=2')
        self.assertTrue(page['more'])
        self.assertEqual([item['direction'] for item in page['releases']], ['upgrade', 'same', 'rollback', 'upgrade'])
        self.assertEqual(page['releases'][0]['profiles'], {
            'full': hashlib.sha256(b'full').hexdigest(), 'lite': hashlib.sha256(b'lite').hexdigest()})
        self.assertEqual(list(page['releases'][2]['profiles']), ['lite'])
        self.assertTrue(page['releases'][3]['prerelease'])
        for value in ('release notes', 'http', 'assets', 'browser_download_url'):
            self.assertNotIn(value, json.dumps(page))

    def test_invalid_page_and_metadata_fail_closed(self):
        with patch.object(update, '_fetch') as fetch:
            for value in (True, 0, '1', 1001):
                with self.assertRaises(ToolError):
                    update.release_page(value, monotonic() + 1)
            fetch.assert_not_called()
            for raw in (b'{}', b'[{"a":1,"a":2}]', b'[NaN]', json.dumps([{}] * 11).encode()):
                fetch.return_value = raw
                with self.assertRaises(ToolError):
                    update.release_page(1, monotonic() + 1)

    def test_allowlisted_asset_redirect_works_with_no_auth_header(self):
        asset = update._DOWNLOADS + '/v1.2.3/OlivOSCockpit.opk'
        destination = 'https://release-assets.githubusercontent.com/id?opaque=1'
        redirect = urllib.error.HTTPError(asset, 302, '', {'Location': destination}, io.BytesIO())
        response = io.BytesIO(b'opk')
        response.status = 200
        opener = Mock(open=Mock(side_effect=[redirect, response]))
        with patch.object(update.urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(update._fetch(asset, 3, monotonic() + 1, asset=True), b'opk')
        requests = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual([req.full_url for req in requests], [asset, destination])
        self.assertTrue(all(req.get_header('Authorization') is None for req in requests))

    def test_rejects_untrusted_or_metadata_redirects_and_bounds_body(self):
        url = update._RELEASES + '/latest'
        for asset, destination in ((True, 'http://release-assets.githubusercontent.com/a'),
                                   (True, 'https://release-assets.githubusercontent.com.invalid/a'),
                                   (False, 'https://release-assets.githubusercontent.com/a')):
            with self.subTest(asset=asset, destination=destination):
                redirect = urllib.error.HTTPError(url, 302, '', {'Location': destination}, io.BytesIO())
                opener = Mock(open=Mock(side_effect=redirect))
                with patch.object(update.urllib.request, 'build_opener', return_value=opener):
                    with self.assertRaisesRegex(ToolError, 'redirect target'):
                        update._fetch(url, 3, monotonic() + 1, asset=asset)
                self.assertEqual(opener.open.call_count, 1)
        response = io.BytesIO(b'too big')
        response.status = 200
        with patch.object(update.urllib.request, 'build_opener', return_value=Mock(open=Mock(return_value=response))):
            with self.assertRaisesRegex(ToolError, 'allowed size'):
                update._fetch(url, 3, monotonic() + 1)


if __name__ == '__main__':
    unittest.main()
