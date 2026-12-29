"""只读原生调度诊断：投影已注册任务键与有界运行状态，不触发任何任务。"""

import hashlib
import json
import math
import re

from . import files, fs, host
from .contracts import Outcome, ToolError, ToolSpec, check_json_budget, failure, object_schema

# 宿主原生 _TASK_LIMIT 是 128；超出即结构化拒绝，不猜测注册语义。
MAX_TASK_LIMIT = 128
_MAX_EPOCH_BITS = 32
# 保存时区配置的读取预算；有界读取宿主文件，不是用户配置。
SETTINGS_BYTES = 64 * 1024
_SETTINGS_REL = 'conf/plugin_schedule.json'
_MAX_ZONE_CHARS = 128
# 保留旧版 update；1.0.8-beta.8 整实例更新时，加载器收到的操作是 stop。
_LIFECYCLE_OPERATIONS = frozenset(('restart', 'update', 'stop'))
# 与宿主 pluginSchedule._TASK_ID 一致：1–64 个 ASCII 字母数字与 _ . -
_TASK_ID = re.compile(r'[a-zA-Z0-9_.-]{1,64}\Z')
_MISSING = 'Native plugin scheduling is unavailable on this host'


def _task_key(entry):
    """验证并投影原生 (namespace, task_id) 键；畸形直接拒绝，不截断或猜测。"""
    if type(entry) is not tuple or len(entry) != 2:
        raise ToolError('Native schedule registration contains an invalid task key')
    namespace, task_id = entry
    if type(namespace) is not str or type(task_id) is not str:
        raise ToolError('Native schedule registration contains an invalid task key')
    files._check_namespace(namespace)
    if _TASK_ID.fullmatch(task_id) is None:
        raise ToolError('Native schedule registration contains an invalid task key')
    return namespace, task_id


def _rows(keys, namespace):
    return [{'namespace': key[0], 'task_id': key[1]}
            for key in keys if namespace is None or key[0] == namespace]


def _registered(schedule_fields, namespace):
    tasks = dict.get(schedule_fields, '_tasks', None)
    if type(tasks) is not dict:
        raise ToolError('Native schedule registration shape is invalid')
    if len(tasks) > MAX_TASK_LIMIT:
        raise ToolError('Native schedule registration exceeds the host task limit')
    return sorted(_rows((_task_key(entry) for entry in tasks), namespace),
                  key=lambda row: (row['namespace'], row['task_id']))


def _running(schedule_fields, namespace):
    """best effort 投影已核实的宿主 _running 字典键；不调用宿主方法。"""
    running = dict.get(schedule_fields, '_running', None)
    if running is None:
        return None
    if type(running) is not dict or len(running) > MAX_TASK_LIMIT:
        raise ToolError('Native schedule running state shape is invalid')
    return sorted(_rows((_task_key(entry) for entry in running), namespace),
                  key=lambda row: (row['namespace'], row['task_id']))


def _instance(ctx):
    fields = host._fields(ctx.proc) if ctx.proc is not None else None
    if fields is None:
        raise ToolError(_MISSING)
    schedule = dict.get(fields, '_schedule', None)
    if schedule is None:
        raise ToolError(_MISSING)
    schedule_fields = host._fields(schedule)
    if schedule_fields is None:
        raise ToolError(_MISSING)
    return schedule_fields


def _scalars(schedule_fields):
    generation = host.scalar(dict.get(schedule_fields, 'generation', None))
    if type(generation) is not str or not generation or len(generation) > 64:
        generation = None
    epoch = dict.get(schedule_fields, 'epoch', None)
    if type(epoch) is not int or epoch.bit_length() > _MAX_EPOCH_BITS:
        epoch = None
    accepting = dict.get(schedule_fields, '_accepting', None)
    if type(accepting) is not bool:
        accepting = None
    return generation, epoch, accepting


def _lifecycle(proc):
    """只投影整个加载器的状态和操作，不返回控制包或截止时间。"""
    fields = host._fields(proc) or {}
    config = fields.get('Proc_config')
    ready = config.get('ready_for_restart') if type(config) is dict else None
    raw = fields.get('_schedule_lifecycle', host.MISSING)
    state, operation = 'unknown', None
    if ready is True:
        state = 'closing'
    elif ready is False and raw is None:
        state = 'idle'
    elif ready is False and type(raw) is tuple and len(raw) == 2:
        request, deadline = raw
        if request is None and deadline is None:
            state = 'recovering'
        elif type(request) is dict:
            candidate = request.get('operation')
            if (type(candidate) is str and len(candidate) <= 16 and candidate in _LIFECYCLE_OPERATIONS
                    and ((type(deadline) is float and math.isfinite(deadline))
                         or (type(deadline) is int and deadline.bit_length() <= 64))):
                state, operation = 'draining', candidate
    return {'state': state, 'operation': operation}


def _auto_restart(proc):
    """只读投影宿主的定时/周期自动重载配置与最近时间点。"""
    fields = host._fields(proc) or {}
    config = fields.get('Proc_config')
    if type(config) is not dict:
        config = {}
    data = fields.get('Proc_data')
    if type(data) is not dict:
        data = {}
    enabled = config.get('enable_auto_restart')
    if type(enabled) is not bool:
        enabled = None
    raw_slots = config.get('restart_at')
    slots = []
    if type(raw_slots) in (set, frozenset, list, tuple) and len(raw_slots) <= 256:
        for item in raw_slots:
            if type(item) is str and len(item) == 5 and item[2] == ':' \
                    and item[:2].isdigit() and item[3:].isdigit() \
                    and 0 <= int(item[:2]) <= 23 and 0 <= int(item[3:]) <= 59:
                slots.append(item)
        if len(slots) != len(raw_slots):
            slots = None
    else:
        slots = None
    if type(slots) is list:
        slots = sorted(set(slots))
    interval = config.get('restart_interval')
    if type(interval) is bool or type(interval) not in (int, float) \
            or not math.isfinite(interval) or interval < 0:
        interval = None
    last = data.get('restart_at_last')
    if type(last) is not str or not last or len(last) > 32:
        last = None
    return {
        'enabled': enabled,
        'restart_at': slots,
        'restart_interval_seconds': interval,
        'restart_at_last': last,
    }


def _saved_settings(ctx):
    """有界安全读取宿主保存时区配置；失败只降级状态，不阻塞调度状态。

    revision 按宿主原生语义为文件原始字节的 SHA-256，不是 JSON 内字段。
    """
    result = {'saved_timezone': None, 'revision': None, 'status': 'unavailable'}
    root = None
    try:
        root = fs.open_root(ctx.root, context=ctx)
        data, size, truncated = fs.read_at(root, _SETTINGS_REL, SETTINGS_BYTES)
        if truncated or size > SETTINGS_BYTES:
            result['status'] = 'too_large'
            return result
        text = data.decode('utf-8', 'strict')
        check_json_budget(text)
        document = json.loads(text)
        if (type(document) is not dict or type(document.get('version')) is not int
                or document['version'] != 1):
            result['status'] = 'invalid_format'
            return result
        zone = document.get('timezone')
        if type(zone) is not str or not zone or len(zone) > _MAX_ZONE_CHARS:
            result['status'] = 'invalid_format'
            return result
        # shortcut: 仅投影保存时区；需要验证生效时区时改用已核实的宿主状态接口。
        result.update(saved_timezone=zone, revision=hashlib.sha256(data).hexdigest(),
                      status='saved')
        return result
    except ToolError:
        return result
    except (UnicodeError, ValueError, OverflowError, RecursionError):
        result['status'] = 'invalid_format'
        return result
    finally:
        if root is not None:
            fs.close(root)


def cockpit_plugin_schedule(ctx, args):
    if not host.allowed(ctx, host.REAL_ACCOUNT_READ):
        return failure('Reading plugin schedule diagnostics is not permitted')
    namespace = None
    if args.get('namespace') is not None:
        namespace = files._check_namespace(args['namespace'])
    schedule_fields = _instance(ctx)
    registered = _registered(schedule_fields, namespace)
    running = _running(schedule_fields, namespace)
    generation, epoch, accepting = _scalars(schedule_fields)
    lifecycle = _lifecycle(ctx.proc)
    settings = _saved_settings(ctx)
    auto_restart = _auto_restart(ctx.proc)
    return Outcome({
        'available': True,
        'lifecycle': lifecycle,
        'generation': generation,
        'epoch': epoch,
        'accepting': accepting,
        'task_limit': MAX_TASK_LIMIT,
        'tasks': registered,
        'task_count': len(registered),
        'running': running,
        'settings': settings,
        'auto_restart': auto_restart,
        'note': 'Saved settings describe the file only; timezone is not verified against '
                'the IANA catalog and does not prove runtime effect',
    })


TOOLS = (
    ToolSpec(
        'cockpit_plugin_schedule',
        'Read-only native plugin schedule diagnostics: registered (namespace, task_id) keys, '
        'bounded running task keys, schedule generation/epoch, whole-loader lifecycle '
        'state/operation, host auto-restart configuration, and the saved timezone settings file. '
        'Never fires tasks or writes settings; saved settings do not prove runtime effect. '
        'Requires real-account read permission.',
        object_schema({
            'namespace': {'type': 'string', 'minLength': 1, 'maxLength': 128},
        }, ()),
        cockpit_plugin_schedule,
        required_permission=host.REAL_ACCOUNT_READ,
    ),
)
