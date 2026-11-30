"""原生 OlivOS 优先级覆盖；Lite 只允许修改自身。"""

import hashlib
import json
from contextlib import contextmanager

from . import atomic_write, config, fs, host
from .contracts import (MAX_ENTRIES, MODE_FULL, MODE_LITE, NAMESPACE, Outcome, ToolError,
                        ToolSpec, check_json_budget, object_schema, validate_arguments)


_PRIORITY_PATH = fs.PRIORITY_PATH
_PRIORITY_NAME = _PRIORITY_PATH.split('/')[-1]
_PRIORITY_MAX = 2 ** 31
_PRIORITY_BYTES = 64 * 1024


def _priority_path(ctx):
    value = host.safe(lambda: getattr(getattr(ctx.olivos, 'pluginAPI', None),
                                     'plugin_priority_path', None))
    if value is None:
        return False
    if fs._relative_names(value) != ['conf', _PRIORITY_NAME]:
        raise ToolError('Host plugin priority path is not supported')
    return True


def _authorize(parent, name):
    lite = parent.context.permission_mode == MODE_LITE
    fs.authorize_rel(parent, name, write=True, priority_write=lite)


def _read_priority(parent):
    if parent is not None:
        _authorize(parent, _PRIORITY_NAME)
    if parent is None or atomic_write._absent(parent, _PRIORITY_NAME):
        return {'version': 1, 'plugins': {}}, None
    _info, raw = atomic_write._read_original(parent, _PRIORITY_NAME, _PRIORITY_BYTES)
    try:
        if raw.startswith(b'\xef\xbb\xbf'):
            raise ValueError('BOM is not accepted by the host')
        document = config._json(raw, 'Plugin priority file')
    except (config.ConfigError, ValueError):
        raise ToolError('Host plugin priority file is malformed') from None
    version = document.setdefault('version', 1)
    entries = document.setdefault('plugins', {})
    if type(version) is not int or version != 1 or type(entries) is not dict:
        raise ToolError('Host plugin priority file format is not supported')
    if len(entries) > MAX_ENTRIES:
        raise ToolError('Host plugin priority entry limit exceeded')
    return document, hashlib.sha256(raw).hexdigest()


@contextmanager
def _priority_document(ctx):
    supported = _priority_path(ctx)
    if not atomic_write.WRITE_LOCK.acquire(blocking=False):
        raise ToolError('Another configuration write is in progress')
    root = parent = None
    try:
        root = fs.open_root(ctx.root, context=ctx)
        if not atomic_write._absent(root, 'conf'):
            parent, kind = fs.open_rel(root, 'conf')
            if kind != 'dir':
                raise ToolError('Host configuration parent is not a directory')
        else:
            _authorize(root, _PRIORITY_PATH)
        document, revision = _read_priority(parent)
        if revision is not None and not supported:
            raise ToolError('Host plugin priority path is not supported')
        yield parent, document, revision
    finally:
        try:
            if parent is not None:
                fs.close(parent)
        finally:
            try:
                if root is not None:
                    fs.close(root)
            finally:
                atomic_write.WRITE_LOCK.release()


def _priority_content(document):
    if len(document['plugins']) > MAX_ENTRIES:
        raise ToolError('Host plugin priority entry limit exceeded')
    try:
        text = json.dumps(document, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n'
        check_json_budget(text)
        content = text.encode('ascii')
    except (ValueError, OverflowError, RecursionError):
        raise ToolError('Host plugin priority document cannot be safely written') from None
    if len(content) > _PRIORITY_BYTES:
        raise ToolError('Host plugin priority file is too large')
    return content


def _store_priority(parent, content, revision, check):
    if parent is None:
        raise ToolError('Host configuration directory is unavailable')
    return atomic_write.replace(parent, _PRIORITY_NAME, content, revision, _authorize, check,
                                temp_prefix=fs.PRIORITY_TEMP_PREFIX, limit=_PRIORITY_BYTES)


def _priority_target(ctx, namespace):
    catalog = host.plugin_catalog(ctx.proc)
    if catalog is not None:
        for item in catalog[2]:
            if item['namespace'] == namespace and 'namespace' not in item['unknown_fields']:
                return item
    raise ToolError('Loaded plugin namespace could not be verified')


def _priority_channel(ctx):
    channel = host.safe(lambda: (ctx.proc.sendControlEvent, ctx.proc.apply_plugin_priority,
                                 ctx.proc.Proc_info.control_queue))
    if (channel is host.MISSING or not callable(channel[0]) or not callable(channel[1])
            or host.safe(lambda: callable(getattr(channel[2], 'put', None))) is not True):
        raise ToolError('Native plugin priority reload is unavailable')
    return channel[0], channel[2]


def _snapshot(ctx, generation=None):
    mode = ctx.permission_mode
    current = host.snapshot(ctx)
    if (not isinstance(current, config.Snapshot) or not current.ready
            or mode not in (MODE_FULL, MODE_LITE)
            or (mode == MODE_FULL and not current.allows(host.REAL_ACCOUNT_WRITE, mode))
            or any(expected is not None and current.generation != expected
                   for expected in (generation, ctx.request_generation))):
        raise ToolError('Plugin priority write is not permitted or configuration changed')
    return current.generation


def cockpit_plugin_priority_update(ctx, args):
    lite = ctx.permission_mode == MODE_LITE
    validate_arguments(LITE_TOOL if lite else FULL_TOOL, args)
    namespace = args['namespace']
    if lite and namespace != NAMESPACE:
        raise ToolError('Lite can only change its own plugin priority')
    generation = _snapshot(ctx)
    setting = args['operation'] == 'set'
    priority = args.get('priority')
    if setting != ('priority' in args):
        raise ToolError('Supply priority for set only')
    if not _priority_path(ctx):
        raise ToolError('Host plugin priority path is not supported')
    _priority_channel(ctx)
    if not fs.updates_supported():
        raise ToolError('Secure file updates are not supported on this platform')

    def check():
        _snapshot(ctx, generation)
        return _priority_target(ctx, namespace)

    def before_replace():
        check()
        _priority_channel(ctx)

    check()
    result = {'namespace': namespace, 'priority_user': priority, 'reload_requested': False}
    try:
        with _priority_document(ctx) as (parent, document, revision):
            entries = document['plugins']
            old = entries.get(namespace)
            old_priority = old.get('priority') if type(old) is dict else old
            changed = (type(old_priority) is not int or old_priority != priority
                       if setting else namespace in entries)
            result.update(changed=changed, persisted=None)
            if changed:
                if setting:
                    entries[namespace] = {**(old if type(old) is dict else {}), 'priority': priority}
                else:
                    del entries[namespace]
                result['durability'] = _store_priority(
                    parent, _priority_content(document), revision, before_replace)
            result['persisted'] = True
            try:
                item = check()
                expected = priority if setting else item['priority_default']
                if (not changed and expected is not None and 'priority_user' not in item['unknown_fields']
                        and item['priority_user'] == priority and item['priority_effective'] == expected):
                    return Outcome(result)
                send, queue = _priority_channel(ctx)
                _snapshot(ctx, generation)
            except ToolError:
                result['error'] = 'Priority is persisted; reload was not requested'
                return Outcome(result, is_error=True)
            sent = host.safe(lambda: send('send', {
                'target': {'type': 'plugin', 'fliter': 'control_only'},
                'data': {'action': 'plugin_priority_reload'},
            }))
            if sent is host.MISSING or host.safe(lambda: ctx.proc.Proc_info.control_queue) is not queue:
                result['reload_requested'] = None
                result['error'] = 'Priority is persisted; reload submission could not be confirmed'
                return Outcome(result, is_error=True)
            result['reload_requested'] = True
            return Outcome(result)
    except atomic_write._UnverifiedCommit:
        result['error'] = atomic_write._UNVERIFIED
        return Outcome(result, is_error=True)
    except (OSError, UnicodeError):
        raise ToolError('Plugin priority update failed safely') from None


def _tool(lite):
    namespace = {'type': 'string', 'minLength': 1, 'maxLength': host.MAX_TEXT}
    if lite:
        namespace['enum'] = [NAMESPACE]
    scope = ('Lite can only change OlivOSCockpit itself.' if lite
             else 'Full write permission allows any loaded plugin, including OlivOSCockpit.')
    return ToolSpec(
        'cockpit_plugin_priority_update',
        'Set or reset the native OlivOS priority override for one exact loaded plugin namespace. '
        + scope + ' Requires confirm=true. Verify the applied priority with cockpit_plugin_loaded_list. '
        'No loader restart.',
        object_schema({
            'namespace': namespace,
            'operation': {'type': 'string', 'enum': ['set', 'reset']},
            'priority': {'type': 'integer', 'minimum': 0, 'maximum': _PRIORITY_MAX},
            'confirm': {'type': 'boolean', 'enum': [True]},
        }, ('namespace', 'operation', 'confirm')),
        cockpit_plugin_priority_update,
        read_only=False,
        required_permission=None if lite else host.REAL_ACCOUNT_WRITE,
    )


FULL_TOOL = _tool(lite=False)
LITE_TOOL = _tool(lite=True)
