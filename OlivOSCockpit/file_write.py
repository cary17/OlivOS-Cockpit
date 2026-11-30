"""Full 专属：仅替换其他插件数据目录内已存在的 UTF-8 配置文件。"""

import hashlib
import json
import posixpath
import re

from . import atomic_write, config, fs, host, redaction
from .contracts import (MAX_FILE, MAX_JSON_DEPTH, MODE_FULL, Outcome, ToolError, ToolSpec,
                        check_json_budget, object_schema, validate_arguments)

_SUFFIXES = frozenset(('.json', '.ini', '.toml', '.yaml', '.yml', '.conf', '.cfg'))
_SHA256 = re.compile(r'[0-9a-fA-F]{64}\Z')


def _has_marker(node, depth=0):
    """出站占位符是保留标记；已解码字符串中的命中（含 JSON 转义还原）都拒绝。"""
    if depth > MAX_JSON_DEPTH:
        raise OverflowError('JSON depth budget exceeded')
    if type(node) is str:
        return redaction.MARKER.casefold() in node.casefold()
    if type(node) is dict:
        return any(_has_marker(key, depth + 1) or _has_marker(value, depth + 1)
                   for key, value in node.items())
    if type(node) is list:
        return any(_has_marker(item, depth + 1) for item in node)
    return False


def _snapshot(ctx, generation=None):
    current = host.snapshot(ctx)
    if (current is None or current is host.MISSING
            or getattr(ctx, 'permission_mode', None) != MODE_FULL
            or getattr(current, 'valid', False) is not True
            or getattr(current, 'full_real_account_write', False) is not True
            or type(getattr(current, 'generation', None)) is not int):
        raise ToolError('Writing plugin configuration is not permitted')
    if any(expected is not None and current.generation != expected
           for expected in (generation, getattr(ctx, 'request_generation', None))):
        raise ToolError('Configuration changed; retry with the current policy')
    return current.generation


def _replace(ctx, parent, name, content, expected, generation, before_replace=None):
    if expected is None:
        raise ToolError('Existing configuration revision is required')
    durability = atomic_write.replace(
        parent, name, content, expected, lambda fd, leaf: fs.authorize_rel(fd, leaf, write=True),
        lambda: _snapshot(ctx, generation), before_replace=before_replace)
    return Outcome({'persisted': True, 'durability': durability,
                    'sha256': hashlib.sha256(content).hexdigest(), 'reloaded': False,
                    'note': 'File persisted; this does not mean the plugin has been reloaded'})


def cockpit_plugin_file_update(ctx, args):
    validate_arguments(TOOLS[0], args)
    generation = _snapshot(ctx)
    namespace, relative = args['namespace'], args['path']
    if (not namespace or namespace in ('.', '..') or '/' in namespace or '\\' in namespace
            or '\x00' in namespace or ':' in namespace
            or namespace.casefold() == config.NAMESPACE_DIR.casefold()):
        raise ToolError('Invalid or protected namespace')
    fs._component(namespace)
    if not relative:
        raise ToolError('Invalid configuration path')
    fs._relative_names(relative)
    relative = posixpath.normpath(relative)
    if posixpath.splitext(relative)[1].lower() not in _SUFFIXES:
        raise ToolError('Unsupported configuration file suffix')
    if not _SHA256.fullmatch(args['expected_sha256']):
        raise ToolError('expected_sha256 must be a SHA-256 hex digest')
    try:
        content = args['content'].encode('utf-8', 'strict')
        if len(content) > MAX_FILE:
            raise ToolError('Configuration content is too large')
        if redaction.MARKER.casefold() in args['content'].casefold():
            raise ToolError('Configuration content contains a reserved redaction placeholder')
        if relative.lower().endswith('.json'):
            # 解码前先限制嵌套与节点数，不依赖宿主的 recursionlimit。
            check_json_budget(args['content'])
            document = json.loads(args['content'], object_pairs_hook=config._unique,
                                  parse_constant=config._bad_constant, parse_float=str,
                                  parse_int=str)
            # 转义形式（如 \u005B）在解析后才现形；对解码后的字符串/键/列表统一复核。
            if _has_marker(document):
                raise ToolError('Configuration content contains a reserved redaction placeholder')
    except (UnicodeError, ValueError, OverflowError, RecursionError):
        raise ToolError('Configuration content is not valid UTF-8 or strict JSON') from None
    fs.require()
    if not fs.updates_supported():
        raise ToolError('Secure file updates are not supported on this platform')
    with atomic_write.WRITE_LOCK:
        _snapshot(ctx, generation)
        root = fs.open_root(ctx.data_root, context=ctx)
        try:
            parent_rel = posixpath.join(namespace, posixpath.dirname(relative))
            parent, kind = fs.open_rel(root, parent_rel)
        finally:
            fs.close(root)
        try:
            if kind != 'dir':
                raise ToolError('Configuration parent is not a directory')
            # 路径策略在 _replace 入口对同一目录句柄复核，这里不重复做按名预检。
            outcome = _replace(ctx, parent, posixpath.basename(relative), content,
                               args['expected_sha256'].lower(), generation)
            outcome.data.update(namespace=namespace, path=relative)
            return outcome
        except (OSError, UnicodeError):
            raise ToolError('Configuration update failed safely') from None
        finally:
            fs.close(parent)


TOOLS = (
    ToolSpec(
        'cockpit_plugin_file_update',
        'Replace an existing non-executable UTF-8 plugin configuration file under its data namespace. '
        'Requires the SHA-256 from a complete cockpit_data read and Full write permission. '
        'Atomic replacement is not cross-process compare-and-swap and does not reload the plugin.',
        object_schema({
            'namespace': {'type': 'string', 'minLength': 1, 'maxLength': 128},
            'path': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
            'expected_sha256': {'type': 'string', 'minLength': 64, 'maxLength': 64},
            'content': {'type': 'string', 'maxLength': MAX_FILE},
        }, ('namespace', 'path', 'expected_sha256', 'content')),
        cockpit_plugin_file_update,
        read_only=False,
        required_permission=config.PERMISSION_REAL_ACCOUNT_WRITE,
    ),
)
