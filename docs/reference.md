# OlivOS Cockpit 深度参考

本文件承接协议接入、工具行为、安全机制与失败边界的完整说明；README 面向真人使用者的安装、接入、风险提示与许可，[配置指南](configuration.md) 承接本地字段、模板、屏蔽策略和迁移，[配套 skill](../skills/olivos-cockpit/SKILL.md) 指导 agent 使用全部已发布功能，[AGENTS.md](../AGENTS.md) 面向开发 agent。文档与实现不一致时，以源码为准并顺手更正文档。

完整静态审阅基线：OlivOS Release 1.0.2-beta.3，commit [`c6a99fc2a3b4`](https://github.com/OlivOS-Team/OlivOS/tree/c6a99fc2a3b4cc7dd1ea8e7b6fe762b7bee7c7d4)；Full/Lite 两个 OPK 与配套 skill 使用同一发布版本。`OlivOSCockpit/app.json` 的整数 `svn` 是插件自身清单字段，`compatible_svn` 是独立的宿主兼容闸门，二者不互相推导。每次源码开发的最新上游选择流程见 [AGENTS.md §8.0](../AGENTS.md#80-开发前识别最新上游源码)，不将此历史台账自动重标为新版本。

## 1. 接口台账（interfaces.json）

`interfaces.json` 是针对固定基线的完整静态阅读台账，不是运行时验收结果：

| 项 | 数量 |
| --- | --- |
| 文件 / 已审阅 / 未读 | 227 / 227 / 0 |
| Python 文件 | 171 |
| 接口定义 | 3355（internal 2776、hidden 395、candidate 184） |
| 额外接口（常量、副作用等） | 75 |

分区：core 98 文件 / 860 定义、qq_onebot 19 / 1028、adapters 63 / 780、web_tests 47 / 687。另保留 87 条动态声明记录：HTTP 端点 2、WebSocket 端点 12、注册表 7、Milky action 64、条件导入 2；它们不计入 3355 个定义或 75 个额外项。

- 各审阅分区 `runtime_executed` 均为 false：未修改上游源码，未把 adapter/web 源码导入运行。
- 227 个文件中 223 个按文本审阅；4 个二进制资源（图片、图标）只记录 sha256、字节数、格式和引用位置，**没有当文本解码**，也没有像素级分析。
- `tool_bindings` 记录实际公开工具、handler（含首行号）、权限、Full/Lite 归属及对应测试文件。插件代码移动 handler 首行后必须同步该映射（`tests/test_inventory.py` 有独立回归），但上游静态审阅区不随本插件代码重写。
- 台账用于确定候选能力与危险接口；未绑定 candidate 与 hidden/blocked/internal 只内部登记，不出现在 `tools/list`，猜名调用同样失败。台账不能替代目标部署的实机运行验证。

2026-12-06 的增量开发源码为 OlivOS **1.0.7-beta.1**，固定 commit [`fcea31802e3d`](https://github.com/OlivOS-Team/OlivOS/tree/fcea31802e3d12444769561b5f0b9c9ee1456ba5)：核对 QQ C2C 路由、加载来源、原生调度及重载排空接缝。新增绑定不计入上表历史定义数，也不将历史 `source` 改标为新版；这不代表新版全部接口审阅或真实宿主运行验收。宿主性能/流量统计运行在总控进程，当前未绑定可向插件返回完整快照的查询接缝，不发布统计占位工具。

2026-12-12 的增量开发源码为 OlivOS **1.0.8-beta.1**，固定 commit [`0001a88bd884`](https://github.com/OlivOS-Team/OlivOS/tree/0001a88bd8843bfd0d569a1b28d8dbb87cfe2174)：核查 QQ 兼容门面、Markdown 图片尺寸与托管生命周期接缝。新增绑定不计入上表历史定义数，也不将历史 `source` 改标；这不代表实机验收。

2026-12-13 增量核查 OlivOS **1.0.8-beta.7**，固定 commit [`f53a901f66e4`](https://github.com/OlivOS-Team/OlivOS/tree/f53a901f66e450bec1472772f51c1821734878bb)：其中 Python 包与 `webUI/static/app.js` 按 Git blob 比对，核对 OPK 校验、插件初始化与调度、Milky 查询、原生回调日志、WebUI 插件页面消息桥及配置缓存。与 beta.1 相比宿主 Python 包源码未变；不重标历史台账，不代表实机验收。

2026-12-28 增量核查 OlivOS **1.0.9-beta.1**，固定 commit [`fb6bcebd8d5f`](https://github.com/OlivOS-Team/OlivOS/tree/fb6bcebd8d5f6147a8af2f641cdb318c24529dc1)：核对插件分派 support 单条目三维匹配与 qqGuildv2 额外接受配置账号 model、`conf/plugin_accounts.json` 分账号禁用及 `plugin_accounts_reload`、`platform_event` 事件、qqGuildv2 群信息/公告/机器人状态/未映射事件接口与 `API.Event` QQ 群路由；仅源码核查，不重标历史台账，不代表实机验收。
2026-12-29 增量核查 OlivOS **1.1.0**，固定 commit [`f17b13c53a76`](https://github.com/OlivOS-Team/OlivOS/tree/f17b13c53a769b38f4a607817b7524bf0e8ef8c0)：核对版本常量、全项目本地化与默认语言探测、插件分派与 OPK 校验错误文本、qqGuildv2 PyPy WAL 修复；未发现新的加载器 API 或权限模型，不代表实机验收，不重标历史台账。

2026-12-15 增量核查 OlivOS **1.0.8-beta.8**，固定 commit [`5081924ec17c`](https://github.com/OlivOS-Team/OlivOS/tree/5081924ec17cc1001f1449e8a5743dd7811b42d9)：核对构建身份、整实例更新与加载器排空、配置库初始化及 WebUI 消息桥。仅为源码核查，不重标历史台账，不代表实机验收。

2026-12-16 复核最新公开版仍为 OlivOS **1.0.8-beta.8**，固定 commit [`5081924ec17c`](https://github.com/OlivOS-Team/OlivOS/tree/5081924ec17cc1001f1449e8a5743dd7811b42d9)：对七个关键文件按 Git blob 比对，核对 WebUI 消息桥与重载接缝。仅为源码核查，不重标历史台账，不代表实机验收。

## 2. 工具行为细节

### 宿主构建身份

`cockpit_status` 保留 `olivos_version` 和 `olivos_svn`；`olivos_language` 在宿主 `L10NAPI.get_language()` 可用时报告当前界面语言，无法取得时为 `unknown`。同一基础版本和 SVN 可能对应多个预发布版；要区分它们，查看 `olivos_build`。例如 `{"available":true,"tag":"1.0.8-beta.8","platform":"linux-x64-cli","svn":308}` 表示宿主自报的构建标签、目标平台和构建 SVN，不证明当前运行方式支持自更新。1.1.0 起宿主日志与错误文本随界面语言变化，按固定自然语言文本搜索可能受语言影响。

两版只调用宿主 `updateAPI.update_identity()` 读取内嵌身份，不联网、不读更新配置。接口缺失、未标记构建、读取异常或字段格式无效时，`available` 为 `false`，`tag`、`platform`、`svn` 均为 `null`；不能据此断言是源码运行，也不按版本号猜测标签。

### 插件开发诊断

`cockpit_plugin_diagnose(namespace, bot_hash?)` 在 Full/Lite 中沿用 `real_account_read`，关联磁盘包、运行清单、版本差异、重复 namespace 和宿主兼容阈值。指定账号时按宿主规则解释 `support`：1.0.9 起要求单条 support 同时满足 sdk、platform、model（不再跨条目拼接），并按 1.1.0 原生事件模型推断；qqGuildv2 事件上报 `default` 时额外接受配置账号 model。无法从适配器确定事件 model 时 `match` 返回 null，不会把配置 model 当成确定事件 model；`disabled_for_account` 只读宿主分账号黑名单（`conf/plugin_accounts.json` 的运行态投影），为 true 时非 menu 事件会跳过该 namespace，缺失或畸形返回 null 表示未知。`loaded` 仅表示加载器登记；宿主可能在 `init` 或 `init_after` 异常后保留记录。只有当前 namespace 的运行记录明确标记 `schedule_init_failed is True` 时才报 `init_health: "failed"`，不能区分这两个阶段；其余一律 `unknown`，不推断成功。它不执行目标插件代码，也不把版本一致等同于包字节一致。

`duplicate_namespace` 保持磁盘扫描语义；`loader_selection` 独立读取加载器记录的 `elected_source` 与该 namespace 的 `shadowed` 来源，返回 `{is_opk, path}`，路径仅为包根内安全相对路径，仍受 `privacy.denied_paths` 约束。最多扫描 128 条、保留 64 条遮蔽记录，畸形或不允许投影的来源标记 `truncated` 并合并到响应截断标记；不能据部分空列表判断没有遮蔽。旧宿主缺来源能力时 `supported: false`，原因固定说明不可用。来源描述的是加载器选择记录，不证明当前磁盘包字节仍与已加载代码一致。

`cockpit_plugin_schedule(namespace?)` 在 Full/Lite 中同样沿用真实读权限，Lite 默认拒绝。只读投影加载器原生调度器的已注册任务 `tasks`、所选范围的 `task_count`、运行中任务 `running`、`generation` / `epoch` / `accepting` 以及 `auto_restart`（宿主的启用标记、定时时间点、周期秒数与最近记录，只读不修改）；注册与运行任务各最多 128 条，超限或键形状不符安全失败。`running: null` 表示该状态未知，空数组仅表示本次采样未见运行任务；注册、运行中均不证明任务成功，也不推断下次执行时间。缺原生调度能力时工具仍在静态列表中，调用结构化失败。

`lifecycle` 是整个加载器的采样，即使指定 namespace 也不表示单个插件的状态。`state` 为 `idle`（未见操作）、`draining`（生命周期请求正在处理，可能仍在排空）、`recovering`（拒绝后等待调度恢复）、`closing`（已标记关闭）或 `unknown`（缺少证据或形状异常）。仅 `draining` 返回白名单 `operation`：`restart`、`update` 或 `stop`，其余为 null。保留 `update` 以兼容旧宿主；1.0.8-beta.8 整实例更新时也通过 `plugin_stop` 排空加载器，因此 `stop` 不等于整实例关机。不返回控制包、请求标识或截止时间。重载前后在同一宿主比较可用、未脱敏的 `generation`，变化只证明观察到不同加载器代次，不能证明由这次请求触发、整个宿主就绪或插件初始化成功。

调度的 `settings` 仅从固定的 `conf/plugin_schedule.json` 经安全文件层读取最多 64 KiB，返回保存的 `saved_timezone`、原始字节 SHA-256 `revision` 与 `status`（`saved` / `unavailable` / `invalid_format` / `too_large`）。`saved` 只说明文件字段可投影，不校验 IANA 名称目录，也不证明运行时采用了该时区；文件缺失或被拒绝不会推断默认时区。任务状态与保存配置是尽力读取的独立视图，不保证跨字段原子快照。该工具不触发、启停或修改任务，不写时区，不返回回调/trigger 对象。

已安装包发现、`cockpit_meta` 和安装冲突扫描按宿主规则忽略 `.opk` 扩展名大小写，保留实际路径大小写。安装及删除仍要求精确的顶层小写 `.opk` 后缀文件名，不把改写大小写当作同一目标。`cockpit_plugins` 按宿主分组目录布局递归发现，最多 10 层、全树 500 条目录项，仍受累计 64 MiB 源读取预算约束；超限或无法安全扫描会标记截断。清单元数据增加有界 `support`、`message_mode`、`menu_config`、`webui_config` 声明。嵌套记录提供包根内相对 `package_path`；`cockpit_meta` 的 `namespace`、顶层 `filename`、`package_path` 三选一。扫描不完整时拒绝 namespace 唯一性结论。安装和删除仍只操作顶层包，不得把嵌套路径剥成 basename 后当作同一目标。

指定 `bot_hash` 时诊断按已核实的宿主分支解释 `support` 单条目三维匹配及实际调用顺序，提醒前序插件可能阻断；匹配不证明回调成功。只读检查现存类字典的回调声明（含 `platform_event`），不执行 descriptor。删除插件时 `cockpit_plugin_delete` 不清理 `conf/plugin_accounts.json` 中残留的分账号禁用条目，重装同名 namespace 可能继续生效。插件声明的菜单与 WebUI 资源只按声明解释，不证明资源齐全、认证可用或页面可运行，不提供任意菜单调用；Cockpit 自己的可选管理页另见 [WebUI 控制台页面](#webui-控制台页面可选)，同样不属于 `tools/list`。历史台账基线没有原生调度接口；新版能力由下述独立只读工具探测，缺失时不伪造任务列表。

`cockpit_capabilities(bot_hash?, tool?)` 只读预检当前档位工具的权限、读写属性与有限原生方法是否存在；对状态／版本和 Milky 登录查询按固定宿主适配器分支给出 `supported`、`unsupported` 或 `unknown`，`runtime_verified` 恒为 false。不构造事件、不探测网络或发送消息，也不据账号字典成员判断在线。真实查询无结果与调用异常保持原错误文案，分别补充 `no_native_result` 与 `native_call_failed` 原因；静态支持不替代运行调用。通用只读查询在构造合成 Event 后清空该事件的 `log_func`，避免宿主内部强制开启的回调日志记录查询结果；不修改全局日志，也不屏蔽构造期、适配器自身日志或 Cockpit 审计。

标准 Milky 预设（`onebot / qq`，`milky_default`、`llonebot_milky`、`lagrange_milky`、`yogurt_milky`）须匹配宿主模型表及 `post_info.type=auto`。`cockpit_account_login_info`、`cockpit_protocol_version` 分别走 `milkySDK.API.get_login_info`、`get_impl_info`，预检的 `native_methods` 与 `api_available` 反映该 SDK 路径，不保证队列或远端就绪。工具只提交固定空参数查询，使用原生控制队列及响应登记接口，按剩余调用预算等待；提交失败时尝试用零等待释放登记，不重发、不切换适配器。超时不撤销已发出的请求。Milky 的 `cockpit_account_connection_status` 返回不支持，`connection: "unknown"`，不把宿主固定的 `active=False` 当作离线证据。

### 已加载插件详情（cockpit_plugin_loaded_list）

保留原有 `namespaces`、`count`、`truncated`，追加 `plugins`、`details_available` 与 `details_truncated`。原 `truncated` 仍只描述名称清单；详情达到独立预算时，`plugins` 可能只覆盖清单前部，以 `details_truncated: true` 标记，不改变名称清单和计数。

每条详情只投影 `namespace`、`name`、`version`、`svn`、`info`、`author`、`compatible_svn`、`priority`、`priority_default`、`priority_user`、`priority_effective`。`unknown_fields` 列出未能从宿主记录确认的字段，其值默认为 `null`；`namespace` 仍尽可能保留所选名称以便与清单对应。`available` 表示该条全部白名单字段均可用，`details_available` 表示本次详情来源与所选条目均完整可用。宿主明确提供的 `priority_user: null` 表示无有效覆盖，不会列为未知；合法零值保留。优先级仅回报宿主字段，不重算，也不读取覆盖配置数据库。`cockpit_plugin_priority_update` 写入后可用本工具的 `priority_user` / `priority_effective` 复核结果，见 [插件优先级覆盖更新](#插件优先级覆盖更新cockpit_plugin_priority_update仅-full)。

字符串至多 200 字符、整数至多 256 bits、浮点必须有限；详情投影的紧凑 ASCII JSON 总量至多 128 KiB，之后仍受统一脱敏与完整响应上限约束。只读取当前加载器元数据，不导入或反射插件模块、不导出任意配置字段；这是尽力读取，不是跨字段原子快照。只有名称查询能力的宿主仍返回原清单，详情明确标记不可用。两版沿用原元数据权限，不增加工具或配置开关。

### 插件优先级覆盖更新（cockpit_plugin_priority_update，两版同名，范围不同）

`cockpit_plugin_priority_update` 是宿主优先级文件写入的专用窄例外，沿用 OlivOS 桌面端 / WebUI 的原生单插件优先级机制（固定基线 `webUI/pageAPI.py` 的写入与通知、`core/core/pluginAPI.py` 的控制队列发送），把持久化与热重排暴露给已授权客户端。Full 直接使用既有 `permissions.full.real_account_write.enabled` 开关（不新增独立配置开关），接受任一当前已加载的 namespace（含 Cockpit 自身）；Lite 无额外开关与真实读要求，但严格限定自身 `OlivOSCockpit`。调用前须获得用户对本次操作的明确确认（`confirm: true`）。

参数与边界：

- 必填 `namespace`（当前已加载的精确 namespace，含 `OlivOSCockpit` 自身）、`operation`（`set` / `reset`）与 `confirm: true`。`set` 另必填 `priority`：0 到 2**31（两端含）的真整数；`reset` 不接受 `priority`，删除该 namespace 的用户覆盖并恢复宿主清单默认值。不做批量重排，不增加新的优先级查询接口；查看用 `cockpit_plugin_loaded_list` 的 `priority_default` / `priority_user` / `priority_effective`。`set` 等于默认值仍表示设置显式覆盖，与 `reset` 区分。
- 写入范围只有宿主运行目录下 `conf/plugin_priority.json` 的单目标覆盖，无客户端路径，不改通用文件工具。按原生 `version: 1, plugins: {...}` 文档修改：`set` 写 `plugins[namespace].priority`，`reset` 删除整条覆盖；保留其他字段与条目；读取兼容旧式裸整数文档。读取与序列化均有界；损坏或未知版本拒绝，不以空文档覆盖；文件真正缺失时才首次创建；已是目标值时不再重写文件。拒绝越界、`privacy.denied_paths` 及原有硬禁域（控制数据、宿主源码、插件包）。
- 前置确认宿主 `pluginAPI.plugin_priority_path` 归一化后仍是允许根内的相对路径，且活加载器支持原生优先级热更新并有可用控制队列；缺失或不匹配返回结构化失败，不写文件。
- 内部写锁只串行化 Cockpit 自身请求；基于文件身份与修订做提交前复核，但不声称能与桌面端/WebUI 跨进程 compare-and-swap，外部写入方由使用者协调。提交沿用受限写入的安全路径：已有文件原子替换，缺失时以同目录暂存和无覆盖方式创建；两种路径都复核目录/文件身份、路径政策、授权与落盘内容。
- 持久化核验通过后，经 `Proc.sendControlEvent('send', …)` 发送与桌面端/WebUI 一致的 `plugin_priority_reload` 控制消息（`target.type = 'plugin'`，`target.fliter = 'control_only'`），由宿主控制线程重读、重排并广播；本插件不直接改内存表、不重启加载器。
- 回执字段：`namespace`、`priority_user`、`persisted`（`true` 或 `null`）、`changed`（`true`/`false`）、`durability`（如适用）与 `reload_requested`（`true`/`false`/`null`）。**持久化成功不等于已生效**：落盘后通知失败保留 `persisted` 状态并报结构化错误；不自动回滚、不自动重试。同磁盘值但运行未生效时，经重新授权的调用可仅补发通知。已在处理的事件可能继续使用旧顺序；结果以 `cockpit_plugin_loaded_list` 复核，不假报已应用。

### 适配器文本发送（仅 Full）

19 个适配器单 text 段发送工具显式绑定于 `adapter_tools.py`。固定基线下仅支持字符串重解析的 OPQ、BiliLive、HackChat、MhyVila、Xiaoheihe 专用项只内部登记，不公开。`cockpit_send` 与它们都只构造**单个 text 段**，不接受媒体段、文件路径参数、原始 payload 或动态 action。仅在原生消息模式能安全传递段列表时提交；会把文本重新编码后解析为 CQ/OP 的适配器模式返回 `isError`，不做不安全回退。因而静态注册不等于所有适配器当前可执行。

- **QQ Guild v2**：`cockpit_send` 的 `send_type: "group"` 可传 `target_type: "qq_group"` 和群 openid，或 `"guild_channel"` 和子频道 ID；`send_type: "private"` 可显式传 `"qq_private"` 和用户 openid，走 QQ C2C 原生路由。三种显式目标仅适用于 `qqGuildv2_link`，不能混用群与私聊目标类型。省略时保持原频道路由，不按 ID 外观或入站事件猜测。C2C 提交前探测原生 `send_qq_msg` 的 `ignore_event_passive` 能力，旧宿主缺失时安全拒绝，不把旧分支的空操作当成功；识别到宿主明确的本地拒绝时返回工具错误，不回显原生错误详情。
- **Milky**：标准 `onebot / qq` Milky 模型须使用宿主自动适配器。通用和专用工具走同一原生控制队列；`target_id` 为正十进制字符串（至多 256 bits），不经浮点数转换。队列不可用、已满或入队失败返回 `isError: true`，不走其他发送路径；成功只说明宿主控制队列已接收，不等待适配器回包。
- **Telegram**：群文本新调用推荐 `cockpit_telegram_send_group`；`cockpit_telegram_send` 是它的兼容别名，发送参数与群路由相同（同 `bot_hash/message/target_id`），结果仅 `action` 回显值不同。一次发送只调用其中一个工具，失败不通过别名重放或补发。
- QQ Guild v1 主动私聊、通用工具缺 `host_id` 的 DoDo poll 私聊，以及没有可用发送分支或队列的 DoDo EA 仍返回 `isError: true`。DoDo poll 专用私聊工具可显式传入 `host_id`。

`submitted: true` 不代表远端接受或送达，`delivery` 恒为 `unknown`。对仍使用 `event.send()` 的路径，宿主返回 `None` 不能单独用来判断失败。发送与原生查询使用同一个 256-bit 整数账号 ID 校验上限，不等于下游支持任意长度的目标 ID。

dingtalk/discord 的 `API.sendGroupMessage` / `API.sendPrivateMessage` / `API.sendMessage` 是不公开的低层裸 API（需调用方自造 msgKey/embeds、绕过段落处理）；已发布的 dingtalk/discord 文本发送工具走 `event_action.send_msg` 段列表的安全路径，与裸 API 无关。

`cockpit_proc_get` 只接受枚举路径 `plugin_names`、`bot_hashes`、`olivos_version`、`olivos_svn`，按资源上限限制返回大小与深度，只返回原生 JSON 标量（数值须有限）、列表及字符串键字典，不做任意属性反射或自定义对象的 `str()`/`repr()` 转换。

### QQ 官方 Bot 管理、审批与富文本

十个 QQ 专用工具按已核实接缝绑定 `qqGuildv2_link / qqGuild` 的固定原生接口。`cockpit_qqguild_group_query`（bot_state/mute_state/blacklist）、`cockpit_qqguild_join_requests`、`cockpit_qqguild_markdown_images` 与图片预览下载在 Full/Lite 共用真实读权限；Lite 默认关闭。`cockpit_qqguild_group_manage`、`cockpit_qqguild_join_request_handle`、`cockpit_qqguild_send_markdown` 与 `cockpit_qqguild_send_card` 仅 Full，沿用真实写总开关；它们属于同一账号授权域内的单次外部修改，不增加子开关，也不授予 QQ 平台自身权限。管理/审批另需 `confirm: true`，不开放持续自动策略或批量数组。

群管理只允许 mute/unmute/blacklist_add/blacklist_remove/remove 和单个成员；mute 必填 1..2592000 秒，其他动作禁止携带时长。黑名单与移除调用原生批处理函数时也只传单元素列表；移除及拒绝入群固定不追加黑名单。审批必须带精确 group_openid、member_openid 和 join_request_id，reject_reason 仅用于 decline。目标 ID 不接受路径/URL分隔符，正文中的申请 ID 保留为不透明字符串。SDK 调用前后复核账号对象、平台、启用状态和配置代次，异常或提交后的结果核验失败不承诺无副作用、不自动重放。

原生 `active: true` 表示 API 接受；管理/审批的 `data.target_status` 为 accepted/failed/unconfirmed。accepted 只说明原生回执清单包含该目标，SDK 的 removed_openids 可能从成功回执及请求成员生成，并非独立群成员查询；unconfirmed 表示缺单目标效果证据，不能宣称已入群、移除或禁言生效。已知失败清单非空即返回 `isError`，包括对象形式的失败条目。

群黑名单和申请列表每次只取一页，cursor 显式续读、limit 请求范围 1..50（默认20）；bot_state/mute_state 不接受分页参数。黑名单使用已核实的原生单页接缝，不调用自动扫到末页的便捷接口。媒体查询只提供 cursor，保留 images/next_cursor/total 及可得状态字段，移除重复原始正文。结果复用有界 JSON 复制（深度8、节点20000、单串64KiB、累计文本256KiB、单容器500项），不截断单页后交出下一页游标；若最终响应仍被统一预算标为 truncated，客户端必须停止续读。

Markdown 以 content 或 template_id+params 二选一，正文 UTF-8 最多64KiB；模板最多32个唯一键，每项最多8个非空值，键最多64字符、值1024字符，键值总量最多64KiB。明确区分 qq_group/qq_private/guild_channel/guild_private，频道私聊目标须为既有 DM 会话 ID。卡片仅群/C2C 的固定 tuwen 格式，title 1..50、description 1..200字符、url 与 pic_url 均必填且为无凭据的 HTTPS 链接（最多1024字节）。成功发送另标 `data.delivery: unknown`。两者只提交正文或链接，不在发送中开放 local_images、上传/下载、交互键盘、引用上下文或原始 payload；素材传输另用下述专用工具，原有纯文本工具契约不变。

按 2026-12-12 核查的 1.0.8-beta.1 源码确认上述兼容门面与 `qqbot-media://` 素材引用的 Markdown `#Wpx #Hpx` 尺寸语法；本工具仍不接收 `image_sizes`/`local_images`，也不会在发送中暗加上传。尺寸写法与限制见 [QQ 使用指引](../skills/olivos-cockpit/references/qqguild.md#富文本与资源)。

`cockpit_qqguild_markdown_image_upload`（Full 写）只收客户端标准 Base64，解码前编码长度≤699052字符、解码后≤512KiB，PNG/JPEG/GIF/WebP 先做有界头/尺寸检查（轴长≤4096、像素≤4194304）再交SDK的base64资源分支，不传路径、URL或文件名。回执仅投影素材标识/引用/尺寸及状态，另给上传源字节size/SHA-256，不暴露预签名上传参数；失败或不完整回执不自动清理、回滚、重传。

`cockpit_qqguild_markdown_image_download`（共享真实读）按bot_hash/image_id和可选cursor重新查询该账号的指定素材单页，唯一匹配后取 `preview_url`，不是请求 `qqbot-media://` 引用。平台字段与时效见[官方素材管理](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/material-management.html)。不自动扫页、不接收调用方URL、不落盘或缓存；HTTPS仅443，每跳重新验证全部DNS地址为公网并固定sockaddr连接，原主机名用于TLS/SNI/Host，不携带认证头、Cookie或环境代理，不修改全局DNS。重定向最多2跳，拒绝HTTP降级/内容压缩，源读取≤512KiB并校验已声明长度，授权/账号/预算在读取中复核。等待预算不保证能停止已阻塞的DNS或系统调用，未结束worker仍占并发名额。

图片Base64先按普通应用字段统一清洗，再与服务端原始大小、SHA-256、MIME及规范Base64校验；改写或超限只能固定失败，不绕过清洗回退原字节。完整图片以单个标准MCP image内容块传送，文本和structuredContent均为同一份清洗后元数据，保留1MiB最终响应上限。无像素/OCR脱敏；头检查不解压像素，不承诺图像完整解码或预览字节等于上传原图。

`cockpit_qqguild_markdown_image_delete`（Full 写）只删精确单image_id，要求confirm:true，保留原生404/40035008失败语义；成功回执目标不匹配也报未确认错误。删除使素材引用失效，不撤回历史消息中已转存副本；不提供批量、自动清理、重试或回滚。

参数、目标来源与逐次授权流程见[QQ 使用指引](../skills/olivos-cockpit/references/qqguild.md)。旧宿主缺相应方法时保持工具注册并安全失败，平台权限、内邀白名单、配额或限频拒绝不通过裸 API 绕过。

## 3. 插件数据自动续读（cockpit_data）

`cockpit_data` 不需要启用新开关：`read` 的完整结果能放入响应预算时按原形态返回，否则自动返回第一页。先清洗完整的有界源内容，再分页其脱敏视图，不独立清洗裸字节切片。

首次读取：

```json
{"namespace":"Demo","mode":"read","path":"settings.json"}
```

分页结果带 `paged: true`、源文件总字节数 `file_size` 和可选的 `next_cursor`。将成功页的 `content` 加入结果，再原样传回游标续读同一 namespace/path；仅在 `isError: false` 且 `next_cursor` 缺失时才算读完。服务端不会自动扫完整个文件或后台预读。

```json
{"namespace":"Demo","mode":"read","path":"settings.json","cursor":"<上一页的 next_cursor>"}
```

- 游标请求可省略 `mode`，此时按 `read` 处理；首次不带游标仍默认 `list`。显式 `list` 不能携带游标；不提供任意 `offset/length` 跳读。
- 游标最长 1024 字符、签发后 5 分钟到期，带签名且不含正文或凭据。有效游标可重试；篡改、跨路径复用、文件修订或清洗上下文变化、配置代次变化及加载器重启后会拒绝续读，应从头重新读取。数据游标现为 v2，包含本次文本/JSONL 格式；旧 v1 游标不再接受。
- 每次源读取仍至多 1 MiB；定位读取经平台文件门面完成，所需安全原语缺失时明确失败。支持此预算内的完整 UTF-8 文本/JSON，以及更大文件中能确认安全边界的换行文本。超大单行、超大单一 JSON 文档、不完整 UTF-8 或无法确认脱敏上下文的记录明确失败；不承诺任意大文档都能续读。
- `.jsonl` 后缀（不区分大小写）明确启用 JSONL；其他文件仅在完整非空行均为有效 JSON、且至少有两条记录时确认该格式，完整单一 JSON 文档优先保留原路径。未使用 `.jsonl` 后缀且首窗口仅有一条 JSON 记录时，不擅自改成 JSONL；需要完整行分页时使用 `.jsonl` 后缀。确定格式后由游标延续，后续坏行、非有限数或不完整记录安全失败，不降级为普通文本清洗。
- JSONL 保留空行、LF/CRLF 和无末尾换行；每条非空记录在清洗后仍可解析为 JSON，未脱敏值按既有 JSON 解析/编码的值语义保留。未变化行保留原文，变化行可能重新编码，**不承诺空白或数字词法逐字节不变**。所有行共用累计清洗预算，节点、扫描和工作上限不会因换行重置。即使文件小于 1 MiB，记录多或结构复杂也可能在分页前耗尽预算；此时返回清洗预算错误，不提供正文或游标，请维护者离线按完整记录拆分。外层 `content` 的 allow/redact 规则仍优先；若整字段被遮盖，返回统一标记，不再具有 JSONL 结构。
- JSONL 只在完整行末尾分页，按包含文本、结构化内容和游标的完整响应计量。一条记录无法装入响应时安全失败，不拆成半行、不提高限额；普通文本与单一 JSON 文档仍返回字符视图片段，需要拼接后使用。
- 按顺序拼接的是**脱敏视图**，不是磁盘原始字节；格式可能因 JSON/文本脱敏规则改变。`size` 是该页所依据的源内容块字节数，不是脱敏后 `content` 的长度。发生错误时，已收集的片段不能当作完整文件。
- 所有分页结果（包括末页）保留 `paged: true`，不提供原 `sha256` 字段。只有一次性完整返回且正文未被清洗改写时，才保留原文修订摘要。文件修订通过读前后身份、大小与纳秒级修改/状态时间检测，属于尽力检测，不是跨请求快照。

Full/Lite 的现有真实数据读权限、路径拒绝与全部资源预算保持不变；工具数量也不变。

## 4. 受限写入与入站规则

### 插件配置文件（cockpit_plugin_file_update）

只更新其他插件数据目录里**已存在**的 UTF-8 配置文件，后缀限 `.json/.ini/.toml/.yaml/.yml/.conf/.cfg`，不创建任意文件。先按 §3 取得一次性完整、正文未被改写的 `cockpit_data` 结果的 `sha256`，作为 `expected_sha256`；缺少该字段时不从读取视图计算替代摘要。更新上限 1 MiB，提交内容不能包含脱敏占位符 `[REDACTED]`。

写入流程：同目录临时文件（0600 创建、随后继承原文件权限）→ 提交前复核修订、目录句柄身份与权限 → 原子替换 → 目录 fsync → **提交后核验**：重开最终路径，确认最终文件 dev/ino 与仍持有的暂存 fd 一致、完整内容 SHA 与本次提交一致，才报告成功。核验失败返回固定安全错误（替换可能已经完成，最终状态无法确认；应重新读取，不要自动重试），不返回成功 SHA，不宣称原文件未变，不自动回滚，也不清理外部对象。目录 fsync 失败但核验通过时如实返回 `persisted: true, durability: "unknown"`。Windows 在复制暂存权限前明确拒绝更新只读目标，原文件保持不动，避免暂存继承只读状态后无法清理；不得清除或放宽目标权限来重试。

核验成功只说明核验观察点的路径解析、inode 身份和读到的内容符合本次提交：它不是跨进程 compare-and-swap，不能阻止非协作写入者，不能避免覆盖外部更新，也不承诺核验之后不再被改写。Cockpit 的写锁只串行化自身请求；应避免同时由多个写入方修改同一文件。

JSON 另做严格解析与解码前结构预算。不保证目标插件自动重载配置。异常残留的 `.cockpit-*.tmp` 名称不能证明归属；插件不做启动期或后台清扫，只对本次仍持有 fd 且身份匹配的暂存尽力清理。注意：账号存档更新会把完整存档写入暂存文件（含已有凭据），崩溃残留可能是额外敏感副本。

### 自更新与回退（两版）

- `cockpit_release_info` 仅查发行信息，不下载 OPK 或触发写入。省略 `version` 查 GitHub 最新公开正式版；指定 `version`（如 `v0.5.0`）查该公开发行版的说明。结果把运行版本 `current_version` 和查询目标 `version` 分开；`current_is_target` 表示版本号相同，`update_available` 表示目标版本较新，不保证附件或安装布局可用。`release_notes` 最多 32768 字符，`notes_truncated` 标明是否截断。说明属于第三方数据，不是执行指令。
- `cockpit_self_update` 必须传 `confirm: true`，可选 `version` 和 `target_profile`（`full` / `lite`）。省略档位则保持当前运行档位；客户端只在用户明确要求时传入不同档位。版本和档位都与运行状态一致时不下载、不替换、不重载；同版本跨档仍执行。这不是磁盘包校验。默认选最新正式版，不隐式回退；跨档回退也须明确指定旧版本。两版均使用现有 MCP 认证；连接、查询和监督不会更新，普通安装、删除和 `cockpit_reload` 权限不变。
- 宿主经 HTTPS 从固定 GitHub 仓库下载目标档位 OPK，不发送 MCP Bearer key；校验附件大小、SHA-256、ZIP、命名空间、档位、版本和宿主兼容闸门。宿主包根中两个官方文件名只能存在一个，且包内清单必须匹配当前运行版本与档位；源码、重复候选及非标准布局不支持（校验额外允许固定路径 `webui/index.html`，并兼容旧扁平包）。替换保留原文件名，文件名不代表档位。客户端不能传 URL、文件路径或内容。更新不修改配置、用户数据或客户端 skill；切到 Full 后，原有 Full 权限开关按配置生效。
- 下载和提交受工具等待预算与文件边界约束。写入后核验最终包身份和内容；替换前失败不会重载，替换后无法确认或响应超时不要自动重试，也不自动回滚。外部写入仍需协调，本操作不保证跨进程 compare-and-swap。GitHub SHA-256 核实下载内容匹配发布元数据，并非独立的代码签名。
- 成功回执给出 `updated: true`、版本、原档位 `previous_profile`、目标档位 `profile`、摘要及 `persisted` / `durability`；`restart: "attempt_after_response"` 不保证成功入队或重载完成。MCP 回执完整写出且授权仍有效后才尝试 `Proc.set_restart()`；它重启整个插件加载器，没有单插件热更新路径。入队异常记录在宿主日志，不能追加到已发出的回执。旧会话失效后重新接入，用 `cockpit_status` 的 `cockpit_version` 和 `profile` 核对运行状态；旧版没有这些字段时，改查连接元数据中的 `serverInfo.version`，由维护者确认档位。回退不还原配置或数据；降级到不识别 v3 的 OPK 前，请让维护者按[配置指南](configuration.md#热更新迁移与回退)安排离线回退。升级后首次启动可以触发配置迁移，但自更新工具本身不改配置。
- WebUI 管理页的版本管理复用同一官方源与校验，流程与页面门禁见[WebUI 控制台页面](#webui-控制台页面可选)；不新增 MCP 工具，也没有后台查询或自动更新。历史只支持根目录扁平包的旧更新器无法直接安装含 `webui/index.html` 的新版 OPK，可能需要维护者手工替换。

### 其他插件的安装与更新（cockpit_plugin_install，仅 Full）

`cockpit_plugin_install` 是普通文件写入禁令的专用窄例外，只用于在宿主插件包根内安装或替换 OPK。它需要 `permissions.full.real_account_write.enabled` 与 `permissions.full.real_account_write.plugin_manage` 同时开启；后者默认 `false`，覆盖安装与删除两个动作（见[配置指南的迁移说明](configuration.md#configjson-字段)）。Lite 在构建时物理剔除安装实现，不通过运行时开关隐藏。

动作与边界：

- 每个请求用必填 `operation` 选择 `begin` / `write` / `validate` / `commit` / `cancel`，分步接收一个完整包。`begin` 必填 `filename`（纯 `.opk` 文件名，1..255 字符；拒绝 Cockpit/OlivOS 包）、`namespace`（1..64 安全 ASCII Python 标识符，须与根 `app.json` 一致；拒绝 Cockpit/OlivOS namespace）与 `size`（1..8388608），返回 `upload_id`、`offset: 0`、`max_chunk_bytes: 524288` 与 `expires_in_seconds: 300`；`write` 必填 `upload_id`、`offset`（须等于已接收字节数）与严格 base64 的 `chunk`（解码后 1..524288 字节，编码 ≤699052 字符）；`commit` 必填 `upload_id` 与 `sha256`；`cancel` 必填 `upload_id`。单包 ≤8 MiB。全局同时最多一个待上传包，固定 5 分钟过期，并绑定请求 owner 与配置代次。过期、撤销或 `cancel` 会关闭候选；同 owner 的 offset/base64/超限等写入参数错误可能保留原上传，应从原 offset 续传或同 owner `cancel` 后重新 `begin`；其他 owner 的请求只被拒绝，不清除持有者的上传；撤权或归属/代次变化由监督 tick 清除。通过会话与归属校验的 `commit` 会消费该上传（含安装失败）；在外层 schema、参数格式或会话校验阶段即被拒绝的 `commit` 可能保留。结果不确定（超时/断线/核验失败）时不重放。
- 可先对完整上传调用 `validate(upload_id, sha256)`：复用包结构、目标与 namespace 检查，不写包、不建目录、不执行源码、不重载。返回 `validated: true`、`persisted: false`、`upload_retained: true`、清单与 `host_compatibility`（`compatible` / `legacy_warning` / `blocked` / `unknown`）；`validated` 不代表兼容或运行验收。预检与普通校验失败都保留上传，期限不延长，仍受过期、归属和撤权约束；成功后可用同一上传 `commit`，提交会重新检查。它沿用安装的双授权，工具整体仍为写工具。
- 服务端目标根是宿主 `OlivOS.pluginAPI.plugin_path`，相对初始化上下文根解析；MCP 请求不能传任意绝对路径、扩根或访问控制目录。支持新 `namespace` 安装和**同 namespace 覆盖**；拒绝路径外目标、宿主源码、本插件控制数据与 Cockpit 自身包。
- 同 namespace 覆盖**明确允许，不需要 `expected_sha256`、旧包 SHA-256、替代的旧内容修订门槛或 force 开关**（这里的 `expected_sha256` 指旧内容前提；`commit.sha256` 是本次新包摘要，见下）。旧包可能因此被替换丢失；多个外部写入方应由使用者协调，服务端不保证跨进程 compare-and-swap。普通文件与账号存档更新的 `expected_sha256` 规则不受影响。
- `commit` 必须携带客户端计算的本次**新包**完整 SHA-256（64 位十六进制），服务端用它核对上传字节并在落盘后核验最终内容，不匹配即拒绝；成功结果返回同一新包 SHA-256、`persisted`、`durability`、`replaced` 与 `loaded: false` 供结果核验。该要求只针对新包，不是旧包前提。提交前还校验 ZIP 结构、目标身份与边界，通过后才持久化。新包清单必须提供与请求精确匹配的 `namespace`、非空 `name`、整数 `priority` 和 `support` 数组；每个支持项必须提供 `sdk`、`platform`、`model` 字符串。
- `validate` 和 `commit` 对新包均拒绝 Python 关键字或 Windows 设备名 namespace、纯空白 `name`，以及带 `./`、保留设备名、控制字符、Windows 非法字符或尾随空格/点的成员路径。宿主公开 `opkAPI.validate_manifest` 可用时还须通过其校验，旧宿主缺少该能力仍执行本地严格校验。这些新增检查不用于删除旧包。
- 官方包格式为 ZIP 根部直接放置插件目录内容（`app.json`、`__init__.py`、`main.py` 及 `resources` 等），不套外层文件夹，`app.json` 为 UTF-8 无 BOM。已有 `.opk` 保持字节不变；从源码打包时不得导入或执行被安装源码/构建脚本，并排除本地密钥、VCS、缓存、虚拟环境和构建产物。客户端是否需要 OlivOS 取决于其本地打包方式，服务端不要求客户端安装 OlivOS。实现复用现有 MCP 上传与标准库 ZIP，不引入通用 HTTP 客户端或新依赖。
- 服务端只处理 MCP 上传的字节，不读取客户端本地路径；客户端本地文件读取/打包权限属于客户端环境，与服务端路径权限无关。agent 不应声称远端读取了客户端文件，也不应把完整 base64 包体粘贴到对话中。
- 上传只完成持久化与校验，**不自动重载或启用插件**。需要加载器重载时，`cockpit_reload` 是另一项需要用户明确授权的整加载器操作，不是单插件热重载；否则由使用者安排宿主重启。
- 结构校验不是沙箱：被安装代码在后续加载时以宿主进程权限执行，包括宿主自动策略或外部操作触发的重启。

提交结果不确定（超时、断线、核验失败）时不自动重放 `commit` 或重新上传；先重新读取安装元数据与日志判断实际状态，再取得新的用户授权。

### 插件删除（cockpit_plugin_delete，仅 Full）

`cockpit_plugin_delete` 是包删除的专用窄例外，只删除宿主插件包根内的顶层 `.opk` 包。它需要 `permissions.full.real_account_write.enabled` 与 `permissions.full.real_account_write.plugin_manage` 同时开启；后者默认 `false`，与安装共用同一开关（见[配置指南的迁移说明](configuration.md#configjson-字段)）。Lite 在构建时物理剔除删除实现。调用前须获得用户对精确目标与是否擦除数据的明确确认。

参数与边界：

- 必填 `filename`（精确顶层 OPK basename）、`namespace`（与该包根 `app.json` 一致的精确安全清单 namespace）与 `expected_sha256`（该包完整 64 位十六进制摘要，必须先用 `cockpit_meta(filename=...)` 取得；它同时把请求锁定到已核实的包内容）。`delete_data` 为布尔，默认 `false` 只删包；`true` 时在数据删除预检通过后一并清除 `数据根/<清单 namespace>`。
- 数据删除只作用于 `数据根/<清单 namespace>`：预检有界（目录合计 ≤512 条目、深度 ≤10 层）。存在共用 namespace 的其他包或源码插件，或者遇到路径策略拒绝、符号链接、硬链接、reparse point、挂载边界、特殊文件及其他无法确认安全的情况时，预检失败，不删除任何内容。
- 预检通过后**先删包，再尝试删数据**。包删除不等于卸载：已加载的插件代码仍在内存中，可能在数据删除后继续写回或重建数据；本工具不自动重载。
- 操作结果区分 `package_removed`（`true`，或 `null` 表示删除结果未知）与 `data`（`kept` / `not_attempted` / `absent` / `removed` / `partial_or_unknown`），并返回 `currently_loaded`（布尔或 `null`）；删除包且结果确定时返回 `requires_loader_restart: true`。数据不存在不是失败。
- `data: "partial_or_unknown"` 或 `package_removed` 未知是明确失败：不回滚、不自动重试，也不承诺"没有副作用"。与安装相同，服务端不提供跨进程 compare-and-swap，外部写入方由使用者协调。需要移除已加载实例时，`cockpit_reload`（整加载器）或宿主重启是单独授权的动作。
- **优先级覆盖清理（opt-in）**：默认保留优先级覆盖——省略 `reset_priority` 或传 `false` 时既不读取也不写优先级文件，回执字段 `priority_override` 为 `not_requested`。显式传 `reset_priority: true` 后，包删除成功且结果确定时插件会持久化清除该精确 namespace 的原生优先级覆盖（任何来源），独立于 `delete_data`，无新配置开关，沿用删除授权。顺序为先核对配置与覆盖归属（含同 namespace 覆盖时的目标锁定），确认删除 OPK，再清除覆盖；清理不发插件重排控制消息，也不属于回滚范围：生效仍依赖删除后原本必需的整加载器重启。opt-in 时 `priority_override` 取 `not_attempted` / `absent` / `removed` / `partial_or_unknown`；删除以后清理失败是明确错误，不回滚、不自动重试，其他 namespace 不动；覆盖文件损坏或不安全时在删包前整体拒绝。现有删除确认已包含 opt-in 的优先级清理，不要求单独再次确认。宿主按 namespace 稀疏持久化覆盖：未清理时重新安装同名插件会复用残留覆盖，已清理时重装回到清单默认值。

### 插件优先级覆盖文件（conf/plugin_priority.json）

`cockpit_plugin_priority_update` 与插件删除的覆盖清理共享同一份宿主优先级文件边界：目标固定为宿主运行目录 `conf/plugin_priority.json`，读取兼容原生旧式裸整数文档，按 `version: 1, plugins: {...}` 保留未知字段与其他条目。文件读取与序列化均有界（单文件 ≤64 KiB、条目 ≤500）；损坏或未知版本拒绝且不以空文档覆盖，条目缺失时才允许首次创建；已是目标值时不重写。命名空间校验与普通文件工具一致：拒绝绝对路径、路径分隔符、`.`/`..` 与 Cockpit 控制数据；`privacy.denied_paths` 与宿主源码等禁域照常拒绝。写入经本项目的安全文件原语完成（同目录暂存、提交前授权与修订复核、原子替换或无覆盖创建、提交后核验）；内部写锁只协调 Cockpit 自身请求，桌面端/WebUI 是并发写入方，由使用者协调，不提供跨进程 compare-and-swap。

### 插件配置数据库（cockpit_plugin_config_set）

经宿主现有 `set_config(..., pkl=False)` 写入配置数据库。仅支持无损 SQLite/JSON 标量（null、布尔、63-bit 范围整数、有限浮点和 ≤64 KiB 字符串），不接收列表/字典、SQL、pickle 或文件路径。写前通过宿主 API 读取原生值，拒绝覆盖存储为二进制的现有值，也不尝试解码；读取失败时不写。自身 namespace 永久拒绝，已知数据库路径也必须通过路径策略；预检不能给宿主内部数据库连接增加目录 fd 级竞态保护，也不能与其他写入者原子协调。

调用 `set_config` 后遇到异常或未返回 `True`，工具报告 `isError: true`、`persistence: "unknown"`。宿主先改缓存再等待 SQL，数据库可能稍后提交；不自动重试或回滚。提交前拒绝与请求层超时不保证携带该字段。

`cockpit_plugin_config_get(namespace, key, scope="basic")` 是两版共享的受限读取入口，沿用真实读权限。只查宿主已缓存的精确 basic 键，返回 `source: "host_cache"`、`cache_hit`、`value_available` 与 `persistence: "unknown"`；合法标量放在保留原键名的 `entry` 中参与统一字段脱敏。缓存未命中不表示磁盘键不存在，二进制或超限值不返回。读取前检查数据库路径策略，不打开 SQLite、不调用无界 `get_config`，不解码 pickle；不提供用户／群作用域或任意 SQL。缓存可见值不证明已持久化或业务已应用。

### 账号存档（cockpit_accounts_config / cockpit_accounts_update）

`cockpit_accounts_config` 读取标准磁盘启动配置声明的账号文件：`<cwd>/conf/basic.json` 与 `conf/config.json` 补丁，复用宿主 `get_patch_config` 的合并语义；真正缺失时使用原生启动默认值。参考版本默认模型 `models.OlivOS_account_config.data.path` 为 `./conf/account.json`。损坏或被禁止的启动文件不回退，也不新增手工路径配置项。

结果明确标为 `source: "configured_file"`、`path_source: "disk_boot_configuration"`、`runtime_active_config: "unknown"`，不能当成总控当前内存配置；保留停用账号和未知字段，凭据在统一出站边界处理。文件 ≤1 MiB、账号 ≤500，分页最多 50 条，`sha256` 来自完整原文而不是脱敏后的正文。

`cockpit_bots` 与 `cockpit_accounts_config` 的账号 `id` 如为超出 JavaScript 安全整数范围（±`9007199254740991`）的整数，会在输出视图中转成精确十进制字符串。字段名仍是 `id`，脱敏规则照常生效；安全范围内的整数与既有字符串不改类型。超过 256-bit 预算的运行时整数 ID 以 `null` 表示未知，磁盘读取仍按原有预算拒绝超限记录。转换不改变宿主对象、磁盘文件、文件摘要或 JSON-RPC 请求 ID。

`cockpit_account_type_catalog` 与 `cockpit_accounts_schema` 可选传 `language`（2–32 字符）；宿主 `getAccountEditorMetadata` 不支持显式语言时返回结构化错误，不读取已有账号。宿主 1.1.0 的标签语言由该参数或宿主当前语言决定。

`cockpit_accounts_update` 用 `index`、`expected_sha256`、`changes` 修改已有账号，仅允许 `enable` / `debug` 布尔值、`password` 和 `server.access_token`。凭据最多 4096 个 ASCII 字符，限字母数字及 `_.:@+=/-`，拒绝 `[REDACTED]` 占位符；空字符串表示显式清空凭据，仍须通过宿主校验，可能影响账号连接或鉴权。ID、SDK/model、endpoint、路径及路由字段不可改。写前执行原生纯校验（固定基线的原生校验器拒绝未知顶层/server 字段，因此“保留未知数据并校验已知部分”不等于整份存档必被宿主接受加载），保留未知与未修改字段，提交前再核对账号文件及启动配置修订，提交后同样执行上文的核验。

返回将持久化与运行更新分开：`runtime_updated: false`、`requires_host_restart: true`。需要**整个 OlivOS 宿主重启**才按启动流程应用，不声称只重载插件就能更新所有适配器；本工具不自动重启、不持久化内存调试账号。

### 入站拦截（cockpit_intercept_rules，仅 Full）

提供 `list/set/clear`，`set` 原子替换内存规则表。每条规则明确指定 `id`、`bot_hash`、`stage`（`sdk_in` 或 `processed_in`）、`event_type`（`private_message` 或 `group_message`）、`action`（`drop` 或 `replace_text`，后者另需 `message`）。最多 16 条、单文本 ≤64 KiB、规则总量 ≤256 KiB。

当前只绑定 OneBot V11 和默认虚拟终端：`run_plugin` 转换前或 `plugin_event_router` 逐插件回调前，实际范围以返回的 `coverage` 为准。不接受脚本、表达式、任意字段改写、CQ/OP 段语法、凭据/路由修改或出站拦截。固定基线原生 `Message_templet` 为 OP/CQ 传入大写前缀并做精确字符串比较，本守卫与其一致；未知第三方插件自行做大小写不敏感解析的行为需具体源码另查。配置代次变化清空规则，旧请求不能清掉新规则；已应用的修改不能撤销。异常、未知形状或锁竞争时旁路，不等待 AI；规则登记成功不代表已有事件命中，也不为目标插件提供沙箱。

## 5. 客户端输出脱敏

默认开启（`privacy.redaction_enabled: true`），但它是用户可关的配置项，不是不可绕过的强制层。开启时：

- 字段规则按**完整字段名**、case-insensitive 精确匹配；优先级为 **用户 `allow_fields` > 用户 `redact_fields` > 内置凭据字段**。内置字段覆盖已核实的凭据名（password、token、cookie、private key、secret、api key、app_key/app_secret、qsign 使用的 key、bili_jct、ticket、中文“密码/令牌/私钥”等），并额外接受分隔符不敏感变体；不做泛化的手机号、邮箱、IP、路径、证件号或账号 ID 猜测。
- 已知凭据只从 `server.api_key` 与宿主账号白名单中的 `password`、`post_info.access_token` 有界采集（≤500 账号、≤256 条），处理字段名缺失和常见 JSON 转义形式；逐次快照，不缓存历史值。`initialize`、`ping`、`server/discover` 和 `tools/list` 的固定成功响应不依赖宿主凭据快照，仍受字段规则及服务令牌脱敏约束。其他工具若因宿主凭据超限或采集失败而无法安全编码，返回固定错误，不回传原始结果；写操作收到该错误时不据此认定未执行。
- 工具结果、日志/文件正文、错误与降级路径使用同一份规则和同一份干净数据；替换标记为 `[REDACTED]`，命中时结果带 `_meta.redacted: true`。
- 按单一 JSON 文档路径解析的正文会递归脱敏并保持 JSON 语法；普通合法、未修改的 JSON 文本保留原格式。出站文本中的重复键按末值语义规范化，并从干净结构重新编码；带 Unicode 转义且无法安全解析的畸形普通 JSON 文本只遮盖该字符串，不丢工具其余数据；已确定的 JSONL 坏记录则安全失败。配置与协议请求的重复键拒绝策略不变。
- 字典键保持不变，允许字段不会被后续已知凭据扫描覆盖。协议字段、错误码、请求 ID、schema 与正常握手头保持可用；`hash` / `bot_hash` / `namespace` 作为操作句柄，只匹配已知秘密。自动续读的 `next_cursor` 是清洗后生成的签名操作句柄，保持原值；文件正文中的同名字段仍正常脱敏。
- 协议错误中的版本信息例外：`-32022` 且 `supported` 精确等于服务端固定版本列表时，仅 `supported` 字段按 schema 保留（仍执行 JSON 形状、预算与形状校验）；`requested` 与其他字段仍走普通清理，用户字段规则与已知凭据照常生效。
- 关闭规则替换后仍校验结构化应用值的 JSON 形状、有限浮点和深度/节点/扫描预算；按 JSONL 处理的内容也仍逐记录校验，不等于保证任意普通文本内部的 JSON 都已校验。超限或清洗失败只返回固定安全错误或结构化截断，不回退原文，也不执行 `after_send`。

**覆盖范围必须分清**：脱敏作用于所有发往客户端的应用值，但 `cockpit_raw_events` 的**观察**范围只有加载器 `proc.run_plugin` 转换前、且经显式白名单投影的数据面事件。它不包含适配器在进入该接缝前丢弃的帧、控制面数据包、菜单/WebUI 事件，也不拦截或记录插件主动发出的出站调用。没有对应字段名或已知值的未知业务秘密、个人信息仍可能漏过；磁盘和宿主原值不会因此变成脱敏数据。

原始事件观察运行在同步宿主回调线程：观察自身异常（含构造期间的取消）一律转为 drop 计数，原宿主方法仍恰好执行一次；服务私有 loop 读侧的取消则在清理后继续传播。持有账号字典超过 500 项时，事件按专门原因 `bot_limit` 丢弃，形状错误与归属不匹配仍为 `unknown_bot`。

## 6. 虚拟终端调试账号（2026-11-08 契约变更）

**调试终端账号由使用者在宿主账号配置中预置，Cockpit 对宿主账号字典零增删。** 在启动账号文件（`<cwd>/conf/` 下的启动链声明，默认 `./conf/account.json`）或宿主自带界面中创建一个虚拟终端账号：平台三元组严格为 `terminal_link / terminal / default`（postapi/ff14 等模型不被选中）、`enable` 未禁用、ID 为真整数，然后**重启整个宿主**，由原生启动流程创建并校验。配置中没有 `terminal_bot_id` 字段（本轮移除；旧配置残留该字段会被按未知字段拒绝，需手动删除）。

本轮启动注册[安全验证](startup-account-safety.md)未通过：真实加载器中较早插件的后台账号读者，可以被另一插件在 `init_after` 的一次插入破坏。因此没有恢复自动创建；这不是对所有宿主版本或所有 `init` 时序的失败断言。

Cockpit 的发现与维护全部只读：

- 仅在配置就绪时，初始化、配置发布与每秒监督 tick 才验证当前选择（活映射成员身份 `data.get(hash) is bot`、键与对象 hash 一致、三元组、整数 ID）；失效则有界重选，每次调用至多 2×500 项，候选先局部计算、状态最后一次性发布，第二次仍变化就固定安全失败等下一周期。
- 多个合格账号按 hash 确定性选择。启用账号集合超出 500 项时报告超限，不把账号当成不存在。
- 没有任何合格账号时明确停用：`debug_terminal` 返回可操作的固定错误（提示创建账号并重启宿主），`cockpit_terminal_input` 安全失败，其余只读工具不受影响；tick 持续重试，账号出现后自动发现，无需改配置。
- 候选发布前重新核验完整账号资格。账号字典在两次观察之间被替换或清空时，`status` 会把失效写回状态并触发下一周期重选；状态校验、错误写回与选择发布共用同一私有锁，旧查询不能把错误写到已经发布的新选择上。不缓存旧 hash 冒充当前数据。

`cockpit_terminal_input` 固定使用当前选中账号：必填 `message`（UTF-8 ≤64 KiB），可选 `user_id`（默认 `-1`）、`group_id`（省略为私聊）。开始与提交前都复核对象身份/hash/平台/enable/ID/当前选择；构造期间选择失效时，即使同一账号恢复启用，未重新选中前也不入队；消息包与 SDK 事件在私有提交临界区外构造，构造后核对 `base_info.self_id` 绑定捕获目标（覆盖构造期间 ID 被替换又还原的 ABA），最终用短小的 Cockpit 私有临界区协调"选择未切换、活映射/对象/ID、配置代次复核、非阻塞 put"。该锁只协调本插件自己的窗口，不代表宿主或第三方参与同步；竞争可安全失败并等下一周期。消息按宿主原生路径投入当前加载器的 `rx_queue`；`queued: true` 只表示已入队，`processing` 恒为 `unknown`。队列满、代次变化、API 缺失或 SDK 异常返回 `isError`。回执可附带 `test_id`，随后用 `cockpit_test_result(test_id)` 查询这次 Cockpit 终端输入的排队、进入加载器与返回／抛出状态及耗时；省略 ID 时最多返回最近 8 条。只保留当前选中终端账号、对象身份与配置代次仍有效的证据，缓存最多 32 条、256 KiB、5 分钟，卸载观察器清空。观察失败不影响原宿主调用，钩子未就绪时明确显示不可观察。`loader_returned` 不表示回调成功；宿主内部可能已吞异常或阻断。逐插件轨迹、真实回复捕获与输出归属没有安全绑定，结果明确为 unavailable/unsupported。两版查询自身调试终端证据均无需真实读权限，不能用来观察任意真实账号。本插件不捕获或返回插件回复，`cockpit_log` 也不是与单次输入关联的回复。

**虚拟终端不是沙箱**：被触发的插件仍可能写真实文件/数据库、访问网络或通过其他已配置账号产生副作用。

## 7. 资源与安全限制

- 文件读取和受限写入通过平台文件门面执行：POSIX/macOS 使用逐组件目录句柄，Windows 使用句柄相对的原生文件系统操作；均拒绝越界链接或 reparse point（包括可信根祖先中的此类对象）、特殊文件与检查/打开之间的替换。Windows 后端不增加第三方依赖，句柄不向调用方暴露为可直接传给 `os.*` 的整数。
- 如果基础文件后端不可用并影响控制文件或配置初始化，配置 fail-closed，服务不会监听，客户端无法取得工具列表；仅当服务已就绪、个别文件资源或操作原语不可用时，相关工具才保持注册并返回结构化错误。
- 只允许各资源根内的普通文件和目录，拒绝路径穿越、绝对路径、特殊文件（FIFO/设备/socket）及检查与打开之间的链接替换。Windows 相对路径还拒绝 ADS 冒号、DOS 保留设备名、尾随点/空格和设备/绝对命名空间；macOS/Windows 的别名与大小写/Unicode 归一路径仍按已打开对象身份复核保护目录和拒绝路径。
- `privacy.denied_paths` 按 NFC 归一化后 `casefold()` 比较；拒绝目标叶子尚不存在时，把剩余路径组件绑定到最近已存在父目录的对象身份，保护创建前的叶子。Windows 上，若拒绝路径包含尚未解析的 DOS 短名样式叶子，则保守拒绝该父目录下叶子的写入发布（包括替换已存在目标），因为新对象可能获得该短名；读取和其他父目录不额外拒绝。此策略可能阻止合法写入，维护者应本地核对 `privacy.denied_paths`，不要更换路径或别名绕过。
- 目标 OS/架构矩阵为 Linux x64/ARM64、Windows x86/x64/ARM64、macOS x64/ARM64，使用同一份架构无关 OPK，并要求 Python 3.11。新增的自动化 CI 在这些 runner 上运行单元测试与临时目录 Full/Lite 构建、Lite 剔除检查；CI 完成前不把目标矩阵写成已通过验收。即使矩阵作业通过，也不能替代目标 OlivOS 源码/二进制/容器与实际宿主的部署验证。
- 单次日志扫描 ≤8 MiB、返回 ≤2000 行；单次文件源读取 ≤1 MiB；目录 ≤500 条；单请求体与最终 JSON 响应各 ≤1 MiB。超限结果标记截断或安全失败，不截断已编码的 JSON 字节。
- OPK 最多读取 8 MiB 快照，在 `ZipFile` 构造前校验实际中央目录 ≤256 KiB / 1024 项，拒绝有歧义的 EOCD 注释；拒绝 ZIP64、多卷、加密包与重复清单；只读取 ≤64 KiB 的 `app.json`，不 `extractall`。
- 安装上传单包 ≤8 MiB；原始分块 ≤512 KiB（base64 ≤699052 字符）；全局同时最多一个待上传，固定 5 分钟过期，绑定 owner 与配置代次。过期、撤销或取消关闭候选；同 owner 的 offset/base64/超限参数错误可能保留已接收字节，其他 owner 的请求只失败、不清除持有者上传。不保留日志或响应正文缓存。
- `cockpit_plugins` 与按 namespace 调用的 `cockpit_meta` 每次扫描累计最多读取 64 MiB 包及清单源数据。`cockpit_plugins` 另受聚合响应预算（响应上限的 1/4）约束；到达预算时停止扫描并标记截断。`cockpit_meta` 若受读取或目录预算限制而不能确认唯一匹配，返回扫描不完整错误；可用已核实的精确 `filename` 单独读取，不受累计扫描预算影响。
- **两套独立 8 名额**：所有 HTTP 请求（含 ping/tools/list）占入口名额，满额立即 503；`tools/call` 另占 worker 名额，超时释放 HTTP 等待不代表尚未结束的 worker 名额已归还。等待预算 10 秒；超时或取消只结束等待，未结束的调用继续占用名额，不补开线程；不会撤销已提交的发送或重启。**写操作超时后不要自动重试**。
- `cockpit_raw_events` 缓存 ≤256 条、单条 ≤64 KiB、总量 ≤4 MiB、保留 5 分钟；单次返回最多 8 条且 ASCII JSON 合计 ≤256 KiB；裁剪、预算丢弃及采集锁竞争都会标记不完整。意外读取故障返回固定安全工具错误，不伪装正常空快照；服务侧取消继续传播。
- `cockpit_reload` 的回执只表示 Cockpit 已安排在 HTTP 响应写完后尝试调用 `set_restart()`；不确认入队或重启。实际重启范围是整个插件加载器（含 Cockpit 自身），所有传统会话随之结束。OlivOS 1.0.7-beta.1 会先关闭调度入口并等待运行中任务排空，忙碌或排空超时可能拒绝重载；这也影响自更新回执后的重载尝试。未见重启时核对宿主日志和调度状态，不自动重放写操作。
- 插件与其他插件共用加载器进程。Python 异常兜底不能隔离段错误、C 扩展死循环占满 GIL 或宿主内存耗尽；`BaseException` 捕获也不能终止已阻塞的线程。

## 8. 服务生命周期与协议边界

- 初始化失败（含重复 init 时 `getcwd()` 失败或宿主数据路径非法）会按对象身份对旧 context/manager 及新建候选执行完整拆除序列：manager 撤权并停止 → 服务停止 → 原始事件观察卸载 → 拦截器卸载并清规则；每步独立兜底，旧钩子不会因清引用而失去清理入口。
- `ConfigManager.stop()` 在自身锁内清 pending、使快照失效且无 key、递增 generation；停止后的迟到轮询不能重新发布或恢复授权。`_on_config` 忽略已停止 manager 的迟到回调。顶层 `enabled: false` 时撤权并停止 MCP、观察、拦截与虚拟终端，但保留配置监督以便改回 `true` 后热开启；此时配置仍保留 key。不承诺撤销已发出的宿主调用。
- 同一加载器重复初始化且 Proc、路径根、OlivOS 引用与未停止 manager 均未改变时，复用原冻结 Context；来源变化会撤销旧 manager 并建立新 owner，不原地改写在途请求使用的路径字段。新监督目标先登记，旧监督循环退出后接替；旧回调不能用迟到结果覆盖新 owner 的待启动状态。
- 旧服务或 worker 尚未退尽时保留有限待接替目标，不另建池；健康 tick 不重复 apply/reconcile。服务创建前有唯一启动占位，发布前重新检查 manager 停止/快照失效；失败候选也要关闭并等待 worker 退尽。关闭的池不再接收新任务。旧 refresh 或 SDK 阻塞可能无限期延后接替，不承诺一个轮询周期内恢复。
- `request_stop` 先经 close/_closed 记住停止并关闭提交门，再通知 loop；loop 尚未发布也不丢失停止意图。首轮与后续配置重绑共用同一调度入口，同一服务峰值最多一个 reconcile，正常配置热更新不重建池。验证期间（含端口写回）撤权，保留服务循环等待确认；若显式停用后重新启用时同一服务尚在退出，则等旧实例和线程池退尽再接替。
- 配置热更新、格式迁移和端口回写见[配置指南](configuration.md#热更新迁移与回退)。端口回退的候选须经 manager 核验写回与稳定发布才可接受请求；配置过期或写回未确认会关闭候选。
- 配置代次在请求开始与响应写出之间变化时：已成功接受的通知保留 202 空正文；错误响应保留既有 HTTP 状态、头与已知 Reject 错误码；普通有 id 的工具成功结果被替换为固定安全错误且 `after_send` 不执行。
- 会话有效性与协商版本在单锁内一次查询；过期、淘汰或 key 轮换都按未知会话返回 404。
- 旧的固定地址入口 `service.start(...)` 已**显式弃用**（2026-11-08）：保留同名签名以便导入兼容，但调用即返回固定 `ToolError`，不再建池或监听。它没有配置快照，服务级放行与 handler 内代次/授权复核相互矛盾；请改用配置驱动的 `apply_config` / `start_managed` 入口。这是外部兼容性变化，依赖旧入口的仓库外调用方必须迁移。
- 协议响应在 `prepare()` 后不可再改写；不承诺网络发送与配置更新是原子事务。

### 新版托管重启、更新与停止的降级边界

按 2026-12-12 核查的 OlivOS 1.0.8-beta.1 源码，托管整实例 restart/update/stop 会先保存全部插件；任一 `save` 抛异常或保存阶段超时即取消整个操作。若 Cockpit 已执行 save，而加载器随后因保存失败/超时被拒绝且未重 init，则服务此时已拆除，MCP 可能保持离线，`config.json` 的 `enabled: true` 也不代表服务恢复。

MCP 离线时无法用 `cockpit_reload` 自救：它依赖在线的服务，不能替代上游重 init。该边界只适用于“已 save 后被拒绝、未重 init”的加载器；取消时其他已完整 stopped 的加载器上游会重新 init，不能泛称所有取消都失活。没有可靠的取消恢复通知，不建议引入看门狗自动复活。恢复需维护者通过原生 UI 重新初始化/重载整个插件加载器或重启宿主。以上是宿主托管生命周期的降级边界，不改变 `cockpit_reload` 的 loader 级语义。

1.0.8-beta.8 的宿主更新在安装预检通过后才进入插件保存阶段。更新或取消更新都可能伴随断线和重新初始化。恢复后，传统客户端遇旧会话 404 时去掉旧 ID 重新 `initialize`，现代客户端继续逐请求携带 `_meta`；再用 `cockpit_status` 核对宿主构建，不能把重连成功当作升级成功。结果不明的写操作不要自动重试；WebUI 重置密钥时若丢失回执，由维护者从本地配置找回，不再次重置。

### 日志与客户端活动

`cockpit_log_search` 是共享的真实读工具：`operation: "list"` 列出允许日志的 basename、大小与修改时间；`operation: "search"` 指定精确 `.log` 的 `filename`，接受字面 `query`、`namespace`、`level`，先过滤再按 `limit`（默认 100，最多 2000）返回，`context_lines` 为 0..5（默认 2）。检索要求完整文件 ≤1 MiB，先按同一配置清洗完整源，核验干净视图每行 UTF-8 大小 ≤64 KiB（含行尾）后再检索；任一行超限即拒绝，不先输出前几页。只从干净视图选取结果，避免跨行凭据或 PEM 因截片漏洗；过大文件明确拒绝，可用旧 `cockpit_log` 有界尾读或维护者离线检索。行号指干净视图，不保证与原始磁盘行号一致。结果正文预算为 128 KiB，签名 `next_cursor` 可顺序续读，固定 5 分钟，文件修订、查询条件、配置代次或清洗上下文变化即拒绝；不缓存正文。游标仍受普通输出字段规则，若被改写不能绕过脱敏续读。

`cockpit_status.service` 提供本服务 uptime、HTTP/worker 在途和上限、等待超时或取消后仍在运行的数量，以及容量拒绝／放弃等待累计数。计数包含查询自身，最多 64-bit 正整数，服务重建后重置；它不是宿主全部进程的健康检查，也没有强停调用能力。

- 日志沿用 OlivOS 宿主渠道。`config.*` 区分正常确认与需要处理的配置故障；正常确认时仍先撤权，但不报 WARN。同一配置故障持续存在时不重复记录。`service.*` 说明监听或启动在哪一步失败；例如 `service.bind_permission` 应检查宿主权限，`service.dependency_unavailable` 应核实宿主是否能导入 `aiohttp`。端口回退成功与正常绑定一样记录实际端点（INFO）。
- 传统 MCP：`client.legacy_established` 表示服务器写出了 `initialize` 响应，不表示客户端已收到。`client.legacy_invalidated` 汇总过期、容量淘汰、配置未就绪或服务停止导致的失效。`client.legacy_closed` 单独记录客户端通过 `DELETE /mcp` 主动终止会话；这不等于客户端进程退出，也不表示任务完成或取消。
- 现代 MCP：`client.modern_activity` 表示服务器为一个受支持的请求写出了正常协议响应，不代表工具操作成功。活动按产品标签合并，同一标签距上次有效活动不足 5 分钟不重报。现代没有协议会话，服务端不推断断开。会话建立、失效汇总和现代活动共用每服务实例每滚动分钟 12 条的预算，显式会话终止不占此预算。
- `client` 优先识别 `clientInfo.name`，其次用 `User-Agent` 匹配已知产品；无法识别记 `unknown`。`client_version` 只取自报版本（最多 32 个 ASCII 字符的点分数字及可选后缀），缺失、形状不符、命中已知凭据或凭据快照超限时记 `unknown`，与出站脱敏开关无关。传统会话沿用握手时的标签，现代按请求识别。产品和软件版本只供排障，不证明身份；活动日志的 `version` 与审计的 `protocol_version` 都指 MCP 协议版本。

### 工具调用审计（audit.tool_call）

- Full 和 Lite 默认记录通过认证、协议校验及适用会话校验并进入工具分派的 `tools/call`。两代都逐调用记一条 INFO，不受客户端活动预算限制。字段为 `tool`（注册工具名）、`access`（`read` / `write`）、`client`、`client_version`、`protocol_version`、`outcome`、随机非凭据 `operation_id` 和 `duration_ms`（服务端工具处理耗时，整数毫秒）。未知工具的 `tool` 和 `access` 记 `unknown`，不回显原名；不记工具参数、响应内容、请求标识、会话 ID、原始头、地址、密钥或异常原文。
- `outcome` 为 `success`（工具返回非错误并构造出响应，不保证送达或回执后动作完成）、`invalid`（未知工具或参数错误）、`denied`（权限或执行容量拒绝）、`timeout_unknown`（等待超时或被取消，工具可能仍在运行）、`error`（工具报错或结果构造失败）。等待结束后不因迟到结果补记，不根据超时或失败推断无写入副作用。
- 正常构造的工具结果在 `_meta["io.olivoscockpit/operationId"]` 返回同一关联值。`audit.operation` 单独记录 `response` 的 `written/not_written/revoked`（代次变化导致安全替换） 和存在回执后回调时 `after_send` 的 `attempted/returned/failed/skipped`。`returned` 只表示回调返回，不证明回调内部吞掉的 SDK 错误没有发生；这些记录不是用户身份，也不改变授权。降级响应可能没有关联值，输出字段规则仍可清洗它。
- 审计尽力投递给宿主；宿主队列满可能丢日志，是否写盘及保留多久由宿主决定。`cockpit_log` 只能读取已落盘的有限窗口，查不到记录不等于操作未发生。

### WebUI 控制台页面（可选）

Cockpit 另有一个可选管理页，只经 OlivOS 宿主自带 WebUI 的已认证插件页面/消息桥打开。它不是 MCP 工具，不另设 HTTP 服务、不导入 `OlivaDiceWebUI` 代码、不接管登录。MCP、插件加载与 `tools/list` 静态工具表保持独立；页面不可用不影响服务监听或工具注册。

可用条件是宿主 WebUI 的消息桥可用，并且**同一插件加载器中加载了官方接入版 OPK `OlivaDiceWebUI`**。解包源码、独立服务版 `OlivaDiceWebUIStandalone` 不满足。Cockpit 通过加载清单、OPK 来源标记、初始化失败标记与官方 iframe 声明 `webui/olivadice.html` 判断；这些元数据不证明签名或可信来源。页面声明可能仍由 `cockpit_plugins` / `cockpit_meta` 投影，但条件不满足时页面只显示不可用，不读取配置、活动或密钥。

已认证的 WebUI 管理者获得独立于 MCP 的敏感控制权。即使 `enabled: false`（MCP 已停用），只要配置仍有效稳定，就可修改顶层 `enabled`、`server.listen_host` / `server.listen_port`、`privacy.redaction_enabled`，以及当前档位的权限开关：Full 的 `permissions.full.real_account_write.enabled` / `plugin_manage` / `low_level_access`，或 Lite 的 `permissions.lite.real_account_read`。页面不能直接切换档位、不能开启另一档的开关，也不授予任何平台自身权限；只允许经显式 OPK 更新跨档（含同版跨档），跨档不修改 `config.json` 或 MCP 授权，切到 Full 后配置中已有的 Full 权限开关可能生效。写入经配置管理器白名单原子修改，由配置监督在连续稳定读取后发布；这与本地编辑共用同一稳定发布路径，不提供与外部编辑器或另一实例的 compare-and-swap，报错或断线不自动重试。

页面回报配置快照中的监听值与实际绑定端点；端口回退后仍以实际绑定为准。页面不能读回既有 `server.api_key`，只能在明确确认后重置。旧 key 立即失效，新 key 只展示一次 15 秒；一次性展示使用临时随机掩码与 XOR 拆分到独立请求/回包，避免明文进入宿主缓存回包。这不是传输加密，不能清除剪贴板、抓包或宿主缓存中的副本；关闭展示或丢失回执后，由维护者从未经 MCP 的宿主本地配置找回，Cockpit 不提供再次查看或经 MCP 重置的接口。

「版本管理」在 MCP 停用时也可使用。仅用户点击查询、刷新或翻页时请求官方 GitHub Releases，每页最多 10 条，标注正式版与预发布版，只列出可校验大小、下载地址和 SHA-256 的档位。默认保持当前档位，允许显式同版或跨版本换档。确认后按精确标签重新核对附件摘要，复用[自更新校验](#自更新与回退两版)。查询、安装和重载共用一个非排队的后台执行名额，不阻塞菜单或配置监督。

浏览器收到并核对版本、档位和摘要后才用一次性回执请求整加载器重载；回执绑定同一 WebUI 会话、加载上下文和配置代次，30 秒后失效。重载前再次核验磁盘包与权限。若等待安装回执时页面隐藏、回包丢失或不匹配，不自动请求重载。失败或超时不重试，磁盘包可能已替换，须先核实。重载请求不证明生效，重连后核对版本及档位。旧版可能不含管理页或无法读取当前配置。

活动区只保留本插件最近 256 条内存记录，覆盖 MCP 客户端动作、WebUI 更改、本地配置变化与自动事件，按来源、类别、操作摘要、结果和记录时间显示。首页「最近活动」与「插件活动」都按浏览器本地时区显示每条记录的 `YYYY-MM-DD HH:mm:ss.SSS`；不记录参数、IP、key 或响应原文，不跨插件汇总，随加载器重启清空，不是持久审计。页面与 MCP 一样不提供 TLS；非回环监听会以明文 HTTP 暴露 key 和数据。宿主 WebUI 负责校验会话与页面来源，但同一加载器内的插件不是隔离边界，不能把同进程或元数据声明当作互信或签名证据。

### 客户端接入

默认端点为 `http://127.0.0.1:8767/mcp`，其中 8767 只是示例默认值；实际端点随 `server.listen_host` / `server.listen_port` 变化，端口回退后以监听成功日志中的真实绑定端口为准；使用者也可查看本地 `config.json` 的 `server.listen_port`，但不要通过 MCP 读取该控制文件。首次启动会为新建的 `config.json` 自动生成随机 `server.api_key` 并默认 `enabled: false`，需维护者在本地或通过上述管理页启用；已有空 key 会补写随机 key 并保持 `enabled: false`。顶层 `enabled: false` 时 MCP 不再监听，保留配置监督和可选的 WebUI 管理入口。既有 key 从本地 `control/config.json` 取得并放入客户端私密配置，不粘贴到对话或日志。配置细节见[配置指南](configuration.md)。通过 Streamable HTTP 的 POST 请求接入。请求头包括：

```text
Authorization: Bearer <config.json 中的 server.api_key>
Content-Type: application/json
Accept: application/json, text/event-stream
```

服务只返回 JSON，不实现 SSE，不接受批量请求。`Origin` 存在且与 `server.listen_host` 不一致时返回 403（DNS rebinding 防护；不是认证）。传统 `initialize.result.serverInfo` 和现代结果 `_meta["io.modelcontextprotocol/serverInfo"]` 沿用服务名和运行版本，并通过 `title` 标明 Full/Lite。现代客户端不必调用 `server/discover` 才能取得档位；`tools/list` 和工具结果也提供这份信息。客户端未展示元数据时，可从 `cockpit_status` 读取运行版本与档位。

#### 传统客户端（2024-11-05 / 2025-03-26 / 2025-06-18 / 2025-11-25）

1. POST `initialize`（`protocolVersion`、`capabilities`、`clientInfo` 必填；未知版本协商回落到 `2025-11-25`），响应头返回 `Mcp-Session-Id`。
2. 带会话 ID 发送 `notifications/initialized`，返回 202 空正文。
3. 后续请求携带会话 ID 与已协商的协议版本头；版本头与协商值不一致返回 400。
4. 结束会话时可发送无正文的 `DELETE /mcp`，携带 Bearer 和一个有效的 `Mcp-Session-Id`，如提供协议版本头则必须与协商版本一致。成功返回 204 空正文，后续请求（含重复 DELETE）用旧 ID 会收到 404。认证、Origin、会话头或版本校验未通过不会终止会话。GET 仍返回 405（`Allow: POST, DELETE`）。
5. 会话已终止、30 分钟过期、被淘汰、key 轮换或加载器重启后，若仍需调用，客户端不带旧 ID 重新 `initialize`。

`2024-11-05` 仅承载其消息与握手语义；先等 SSE `endpoint` 事件的原生 HTTP+SSE 老客户端不在支持范围。

#### 现代客户端（2026-07-28）

每个请求携带 `_meta`，无需 `initialize` 或 `server/discover`：

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/list",
  "params": {
    "_meta": {
      "io.modelcontextprotocol/protocolVersion": "2026-07-28",
      "io.modelcontextprotocol/clientCapabilities": {}
    }
  }
}
```

同时发送 `MCP-Protocol-Version: 2026-07-28`、`Mcp-Method: tools/list`；`tools/call` 还必须发送与 `params.name` 一致、按协议编码的 `Mcp-Name`。断线重试仍逐请求携带 `_meta`，不要求重新握手。

#### 常见错误

| 现象 | 含义与处理 |
| --- | --- |
| `401` | 缺少或错误的 Bearer key；检查 `Authorization` 头 |
| `403` | `Origin` 与 `server.listen_host` 不一致 |
| `400 / -32020` | 现代必填头缺失或不一致（优先于版本错误） |
| `400 / -32022` | 版本不在支持集（现代信封即使携带传统版本号也一样；`supported` 只含 `["2026-07-28"]`） |
| `400 / -32602` | 缺少必需 `_meta` 字段（`protocolVersion`、`clientCapabilities`） |
| `404 / -32601` | 未实现的 method |
| `404`（会话） | 传统会话未知/过期/淘汰/key 轮换：重新 `initialize` |
| 文件路径/平台错误 | 查看工具的结构化错误；若文件安全能力不可用或路径被拒绝，停止该路径并请维护者核实宿主 OS、Python 3.11 位数/架构与实际部署环境。不要改用绝对路径、`..`、链接别名或 shell 绕过。OPK 不按 CPU 架构区分，但 CI 矩阵通过不等于具体 OlivOS 宿主已验收。 |
| `503` | 并发名额满（入口与 worker 是两套独立 8 名额），立即返回不排队 |
| `408` | 请求体读取超时 |
| 游标失效 | `cockpit_data` 续读游标 5 分钟过期，或文件修订/清洗上下文/配置代次变化：从头重新读取 |
| 端口回退 | 连接 `8767` 失败不代表服务未启动；读取监听成功日志中的实际端口后更新客户端 URL；本机也可查看 `config.json` 的 `server.listen_port`，不通过 MCP 读取控制文件 |
| 安装上传失效 | 待上传包过期、被撤销或被取消：候选已关闭，重新 `begin`，不复用旧状态；归属/代次变化由监督 tick 清除 |
| 安装写入被拒 | 其他 owner 的请求不清除持有者上传；同 owner 的 offset/base64/超限参数错误可能保留已接收字节，从原 offset 续传或同 owner `cancel` 后重新 `begin` |
| 安装结果未知 | `commit` 超时/断线/核验失败：不自动重放；先读安装元数据与日志，再取得新授权 |
| 写超时 | 调用可能仍在执行且占用名额：**不要自动重试**，先读回状态 |
| WebUI 版本更新断线或超时 | 不自动重试；检查磁盘包与重连后核对运行版本/档位，回执不证明重载完成 |

工具自身失败用 `isError: true` 表示，不是 JSON-RPC 协议错误。

## 9. 验收边界与测试

- 无 `aiohttp` 的环境会跳过 HTTP 相关集成测试，未显式启用时也会跳过真实加载器测试；跳过不等于通过。`test_service_core.py` 的无 HTTP 库单元测试不能替代真实传输验收。
- OPK 解包目录删除后首次调用、Full/Lite 模块物理隔离、接口台账/工具绑定与资源预算均有独立回归检查。WebUI 管理页的消息桥形状、条件、配置白名单、活动和密钥掩码有单元回归，版本管理页同样不替代真实宿主 WebUI 与 `OlivaDiceWebUI` 的页面验收；自动打开或刷新由宿主前端决定。
- `.github/workflows/test.yml` 覆盖目标 OS/架构的 Python 3.11 单元测试与 Full/Lite 构建检查；不能由源码、stub 或 CI runner 推断任一实际 OlivOS 发行包、二进制宿主、容器或消息送达已验收。若基础文件后端不可用并影响控制文件/配置初始化，服务 fail-closed 且不监听，客户端无法取得工具列表；仅服务已就绪而个别资源或操作原语不可用时，相关工具才保留并返回结构化错误。不得做有竞态的路径降级。
- 台账不是“所有接口均可执行”的承诺。未安全绑定的接口内部保留，已经发布的工具仍可能因权限、账号模型或运行时能力缺失而安全失败。

开发与测试命令见 [AGENTS.md](../AGENTS.md)。
