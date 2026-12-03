"""受限配置缓存读取；不打开 SQLite，也不执行 pickle 反序列化。"""

import math
import os

from . import fs, host
from .contracts import NAMESPACE, Outcome, ToolError, ToolSpec, failure, object_schema, validate_arguments

MAX_VALUE = 64 * 1024
PERMISSION = host.REAL_ACCOUNT_READ


def cockpit_plugin_config_get(ctx, args):
    if not host.allowed(ctx, PERMISSION):
        return failure('Reading real configured accounts is not permitted')
    validate_arguments(TOOL, args)
    namespace, key = args['namespace'], args['key']
    if (namespace.casefold() == NAMESPACE.casefold() or namespace in ('.', '..')
            or any(char in namespace for char in ('/', '\\', '\x00')) or '\x00' in key):
        raise ToolError('Namespace or key is not readable')
    if not ctx.root:
        return failure('Plugin configuration path is unavailable')
    fs.authorize_path(ctx, os.path.join(ctx.root, 'plugin', 'conf', 'UserConfAll.db'))
    database = (host._fields(ctx.proc) or {}).get('database')
    cache = (host._fields(database) or {}).get('cache')
    if type(cache) is not dict:
        return failure('Host plugin configuration cache is unavailable')

    def cache_key():
        api = ctx.olivos.userModule.UserConfDB
        namespace_hash = api.get_namespace_hash(namespace)
        if (type(namespace_hash) is not str or len(namespace_hash) > 64):
            return None
        return api.get_hash(namespace_hash, '--NONEED--', key)

    digest = host.safe(cache_key)
    if type(digest) is not str or len(digest) != 40 or any(char not in '0123456789abcdef' for char in digest):
        return failure('Host plugin configuration hash API is unavailable')
    value = dict.get(cache, digest, host.MISSING)
    result = {'namespace': namespace, 'key': key, 'scope': 'basic',
              'source': 'host_cache', 'cache_hit': value is not host.MISSING,
              'value_available': False, 'persistence': 'unknown'}
    if value is host.MISSING:
        result['reason'] = 'not_cached'
    elif value is None or type(value) is bool:
        result.update(value_available=True, entry={key: value})
    elif type(value) is int and value.bit_length() <= 63:
        result.update(value_available=True, entry={key: value})
    elif type(value) is float and math.isfinite(value):
        result.update(value_available=True, entry={key: value})
    elif type(value) is str and len(value) <= MAX_VALUE and len(value.encode('utf-8', 'surrogatepass')) <= MAX_VALUE:
        result.update(value_available=True, entry={key: value})
    else:
        result['reason'] = 'value_is_binary_or_exceeds_scalar_budget'
    if not host.allowed(ctx, PERMISSION) or not host.unchanged(ctx):
        return failure('Configuration changed before plugin configuration read')
    return Outcome(result)


TOOL = ToolSpec(
    'cockpit_plugin_config_get',
    'Read one basic-scope scalar already present in the native host configuration cache. '
    'Does not load SQLite or decode binary/pickle. A cache miss is not a missing database key; '
    'persistence and runtime application remain unknown. Requires real_account_read.',
    object_schema({
        'namespace': {'type': 'string', 'minLength': 1, 'maxLength': 128},
        'key': {'type': 'string', 'minLength': 1, 'maxLength': 256},
        'scope': {'type': 'string', 'enum': ['basic'], 'default': 'basic'},
    }, ('namespace', 'key')),
    cockpit_plugin_config_get, required_permission=PERMISSION,
)
TOOLS = (TOOL,)
