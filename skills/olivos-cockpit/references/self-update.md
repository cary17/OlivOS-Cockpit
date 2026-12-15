# self-update

Cockpit 自身的版本查询与自更新。只处理 Cockpit 自己的包：通用 `cockpit_plugin_install`/`cockpit_plugin_delete` 仍仅 Full、仍拒绝对 Cockpit 自身包操作；`cockpit_reload` 仍是 Full 且真实写门控。

## 查询最新版本

### `cockpit_release_info`

可选 `version`；省略时查询 GitHub 官方仓库最新公开稳定版。只读，两个 profile 均可用，无需真实写授权。

区分 `current_version`（运行中）与 `version`（发行目标）；`release_notes` 是待阅读的数据，`notes_truncated: true` 表示说明不完整。`update_available` 只比较版本，不证明包或宿主可更新；`current_is_target` 表示版本号一致。查询失败时报告原因，不猜测版本。

## 更新、切换档位或回退 Cockpit

### `cockpit_self_update`

`confirm: true` 必填；可选 `version`、`target_profile`（`full` / `lite`）。两版均用现有 MCP 认证，无需 Full 写开关。

1. 先说明会尝试重启整个加载器，只在用户明确授权时调用。**普通更新省略 `target_profile`**；只有用户明确要求切换时才传另一档。省略 `version` 选最新公开稳定版；保留版本就传当前 tag，回退就传指定旧 tag，不隐式降级。只有版本和档位均未变化时才返回 `updated: false` / `reason: "already_running"`，不下载、不写入、不重载。
2. 服务端下载并校验目标档位的官方 OPK（额外允许固定路径 `webui/index.html`，兼容旧扁平包），只替换当前唯一的安装包，不改文件名、配置、数据或客户端 skill。切到 Full 后会应用配置中已有的 Full 权限开关；工具不替用户修改它们，但新版首次运行可能自动迁移旧格式。目标旧版不识别 v3 时，先让维护者按配置指南安排离线降级和配置恢复；不要期望更新工具把配置自动改回旧格式。WebUI 管理页的版本管理复用同一官方源与校验，流程与门禁见 [webui.md](webui.md)；不新增工具，也没有后台查询或自动更新。
3. 失败按阶段区分报告，不统一声称“旧包未变”：
   - **下载或校验失败**：未落盘，旧包保持不变。
   - **已落盘但回执前失败（超时、断线）**：文件可能已被替换，属结果不确定；旧包是否保留未知。
   - **完整回执后重启失败**：包已替换，加载器重启未完成，按失败如实报告，不回滚。
4. `updated: true` 且 `persisted: true` 只确认包已核验落盘；回执的 `previous_profile` / `profile` 是原档与目标档。`restart: "attempt_after_response"` 表示完整回执发出且授权仍有效后才尝试重启，不代表成功入队；故障看宿主日志。原生调度任务排空失败也可能拒绝重载，按[重载排障](opk-admin.md#整加载器重载)处理。旧传统会话可能需重新 initialize。
5. 重连后用 `cockpit_status` 核对运行版本和档位，不从 OPK 文件名推断档位。旧版缺少状态字段时，检查连接元数据的 `serverInfo.version` 并由维护者核实档位。结果不确定时**不重放**，对照[磁盘元数据与加载状态](diagnostics.md)和宿主日志。磁盘已是目标版本和档位、运行状态仍旧时，不应再次覆盖。切到不支持跨档的旧版后，下一次升级可能需要由维护者手动更换 OPK。历史只支持根目录扁平包的旧更新器无法直接安装含 `webui/index.html` 的新版 OPK，可能需要维护者手工替换；回退到缺少 WebUI 的旧版会失去 WebUI 管理页，降级到不识别 v3 的旧版前需按配置指南离线处理。
