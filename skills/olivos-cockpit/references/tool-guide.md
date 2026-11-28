# 工具路由与读取

这是运行时使用参考，不是源码模块地图。名称与参数来自当前公开注册表；现场工具 schema 与实际返回值始终优先。不要猜不存在的候选工具或从名字推导额外参数。先按主 skill 确认实际接入与调用条件：没有实际工具时停止；目标与必填参数来自已授权、可核实的结果。

## 1. 总览、插件与元数据

| 工具 | 必填参数 | 适用问题与限制 |
|---|---|---|
| `cockpit_status` | 无 | 宿主/加载器总览、已加载 namespace、配置账号数量、调试终端状态；读取权限不足的字段可能 unknown |
| `cockpit_plugins` | 无 | 已安装 OPK/解包目录的安全元数据；扫描到达预算会截断，清单不证明已经加载 |
| `cockpit_meta` | namespace 或 filename 选目标 | 只返回 app.json 元数据，不整体解包；按 namespace 不能完整核对时不等于未安装，改用已核实的精确 filename |
| `cockpit_plugin_loaded_list` | 无 | 当前加载清单与可取得的详情，注意 available、unknown_fields 和 details_truncated |
| `cockpit_account_type_catalog` | 无 | 宿主声明的账号类型，不是当前账号清单 |
| `cockpit_accounts_schema` | 无 | 账号输入 schema，不读取现有凭据 |
| `cockpit_accounts_validate` | account | 对给定账号配置做校验，不创建账号、不证明能连接；不要求用户把凭据贴到对话 |
| `cockpit_plugin_install` | `operation`（begin/write/commit/cancel）及各动作字段，以现场 schema 为准 | 仅 Full，需 `full_real_account_write` 与 `full_plugin_install` 双开关；安装/覆盖 OPK；服务端只收 MCP 上传字节，不读客户端本地路径；不自动重载 |
| `cockpit_plugin_delete` | `filename`、`namespace`、`expected_sha256`；可选 `delete_data` | 仅 Full，需 `full_real_account_write` 与 `full_plugin_delete` 双开关；删除插件包根内的顶层 OPK；`expected_sha256` 须来自 `cockpit_meta(filename=...)`；包删除不等于卸载，不自动重载 |

示例（目标 namespace 须来自实际安装清单）：

```json
{"name":"cockpit_plugin_loaded_list","arguments":{}}
```

```json
{"name":"cockpit_meta","arguments":{"namespace":"target_plugin"}}
```

## 2. 账号、日志、数据和事件

| 工具 | 参数入口 | 正确解释 |
|---|---|---|
| `cockpit_bots` | `{}` | 加载器账号字典的配置账号；从实际返回的 `bots[].hash` 原样取得值，作为下游工具的 `bot_hash` 参数；不计算或猜 hash。存在不等于在线 |
| `cockpit_log` | 可选 filename、lines、level、namespace | 只读宿主日志目录；先少量尾部再缩小范围；最多 2000 行。插件数据 namespace 内的 `.log` 文件用 `cockpit_data` 读取。当前 `lines` 返回拼接字符串，分析时按换行处理，不按数组逐字符消费 |
| `cockpit_data` | namespace；可选 mode、path、cursor | mode=list/read，path 相对 namespace；只读文本/目录，不接受任意 offset；游标续读保持原目标 |
| `cockpit_raw_events` | 可选 limit（1–8） | 加载器 run_plugin 转换前的白名单快照；有界缓存约保留 5 分钟，不是网络抓包或全部原始流量 |
| `cockpit_accounts_config` | 可选 offset、limit（每页最多 50） | 磁盘启动链声明的账号存档，含停用项；不是总控当前内存配置 |

读取原则：

- 日志没有匹配项、原始事件为空，都要同时检查权限、过滤、采样范围、截断和可用性；不直接判定“对方没发”或“插件没收到”。
- 解读 Cockpit 自身日志时，`client.legacy_established` 是服务端写出了初始化响应；`client.legacy_invalidated` 是服务端会话失效，按其原因说明；`client.modern_activity` 是去重后的请求活动。产品标签自报，缺少记录或会话失效均不足以判断客户端退出、用户任务结束或工具操作成功。
- raw 不包括适配器在接缝前丢弃的帧、控制面/菜单/WebUI，也不记录插件主动出站调用。Lite 真实读关闭时只保留允许的选中虚拟终端范围。
- `cockpit_data` 每次源读和响应有预算；paged 结果按 next_cursor 续读。末页仍是分页片段，不带完整原文 SHA。
- 账号存档另用 offset/limit。返回 `accounts[].index`、全文件 `sha256` 和 total；每次写前重读目标页并核对用户目标，不能把不同修订的索引/哈希拼在一起。
- 返回正文可能已经脱敏。`[REDACTED]` 不是真实密码或可回写配置；未知敏感值也可能没有被识别。

## 3. 原生账号只读查询

这些查询需要真实账号读权限，并可能联系适配器。只对当前任务的目标账号按需调用；不在 status 初查时遍历所有账号发起全部查询。`bot_hash` 参数值只从 `cockpit_bots` 实际返回的 `bots[].hash` 原样取得；虚拟终端目标只从 `cockpit_status.debug_terminal.account.hash` 的实际返回取得（字段以现场返回为准）。普通账号、终端账号都不猜、不遍历扇出；群/用户/消息 ID 从用户授权范围或对应清单取得。

schema 校验通过不等于适配器查询成功；原生查询返回 unsupported、failed safely 或 `isError` 时保留不确定性，不当作空列表、离线或成功。

下表只列必填参数；可选 no_cache、host_id、count、file_count 等必须按现场 schema 使用，ID 类型也以 schema 为准。

| 工具 | 必填参数 |
|---|---|
| `cockpit_account_connection_status` | bot_hash |
| `cockpit_account_login_info` | bot_hash |
| `cockpit_protocol_version` | bot_hash |
| `cockpit_send_capabilities` | bot_hash |
| `cockpit_friend_list` | bot_hash |
| `cockpit_friend_doubt_requests` | bot_hash |
| `cockpit_group_list` | bot_hash |
| `cockpit_group_info` | bot_hash、group_id |
| `cockpit_group_member_list` | bot_hash、group_id |
| `cockpit_group_member_info` | bot_hash、group_id、user_id |
| `cockpit_group_notice_list` | bot_hash、group_id |
| `cockpit_group_system_msg` | bot_hash |
| `cockpit_group_ignored_requests` | bot_hash |
| `cockpit_group_essence_list` | bot_hash、group_id |
| `cockpit_group_file_stats` | bot_hash、group_id |
| `cockpit_group_file_list` | bot_hash、group_id |
| `cockpit_group_folder_list` | bot_hash、group_id、folder_id |
| `cockpit_host_list` | bot_hash |
| `cockpit_host_info` | bot_hash、host_id |
| `cockpit_user_info` | bot_hash、user_id |
| `cockpit_message_get` | bot_hash、message_id |
| `cockpit_message_forward_get` | bot_hash、message_id |

`cockpit_protocol_version` 查询的是账号适配器的原生版本信息，不是 MCP 协议协商。群文件查询返回原生信息，不授权下载任意 URL 或读取宿主任意文件。

报告 SDK 查询结论时保留来源，例如“该适配器查询报告在线”；不要用它把所有账号统一标成在线，也不要用一次查询证明历史时刻的状态。

## 4. 高权限只读取值

常规版本/加载信息先用 status，不为方便而要求开启底层权限。

`cockpit_proc_get` 仅接受 `plugin_names`、`bot_hashes`、`olivos_version`、`olivos_svn` 四个 path，不能读取任意对象、调用方法或访问凭据。即使 readOnlyHint 为真，仍需 Full 写与底层开关同时开启。

```json
{"name":"cockpit_proc_get","arguments":{"path":"bot_hashes"}}
```

该例仅供已经具备相应授权的底层诊断任务使用；取到空数组也需检查截断和采样语义，不把它等同于原子快照中的“全局没有账号”。

## 5. 插件安装（仅 Full）

`cockpit_plugin_install` 的每个请求都用必填 `operation` 选择 `begin` → `write` → `commit`，放弃时 `cancel`；逐字段以现场 schema 为准。`begin` 传 `filename`、`namespace`、`size` 并取得 `upload_id`；`write` 传 `upload_id`、`offset` 与严格 base64 的 `chunk`；`commit` 传 `upload_id` 与新完整包的 64 位十六进制 `sha256`；`cancel` 传 `upload_id`。单包 ≤8 MiB，原始分块 ≤512 KiB（base64 ≤699052 字符），同时只允许一个待上传，固定 5 分钟过期并绑定 owner/配置代次。

- 服务端目标根仅宿主 `OlivOS.pluginAPI.plugin_path`，只接受上传字节；客户端本地路径不会因此可读。不要粘贴完整 base64 包体。
- 同 namespace 覆盖是允许的正常操作，不需要旧包 SHA-256、旧修订门槛或 force 开关；旧包可能丢失，外部写入方由用户协调。
- 已有 `.opk` 保持字节；从源码打包时 ZIP 根部直接放插件目录内容，无外层文件夹，`app.json` UTF-8 无 BOM，排除密钥/VCS/缓存/虚拟环境/构建产物，不执行被安装源码或构建脚本。
- `commit` 的 `sha256` 必须是本次新完整包的摘要，供服务端校验上传字节与最终落盘内容；不匹配拒绝，成功结果返回同一值供核验。它是新包要求，不是旧包前提；同 namespace 覆盖不需要旧包 SHA-256、旧修订门槛或 force。结果未知不要重放。安装成功不代表已加载：`cockpit_reload` 是单独授权的整加载器动作，不是单插件热重载。结构校验不是沙箱。

## 6. 插件删除（仅 Full）

`cockpit_plugin_delete` 需要 `full_real_account_write` 与独立的 `full_plugin_delete` 同时开启；Lite 物理不含该工具。先取得用户对精确目标与是否清除数据的确认，再按现场 schema 调用：

1. `cockpit_meta(filename=...)` 读取目标包，用返回的完整 64 位十六进制摘要作 `expected_sha256`；核对包内 `app.json` 的 namespace 与目标一致后才提交 `filename`/`namespace`。
2. `delete_data` 只在用户明确要求时传 `true`；服务端只在 `数据根/<清单 namespace>` 内做有界预检后清除，不触及其他插件数据或宿主源码。数据不存在不算失败。
3. 预检不安全（策略拒绝、链接/hardlink/reparse point/挂载点/特殊文件、无法安全核验）时整体失败，不删除；不换路径、解包或别名绕过。
4. 先删包再尝试删数据；包删除不等于卸载，已加载插件仍可写回数据，也不自动重载。结果区分 `package_removed`（`true` 或 `null`=结果未知）与 `data`（`kept`/`not_attempted`/`absent`/`removed`/`partial_or_unknown`）；删除包且结果确定时 `requires_loader_restart: true`。
5. `partial_or_unknown` 或包结果未知是明确失败：不回滚、不自动重试、不承诺无副作用。需要移除已加载实例时另行取得整加载器 `cockpit_reload` 授权。
