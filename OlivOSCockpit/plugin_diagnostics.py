"""只读安装／加载对照和声明路由诊断，不导入待诊断插件。"""

from . import files, fs, host
from .contracts import MAX_ENTRIES, Outcome, ToolError, ToolSpec, failure, object_schema

# 遮蔽条目扫描与保留预算；宿主列表只迭代不复制。
_MAX_SHADOWED = 64
_MAX_SOURCE_PATH = 1024

_EVENT_NAMES = (
    'init', 'init_after', 'save', 'private_message', 'private_message_sent',
    'group_message', 'group_message_sent', 'group_file_upload', 'group_admin',
    'group_member_decrease', 'group_member_increase', 'group_ban',
    'group_message_recall', 'private_message_recall', 'poke', 'button_click',
    'group_lucky_king', 'group_honor', 'friend_add', 'friend_add_request',
    'group_add_request', 'group_invite_request', 'lifecycle', 'heartbeat', 'menu',
)


def _compatibility(ctx, manifest):
    info = host.safe(lambda: ctx.olivos.infoAPI)
    current = host.safe(lambda: info.OlivOS_SVN_Compatible)
    old = host.safe(lambda: info.OlivOS_SVN_OldCompatible)
    declared = manifest.get('compatible_svn', host.MISSING)
    if declared is host.MISSING:
        declared = host.safe(lambda: info.OlivOS_compatible_svn_default)
    if (type(current) is not int or type(old) is not int or type(declared) is not int
            or current < old or max(current.bit_length(), old.bit_length(),
                                    declared.bit_length()) > 256):
        return {'decision': 'unknown'}
    # 与固定宿主加载分支一致；不是把 compatible_svn 当最低运行版本。
    decision = 'accepted' if declared >= current else 'warning' if declared >= old else 'rejected'
    return {'decision': decision, 'declared_svn': declared,
            'host_compatible_svn': current, 'host_old_compatible_svn': old}


def _runtime(ctx, namespace):
    catalog = host.plugin_catalog(ctx.proc)
    if catalog is None:
        return None, None, None
    names, truncated, details, _, details_truncated = catalog
    loaded = True if namespace in names else None if truncated else False
    detail = next((item for item in details if item['namespace'] == namespace), None)
    proc = host._fields(ctx.proc) or {}
    models = dict.get(proc, 'plugin_models_dict')
    record = dict.get(models, namespace) if type(models) is dict else None
    if type(record) is not dict or dict.get(record, 'namespace') != namespace:
        record = None
    if detail is None and details_truncated:
        return loaded, None, record
    return loaded, detail, record


def _callbacks(record):
    model = host._fields(dict.get(record, 'model')) if record is not None else None
    main = host._fields(dict.get(model, 'main')) if model is not None else None
    event = dict.get(main, 'Event') if main is not None else None
    if type(event) is not type:
        return None
    # 只检查现存类字典，不调用 descriptor、回调或其他插件的辅助 API。
    methods = host.safe(lambda: type.__getattribute__(event, '__dict__'))
    if methods is host.MISSING:
        return None
    return [name for name in _EVENT_NAMES if name in methods]


def _declarations(record):
    if record is None:
        return None
    result = files._declarations(record)
    mode = dict.get(record, 'message_mode')
    if type(mode) is str and len(mode) <= files.MAX_DECLARATION_TEXT:
        result['message_mode'] = mode
    return result


def _route(ctx, bot_hash, namespace, record):
    bots = host.bot_info_dict(ctx.proc)
    if bots is None or len(bots) > MAX_ENTRIES:
        return {'match': None, 'reason': 'Account mapping is unavailable or exceeds its budget'}
    bot = dict.get(bots, bot_hash)
    fields = bot if type(bot) is dict else host._fields(bot)
    if fields is None:
        raise ToolError('Configured account was not found')
    platform = dict.get(fields, 'platform')
    if (type(platform) is not dict or any(type(platform.get(key)) is not str
            or len(platform[key]) > 128 for key in ('sdk', 'platform', 'model'))):
        return {'match': None, 'reason': 'Account platform is unavailable'}
    account = {key: platform[key] for key in ('sdk', 'platform', 'model')}
    result = {'platform': account, 'match': None, 'matched_fields': [],
              'call_order': None, 'earlier_plugins_may_block': True,
              'execution_confirmed': False}
    proc = host._fields(ctx.proc) or {}
    order = dict.get(proc, 'plugin_models_call_list')
    if (type(order) in (list, tuple) and len(order) <= MAX_ENTRIES
            and all(type(name) is str and len(name) <= 128 for name in order)):
        result['call_order'] = list(order)
        result['target_position'] = order.index(namespace) if namespace in order else None
    if record is None:
        result['reason'] = 'Runtime declarations are unavailable'
        return result
    support = dict.get(record, 'support')
    if (type(support) is not list or len(support) > files.MAX_DECLARATIONS
            or any(type(rule) is not dict or any(type(rule.get(key)) is not str
                    or len(rule[key]) > files.MAX_DECLARATION_TEXT for key in account)
                   for rule in support)):
        result['reason'] = 'Runtime support declarations are unavailable or invalid'
        return result
    # 宿主在 support 多项之间累计三个维度的匹配标记，不重置到单个条目。
    matched = {key: False for key in account}
    for rule in support:
        for key, value in account.items():
            matched[key] = matched[key] or value == 'all' or rule[key] in ('all', value)
    result['matched_fields'] = [key for key in account if matched[key]]
    result['match'] = all(matched.values())
    result['reason'] = 'Host support matching only; callbacks and previous blocking are separate'
    return result


def _safe_source(app_fd, entry):
    """把宿主 source dict 投影为安全的相对来源描述；经包根句柄校验路径政策。

    畸形、越界或被 deny 规则拒绝的来源返回 None，由调用方标记不完整。
    """
    if type(entry) is not dict:
        return None
    is_opk = entry.get('is_opk')
    path = entry.get('path')
    if type(is_opk) is not bool or type(path) is not str or not path or len(path) > _MAX_SOURCE_PATH:
        return None
    try:
        # authorize_rel 汇集相对名校验、deny 规则与对象身份核对，不打开目标。
        fs.authorize_rel(app_fd, path)
    except ToolError:
        return None
    return {'is_opk': is_opk, 'path': '/'.join(fs._relative_names(path))}


def _loader_selection(ctx, namespace, record, result):
    """读取 Proc.plugin_shadowed_list 与已加载 source；旧宿主缺失字段按 unknown 处理。

    任何失败都不当成无重复：supported=False 或 incomplete=True 时 shadowed
    只是已知来源的部分视图。
    """
    result['supported'] = False
    result['shadowed'] = []
    result['elected_source'] = None
    result['incomplete'] = False
    proc_fields = host._fields(ctx.proc)
    if proc_fields is None:
        result['reason'] = 'Runtime loader state is unavailable'
        return None
    raw_list = dict.get(proc_fields, 'plugin_shadowed_list')
    if type(raw_list) not in (list, tuple):
        # 旧宿主没有该字段：不能把缺能力当成无重复。
        result['reason'] = 'Loader shadowed list is not exposed by this host version'
        return None
    result['supported'] = True
    try:
        app_fd = fs.open_package_root(ctx)
    except ToolError:
        result['incomplete'] = True
        result['reason'] = 'Plugin package root is unavailable'
        return None
    try:
        if record is not None:
            # 宿主 plugin_models_dict 的值本来就是 dict；非 dict 才走只读投影。
            fields = record if type(record) is dict else host._fields(record)
            source = fields.get('source') if fields is not None else None
            if type(source) is dict:
                result['elected_source'] = _safe_source(app_fd, source)
            if result['elected_source'] is None:
                # 入选来源未知；不做无重复或唯一来源的断言。
                result['incomplete'] = True
                result.setdefault('reason', 'Elected source is unknown or not permitted')
        matched = 0
        for index, entry in enumerate(raw_list):
            if matched >= _MAX_SHADOWED or index >= 2 * _MAX_SHADOWED:
                result['incomplete'] = True
                result.setdefault('reason', 'Shadowed entries exceed the scan budget')
                break
            target = dict.get(entry, 'namespace') if type(entry) is dict else None
            if type(target) is not str or not target or len(target) > 128:
                result['incomplete'] = True
                result.setdefault('reason', 'Some shadowed entries have unknown ownership')
                continue
            if target != namespace:
                continue
            matched += 1
            safe = _safe_source(app_fd, entry)
            if safe is None:
                result['incomplete'] = True
                result.setdefault('reason', 'Some shadowed sources are malformed or not permitted')
            else:
                result['shadowed'].append(safe)
        result['shadowed'] = result['shadowed'][:_MAX_SHADOWED]
        if not result['incomplete']:
            result.pop('reason', None)
    finally:
        fs.close(app_fd)
    return result


def _init_health(record):
    """只有可信运行记录的显式失败标记才改变结论；缺失不是成功。"""
    if type(record) is dict and dict.get(record, 'schedule_init_failed') is True:
        return ('failed',
                'Host recorded an init or init_after callback failure; '
                'other callback health remains unverified')
    return ('unknown',
            'Loader registration does not prove initialization or callback success')


def cockpit_plugin_diagnose(ctx, args):
    if not host.allowed(ctx, host.REAL_ACCOUNT_READ):
        return failure('Reading real plugin diagnostics is not permitted')
    namespace = files._check_namespace(args['namespace'])
    installed = files.cockpit_plugins(ctx, {})
    records = installed.data['plugins']
    complete = not installed.truncated and not any('error' in record for record in records)
    matches = [record for record in records if record.get('manifest', {}).get('namespace') == namespace]
    loaded, runtime, raw_runtime = _runtime(ctx, namespace)
    disk = matches[0]['manifest'] if len(matches) == 1 else None
    version_match = None
    if (loaded is True and disk is not None and runtime is not None
            and 'version' not in runtime.get('unknown_fields', ())
            and type(disk.get('version')) is str and type(runtime.get('version')) is str):
        version_match = disk['version'] == runtime['version']
    result = {
        'namespace': namespace,
        'installed': {'packages': matches, 'scan_complete': complete},
        'loaded': loaded,
        'runtime': runtime,
        'runtime_declarations': _declarations(raw_runtime),
        'declared_callbacks': _callbacks(raw_runtime),
        'version_match': version_match,
        'duplicate_namespace': True if len(matches) > 1 else False if complete else None,
        'loader_selection': {'supported': False, 'shadowed': [], 'elected_source': None,
                             'incomplete': True, 'truncated': False},
    }
    selection = result['loader_selection']
    _loader_selection(ctx, namespace, raw_runtime, selection)
    init_health, health_note = _init_health(raw_runtime)
    result.update(
        compatibility=[dict(package_path=record.get('package_path', record['filename']),
                            **_compatibility(ctx, record['manifest'])) for record in matches],
        init_health=init_health,
        health_note=health_note,
    )
    if args.get('bot_hash') is not None:
        result['route'] = _route(ctx, args['bot_hash'], namespace, raw_runtime)
    # 遮蔽视图不完整时向响应层标截断，避免上层误认完整。
    selection['truncated'] = selection.pop('incomplete', False)
    return Outcome(result, truncated=installed.truncated or selection['truncated'])


TOOLS = (
    ToolSpec(
        'cockpit_plugin_diagnose',
        'Compare bounded installed metadata with loaded state and optional account support routing; '
        'include bounded loader source selection when available, and expose menu/WebUI declarations '
        'without executing callbacks. Initialization health is failed only when the trusted runtime '
        'record reports schedule_init_failed; otherwise it remains unknown.',
        object_schema({
            'namespace': {'type': 'string', 'minLength': 1, 'maxLength': 128},
            'bot_hash': {'type': 'string', 'minLength': 1, 'maxLength': 256},
        }, ('namespace',)),
        cockpit_plugin_diagnose,
        required_permission=host.REAL_ACCOUNT_READ,
    ),
)
