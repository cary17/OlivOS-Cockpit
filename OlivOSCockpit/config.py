"""本地配置与脱敏规则：只读写控制目录内的两个文件，发布不可变快照。

本模块不监听端口、不导入 aiohttp；阻塞 I/O 只发生在监督线程内。
普通文件工具通过 fs 的路径策略永久拒绝访问控制目录（含临时文件）。
"""

import concurrent.futures
import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
import string
import threading
from dataclasses import dataclass, field, replace

from . import activity, fs
from .contracts import MODE_FULL, MODE_LITE, check_json_budget

CONFIG_NAME = 'config.json'
REDACTION_NAME = 'redaction.json'
NAMESPACE_DIR = 'OlivOSCockpit'
CONTROL_DIR = 'control'

MAX_FILE = 64 * 1024
# Room for grouping and a fallback port even for an already-full flat file.
MAX_CONFIG_FILE = MAX_FILE + 256
CONFIG_VERSION = 3
MAX_DENIED_PATHS = 256
MAX_RULES = 256
MAX_PATH_CHARS = 1024
MAX_RULE_CHARS = 128
MAX_HOST_CHARS = 255
MAX_KEY_CHARS = 96

DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8767
KEY_PREFIX = 'OlivOS-'
POLL_INTERVAL = 1.0
# 同一指纹的写回失败后，约每 10 个轮询周期自动重试一次，避免每次轮询都重试和刷日志。
REWRITE_RETRY_POLLS = 10

VERIFYING = 'Configuration changed; verifying'
NOT_LOADED = 'Configuration not loaded'
STOPPED = 'Configuration monitor stopped'

PERMISSION_REAL_ACCOUNT_READ = 'real_account_read'
PERMISSION_REAL_ACCOUNT_WRITE = 'real_account_write'
PERMISSION_LOW_LEVEL_ACCESS = 'low_level_access'
PERMISSION_PLUGIN_MANAGE = 'plugin_manage'

_KEY_RE = re.compile(r'OlivOS-[A-Za-z0-9]{32,64}\Z')
_KEY_ALPHABET = string.ascii_letters + string.digits
_KEY_SUFFIX = 48
_DIR_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_CLOEXEC', 0)
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_DIR_FLAGS |= _NOFOLLOW
_FILE_FLAGS = (os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | _NOFOLLOW
               | getattr(os, 'O_NONBLOCK', 0))
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_CLOEXEC', 0) | _NOFOLLOW


class ConfigError(Exception):
    """固定安全错误；不携带文件内容或凭据。"""

    def __init__(self, message, category='invalid_field'):
        super().__init__(message)
        self.category = category


_CONFIG_LAYOUT = {
    'enabled': 'enabled',
    'server': {'listen_host': 'listen_host', 'listen_port': 'listen_port', 'api_key': 'api_key'},
    'privacy': {'redaction_enabled': 'redaction_enabled', 'denied_paths': 'denied_paths'},
    'permissions': {
        'lite': {'real_account_read': 'lite_real_account_read'},
        'full': {'real_account_write': {
            'enabled': 'full_real_account_write',
            'low_level_access': 'full_low_level_access',
            'plugin_manage': 'full_plugin_manage',
        }},
    },
}

# WebUI 单次只接受一个开关、一组监听端点或密钥重置；字段名与 Snapshot 同名。
WEBUI_SWITCHES_FULL = frozenset((
    'enabled', 'redaction_enabled',
    'full_real_account_write', 'full_low_level_access', 'full_plugin_manage',
))
WEBUI_SWITCHES_LITE = frozenset(('enabled', 'redaction_enabled', 'lite_real_account_read'))
WEBUI_ENDPOINT_KEYS = frozenset(('listen_host', 'listen_port'))
# 子开关开启时总控必须已开启；这里只校验目标值，不改写总控。
WEBUI_MASTER_SWITCHES = {
    'full_low_level_access': 'full_real_account_write',
    'full_plugin_manage': 'full_real_account_write',
}


def _flat_template():
    return {
        'enabled': False,
        'listen_host': DEFAULT_HOST,
        'listen_port': DEFAULT_PORT,
        'api_key': '',
        'redaction_enabled': True,
        'lite_real_account_read': False,
        'full_real_account_write': False,
        'full_low_level_access': False,
        'denied_paths': [],
        'full_plugin_manage': False,
    }


def _nest_config(flat, layout=_CONFIG_LAYOUT):
    nested = {}
    for key, child in layout.items():
        if isinstance(child, dict):
            group = _nest_config(flat, child)
            if group:
                nested[key] = group
        elif child in flat:
            nested[key] = flat[child]
    return nested


def _group_config(flat):
    return {'version': CONFIG_VERSION, **_nest_config(flat)}


def config_template():
    return _group_config(_flat_template())


def redaction_template():
    return {'redact_fields': [], 'allow_fields': []}


@dataclass(frozen=True)
class Snapshot:
    """不可变策略快照；api_key 不进入 repr。"""

    listen_host: str = DEFAULT_HOST
    listen_port: int = DEFAULT_PORT
    api_key: str = field(default='', repr=False)
    redaction_enabled: bool = True
    lite_real_account_read: bool = False
    full_real_account_write: bool = False
    full_low_level_access: bool = False
    denied_paths: tuple = ()
    redact_fields: tuple = ()
    allow_fields: tuple = ()
    valid: bool = False
    error: str | None = None
    generation: int = 0
    fingerprint: str | None = None
    full_plugin_manage: bool = False
    enabled: bool = False

    @property
    def ready(self):
        return self.valid and self.enabled and bool(self.api_key)

    def allows(self, permission, mode):
        """默认拒绝；Lite 忽略 Full 专属字段，只在调用层判定。"""
        if not self.valid or not self.enabled or mode not in (MODE_FULL, MODE_LITE):
            return False
        if permission is None:
            return True
        if permission == PERMISSION_REAL_ACCOUNT_READ:
            return mode == MODE_FULL or self.lite_real_account_read
        if permission == PERMISSION_REAL_ACCOUNT_WRITE:
            return mode == MODE_FULL and self.full_real_account_write
        if permission == PERMISSION_LOW_LEVEL_ACCESS:
            return (mode == MODE_FULL and self.full_real_account_write
                    and self.full_low_level_access)
        if permission == PERMISSION_PLUGIN_MANAGE:
            return (mode == MODE_FULL and self.ready and self.full_real_account_write
                    and self.full_plugin_manage)
        return False


def control_dir(data_root):
    try:
        data_root = fs._absolute(data_root)
    except fs.ToolError:
        return None
    return os.path.join(data_root, NAMESPACE_DIR, CONTROL_DIR)


def is_protected(data_root, path):
    """控制目录及其临时文件对所有普通文件入口永久禁止；无法确认时拒绝。

    纯路径判断，按组件比较；实际打开仍需 fs 的目录 fd 与身份校验。
    """
    control = control_dir(data_root)
    if control is None:
        return True
    if (type(path) is not str or not path or '\x00' in path
            or '..' in path.replace('\\', '/').split('/')):
        return True
    # Python 3.13 不再将有根无盘符的 Windows 路径视为绝对路径，不能借拼接补盘符。
    if fs._WINDOWS and os.path.splitdrive(path)[0] == '' and path[0] in '/\\':
        return True
    target = path if os.path.isabs(path) else os.path.join(data_root, path)
    try:
        target = os.path.normcase(fs._absolute(target))
        control = os.path.normcase(control)
        return os.path.commonpath((target, control)) == control
    except (fs.ToolError, ValueError, OSError):
        return True


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _bad_constant(_name):
    raise ValueError('non-finite number')


def _json(raw, label):
    if raw.startswith(b'\xef\xbb\xbf'):
        raw = raw[3:]
    try:
        text = raw.decode('utf-8', 'strict')
        check_json_budget(text)
        value = json.loads(text, object_pairs_hook=_unique, parse_constant=_bad_constant)
    except (UnicodeDecodeError, ValueError, OverflowError, RecursionError):
        raise ConfigError(label + ' is not valid JSON', 'invalid_json') from None
    if type(value) is not dict:
        raise ConfigError(label + ' must be a JSON object', 'invalid_json')
    return value


def _known(data, template, label):
    if set(data) - set(template):
        raise ConfigError('Unknown ' + label + ' field')


def _boolean(data, key, default):
    value = data.get(key, default)
    if type(value) is not bool:
        raise ConfigError(key + ' must be true or false')
    return value


def _strings(data, key, max_chars, max_count):
    value = data.get(key, [])
    if type(value) is not list or len(value) > max_count:
        raise ConfigError('%s must be a list of at most %d strings' % (key, max_count))
    result = []
    for item in value:
        if type(item) is not str or not item or len(item) > max_chars or '\x00' in item:
            raise ConfigError('%s entries must be non-empty strings of at most %d characters without NUL'
                              % (key, max_chars))
        if item not in result:
            result.append(item)
    return tuple(result)


def _host(value):
    if type(value) is not str or not value or len(value) > MAX_HOST_CHARS or '\x00' in value:
        raise ConfigError('listen_host must be localhost or an IP address')
    if value == 'localhost':
        return value
    try:
        ipaddress.ip_address(value)
    except ValueError:
        raise ConfigError('listen_host must be localhost or an IP address') from None
    return value


def _port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ConfigError('listen_port must be an integer from 1 to 65535')
    return value


def _api_key(value):
    if type(value) is not str or len(value) > MAX_KEY_CHARS:
        raise ConfigError('api_key must be a string of at most %d characters' % MAX_KEY_CHARS)
    if not value:
        return ''
    if not _KEY_RE.match(value):
        raise ConfigError('api_key must start with OlivOS- followed by 32–64 ASCII letters and digits')
    suffix = value[len(KEY_PREFIX):]
    if not (any('A' <= char <= 'Z' for char in suffix)
            and any('a' <= char <= 'z' for char in suffix)
            and any('0' <= char <= '9' for char in suffix)):
        raise ConfigError('api_key must contain upper- and lowercase letters and a digit')
    return value


def _new_api_key():
    """生成符合 _api_key 的随机 key；不合格随机串重试，不发布无效值。"""
    for _ in range(64):
        value = KEY_PREFIX + ''.join(secrets.choice(_KEY_ALPHABET) for _ in range(_KEY_SUFFIX))
        try:
            return _api_key(value)
        except ConfigError:
            pass
    raise ConfigError('api_key could not be generated', 'key_generation_failed')


def _webui_allowed(target, mode, values):
    """按档位与总控复核规范化目标；参数在入队和提交前各校验一次。"""
    if mode not in (MODE_FULL, MODE_LITE):
        return False
    if target[0] == 'switch':
        name, value = target[1], target[2]
        allowed = WEBUI_SWITCHES_LITE if mode == MODE_LITE else WEBUI_SWITCHES_FULL
        if name not in allowed:
            return False
        master = WEBUI_MASTER_SWITCHES.get(name)
        if master and value:
            return (values[master] if type(values) is dict else getattr(values, master)) is True
        return True
    return target[0] in ('endpoint', 'reset_key')


def _webui_target(changes, mode, values):
    """规范化 WebUI 目标；非法形状、档位或总控状态返回 None，不做 I/O。"""
    if mode not in (MODE_FULL, MODE_LITE) or type(changes) is not dict or not 1 <= len(changes) <= 2:
        return None
    keys = set(changes)
    if keys == {'reset_key'}:
        # 只有独立的密钥重置操作可携带 reset_key；update 混入该项按非法形状拒绝。
        return ('reset_key',) if changes['reset_key'] is True else None
    if keys == WEBUI_ENDPOINT_KEYS:
        try:
            host = _host(changes['listen_host'])
            port = _port(changes['listen_port'])
        except ConfigError:
            return None
        # 文件配置可保留原生 IPv6 zone ID；WebUI 提交不允许 '%'（避免作用域注入）。
        return None if '%' in host else ('endpoint', host, port)
    if len(changes) == 1:
        name, value = next(iter(changes.items()))
        if type(value) is not bool:
            return None
        target = ('switch', name, value)
        return target if _webui_allowed(target, mode, values) else None
    return None


def _webui_guard(request):
    """提交前复核 owner/官方 OPK；guard 不得调用 manager.snapshot。异常按拒绝处理。"""
    try:
        return bool(request['guard']())
    except BaseException:
        return False


def _webui_noop(target, snapshot):
    if target[0] == 'switch':
        return getattr(snapshot, target[1]) == target[2]
    if target[0] == 'endpoint':
        return (snapshot.listen_host == target[1] and snapshot.listen_port == target[2])
    return False


def _apply_webui_target(data, target):
    """只改目标字段；server 组缺失时创建，其他组与两档字段原样保留。"""
    if target[0] == 'switch':
        # 复用 v3 布局，只合入目标叶子，保留用户省略的其他字段。
        patch = _nest_config({target[1]: target[2]})
        while True:
            name, value = next(iter(patch.items()))
            if type(value) is not dict:
                data[name] = value
                return
            data, patch = data.setdefault(name, {}), value
    server = data.setdefault('server', {})
    if target[0] == 'endpoint':
        server['listen_host'] = target[1]
        server['listen_port'] = target[2]
    else:
        server['api_key'] = _new_api_key()


def _flatten_config(data, layout, label):
    if type(data) is not dict:
        raise ConfigError(label + ' must be a JSON object')
    _known(data, layout, label)
    flat = {}
    for key, value in data.items():
        child = layout[key]
        if isinstance(child, dict):
            flat.update(_flatten_config(value, child, label + '.' + key))
        else:
            flat[child] = value
    return flat


def _merge_opk_permissions(data, prefix=''):
    install, delete, manage = (prefix + name for name in ('plugin_install', 'plugin_delete', 'plugin_manage'))
    if manage in data:
        raise ConfigError('Unknown legacy OPK permission field')
    installed = _boolean(data, install, False)
    deleted = _boolean(data, delete, False)
    data.pop(install, None)
    data.pop(delete, None)
    # Omit the default false so even a legacy file at its byte limit can migrate.
    if installed and deleted:
        data[manage] = True
    return installed != deleted


def _upgrade_config(data):
    if 'version' not in data:
        # Legacy flat files predate enabled; it only exists in v3 documents.
        allowed = (set(_flat_template()) - {'full_plugin_manage', 'enabled'}
                   | {'full_plugin_install', 'full_plugin_delete'})
        _known(data, allowed, CONFIG_NAME)
        reduced = _merge_opk_permissions(data, 'full_')
        return _group_config(data), reduced
    if type(data['version']) is int and data['version'] == 2:
        if 'enabled' in data:
            # v2 没有顶层 enabled；迁移前拒绝，不静默当作 v3 字段接受。嵌套 enabled 不受影响。
            raise ConfigError('Unknown ' + CONFIG_NAME + ' field')
        data['version'] = CONFIG_VERSION
        write = data
        for group in ('permissions', 'full', 'real_account_write'):
            write = write.get(group)
            if type(write) is not dict:
                # _config_values rejects malformed groups and accepts omitted groups.
                return data, False
        return data, _merge_opk_permissions(write)
    return data, False


def _config_values(data):
    if type(data.get('version')) is not int or data['version'] != CONFIG_VERSION:
        raise ConfigError('Unsupported config.json version')
    data = _flatten_config({key: value for key, value in data.items() if key != 'version'},
                           _CONFIG_LAYOUT, CONFIG_NAME)
    return {
        'enabled': _boolean(data, 'enabled', False),
        'listen_host': _host(data.get('listen_host', DEFAULT_HOST)),
        'listen_port': _port(data.get('listen_port', DEFAULT_PORT)),
        'api_key': _api_key(data.get('api_key', '')),
        'redaction_enabled': _boolean(data, 'redaction_enabled', True),
        'lite_real_account_read': _boolean(data, 'lite_real_account_read', False),
        'full_real_account_write': _boolean(data, 'full_real_account_write', False),
        'full_low_level_access': _boolean(data, 'full_low_level_access', False),
        'denied_paths': _strings(data, 'denied_paths', MAX_PATH_CHARS, MAX_DENIED_PATHS),
        'full_plugin_manage': _boolean(data, 'full_plugin_manage', False),
    }


def _redaction_values(data):
    _known(data, redaction_template(), REDACTION_NAME)
    values = {
        'redact_fields': _strings(data, 'redact_fields', MAX_RULE_CHARS, MAX_RULES),
        'allow_fields': _strings(data, 'allow_fields', MAX_RULE_CHARS, MAX_RULES),
    }
    for key, fields in values.items():
        if any(len(item.casefold()) > MAX_RULE_CHARS for item in fields):
            raise ConfigError('%s entries exceed %d characters after case folding'
                              % (key, MAX_RULE_CHARS))
    return values


def _encode(template):
    return (json.dumps(template, ensure_ascii=False, indent=2) + '\n').encode('utf-8', 'backslashreplace')


def _encode_config(data):
    encoded = _encode(data)
    if len(encoded) > MAX_CONFIG_FILE:
        encoded = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'backslashreplace')
    if len(encoded) > MAX_CONFIG_FILE:
        raise _too_large(CONFIG_NAME, MAX_CONFIG_FILE)
    return encoded


def _too_large(name, limit):
    size = '64 KiB' if limit == MAX_FILE else '64 KiB + 256 bytes'
    return ConfigError(name + ' exceeds the ' + size + ' limit; reduce configured entries',
                       'file_too_large')


def _config_document(raw):
    data = _json(raw, CONFIG_NAME)
    if 'version' not in data and len(raw) > MAX_FILE:
        raise _too_large(CONFIG_NAME, MAX_FILE)
    return data


def _read_bounded(fd, limit, name):
    chunks = []
    total = 0
    while total <= limit:
        try:
            chunk = fs.read(fd, min(65536, limit + 1 - total))
        except OSError:
            raise ConfigError(name + ' could not be read; check file type and permissions',
                              'file_unreadable') from None
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > limit:
        raise _too_large(name, limit)
    return b''.join(chunks)


def _read_file(dir_fd, name):
    try:
        fd = fs.open_file(name, _FILE_FLAGS, dir_fd=dir_fd, directory=False)
    except FileNotFoundError:
        raise ConfigError(name + ' is missing', 'file_missing') from None
    except OSError:
        raise ConfigError(name + ' could not be read; check file type and permissions',
                          'file_unreadable') from None
    try:
        info = fs.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError(name + ' is not a regular file', 'file_type')
        limit = MAX_CONFIG_FILE if name == CONFIG_NAME else MAX_FILE
        if info.st_size > limit:
            raise _too_large(name, limit)
        data = _read_bounded(fd, limit, name)
        return data, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    except OSError:
        raise ConfigError(name + ' could not be read; check file type and permissions',
                          'file_unreadable') from None
    finally:
        fs.close(fd)


def _remove_temp(dir_fd, temp, fd):
    try:
        staged = fs.stat_at(temp, dir_fd=dir_fd, follow_symlinks=False)
        owned = fs.fstat(fd)
        if (staged.st_dev, staged.st_ino) == (owned.st_dev, owned.st_ino):
            fs.unlink(temp, dir_fd=dir_fd)
    except OSError:
        pass


def _write_temp(dir_fd, name, data, original_info=None):
    temp = '.' + name + '.' + secrets.token_hex(8) + '.tmp'
    try:
        fd = fs.open_file(temp, _WRITE_FLAGS, 0o600, dir_fd=dir_fd, directory=False)
    except OSError:
        raise ConfigError(name + ' could not be written; check directory permissions and free space',
                          'file_write_failed') from None
    try:
        offset = 0
        while offset < len(data):
            written = fs.write(fd, data[offset:])
            if written <= 0:
                raise ConfigError(name + ' could not be written; check directory permissions and free space',
                                  'file_write_failed')
            offset += written
        if original_info is not None:
            fs.preserve_permissions(fd, original_info)
        fs.fsync(fd)
        return temp, fd
    except BaseException as exc:
        try:
            _remove_temp(dir_fd, temp, fd)
        finally:
            fs.close(fd)
        if isinstance(exc, OSError):
            raise ConfigError(name + ' could not be written; check directory permissions and free space',
                              'file_write_failed') from None
        raise


def _create_new(dir_fd, name, data):
    """临时文件 + fsync；用 link 发布，绝不覆盖已存在文件。"""
    temp, fd = _write_temp(dir_fd, name, data)
    try:
        staged = fs.stat_at(temp, dir_fd=dir_fd, follow_symlinks=False)
        owner = fs.fstat(fd)
        if (staged.st_dev, staged.st_ino) != (owner.st_dev, owner.st_ino):
            raise ConfigError(name + ' staging file changed before publication', 'staging_changed')
        try:
            fs.link(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except FileExistsError:
            return False
    except OSError:
        raise ConfigError(name + ' could not be written; check directory permissions and free space',
                          'file_write_failed') from None
    finally:
        try:
            _remove_temp(dir_fd, temp, fd)
        finally:
            fs.close(fd)
    try:
        fs.fsync(dir_fd)
    except OSError:
        pass
    return True


def _replace_file(dir_fd, name, data, expected_identity, guard=None):
    """保留原权限并原子替换；提交后核验本进程暂存对象及完整内容，不提供 CAS。"""
    original = None
    try:
        original = fs.open_file(name, _FILE_FLAGS, dir_fd=dir_fd, directory=False)
        original_info = fs.fstat(original)
    except OSError:
        return None
    finally:
        if original is not None:
            fs.close(original)
    if (original_info.st_dev, original_info.st_ino, original_info.st_size,
            original_info.st_mtime_ns) != expected_identity:
        return None
    temp, fd = _write_temp(dir_fd, name, data, original_info)
    replaced = False
    try:
        try:
            info = fs.stat_at(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return None
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != expected_identity:
            return None
        staged = fs.stat_at(temp, dir_fd=dir_fd, follow_symlinks=False)
        owner = fs.fstat(fd)
        if (staged.st_dev, staged.st_ino) != (owner.st_dev, owner.st_ino):
            raise ConfigError(name + ' staging file changed before publication', 'staging_changed')
        if guard is not None and not guard():
            return None
        fs.replace(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
        try:
            fs.fsync(dir_fd)
        except OSError:
            pass
        raw, identity = _read_file(dir_fd, name)
        if raw != data or identity[:2] != (owner.st_dev, owner.st_ino):
            raise ConfigError(name + ' could not be verified after write-back', 'writeback_verification_failed')
        return identity
    except OSError:
        raise ConfigError(name + ' could not be written; check directory permissions and free space',
                          'file_write_failed') from None
    finally:
        try:
            if not replaced:
                _remove_temp(dir_fd, temp, fd)
        finally:
            fs.close(fd)


def _child_dir(parent_fd, name, create):
    try:
        return fs.open_file(name, _DIR_FLAGS, dir_fd=parent_fd, directory=True)
    except FileNotFoundError:
        if not create:
            raise ConfigError('Control directory is missing; check the plugin data root',
                              'directory_missing') from None
    except OSError:
        raise ConfigError('Control directory unavailable; check the plugin data root and permissions',
                          'directory_unavailable') from None
    try:
        fs.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    except OSError:
        raise ConfigError('Control directory unavailable; check the plugin data root and permissions',
                          'directory_unavailable') from None
    try:
        return fs.open_file(name, _DIR_FLAGS, dir_fd=parent_fd, directory=True)
    except OSError:
        raise ConfigError('Control directory unavailable; check the plugin data root and permissions',
                          'directory_unavailable') from None


def _fingerprint(parts):
    digest = hashlib.sha256()
    for name, data, identity in parts:
        digest.update(name.encode('ascii'))
        digest.update(repr(identity).encode('ascii'))
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    return digest.hexdigest()


class ConfigManager:
    """线程安全快照与变更回调；run_forever 由 main 的唯一 daemon 线程调用。"""

    def __init__(self, data_root, mode=MODE_FULL):
        self.data_root = data_root
        self.mode = mode
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pending = None
        self._rewrite_retry_in = 0
        self._seeded = False
        self._generation = 0
        self._notify_cb = None
        self._log_cb = None
        self._tick_cb = None
        self._snapshot = Snapshot(valid=False, error=NOT_LOADED)
        self._published_key = (False, NOT_LOADED, None)
        # 至多一个服务启动端口写回请求；由监督线程执行 I/O 并确认发布。
        self._write_request = None
        # 至多一个 WebUI 写入请求；与端口写回分开排队，仍由同一监督线程执行。
        self._webui_request = None
        # 本插件自动迁移/补写产生的指纹；下次稳定发布归因给 system。
        self._system_fingerprint = None
        self.activity = activity.Activity(mode)

    def prepare(self):
        """初始化阶段只记录默认快照，不做 I/O。"""
        return self._snapshot

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def peek_snapshot(self):
        """宿主事件回调只读已发布的不可变对象，不等待监视器锁。"""
        return self._snapshot

    @property
    def stopped(self):
        return self._stop.is_set()

    def set_notify(self, callback):
        self._notify_cb = callback if callable(callback) else None

    def set_tick(self, callback):
        """监督循环每秒的只读接缝；回调不得发布配置或做阻塞 I/O。"""
        self._tick_cb = callback if callable(callback) else None

    def set_log(self, callback):
        self._log_cb = callback if callable(callback) else None

    def allowed(self, permission=None):
        return self.snapshot().allows(permission, self.mode)

    def request_listen_port(self, port, expected_fingerprint):
        """请求把实际监听端口写回配置；返回一次性 Future，或 None。

        只接受当前有效且指纹一致的快照；同一时刻至多一个请求。写回与
        两次观测确认都由监督线程完成，调用线程不做文件 I/O。
        """
        if (type(port) is not int or not 1 <= port <= 65535
                or type(expected_fingerprint) is not str or not expected_fingerprint):
            return None
        future = concurrent.futures.Future()
        with self._lock:
            if self._stop.is_set() or self._write_request is not None:
                return None
            current = self._snapshot
            if (not current.valid or not current.ready
                    or current.fingerprint != expected_fingerprint):
                return None
            self._write_request = {
                'port': port,
                'expected': expected_fingerprint,
                'future': future,
                'state': 'pending',
                'fingerprint': None,
            }
        return future

    def request_webui(self, changes, generation, guard):
        """排队一次 WebUI 配置写入；返回一次性 Future，或 None。

        只接受已稳定发布的有效快照（enabled 可为 false），并与入队代次一致。
        每次至多一个待写请求；任何 I/O、校验与最终发布都在监督线程内完成。
        Future 成功时为稳定发布的新 Snapshot，失败或停止为 None。
        """
        if type(generation) is not int or not callable(guard):
            return None
        future = concurrent.futures.Future()
        with self._lock:
            if self._stop.is_set() or self._webui_request is not None:
                return None
            current = self._snapshot
            if not current.valid or current.generation != generation:
                return None
            target = _webui_target(changes, self.mode, current)
            if target is None:
                return None
            self._webui_request = {
                'target': target,
                'generation': generation,
                'expected': current.fingerprint,
                'guard': guard,
                'future': future,
                'state': 'pending',
                'fingerprint': None,
            }
        return future

    def stop(self):
        """非阻塞撤权并停止：清 pending、快照失效且无 key、递增 generation。

        在自身锁内完成失效更新，停止后的迟到 commit/ready 不再发布；
        stop 自己的失效更新不受停止 guard 拦截。待写回请求在锁外结束。
        """
        with self._lock:
            self._stop.set()
            self._pending = None
            self._generation += 1
            self._snapshot = Snapshot(valid=False, error=STOPPED,
                                      generation=self._generation)
            self._published_key = (False, STOPPED, None)
            request = self._write_request
            self._write_request = None
            webui = self._webui_request
            self._webui_request = None
        if request is not None:
            self._resolve(request, False)
        if webui is not None:
            self._resolve_webui(webui, None)

    def refresh(self):
        """在调用线程执行一次有界轮询；监督线程也使用它。"""
        try:
            self._poll_once()
        except ConfigError as exc:
            self._fail(str(exc), exc.category)
        except fs.ToolError:
            self._fail('Control directory unavailable; check the plugin data root and permissions',
                       'directory_unavailable')
        except OSError:
            self._fail('Control files unavailable; check the plugin data root and permissions',
                       'file_unreadable')

    def run_forever(self):
        """在调用方的 daemon 线程内轮询；重复调用不会产生第二个监视器。"""
        failed = set()

        def run(action, message):
            try:
                action()
            except BaseException:
                if message not in failed:
                    failed.add(message)
                    self._log(message, 4)
            else:
                failed.discard(message)

        while not self._stop.is_set():
            run(self.refresh, 'config.poll_failed: Unexpected error while polling control files.')
            run(self._process_write_request, 'config.writeback_failed: Unexpected error while processing port write-back.')
            run(self._process_webui_request, 'config.webui_failed: Unexpected error while processing a WebUI update.')
            tick = self._tick_cb
            if tick is not None and not self._stop.is_set():
                run(tick, 'config.tick_failed: Unexpected error in the supervision callback.')
            if self._stop.wait(POLL_INTERVAL):
                return

    def _log(self, message, level):
        callback = self._log_cb
        if callback is None:
            return
        try:
            callback(message, level)
        except BaseException:
            pass

    def _notify(self, snapshot):
        if snapshot is None:
            return
        callback = self._notify_cb
        if callback is None:
            return
        try:
            callback(snapshot)
        except BaseException:
            pass

    def _commit_locked(self, snapshot, source='file'):
        if self._stop.is_set():
            # 已停止：迟到轮询不得重新发布或恢复授权；stop 自身更新在加锁内直接写入。
            return None
        key = (snapshot.valid, snapshot.error, snapshot.fingerprint)
        if key == self._published_key:
            return None
        self._generation += 1
        snapshot = replace(snapshot, generation=self._generation)
        self._snapshot = snapshot
        self._published_key = key
        self._record_activity(snapshot, source)
        return snapshot

    def _record_activity(self, snapshot, source):
        """活动归因只接收已发布快照；验证中与异常不得打断配置监督。"""
        if snapshot is None or snapshot.error == VERIFYING:
            return
        try:
            self.activity.config(snapshot, source)
        except BaseException:
            pass

    def _observation_source(self, fingerprint):
        """在 _observe 的锁内判定本次稳定发布的来源。"""
        request = self._webui_request
        if (request is not None and request['state'] == 'written'
                and request['fingerprint'] == fingerprint):
            return 'web'
        request = self._write_request
        if (request is not None and request['state'] == 'written'
                and request['fingerprint'] == fingerprint):
            return 'system'
        return 'system' if self._system_fingerprint == fingerprint else 'file'

    def _fail(self, message, category, *, rewrite_fingerprint=None):
        with self._lock:
            if self._stop.is_set():
                return
            self._pending = rewrite_fingerprint
            self._rewrite_retry_in = REWRITE_RETRY_POLLS if rewrite_fingerprint else 0
            published = self._commit_locked(Snapshot(valid=False, error=message, fingerprint=rewrite_fingerprint))
        if published is not None:
            self._log('config.%s: %s' % (category, message), 3)
        self._notify(published)

    def _observe(self, fingerprint, values, rewrite=False):
        with self._lock:
            if self._stop.is_set():
                return
            current = self._snapshot
            if current.valid and current.fingerprint == fingerprint:
                self._pending = None
                return
            if self._pending == fingerprint:
                if self._rewrite_retry_in:
                    self._rewrite_retry_in -= 1
                    return
                self._pending = None
                if rewrite:
                    # 仅在两次稳定读取后重写旧格式或补写 key/enabled，且不先授权。
                    return True
                published = self._commit_locked(
                    Snapshot(valid=True, error=None, fingerprint=fingerprint, **values),
                    source=self._observation_source(fingerprint))
            else:
                self._rewrite_retry_in = 0
                self._pending = fingerprint
                if (current.valid is False and current.error == VERIFYING
                        and current.fingerprint == fingerprint):
                    return
                # 内容或文件身份变化时先撤权，稳定确认后再发布。
                published = self._commit_locked(
                    Snapshot(valid=False, error=VERIFYING, fingerprint=fingerprint))
        self._notify(published)

    def _resolve(self, request, result):
        """锁外完成 Future；等待方可能已取消或超时。"""
        future = request.get('future') if type(request) is dict else None
        if future is None:
            return
        try:
            if not future.done():
                future.set_result(result is True)
        except BaseException:
            pass

    def _finish_write(self, request, result):
        with self._lock:
            if self._write_request is request:
                self._write_request = None
        self._resolve(request, result)

    def _process_write_request(self):
        """监督线程的写回接缝：先 refresh 观测，再处理至多一个请求。"""
        with self._lock:
            request = self._write_request
            if request is None:
                return
            future = request['future']
            if future.done():
                self._write_request = None
                return
            state = request['state']
        if self._stop.is_set():
            self._finish_write(request, False)
            return
        try:
            if state == 'pending':
                self._write_port(request)
            else:
                self._confirm_write(request)
        except BaseException:
            self._finish_write(request, False)

    def _write_port(self, request):
        port = request['port']
        expected = request['expected']
        try:
            dir_fd = self._control_fd(create=False)
        except ConfigError:
            self._finish_write(request, False)
            return
        try:
            config_file = _read_file(dir_fd, CONFIG_NAME)
            redaction_file = _read_file(dir_fd, REDACTION_NAME)
            current = _fingerprint(((CONFIG_NAME, *config_file), (REDACTION_NAME, *redaction_file)))
            if current != expected:
                self._finish_write(request, False)
                return
            data = _config_document(config_file[0])
            values = _config_values(data)
            if values['listen_port'] == port:
                self._finish_write(request, False)
                return
            # Only the confirmed listener port changes; omitted settings stay omitted.
            data.setdefault('server', {})['listen_port'] = port
            encoded = _encode_config(data)
            identity = _replace_file(dir_fd, CONFIG_NAME, encoded, config_file[1],
                                     lambda: self._current_pair(dir_fd, config_file, redaction_file)
                                     and not request['future'].done())
            if identity is None:
                self._finish_write(request, False)
                return
            fingerprint = _fingerprint(((CONFIG_NAME, encoded, identity), (REDACTION_NAME, *redaction_file)))
            with self._lock:
                if self._write_request is not request or request['future'].done():
                    return
                request['state'] = 'written'
                request['fingerprint'] = fingerprint
        finally:
            try:
                fs.close(dir_fd)
            except OSError:
                pass

    def _confirm_write(self, request):
        with self._lock:
            snapshot = self._snapshot
            stopped = self._stop.is_set()
        if stopped or snapshot is None:
            self._finish_write(request, False)
            return
        if (snapshot.valid and snapshot.fingerprint == request['fingerprint']
                and snapshot.listen_port == request['port']):
            # 第二次一致观测已发布：端口进入策略，调用方可接受连接。
            self._finish_write(request, True)
            return
        if (not snapshot.valid and snapshot.error == VERIFYING
                and snapshot.fingerprint == request['fingerprint']):
            # 第一次观测已撤权；等待第二次一致观测。
            return
        self._finish_write(request, False)

    def _process_webui_request(self):
        """监督线程的 WebUI 写入接缝：先 refresh 观测，再处理至多一个请求。"""
        with self._lock:
            request = self._webui_request
            if request is None:
                return
            if request['future'].done():
                self._webui_request = None
                return
            state = request['state']
            snapshot = self._snapshot
        if self._stop.is_set():
            self._finish_webui(request, None)
            return
        try:
            if state == 'pending':
                self._apply_webui(request, snapshot)
            else:
                self._confirm_webui(request, snapshot)
        except BaseException:
            self._finish_webui(request, None)

    def _apply_webui(self, request, snapshot):
        """提交前复核代次/指纹/档位/总控与 guard；只改目标字段。"""
        target = request['target']
        if (not snapshot.valid or snapshot.generation != request['generation']
                or snapshot.fingerprint != request['expected']):
            self._finish_webui(request, None)
            return
        if _webui_noop(target, snapshot):
            self._finish_webui(request, snapshot if _webui_guard(request) else None)
            return
        try:
            dir_fd = self._control_fd(create=False)
        except ConfigError:
            self._finish_webui(request, None)
            return
        try:
            config_file = _read_file(dir_fd, CONFIG_NAME)
            redaction_file = _read_file(dir_fd, REDACTION_NAME)
            current = _fingerprint(((CONFIG_NAME, *config_file), (REDACTION_NAME, *redaction_file)))
            if current != request['expected']:
                self._finish_webui(request, None)
                return
            data = _config_document(config_file[0])
            if not _webui_allowed(target, self.mode, _config_values(data)):
                # 入队后总控或其他字段可能已被本地编辑改动，按目标状态重验。
                self._finish_webui(request, None)
                return
            _apply_webui_target(data, target)
            encoded = _encode_config(data)
            identity = _replace_file(
                dir_fd, CONFIG_NAME, encoded, config_file[1],
                lambda: (_webui_guard(request) and not request['future'].done()
                         and self._current_pair(dir_fd, config_file, redaction_file)))
            if identity is None:
                self._finish_webui(request, None)
                return
            fingerprint = _fingerprint(
                ((CONFIG_NAME, encoded, identity), (REDACTION_NAME, *redaction_file)))
            with self._lock:
                if self._webui_request is not request or request['future'].done():
                    return
                request['state'] = 'written'
                request['fingerprint'] = fingerprint
            # 替换已核验，立即触发首次观测撤权，不让旧密钥继续有效一整个轮询周期。
            self.refresh()
        except ConfigError:
            self._finish_webui(request, None)
        finally:
            try:
                fs.close(dir_fd)
            except OSError:
                pass

    def _confirm_webui(self, request, snapshot):
        if self._stop.is_set():
            self._finish_webui(request, None)
            return
        if snapshot.valid and snapshot.fingerprint == request['fingerprint']:
            # 预期指纹绑定本次编码的完整内容和替换后的文件身份；再核验两份文件，
            # 不把其他写入者的密钥当作本次结果，也不在请求槽缓存密钥或文档。
            dir_fd = self._control_fd(create=False)
            try:
                current = _fingerprint(((CONFIG_NAME, *_read_file(dir_fd, CONFIG_NAME)),
                                        (REDACTION_NAME, *_read_file(dir_fd, REDACTION_NAME))))
            finally:
                fs.close(dir_fd)
            if current != request['fingerprint'] or not _webui_guard(request):
                self._finish_webui(request, None)
                return
            self._finish_webui(request, snapshot)
            return
        if (not snapshot.valid and snapshot.error == VERIFYING
                and snapshot.fingerprint == request['fingerprint']):
            # 第一次观测已撤权；等待第二次一致观测。
            return
        self._finish_webui(request, None)

    def _finish_webui(self, request, result):
        with self._lock:
            if self._webui_request is request:
                self._webui_request = None
        # Future 回调在锁外执行，不得让等待方持有或等待监督器锁。
        self._resolve_webui(request, result)

    def _resolve_webui(self, request, result):
        future = request.get('future') if type(request) is dict else None
        if future is None:
            return
        try:
            if not future.done():
                future.set_result(result)
        except BaseException:
            pass

    def _control_fd(self, create):
        try:
            root_fd = fs.open_root(self.data_root)
        except fs.ToolError:
            raise ConfigError('Control directory unavailable; check the plugin data root and permissions',
                              'directory_unavailable') from None
        try:
            ns_fd = _child_dir(root_fd, NAMESPACE_DIR, create)
        finally:
            fs.close(root_fd)
        try:
            return _child_dir(ns_fd, CONTROL_DIR, create)
        finally:
            fs.close(ns_fd)

    def _seed(self, dir_fd):
        if self._seeded:
            # 首次加载后文件被删除或替换：不重建，按缺失安全失败。
            for name in (CONFIG_NAME, REDACTION_NAME):
                try:
                    fs.close(fs.open_file(name, _FILE_FLAGS, dir_fd=dir_fd, directory=False))
                except FileNotFoundError:
                    raise ConfigError(name + ' is missing', 'file_missing') from None
                except OSError:
                    raise ConfigError(name + ' could not be opened; check file type and permissions',
                                      'file_unreadable') from None
            return
        present = {}
        for name in (CONFIG_NAME, REDACTION_NAME):
            try:
                fs.close(fs.open_file(name, _FILE_FLAGS, dir_fd=dir_fd, directory=False))
                present[name] = True
            except FileNotFoundError:
                present[name] = False
            except OSError:
                raise ConfigError(name + ' could not be opened; check file type and permissions',
                                  'file_unreadable') from None
        # 先标记，创建失败后不重试，避免用户删除后又被自动补回；补 key 只在现有文件的稳定迁移分支做。
        self._seeded = True
        for name, template in ((CONFIG_NAME, config_template()),
                               (REDACTION_NAME, redaction_template())):
            if name == CONFIG_NAME and not present[name]:
                template['server']['api_key'] = _new_api_key()
            if not present[name] and not _create_new(dir_fd, name, _encode(template)):
                raise ConfigError(name + ' could not be created; check directory permissions',
                                  'file_create_failed')

    def _current_pair(self, dir_fd, config_file, redaction_file):
        return (not self._stop.is_set()
                and _read_file(dir_fd, REDACTION_NAME) == redaction_file
                and _read_file(dir_fd, CONFIG_NAME) == config_file
                and not self._stop.is_set())

    def _poll_once(self):
        if self._stop.is_set():
            return
        dir_fd = self._control_fd(create=not self._seeded)
        try:
            self._seed(dir_fd)
            config_file = _read_file(dir_fd, CONFIG_NAME)
            redaction_file = _read_file(dir_fd, REDACTION_NAME)
            fingerprint = _fingerprint(((CONFIG_NAME, *config_file), (REDACTION_NAME, *redaction_file)))
            # 两份文件均已安全重读；只对已稳定发布的相同内容及身份省略解析。
            current = self.snapshot()
            if current.valid and current.fingerprint == fingerprint:
                return
            data = _config_document(config_file[0])
            legacy = data.get('version') != CONFIG_VERSION
            enabled_missing = not legacy and 'enabled' not in data
            data, reduced = _upgrade_config(data)
            values = _config_values(data)
            values.update(_redaction_values(_json(redaction_file[0], REDACTION_NAME)))
            if values['api_key'] == '':
                # Existing document without a key: mint one but stay disabled
                # until it is persisted after two stable reads.
                values['enabled'] = False
            rewrite = legacy or enabled_missing or values['api_key'] == ''
            if self._observe(fingerprint, values, rewrite=rewrite):
                try:
                    # 重写前再次确认仍是同一配置/规则，且未停止或取消。
                    if values['api_key'] == '':
                        data.setdefault('server', {})['api_key'] = _new_api_key()
                        data['enabled'] = False
                    elif 'enabled' not in data:
                        data['enabled'] = values['enabled']
                    encoded = _encode_config(data)
                    identity = _replace_file(dir_fd, CONFIG_NAME, encoded, config_file[1],
                                             lambda: self._current_pair(dir_fd, config_file, redaction_file))
                except ConfigError as exc:
                    self._fail(str(exc), exc.category, rewrite_fingerprint=fingerprint)
                    return
                if identity is not None and not self._stop.is_set():
                    # 自动迁移/补写：下一次稳定发布归因给 system，而不是本地 file。
                    with self._lock:
                        if not self._stop.is_set():
                            self._system_fingerprint = _fingerprint(
                                ((CONFIG_NAME, encoded, identity), (REDACTION_NAME, *redaction_file)))
                if identity is not None and not self._stop.is_set() and legacy:
                    self._log('config.migrated: Upgraded config.json to version 3.', 2)
                    if reduced:
                        self._log('config.opk_permission_reduced: Only one legacy OPK permission was enabled; '
                                  'plugin_manage is disabled. Review the new permission locally.', 3)
        finally:
            fs.close(dir_fd)


__all__ = [
    'CONFIG_NAME', 'CONTROL_DIR', 'ConfigError', 'ConfigManager', 'DEFAULT_HOST',
    'DEFAULT_PORT', 'NAMESPACE_DIR', 'PERMISSION_LOW_LEVEL_ACCESS',
    'PERMISSION_PLUGIN_MANAGE',
    'PERMISSION_REAL_ACCOUNT_READ',
    'PERMISSION_REAL_ACCOUNT_WRITE', 'REDACTION_NAME', 'Snapshot', 'config_template',
    'control_dir', 'is_protected', 'redaction_template',
]
