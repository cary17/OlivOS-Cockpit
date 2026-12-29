# diagnostics

初查、日志、原始事件与底层读取。先按主 skill 确认接入与最小权限；现场 schema 与实际返回值始终优先。

## 排障流程

1. 明确症状、涉及的插件/账号、发生时间与希望验证的行为；信息不足时只问会改变排查路径的最小问题。
2. `cockpit_status` 初查，再看当前加载清单；`connection='unknown'` 是未知，不是在线或离线。配置账号存在不等于已连接。
3. 取目标插件最近少量日志：

```json
{"name":"cockpit_log","arguments":{"namespace":"target_plugin","lines":100}}
```

4. 定时任务未运行或重载排空问题，用 `cockpit_plugin_schedule` 按 namespace 查询；保留运行状态、不可用与错误标记，不通过低层工具补猜。宿主 1.1.0 起日志与错误文本会随界面语言（`olivos_language`）变化，按固定自然语言原文搜索可能漏检，优先按 namespace、级别和已知上下文筛选；需要判断“事件是否进入插件加载器”时再取少量 raw；仅“排查不响应”不等于授权注入命令、发消息或重载。
5. MCP 在宿主托管重启/更新/停止后可能保持离线：若 Cockpit 已执行插件 save、加载器随后因保存失败或超时被拒绝且未重 init，`enabled: true` 也不代表服务恢复。此时 MCP 不可用，无法用 `cockpit_reload` 自救；请维护者通过原生 UI 重新初始化/重载整个插件加载器或重启宿主，再重新接入核对 `cockpit_status`。
6. 宿主更新或取消更新可能中断连接。传统客户端遇旧会话 404 时不带旧 ID 重新 `initialize`，现代客户端沿用逐请求 `_meta`。重连后用 `cockpit_status` 核对宿主构建，不以重连成功证明已升级。不要自动重试结果不明的写操作；WebUI 密钥重置回执丢失时请维护者按[管理页说明](webui.md)从本地配置找回；WebUI 版本更新失败或断线同样不自动重试，按该说明检查磁盘并重连核对。

## 工具

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_status` | 无 | `service` 另报 Cockpit HTTP/worker 在途、放弃等待后仍运行数、累计拒绝／超时与 uptime；计数包含自身，不是宿主全进程健康。宿主/加载器总览：`cockpit_version`、`profile`（full/lite）、Python/OlivOS 版本（`unknown` 表示拿不到）、`olivos_language`（当前宿主界面语言，拿不到为 `unknown`）、`olivos_build`、已加载 namespace、配置账号数、`debug_terminal` 状态、初始化时的宿主运行目录（不是插件数据根）。权限不足的字段可能 unknown。`olivos_build.available: true` 时，按 `tag`（如 `1.0.8-beta.8`）、`platform`（构建目标）与 `svn` 报告宿主自报构建。为 `false` 时三者均为 `null`；旧插件可能缺少整个字段。不要按 SVN 反推 beta 版本，也不能据此判断源码运行或自更新能力 |
| `cockpit_plugins` | 无 | 已安装 OPK/解包目录的安全元数据；扫描到达预算会截断，清单不证明已加载 |
| `cockpit_meta` | namespace / 顶层 filename / package_path 三选一 | 读 `app.json`，不整体解包；精确 `.opk` 文件名查询另返回整个包的 `sha256` 和 `size`。按 namespace 不能完成完整扫描不等于未安装，改用已核实的精确 filename |
| `cockpit_plugin_diagnose` | namespace 必填，bot_hash 可选 | 对照递归安装清单和加载记录、版本与兼容阈值；`loader_selection` 另报原生入选及被遮蔽来源，缺能力或不完整不能当作没有重复包。指定账号时按宿主规则解释 support 单条目三维匹配、调用顺序及前序阻断可能；事件 model 无法从适配器确定时 `match` 为 null，不把配置 model 猜成事件 model；`disabled_for_account` 只读宿主分账号禁用配置（true 时非 menu 事件会跳过，null 表示未知），不提供写入。菜单／WebUI／回调（含 `platform_event`）仅声明，不执行；`init_health=failed` 表示宿主记录了 `init` 或 `init_after` 异常，查日志定位阶段；`unknown` 不是成功，登记也不是成功。需真实读权限 |
| `cockpit_log_search` | operation=list/search；search 必填 filename | list 发现允许日志；search 对完整 ≤1 MiB 文件先清洗再按 query/namespace/level 字面检索，limit 默认100，最多2000，context_lines 0..5。行号属于干净视图，next_cursor 原样续读；文件／配置／清洗变化拒绝，游标5分钟。干净视图中任一行超过 64 KiB 即拒绝整次检索，缩小 limit 无效。超限时可改用有界尾读或请维护者离线检索，不自行分裸字节清洗 |
| `cockpit_plugin_loaded_list` | 无 | 当前加载清单 + 可取得的插件详情；注意 `available/unknown_fields` 与独立的 `details_truncated`（详情截断不改名称清单与计数） |
| `cockpit_plugin_schedule` | 可选 namespace | 只读原生注册任务及运行状态、调度 generation/epoch 和保存的时区文件状态。`lifecycle.state` 描述整个加载器：idle 未见操作、draining 正在处理 restart/update/stop、recovering 等待恢复、closing 正在关闭、unknown 未知；1.0.8-beta.8 宿主更新期间也可能显示 `draining` + `stop`，1.1.0 仍然兼容，不能据此认定整实例关机；旧宿主仍可能报告 `update`；重载前后代次核对见 [opk-admin.md](opk-admin.md#整加载器重载)；两版均需真实读权限。`running: null` 表示未知，已注册或运行中都不证明成功；`auto_restart` 只读报告宿主自动重载配置与最近时间点；`settings` 不证明当前生效时区，不推断下一次运行时间。缺能力、权限拒绝或错误不是空任务列表；不触发任务或改设置 |
| `cockpit_log` | 可选 filename、lines、level、namespace | 只读宿主已落盘的日志，最多 2000 行；先读少量尾部，`lines` 返回按换行拼接的字符串。插件数据 namespace 内的 `.log` 用 `cockpit_data` 读。审查 MCP 行为按下节解读 |
| `cockpit_raw_events` | 可选 limit（1–8） | 加载器 `run_plugin` 转换前的白名单字段快照；有界缓存约 5 分钟。不覆盖适配器接缝前丢弃的帧、控制面/菜单/WebUI，也不记录插件出站调用——不是网络抓包或全流量。Lite 真实读关闭时只保留选中虚拟终端范围 |
| `cockpit_proc_get` | `path` 仅限 `plugin_names`/`bot_hashes`/`olivos_version`/`olivos_svn` | 加载器内存白名单读取；需 Full 写 + `permissions.full.real_account_write.low_level_access` 双授权。空数组要检查截断/采样，不等同于“全局没有账号” |

发现和元数据查询也识别 `.OPK` 等混合大小写后缀，按返回的原始大小写使用路径；安装／删除要求 `.opk` 小写后缀，不自行改名。插件包可在分组子目录内，安装清单的 `package_path` 用于精确只读元数据查询；扫描截断不能证明不存在或唯一。安装／删除仍只接受顶层目标，不把嵌套路径截成 basename 操作。`support`／`message_mode` 仅解释静态路由；虚拟终端不能模拟所有适配器和非消息事件，源码静态检查与单元测试交给客户端或隔离测试宿主。

## 审查 MCP 操作与会话

- `audit.tool_call` 是逐调用的服务端记录。可用工具结果 `_meta["io.olivoscockpit/operationId"]` 与日志 `operation_id` 关联执行、`audit.operation` 的响应写出及回执后尝试；这些值不是身份，`after_send returned` 不证明内部 SDK 动作成功。报告 `tool`、`access`、`outcome` 和 `duration_ms`；`success` 不证明送达或回执后的动作已生效，`timeout_unknown` 表示工具可能仍在运行。宿主可能丢弃日志，查不到记录不等于操作未发生。
- `client.legacy_established` 表示服务端写出了初始化响应，`client.legacy_closed` 表示客户端通过 DELETE 主动结束传统会话，`client.legacy_invalidated` 表示服务端使会话失效；这三者都不证明任务完成。`client.modern_activity` 只是去重后的请求活动，不从静默推断断开。产品标签和自报版本不是身份凭证；会话终止和重连由客户端处理，不用 MCP 工具试探。

## 平台与端口错误

- 热更新验证期间暂时撤权；关闭再开启时等待旧服务和工作线程退出。迁移或补写失败会保持停用并限频重试；请维护者按本地日志排查文件权限、空间或补写后超限，不要索取密钥或自动重放写操作。

- 文件工具的平台/路径错误按结构化错误解读，不是空目录或文件不存在。Windows 未解析的 DOS 短名拒绝项会保守拒绝同父目录叶子的写入发布（含已有目标替换），但不额外拒绝读取或其他父目录；请维护者本地核对 `privacy.denied_paths`，停止该路径，不换短名/别名/绝对路径重试。
- Full/Lite OPK 不按 CPU 架构拆包，宿主须 Python 3.11；不建议按架构换包或据 CI 矩阵断言某宿主已验收。
- 控制目录与本插件 namespace 永久拒绝；普通读取限于允许根内的日志、包元数据与其他插件数据。POSIX/macOS 与 Windows 使用各自安全文件后端，符号链接越界、FIFO/设备/socket 均拒绝。
- 接入端口：8767 只是示例；端口被占用会回退到有界范围内的后续正整数端口，IPv4/IPv6 用同一实际端口，真实绑定成功才把 `server.listen_port` 写回 `config.json`（不承诺与并发编辑 CAS）。连接失败但宿主已运行时，按监听成功日志的实际绑定端口更新客户端 URL（本机也可看 `config.json`，但不要通过 MCP 读控制文件）；容器回环不等于宿主回环，跨机优先 SSH 隧道。
