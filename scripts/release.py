"""发布辅助：testing 自动升版、核验 main 晋升条件、预留并发布草稿。"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from build_opk import release_version, VERSION_RE

ROOT = Path(__file__).resolve().parents[1]
RELEASE_SUBJECT = re.compile(r'(feat|fix|perf)\((?:plugin|skill)\)!?:\s*(.+)')
STABLE_VERSION = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
VERSION_FILES = {
    'OlivOSCockpit/app.json': '    "version": "{}",',
    'OlivOSCockpit/contracts.py': "VERSION = '{}'",
    'skills/olivos-cockpit/SKILL.md': '  version: {}',
}
TESTING_REF = 'refs/heads/testing'
FIRST_RELEASE = """**新增**

- 提供 Full / Lite 两种 OPK，通过 MCP 查询宿主、账号、插件、日志与插件数据。
- 支持预置虚拟终端账号的消息输入和入站事件观察。
- Full 支持受控消息发送、加载器重载、配置与账号存档更新及入站规则。
- 提供同版本 AI 使用 skill，覆盖排障、数据读取、权限与受控操作。
"""


def api(endpoint, *options, body=None, missing_ok=False):
    command = ['gh', 'api', endpoint, *options]
    if body is not None:
        command += ['--input', '-']
    result = subprocess.run(command, input=json.dumps(body) if body is not None else None,
                            capture_output=True, text=True, encoding='utf-8', check=False)
    if result.returncode:
        if missing_ok and '(HTTP 404)' in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip() or 'GitHub API request failed')
    return json.loads(result.stdout) if result.stdout.strip() else None


def git(*args, env=None, raw=False):
    data = subprocess.check_output(['git', '-C', str(ROOT), *args], env=env)
    return data if raw else data.decode('utf-8').strip()


def releases(repo):
    pages = api(f'repos/{repo}/releases', '--paginate', '--slurp')
    return [release for page in pages for release in page]


def previous_release(rows, version=None):
    public = [row for row in rows if not row['draft'] and row.get('published_at')
              and row['tag_name'] != version]
    return max(public, key=lambda row: (row['published_at'], row['id']), default=None)


def functional_changes(subjects):
    for subject in subjects:
        match = RELEASE_SUBJECT.fullmatch(subject)
        if match and (title := match[2].strip()):
            yield match[1], title


def render_notes(subjects):
    groups = {'新增': [], '优化': [], '修复': []}
    for kind, title in functional_changes(subjects):
        group = {'feat': '新增', 'fix': '修复', 'perf': '优化'}[kind]
        if title not in groups[group]:
            groups[group].append(title)
    blocks = [f'**{group}**\n\n' + '\n'.join(f'- {title}' for title in titles)
              for group, titles in groups.items() if titles]
    return '\n\n'.join(blocks) + '\n' if blocks else ''


def subjects_since(base, commit):
    if subprocess.run(['git', '-C', str(ROOT), 'merge-base', '--is-ancestor', base, commit]).returncode:
        raise ValueError('Version baseline commit is not an ancestor of HEAD')
    return git('log', '--no-merges', '--reverse', '--format=%s', f'{base}..{commit}').splitlines()


def release_subjects(tag, commit):
    try:
        base = git('rev-parse', '--verify', '--quiet', '--end-of-options', f'refs/tags/{tag}^{{commit}}')
    except subprocess.CalledProcessError:
        raise ValueError(f'Cannot resolve previous public release tag {tag!r}; '
                         'restore its verified tag before rerunning') from None
    if subprocess.run(['git', '-C', str(ROOT), 'merge-base', '--is-ancestor', base, commit]).returncode:
        raise ValueError(f'Cannot verify previous public release tag {tag!r} as an ancestor; '
                         'check the tag and release commit history before rerunning')
    return subjects_since(base, commit)


def notes(repo, version, commit):
    previous = previous_release(releases(repo), version)
    return render_notes(release_subjects(previous['tag_name'], commit)) if previous else FIRST_RELEASE


def stable_parts(version):
    match = STABLE_VERSION.fullmatch(version)
    if match is None:
        raise ValueError('Automatic versioning requires stable vX.Y.Z versions; use the manual release flow')
    return tuple(map(int, match.groups()))


def version_key(version):
    if type(version) is not str or len(version) > 48 or VERSION_RE.fullmatch(version) is None:
        raise ValueError(f'Invalid release version {version!r}')
    core, separator, prerelease = version[1:].partition('-')
    parts = tuple(map(int, core.split('.')))
    if not separator:
        return parts, 1, ()
    tokens = tuple((0, int(item)) if item.isdigit() else (1, item)
                   for item in prerelease.split('.'))
    return parts, 0, tokens


def version_baseline(version, commit):
    def declared(data):
        text = data.decode('utf-8')
        return re.search(rf"(?m)^VERSION\s*=\s*['\"]{re.escape(version)}['\"]\s*$", text) is not None

    candidates = git('log', '--format=%H', '-S', version, commit, '--',
                     'OlivOSCockpit/contracts.py').splitlines()
    for candidate in candidates:
        try:
            if not declared(git('show', f'{candidate}:OlivOSCockpit/contracts.py', raw=True)):
                continue
        except subprocess.CalledProcessError:
            continue
        try:
            parent = git('rev-parse', '--verify', '--quiet', f'{candidate}^')
            try:
                parent_data = git('show', f'{parent}:OlivOSCockpit/contracts.py', raw=True)
            except subprocess.CalledProcessError:
                parent_data = b''
            if declared(parent_data):
                continue
        except subprocess.CalledProcessError:
            pass
        return candidate
    raise ValueError(f'Cannot locate the commit that set source version {version}; '
                     'use the manual release flow')


def next_release_version(repo, commit):
    current = release_version(ROOT)
    x, y, z = stable_parts(current)
    baseline = version_baseline(current, commit)
    subjects = subjects_since(baseline, commit)
    if any(re.fullmatch(r'chore\(release\)!:\s*\S.*', subject) for subject in subjects):
        return f'v{x + 1}.0.0'
    changes = {kind for kind, _ in functional_changes(subjects)}
    if 'feat' in changes:
        return f'v{x}.{y + 1}.0'
    if 'fix' in changes:
        return f'v{x}.{y}.{z + 1}'
    return None


def updated_version(relative, data, current, version):
    # shortcut: 声明格式固定；调整格式时同步这里和构建校验。
    line = VERSION_FILES[relative]
    pattern = rb'(?m)^' + re.escape(line.format(current).encode()) + rb'(?=\r?$)'
    updated, count = re.subn(pattern, line.format(version).encode(), data)
    if count != 1:
        raise ValueError(f'Expected one version declaration in {relative}')
    return updated


def write_version(version):
    current = release_version(ROOT)
    if version_key(version) <= version_key(current):
        raise ValueError(f'Refusing to replace source version {current} with non-increasing {version}')
    changes = {relative: updated_version(relative, (ROOT / relative).read_bytes(), current, version)
               for relative in VERSION_FILES}
    for relative, data in changes.items():
        (ROOT / relative).write_bytes(data)
    if release_version(ROOT) != version:
        raise ValueError('Version declarations were not updated consistently')


def require_testing_ci(repo, commit):
    runs = api(f'repos/{repo}/actions/workflows/test.yml/runs?'
               f'head_sha={commit}&branch=testing&per_page=10')['workflow_runs']
    run = next((row for row in runs if row.get('event') == 'workflow_dispatch'), {})
    if (run.get('head_sha') != commit or run.get('head_branch') != 'testing'
            or run.get('status') != 'completed' or run.get('conclusion') != 'success'
            or (run.get('head_repository') or {}).get('full_name', '').lower() != repo.lower()):
        raise ValueError(f'No successful testing workflow run for promoted SHA {commit}')


def create_version_commit(commit, version):
    if git('rev-parse', '--abbrev-ref', 'HEAD') != 'HEAD' or git('status', '--porcelain'):
        raise ValueError('Version bump requires a clean detached HEAD')
    write_version(version)
    git('add', '--', *VERSION_FILES)
    # 使用同一父提交的时间，使重跑定位到原来的版本提交。
    date = git('show', '-s', '--format=%cI', commit)
    identity = {'NAME': 'github-actions[bot]',
                'EMAIL': '41898282+github-actions[bot]@users.noreply.github.com', 'DATE': date}
    env = {**os.environ, **{f'GIT_{role}_{field}': value for role in ('AUTHOR', 'COMMITTER')
                           for field, value in identity.items()}}
    release_commit = git('-c', 'commit.gpgSign=false', 'commit-tree', git('write-tree'),
                         '-p', commit, '-m', f'chore(release): {version}', env=env)
    git('reset', '--soft', release_commit)
    return release_commit


def push_testing(commit, release_commit):
    auth = ('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential')
    tip = git(*auth, 'ls-remote', '--exit-code', 'origin', TESTING_REF).split()[0]
    if tip == release_commit:
        return
    if tip != commit:
        raise ValueError('testing moved after tests; refusing version push')
    # 上面的唯一父提交检查保证是快进；租约只用于拒绝并发更新。
    git(*auth, 'push', f'--force-with-lease={TESTING_REF}:{commit}', 'origin',
        f'{release_commit}:{TESTING_REF}')


def bump(repo, version=None):
    commit = git('rev-parse', '--verify', 'HEAD^{commit}')
    current = release_version(ROOT)
    if version is None:
        version = next_release_version(repo, commit)
        if version is None or version_key(version) <= version_key(current):
            return None
    else:
        key = version_key(version)
        if key == version_key(current):
            return None
        if key < version_key(current):
            raise ValueError(f'Refusing to replace source version {current} with non-increasing {version}')
    release_commit = create_version_commit(commit, version)
    push_testing(commit, release_commit)
    return version


def version_only_parent(commit, version):
    parents = git('rev-list', '--parents', '-n', '1', commit).split()[1:]
    if len(parents) != 1:
        return None
    promoted = parents[0]
    if (set(git('diff', '--name-only', '--no-renames', promoted, commit).splitlines()) != VERSION_FILES.keys()
            or git('diff', '--summary', '--no-renames', promoted, commit)):
        return None
    current = json.loads(git('show', f'{promoted}:OlivOSCockpit/app.json'))['version']
    for relative in VERSION_FILES:
        before = git('cat-file', 'blob', f'{promoted}:{relative}', raw=True)
        after = git('cat-file', 'blob', f'{commit}:{relative}', raw=True)
        if after != updated_version(relative, before, current, version):
            raise ValueError(f'Unexpected changes in version file {relative}')
    return promoted


def verify_promotion(repo, before):
    commit = git('rev-parse', '--verify', 'HEAD^{commit}')
    if re.fullmatch(r'[0-9a-f]{40}', before) is None or git('merge-base', before, commit) != before:
        raise ValueError('Automatic release requires a fast-forward of main')
    auto_error = None
    try:
        version = next_release_version(repo, commit)
    except ValueError as error:
        version, auto_error = None, error
    current = release_version(ROOT)
    if version == current:
        tested = version_only_parent(commit, current) or commit
        require_testing_ci(repo, tested)
        return current
    parent = version_only_parent(commit, current)
    if parent is not None:
        previous = previous_release(releases(repo))
        if previous is not None and version_key(current) > version_key(previous['tag_name']):
            require_testing_ci(repo, parent)
            return current
    if auto_error is not None:
        raise auto_error
    if version is None:
        return None
    raise ValueError(f'Main source version {current} must match candidate {version}; '
                     'bump on testing before promoting')


def check_tag(repo, version, commit):
    reference = api(f'repos/{repo}/git/ref/tags/{version}', missing_ok=True)
    if reference is None:
        return  # 草稿可先引用尚未创建的 tag，发布时按固定 commit 创建。
    target = reference['object']
    for _ in range(16):
        if target['type'] == 'commit' and target['sha'] == commit:
            return
        if target['type'] != 'tag':
            break
        target = api(f'repos/{repo}/git/tags/{target["sha"]}')['object']
    raise ValueError('Release tag points to a different commit or cannot be resolved')


def check_draft(release, version, commit):
    if (release['tag_name'] != version or not release['draft']
            or release['target_commitish'] != commit):
        raise ValueError('Release was published or changed; refusing to overwrite it')


def prepare(repo, version, state_path):
    if version != release_version(ROOT):
        raise ValueError('Requested version does not match plugin and skill')
    commit = git('rev-parse', '--verify', 'HEAD^{commit}')
    check_tag(repo, version, commit)
    current = next((row for row in releases(repo) if row['tag_name'] == version), None)
    body = notes(repo, version, commit)
    if current is not None:
        check_draft(current, version, commit)
    # shortcut: 重跑缺草稿统一按撤回处理；需要区分预留前失败时再持久化运行状态。
    elif int(os.environ.get('GITHUB_RUN_ATTEMPT', '1')) > 1:
        raise ValueError('Release draft is missing or withdrawn; start a new manual run')
    if current is None:
        current = api(f'repos/{repo}/releases', '--method', 'POST', body={
            'tag_name': version, 'target_commitish': commit, 'name': version,
            'body': body, 'draft': True, 'prerelease': '-' in version,
        })
        check_draft(current, version, commit)
    state_path.write_text(json.dumps({'repo': repo, 'version': version, 'commit': commit,
                                      'release_id': current['id']}) + '\n', encoding='utf-8')
    print(f'Reserved draft {version} (release ID {current["id"]})')


def publish(repo, state_path, assets):
    state = json.loads(state_path.read_text(encoding='utf-8'))
    version, commit = release_version(ROOT), git('rev-parse', '--verify', 'HEAD^{commit}')
    if (state['repo'], state['version'], state['commit']) != (repo, version, commit):
        raise ValueError('Release state does not match this checkout')
    endpoint = f'repos/{repo}/releases/{int(state["release_id"])}'
    check_draft(api(endpoint), version, commit)
    check_tag(repo, version, commit)
    expected = {'OlivOSCockpit.opk', 'OlivOSCockpitLite.opk', 'olivos-cockpit-skill.zip'}
    files = list(assets.iterdir())
    if ({path.name for path in files} != expected
            or any(path.is_symlink() or not path.is_file() for path in files)):
        raise ValueError('Expected exactly the Full OPK, Lite OPK and matching skill ZIP')
    # upload 不创建 Release；最终发布始终使用预留的 ID，删除后只会失败。
    subprocess.run(['gh', 'release', 'upload', version, '--repo', repo, '--clobber',
                    *[str(path) for path in sorted(files)]], check=True)
    check_draft(api(endpoint), version, commit)
    check_tag(repo, version, commit)
    # 上一版也可能在构建期间被撤回，发布前按仍公开的 Release 重新生成说明。
    body = notes(repo, version, commit)
    published = api(endpoint, '--method', 'PATCH', body={'body': body, 'draft': False})
    print(published['html_url'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    preparing = commands.add_parser('prepare')
    preparing.add_argument('--version', required=True)
    preparing.add_argument('--state', type=Path, required=True)
    publishing = commands.add_parser('publish')
    publishing.add_argument('--state', type=Path, required=True)
    publishing.add_argument('--assets', type=Path, required=True)
    promotion = commands.add_parser('verify-promotion')
    promotion.add_argument('--before', required=True)
    bumping = commands.add_parser('bump')
    bumping.add_argument('--version')
    args = parser.parse_args()
    repo = os.environ['GITHUB_REPOSITORY']
    if args.command == 'bump':
        version = bump(repo, args.version)
        if version is not None:
            print(f'Bumped testing to {version}')
    elif args.command == 'verify-promotion':
        if os.environ.get('GITHUB_EVENT_NAME') != 'push' or os.environ.get('GITHUB_REF') != 'refs/heads/main':
            parser.error('Promotion verification requires the main push event')
        version = verify_promotion(repo, args.before)
        if version is not None:
            print(f'Bumped testing to {version}')
    elif args.command == 'prepare':
        prepare(repo, args.version, args.state)
    else:
        publish(repo, args.state, args.assets)


if __name__ == '__main__':
    main()
