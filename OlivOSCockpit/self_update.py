"""显式更新 Cockpit 自身；查询、启动和配置轮询不会下载 OPK。"""

import asyncio
import hashlib
import hmac
import http.client
import io
import os
import re
import secrets
import stat
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from queue import Full
from time import monotonic

from . import fs, host, protocol
from .contracts import (CALL_TIMEOUT, MAX_MANIFEST, MAX_OPK, MODE_FULL, MODE_LITE,
                        NAMESPACE, VERSION, Outcome, ToolError, ToolSpec,
                        object_schema, validate_arguments)

_REPOSITORY = 'cary17/OlivOS-Cockpit'
_RELEASES = f'https://api.github.com/repos/{_REPOSITORY}/releases'
_DOWNLOADS = f'https://github.com/{_REPOSITORY}/releases/download'
_ASSET_HOSTS = frozenset(('release-assets.githubusercontent.com', 'objects.githubusercontent.com'))
_EDITION = {MODE_FULL: ('OlivOS Cockpit', 'OlivOSCockpit'),
            MODE_LITE: ('OlivOS Cockpit Lite', 'OlivOSCockpitLite')}
_INSTALLED_NAMES = tuple(f'{stem}.opk' for _, stem in _EDITION.values())
_INSTALLED_KEYS = frozenset(name.casefold() for name in _INSTALLED_NAMES)
_VERSION = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z')
_HASH = re.compile(r'sha256:([0-9a-f]{64})\Z')
_WEBUI_PAGE = 'webui/index.html'
_MEMBER = re.compile(r'(?:[A-Za-z_][A-Za-z0-9_]*\.py|app\.json|LICENSE)\Z')
_MAX_METADATA = 256 * 1024
_MAX_NOTES = 32 * 1024
_MAX_EXPANDED = 16 * 1024 * 1024
_SCAN_ENTRIES = 512
_SCAN_BYTES = 64 * 1024 * 1024
_SCAN_DEPTH = 10
_FLAGS = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
          | getattr(os, 'O_CLOEXEC', 0))
_UNVERIFIED = ('The package may have been replaced; the final state could not be verified. '
               'Check the installed package before taking further action; do not retry automatically.')


class UpdateUncertain(ToolError):
    """已进入替换阶段，不能据失败回执判断磁盘仍是旧包。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _remaining(deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ToolError('Self-update time budget expired')
    return remaining


def _download_host(url):
    try:
        parts = urllib.parse.urlsplit(url)
        return (parts.scheme == 'https' and parts.netloc in _ASSET_HOSTS
                and bool(parts.path) and not parts.fragment)
    except ValueError:
        return False


def _fetch(url, limit, deadline, *, asset=False):
    opener = urllib.request.build_opener(_NoRedirect)
    headers = {'User-Agent': 'OlivOS-Cockpit-Updater',
               'Accept': 'application/octet-stream' if asset else 'application/vnd.github+json'}
    for hop in range(4):
        timeout = min(4, _remaining(deadline))
        try:
            with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
                if response.status != 200:
                    raise ToolError('GitHub returned an unexpected response')
                data = bytearray()
                while len(data) <= limit:
                    _remaining(deadline)
                    chunk = response.read1(min(65536, limit + 1 - len(data)))
                    if not chunk:
                        _remaining(deadline)
                        return bytes(data)
                    data.extend(chunk)
                raise ToolError('GitHub response exceeds the allowed size')
        except urllib.error.HTTPError as exc:
            with exc:
                code = exc.code
                location = exc.headers.get('Location')
            if code in (301, 302, 303, 307, 308):
                if not asset or hop == 3 or not location or not _download_host(location):
                    raise ToolError('GitHub redirect target is not allowed') from None
                url = location
                continue
            if code == 404:
                raise ToolError('GitHub release or attachment was not found') from None
            if code in (403, 429):
                raise ToolError('GitHub denied or rate-limited the request') from None
            raise ToolError('GitHub returned an HTTP error') from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(reason, TimeoutError):
                raise ToolError('GitHub request timed out') from None
            raise ToolError('Could not connect to or read from GitHub') from None


def _json(raw, message):
    try:
        return protocol.loads(raw)
    except protocol.Reject:
        raise ToolError(message) from None


def _version_key(tag):
    match = _VERSION.fullmatch(tag) if type(tag) is str and len(tag) <= 48 else None
    if match is None:
        raise ToolError('Invalid release tag; use vX.Y.Z or an explicit prerelease tag')
    pre = match[4]
    return (int(match[1]), int(match[2]), int(match[3]), pre is None,
            tuple((0, int(part)) if part.isdigit() else (1, part)
                  for part in pre.split('.')) if pre else ())


def _release(version, deadline):
    if version is not None:
        _version_key(version)
    route = '/latest' if version is None else '/tags/' + version
    release = _json(_fetch(_RELEASES + route, _MAX_METADATA, deadline), 'Invalid GitHub release metadata')
    if type(release) is not dict:
        raise ToolError('Invalid GitHub release metadata')
    tag = release.get('tag_name')
    _version_key(tag)
    if (release.get('draft') is not False or not isinstance(release.get('published_at'), str)
            or not release['published_at'] or type(release.get('prerelease')) is not bool
            or (version is None and release['prerelease']) or (version is not None and tag != version)):
        raise ToolError('GitHub did not return the requested public release')
    return release


def _asset(release, stem):
    tag = release['tag_name']
    name = f'{stem}-v0.1.0.opk' if tag == 'v0.1.0' else f'{stem}.opk'
    assets = release.get('assets')
    if type(assets) is not list:
        raise ToolError('GitHub release attachment metadata is unavailable')
    matches = [a for a in assets if type(a) is dict and a.get('name') == name]
    if len(matches) != 1 or matches[0].get('state') != 'uploaded':
        raise ToolError('No unique OPK attachment for the running edition')
    item = matches[0]
    size, digest = item.get('size'), item.get('digest')
    sha = _HASH.fullmatch(digest) if type(digest) is str else None
    url = f'{_DOWNLOADS}/{tag}/{name}'
    if type(size) is not int or not 1 <= size <= MAX_OPK or sha is None:
        raise ToolError('OPK attachment lacks a valid size or SHA-256 digest')
    if item.get('browser_download_url') != url:
        raise ToolError('OPK attachment is not at the official download path')
    return url, size, sha[1]


def direction(tag):
    target, current = _version_key(tag), _version_key(VERSION)
    return 'upgrade' if target > current else 'rollback' if target < current else 'same'


def release_page(page, deadline):
    """仅按请求查询固定仓库。投影经过校验的可选档位，不转发 Release 原文。"""
    if type(page) is not int or not 1 <= page <= 1000:
        raise ToolError('Invalid release page')
    raw = _fetch(f'{_RELEASES}?per_page=10&page={page}', _MAX_METADATA, deadline)
    # GitHub 列表为数组；沿用严格 JSON 预算和重复键检查，不改变 MCP 的对象约束。
    data = _json(b'{"items":' + raw + b'}', 'Invalid release list')
    items = data.get('items')
    if len(data) != 1 or type(items) is not list or len(items) > 10:
        raise ToolError('Invalid release list')
    choices = []
    for release in items:
        if type(release) is not dict or release.get('draft') is not False:
            continue
        tag, date, pre = release.get('tag_name'), release.get('published_at'), release.get('prerelease')
        if type(pre) is not bool or type(date) is not str or not re.fullmatch(r'[0-9T:Z.+-]{10,32}', date):
            continue
        try:
            change = direction(tag)
        except ToolError:
            continue
        profiles = {}
        for profile, (_, stem) in _EDITION.items():
            try:
                profiles[profile] = _asset(release, stem)[2]
            except ToolError:
                continue
        if profiles:
            choices.append({'version': tag, 'direction': change, 'published_at': date,
                            'prerelease': pre, 'profiles': profiles})
    return {'page': page, 'more': len(items) == 10 and page < 1000, 'releases': choices}


def _guard(ctx, deadline=None):
    snapshot = host.snapshot(ctx)
    if (getattr(snapshot, 'ready', None) is not True
            or (ctx.request_generation is not None and snapshot.generation != ctx.request_generation)):
        raise ToolError('Cockpit authorization changed or is unavailable')
    if deadline is not None:
        _remaining(deadline)
        if ctx.request_abandoned is not None and ctx.request_abandoned():
            raise ToolError('Self-update request was abandoned')


def _deadline(ctx):
    limit = monotonic() + CALL_TIMEOUT - 0.5
    return limit if ctx.request_deadline is None else min(limit, ctx.request_deadline - 0.1)


def _manifest(raw):
    return _json(raw, 'Invalid OPK manifest')


def _check_manifest(manifest, title, version):
    support = manifest.get('support')
    if (manifest.get('namespace') != NAMESPACE or manifest.get('name') != title
            or manifest.get('version') != version or type(manifest.get('priority')) is not int
            or type(manifest.get('compatible_svn')) is not int or type(support) is not list
            or any(type(item) is not dict or any(type(item.get(key)) is not str for key in
                   ('sdk', 'platform', 'model')) for item in support)):
        raise ToolError('OPK manifest does not match the expected version, edition or loader format')


def _validate_opk(data, ctx, title, tag, deadline):
    manifest = _manifest(fs.package_manifest(data))
    _check_manifest(manifest, title, tag)
    compatible = host.safe(lambda: ctx.olivos.infoAPI.OlivOS_SVN_Compatible)
    old = host.safe(lambda: ctx.olivos.infoAPI.OlivOS_SVN_OldCompatible)
    svn = manifest['compatible_svn']
    if type(compatible) is not int or type(old) is not int or old > compatible:
        raise ToolError('Host compatibility threshold is unavailable')
    if svn < old:
        raise ToolError('Target OPK is incompatible with this OlivOS loader')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            seen = set()
            total = 0
            for item in archive.infolist():
                name = item.orig_filename
                mode = stat.S_IFMT(item.external_attr >> 16)
                if (len(name) > 96 or (name != _WEBUI_PAGE and not _MEMBER.fullmatch(name))
                        or name.lower() in seen
                        or mode not in (0, stat.S_IFREG) or item.flag_bits & 0x41):
                    raise ToolError('Target OPK does not use the official flat archive layout')
                for component in name.split('/'):
                    fs._component(component)
                seen.add(name.lower())
                start = total
                remaining = min(MAX_OPK, _MAX_EXPANDED - total)
                if item.file_size > remaining:
                    raise ToolError('Target OPK expands beyond the allowed size')
                with archive.open(item) as stream:
                    while True:
                        _remaining(deadline)
                        chunk = stream.read1(min(65536, remaining + 1))
                        if not chunk:
                            break
                        total += len(chunk)
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise ToolError('Target OPK expands beyond the allowed size')
                if (total - start != item.file_size or (item.compress_type == zipfile.ZIP_STORED
                                                       and item.compress_size != item.file_size)):
                    raise ToolError('Target OPK member size does not match its declaration')
            if _WEBUI_PAGE in seen or 'webui_config' in manifest:
                pages = manifest.get('webui_config')
                if (_WEBUI_PAGE not in seen or type(pages) is not list or len(pages) != 1
                        or type(pages[0]) is not dict or pages[0].get('type') != 'iframe'
                        or pages[0].get('path') != _WEBUI_PAGE):
                    raise ToolError('Target OPK WebUI declaration and entry do not match')
            if not {'app.json', '__init__.py', 'main.py', 'registry.py'} <= set(archive.namelist()):
                raise ToolError('Target OPK is missing required root files')
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile):
        raise ToolError('Target OPK structure could not be verified') from None


def _without_duplicates(root, filename, deadline, bytes_left):
    budget = [_SCAN_ENTRIES, bytes_left]

    def same_namespace(raw, fallback):
        found = _manifest(raw).get('namespace', fallback)
        if type(found) is not str:
            raise ToolError('Plugin package identity is unclear')
        if found.casefold() == NAMESPACE.casefold():
            raise ToolError('Another candidate for the Cockpit namespace exists')

    def visit(parent, depth):
        _remaining(deadline)
        if budget[0] <= 0 or depth > _SCAN_DEPTH:
            raise ToolError('Package root scan is incomplete')
        entries, truncated, blocked = fs.scan_dir(parent, budget[0])
        if truncated or blocked:
            raise ToolError('Package root scan is incomplete')
        budget[0] -= len(entries)
        for entry in entries:
            _remaining(deadline)
            name, kind = entry['name'], entry['type']
            if name.startswith('.'):
                continue
            if depth == 0:
                key = name.casefold()
                if key == 'app.json':
                    raise ToolError('Package root layout is ambiguous')
                if key in _INSTALLED_KEYS:
                    if kind != 'file' or name != filename:
                        raise ToolError('Installed Cockpit OPK filenames are ambiguous')
                    continue
            if kind == 'dir':
                child, _ = fs.open_rel(parent, name)
                try:
                    try:
                        fs.stat_at('app.json', dir_fd=child, follow_symlinks=False)
                    except FileNotFoundError:
                        visit(child, depth + 1)
                    else:
                        raw, _, more = fs.read_at(child, 'app.json', min(MAX_MANIFEST, budget[1]))
                        budget[1] -= len(raw)
                        if more:
                            raise ToolError('Package root scan is incomplete')
                        same_namespace(raw, name)
                finally:
                    fs.close(child)
            elif kind != 'file':
                raise ToolError('Package root layout is ambiguous')
            elif name.casefold().endswith('.opk'):
                if entry['size'] > budget[1]:
                    raise ToolError('Package root scan is incomplete')
                data = fs.read_package(parent, name)
                budget[1] -= len(data)
                if budget[1] < 0:
                    raise ToolError('Package root scan is incomplete')
                same_namespace(fs.package_manifest(data), name[:-4])

    visit(root, 0)
    return budget[1]


def _package(root, name):
    fd, kind = fs.open_rel(root, name)
    try:
        if kind != 'file':
            raise ToolError('Package target is not a regular file')
        fs.require_same_mount(root, fd)
        before = fs.fstat(fd)
        data, size, more = fs.read_fd(fd, MAX_OPK)
        if more or size != before.st_size or fs._revision(before) != fs._revision(fs.fstat(fd)):
            raise ToolError('Package is oversized or changed while being read')
        return before, data
    finally:
        fs.close(fd)


def _installed_package(root, profile, version=None):
    # 跨档替换不改名，所以文件名只能定位候选，不能代表当前档位。
    names = []
    for name in _INSTALLED_NAMES:
        try:
            fs.stat_at(name, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError:
            raise ToolError('Could not check the installed Cockpit OPK filenames') from None
        names.append(name)
    if len(names) != 1:
        raise ToolError('Expected exactly one installed Cockpit OPK at an official filename')
    filename = names[0]
    fs.authorize_rel(root, filename, write=True, package_write=True)
    try:
        original, installed = _package(root, filename)
        title, _ = _EDITION[profile]
        _check_manifest(_manifest(fs.package_manifest(installed)), title, VERSION if version is None else version)
    except (OSError, ToolError):
        raise ToolError('Cannot confirm the installed Cockpit OPK matches the running edition and version') from None
    return filename, original


def _replace(root, filename, original, data, digest, deadline, authorize):
    temp = '.cockpit-update-' + secrets.token_hex(16) + '.tmp'
    stage = None
    published = False
    try:
        fs.authorize_rel(root, temp, write=True, package_write=True)
        stage = fs.open_file(temp, _FLAGS, 0o600, dir_fd=root, directory=False)
        offset = 0
        while offset < len(data):
            _remaining(deadline)
            count = fs.write(stage, data[offset:offset + 65536])
            if count <= 0:
                raise ToolError('Could not stage the OPK')
            offset += count
        fs.preserve_permissions(stage, original)
        fs.fsync(stage)
        info, staged = _package(root, temp)
        if (fs._revision(info) != fs._revision(fs.fstat(stage))
                or not hmac.compare_digest(hashlib.sha256(staged).hexdigest(), digest)):
            raise ToolError('Staged OPK changed before replacement')
        fs.authorize_rel(root, filename, write=True, package_write=True)
        current = fs.stat_at(filename, dir_fd=root, follow_symlinks=False)
        if (not stat.S_ISREG(current.st_mode) or current.st_nlink != 1
                or fs._revision(current) != fs._revision(original)
                or fs.permission_identity(current) != fs.permission_identity(original)):
            raise ToolError('Installed OPK changed before replacement')
        _remaining(deadline)
        authorize()
        # shortcut: handle-bound checks narrow the race; external writers need a shared lock for CAS.
        try:
            fs.replace(temp, filename, src_dir_fd=root, dst_dir_fd=root)
        except OSError:
            raise UpdateUncertain('Could not replace the installed OPK; check its state before retrying') from None
        published = True
        try:
            fs.fsync(root)
            durability = 'synced'
        except OSError:
            durability = 'unknown'
        final, written = _package(root, filename)
        if (fs._revision(final) != fs._revision(fs.fstat(stage))
                or fs.permission_identity(final) != fs.permission_identity(original)
                or not hmac.compare_digest(hashlib.sha256(written).hexdigest(), digest)):
            raise UpdateUncertain(_UNVERIFIED)
        return durability
    except (OSError, ToolError) as exc:
        if published:
            raise UpdateUncertain(_UNVERIFIED) from None
        if isinstance(exc, ToolError):
            raise
        raise ToolError('Could not stage or replace the installed OPK safely') from None
    finally:
        if stage is not None:
            try:
                owned = fs._revision(fs.fstat(stage))[:2]
                if not published and fs._revision(fs.stat_at(temp, dir_fd=root))[:2] == owned:
                    fs.unlink(temp, dir_fd=root)
            except OSError:
                pass
            finally:
                fs.close(stage)


def _restart(ctx, restart):
    try:
        _guard(ctx)
    except ToolError:
        message, level = 'self_update.restart_skipped: authorization changed.', 3
    else:
        try:
            restart()
        except asyncio.CancelledError:
            raise
        except Full:
            message, level = 'self_update.restart_rejected: plugin loader queue is full.', 3
        except BaseException:
            message, level = 'self_update.restart_rejected: host restart request failed.', 3
        else:
            message, level = 'self_update.restart_requested: plugin loader restart requested.', 2
    host.safe(lambda: ctx.proc.log(level, '[OlivOSCockpit] ' + message))


def cockpit_release_info(ctx, args):
    validate_arguments(TOOLS[0], args)
    deadline = _deadline(ctx)
    _guard(ctx, deadline)
    release = _release(args.get('version'), deadline)
    target = release['tag_name']
    notes = release.get('body')
    notes = notes if type(notes) is str else ''
    return Outcome({'current_version': VERSION, 'profile': ctx.permission_mode, 'version': target,
                    'published_at': release['published_at'], 'prerelease': release['prerelease'],
                    'release_notes': notes[:_MAX_NOTES], 'notes_truncated': len(notes) > _MAX_NOTES,
                    'current_is_target': VERSION == target,
                    'update_available': _version_key(target) > _version_key(VERSION)})


def cockpit_self_update(ctx, args):
    deadline = _deadline(ctx)
    return _install(ctx, args, deadline, lambda: _guard(ctx, deadline))


def _install(ctx, args, deadline, authorize, *, expected_sha256=None):
    """两条入口独立授权，下载、校验和原子替换共用；只有 MCP 使用 after_send。"""
    validate_arguments(TOOLS[1], args)
    authorize()
    profile = ctx.permission_mode
    if profile not in _EDITION:
        raise ToolError('Running Cockpit edition is unavailable')
    target_profile = args.get('target_profile', profile)
    requested = args.get('version')
    release = _release(requested, deadline)
    tag = release['tag_name']
    if tag == VERSION and target_profile == profile:
        return Outcome({'updated': False, 'reason': 'already_running', 'version': VERSION,
                        'profile': profile, 'restart': 'not_requested'})
    if requested is None and _version_key(tag) < _version_key(VERSION):
        raise ToolError('Latest stable release is older; specify an explicit version to roll back')
    restart = host.safe(lambda: ctx.proc.set_restart)
    if not callable(restart):
        raise ToolError('Host plugin loader restart API is unavailable')
    title, stem = _EDITION[target_profile]
    url, size, digest = _asset(release, stem)
    if expected_sha256 is not None and not hmac.compare_digest(expected_sha256, digest):
        raise ToolError('The selected release attachment has changed')
    authorize()
    if not fs.updates_supported():
        raise ToolError('Secure OPK replacement is not available on this platform')
    if not fs.PACKAGE_LOCK.acquire(blocking=False):
        raise ToolError('Another plugin package operation is in progress')
    try:
        root = fs.open_package_root(ctx)
        try:
            filename, original = _installed_package(root, profile)
            scan_bytes = _without_duplicates(root, filename, deadline, _SCAN_BYTES)
            data = _fetch(url, size, deadline, asset=True)
            if len(data) != size or not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
                raise ToolError('Downloaded OPK does not match the release size or SHA-256')
            authorize()
            _validate_opk(data, ctx, title, tag, deadline)
            _without_duplicates(root, filename, deadline, scan_bytes)
            durability = _replace(root, filename, original, data, digest, deadline, authorize)
        finally:
            fs.close(root)
    finally:
        fs.PACKAGE_LOCK.release()
    if expected_sha256 is not None:
        return Outcome({'updated': True, 'version': tag, 'profile': target_profile, 'sha256': digest})
    return Outcome({'updated': True, 'previous_version': VERSION, 'version': tag,
                    'previous_profile': profile, 'profile': target_profile, 'filename': filename,
                    'sha256': digest, 'persisted': True, 'durability': durability,
                    'requires_loader_restart': True, 'restart': 'attempt_after_response'},
                   after_send=lambda: _restart(ctx, restart))


def restart_verified(ctx, profile, version, digest, deadline, authorize):
    """浏览器已收到落盘回执；重载前复核包与会话授权，不重新执行更新。"""
    if not fs.PACKAGE_LOCK.acquire(blocking=False):
        raise ToolError('Another plugin package operation is in progress')
    try:
        root = fs.open_package_root(ctx)
        try:
            filename, _ = _installed_package(root, profile, version)
            _without_duplicates(root, filename, deadline, _SCAN_BYTES)
            _, installed = _package(root, filename)
            if not hmac.compare_digest(hashlib.sha256(installed).hexdigest(), digest):
                raise ToolError('Installed package changed after update')
        finally:
            fs.close(root)
        _remaining(deadline)
        authorize()
        ctx.proc.set_restart()
    finally:
        fs.PACKAGE_LOCK.release()


_VERSION_ARG = {'type': 'string', 'minLength': 6, 'maxLength': 48,
                'description': 'Public GitHub release tag, e.g. v1.2.3.'}
TOOLS = (
    ToolSpec('cockpit_release_info', 'Read GitHub release notes and compare with the running Cockpit version. '
             'Without a tag, query the latest stable release. Does not download or install an OPK.',
             object_schema({'version': _VERSION_ARG}), cockpit_release_info),
    ToolSpec('cockpit_self_update', 'Replace the installed Cockpit OPK with an official release and request '
             'an entire plugin-loader restart after the reply. Omit version for latest stable; specify an '
             'older version to roll back. Omit target_profile to keep the current edition; only specify a '
             'different edition if explicitly requested. An unchanged version and edition is a no-op.',
             object_schema({
                 'version': _VERSION_ARG,
                 'target_profile': {'type': 'string', 'enum': [MODE_FULL, MODE_LITE],
                                    'description': 'Target edition; defaults to the running edition.'},
                 'confirm': {'type': 'boolean', 'enum': [True]},
             }, ('confirm',)), cockpit_self_update, read_only=False),
)
