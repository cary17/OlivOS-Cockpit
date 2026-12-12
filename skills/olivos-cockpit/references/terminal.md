# terminal

虚拟终端测试输入与入站拦截。两者都会触发真实插件副作用：插件可能写文件/数据库、访问网络或向其他账号发消息；不是沙箱。

## 虚拟终端输入（Full/Lite 通用）

账号由使用者在宿主账号配置中预置（三元组严格 `terminal_link / terminal / default`，`enable` 未禁用，整数 ID；不选 postapi/ff14 等模型），重启宿主后由原生流程创建。Cockpit 不自动建号；配置中没有 `terminal_bot_id` 字段（旧配置残留会被按未知字段拒绝）。

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_test_result` | 可选 test_id、limit（1..8） | 只读当前选中终端的 Cockpit 测试证据；无需真实读权限。最多32条、256KiB、5分钟，换账号／代次或卸载后失效。只记录加载器进出，逐插件轨迹与回复归属不可用，不重放输入来填补未知 |
| `cockpit_terminal_input` | `message` 必填（UTF-8 ≤64 KiB）；可选 `user_id`（默认 -1）、`group_id`（省略为私聊，提供才是群聊） | 固定使用当前选中终端账号；不接受 bot_hash、平台、send_type 或原始 payload |

1. `cockpit_status.debug_terminal` 确认选中（`selected: true`，账号 hash 在 `account.hash`；以现场返回为准）。未选中时报告固定错误并请维护者预置账号后重启宿主；不自建账号、不传已移除的 `terminal_bot_id`。
2. 确认用户授权的具体消息、模拟身份与私/群范围，只提交该次测试：

```json
{"name":"cockpit_terminal_input","arguments":{"message":"用户已确认的测试消息"}}
```

3. `queued: true` 只证明已入队，`processing` 恒为 `"unknown"`。若有 `test_id`，原样传给证据查询；`entered_loader` 与 `loader_returned` 可确认有限处理边界，但不保证回调成功或回复。ID被脱敏改写、观察未就绪或证据失效时保留未知，不猜ID。可按任务授权看之后的日志/事件，但不把无关联新日志当作本次输入的确定回复；不自行拆分命令反复注入。
4. 队列满、代次变化、账号切换/失效、API 缺失或 SDK 异常返回 `isError`，不自动重放。构造期间终端选择失效，即使同一账号恢复启用，也须等监督器重新选中；用 `cockpit_status` 核对 `debug_terminal.selected`。

## 入站拦截与改写（仅 Full）

`cockpit_intercept_rules` 需 Full 真实写 + `permissions.full.real_account_write.low_level_access` 双授权。先 `list`，不在不了解现有规则时 `set`/`clear`。

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_intercept_rules` | `operation`（list/set/clear）；set 另需规则数组 | 原子替换整张规则表，不是追加 |

- 单规则需 `id`、`bot_hash`、`stage`、`event_type`、`action`；`replace_text` 另需 `message`。`stage` 为 `sdk_in`/`processed_in`；事件仅 `private_message`/`group_message`；`action` 为 `drop`/`replace_text`。
- 最多 16 条，单文本 UTF-8 ≤64 KiB；只允许纯文本，不放 CQ/OP 段语法、脚本、表达式、路由或凭据修改。
- 当前绑定范围限 OneBot V11 与默认虚拟终端，按返回 `coverage` 报告，不称全平台/全流量拦截；配置代次变化会清空规则。
- `clear` 清当前规则表，旧请求不能据旧状态清新规则；停止测试时先 `list` 确认当前状态与清理范围，不盲目重放旧 `clear`。
- 规则登记成功不等于已命中；drop/replace 影响真实插件处理，需实际观察授权测试事件才能报告命中。
