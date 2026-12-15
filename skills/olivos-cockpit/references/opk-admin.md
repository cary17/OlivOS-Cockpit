# opk-admin

第三方 OPK 安装/覆盖、删除和整加载器重载仅 Full；优先级覆盖在两版可用，Lite 只允许修改自身。普通文件工具不能写或删插件包。Cockpit 自身的安装、更新与跨档走 [self-update.md](self-update.md)（MCP）或 WebUI 管理页（见 [webui.md](webui.md)），这里的优先级操作适用于 Cockpit 自身，但第三方包管理不适用。

前置：用户明确授权目标包与动作；`permissions.full.real_account_write.enabled` 与 `permissions.full.real_account_write.plugin_manage`（安装与删除共用的独立开关，默认关闭）均已开启——优先级覆盖不需要该开关，直接使用 `permissions.full.real_account_write.enabled`。缺工具或授权时停止，不猜名调用、不建议为通过验证擅自开权限。

**两侧文件系统**：客户端能读取/打包本地文件，不等于服务端能读同一路径。服务端只接受 MCP 上传的包内容，目标根固定为宿主 `OlivOS.pluginAPI.plugin_path`；不传绝对路径、控制目录或 Cockpit 自身包，不把完整 base64 包体粘贴到对话。

## 安装或覆盖

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_plugin_install` | 每个请求必填 `operation`（begin/write/validate/commit/cancel）+ 该动作字段 | 单包 ≤8 MiB；原始分块 ≤512 KiB（base64 ≤699052 字符）；全局至多 1 个待上传，固定 5 分钟过期，绑定 owner 与配置代次 |

1. `begin` 传 `filename`、`namespace`、`size` 取得 `upload_id`；按已接收字节数设置 `offset` 依次 `write` 传 `upload_id`、`offset` 与严格 base64 `chunk`；`commit` 传 `upload_id` 与**新完整包** 64 位十六进制 `sha256`；放弃时 `cancel` 传 `upload_id`。
2. 包来源二选一：
   - 已有 `.opk`：保持原始字节，不重新打包。客户端无需安装 OlivOS。
   - 本地源码：客户端自行打包 ZIP，根部直接放插件目录内容（`app.json`、`__init__.py`、`main.py` 及 `resources` 等），无外层文件夹；`app.json` UTF-8 无 BOM，核对必填 `name`、`priority`、`support` 与确认的 `namespace`。不导入或执行被安装源码/构建脚本；排除本地密钥、VCS、缓存、虚拟环境和构建产物。缺必填字段或 `support` 无效时拒绝，旧包不变。
   - 新包的 `namespace` 不可用 Python 关键字或 Windows 设备名，`name` 不能全是空白。ZIP 成员名不要加 `./` 前缀，避免设备名、控制字符、Windows 非法字符和尾随点或空格。校验拒绝时报告原因，不改包重试。
3. **同 namespace 覆盖是明确允许的正常操作**：不要求旧包 SHA-256、旧内容修订门槛或 force 开关。旧包可能丢失；有外部写入方先请用户协调，不承诺跨进程 CAS。
4. 上传边界：到期、被撤销或被取消会关闭上传；同 owner 的 offset/base64/超限写入错误可能保留上传，按原 offset 续传或同 owner `cancel` 后重新 `begin`；其他 owner 的请求不清除持有者上传。
5. 安装前可 `validate` 传同一 `upload_id` 和新包完整 `sha256`：只预检结构、目标和兼容声明，不落盘、不加载、不执行源码。返回 `validated=true/persisted=false/upload_retained=true` 不等于可运行；兼容状态 blocked/unknown 要报告。普通预检失败也保留上传且不延长期限，成功后仍需已授权 `commit` 并重新校验，预检不能代替安装授权。
6. `commit` 校验：`sha256` 必须是新完整包摘要，服务端据此校验上传字节与最终落盘内容，不匹配拒绝；成功返回同一 SHA 供核验。通过会话/归属校验的 commit 消费上传（含安装失败）；外层 schema/参数/会话校验阶段即被拒的 commit 可能保留。**结果不确定（超时/断线/核验失败）时不重放 commit 或重新上传**：先读安装元数据与日志判断状态，再取得新授权；返回的 SHA 不构成重放授权。
7. 提交只持久化并校验，**不自动重载或启用插件**；持久化/返回 SHA 不等于已加载。结构校验不是沙箱：包内代码在后续加载（含自动或外部触发的重启）时以宿主进程权限执行，只安装用户确认可信的包。

## 删除

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_plugin_delete` | `filename`（精确顶层 OPK basename）、`namespace`（精确安全清单 namespace）、`expected_sha256`；可选 `delete_data`（默认 false） | 不可逆；须用户明确确认精确目标与是否同时清数据 |

1. `cockpit_meta(filename=...)` 读取目标包，用返回的完整 64 位十六进制 SHA 作 `expected_sha256`；核对包内 `app.json` namespace 与目标一致。摘要不匹配说明目标变化，重新读取而不是重试旧值；不猜 filename/namespace。
2. `delete_data: true` 时服务端只在 `数据根/<清单 namespace>` 内做有界预检（≤512 条目、10 层）后清除，拒绝触及其他插件数据或宿主源码；数据不存在不算失败。
3. 预检遇策略拒绝、符号链接/hardlink/reparse point/挂载点/特殊文件，或无法安全核验边界时**整体失败，不删除任何内容**；不换路径、解包、别名或 shell 绕过，与用户重新确认目标。
4. 顺序先删包再尝试删数据。删除包不等于卸载：已加载插件代码仍在内存，可能在数据删除后继续写回或重建数据；不自动重载。
5. 结果字段：`package_removed`（`true` 或 `null`=结果未知）、`data`（`kept`/`not_attempted`/`absent`/`removed`/`partial_or_unknown`）、`currently_loaded`；删除包且结果确定时 `requires_loader_restart: true`。`partial_or_unknown` 或包结果未知是**明确失败**：不回滚、不自动重试、不承诺无副作用；先重读元数据、数据目录与日志判断实际状态，再取得新授权。
6. **优先级覆盖清理（opt-in）**：默认保留覆盖——省略 `reset_priority` 或传 `false` 时不读取也不写优先级文件，回执 `priority_override` 为 `not_requested`；现有删除确认已包含显式 `reset_priority: true` 的该精确 namespace 覆盖清除（独立于 `delete_data`，无新配置开关）。opt-in 时包删除成功且结果确定后持久化清除覆盖，回执 `priority_override` 取 `not_attempted`/`absent`/`removed`/`partial_or_unknown`；清理不发插件重排通知，生效依赖删除后原本必需的整加载器重启。宿主按 namespace 稀疏持久化覆盖：未清理时重装同名插件会复用残留覆盖，已清理时重装回到默认。删除以后清理失败是明确错误：不回滚、不自动重试、其他 namespace 不动；覆盖文件损坏或不安全时删包前整体拒绝。

## 插件优先级覆盖

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_plugin_priority_update` | `namespace`（已加载精确 namespace，含 `OlivOSCockpit`）、`operation`（`set`/`reset`）、`confirm: true`；`set` 另必填 `priority`（0..2**31 两端含真整数），`reset` 不收 `priority` | Full 使用 `permissions.full.real_account_write.enabled`，可改任一已加载插件；Lite 仅可改 `OlivOSCockpit`，不需要真实读或独立开关。写宿主 `conf/plugin_priority.json` 单目标覆盖后发原生 `plugin_priority_reload` 热重排，不重启加载器 |

1. 调用前用 `cockpit_plugin_loaded_list` 核对目标：`namespace` 必须在当前加载清单中（含 Cockpit 自身），并记下 `priority_default` / `priority_user` / `priority_effective`；不猜未加载 namespace。查看优先级没有写路径之外的查询接口，也不做批量重排。
2. 每次调用须用户明确确认（`confirm: true`）。`set` 接受 0 到 2**31 两端含的真整数，等于默认值仍是显式覆盖；`reset` 删除该 namespace 的覆盖并恢复默认，不传 `priority`。
3. 写入只改该单目标条目并保留文档其他字段与条目；文件损坏或未知版本时拒绝，不以空文档覆盖；真正缺失时才首次创建。`persisted: true` / `changed: true` / `reload_requested: true` 分别表示落盘核验、有实际变更、已请求宿主热重排，三者不是同一个事实。
4. **持久化成功不等于已生效**：落盘后通知失败保留 `persisted` 并报错；不自动回滚、不自动重试，无与桌面端/WebUI 的跨进程 CAS，外部写入方由使用者协调。磁盘已是目标值但运行未生效时，可在重新授权后再次调用并仅补发通知。
5. 结果以 `cockpit_plugin_loaded_list` 复核 `priority_user` / `priority_effective`；已在处理的事件可能继续使用旧顺序，不假报已应用。

## 整加载器重载

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_reload` | `confirm: true` | 重启**整个插件加载器**（全部插件含 Cockpit、HTTP 服务与所有内存会话）；不是单插件热重载，也不是宿主重启 |

- 只有用户明确接受整加载器影响时调用。`accepted: true` 只表示 Cockpit 已安排尝试，`queued: "unknown"` 表示回执不确认宿主入队；HTTP 响应完整发送、授权仍有效时才尝试入队，响应不承诺重启完成。
- 断线是可能的结果，不是入队证据；恢复连接后旧传统会话需重新 initialize。账号更新、配置变化或宿主自动重启策略也可能打断服务，按断线处理；不因断线或未见重启自动重发。
- 支持原生调度的宿主会等待运行中任务排空，忙碌或排空超时可能拒绝重载；未见重启时查宿主日志和 `cockpit_plugin_schedule`，不据 `accepted` 或已入队日志宣称完成，也不自动重试。缺少调度能力时保留未知，不能猜任务为空。
- 有真实读权限且调度可用时，重载前记录 `cockpit_plugin_schedule` 的 `generation`，重连同一宿主后再查。两次均可用且未脱敏时，值改变是加载器实例更替的证据，不证明由本请求引起；不变或无法比较则重载未确认。不要用 `epoch`、MCP 会话或 HTTP 恢复代替此证据。
- 再用 `cockpit_plugin_diagnose` 核对目标版本和初始化失败标记，结合日志或目标行为判断。加载器更替本身不证明插件成功初始化。
