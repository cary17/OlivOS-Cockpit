# send

真实账号消息发送（仅 Full，需 `permissions.full.real_account_write.enabled`）。接收方、账号与文本由用户确认；先读现状再执行，仅排查不构成发送授权。

## 通用发送

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_send` | `bot_hash`、`send_type`（仅 private/group）、`target_id`、`message`；QQ Guild v2 可选 target_type | `group` 可选 qq_group/guild_channel，`private` 仅可显式 qq_private；省略保留原频道路由。单个文本段，不接受媒体或文件/URL 资源参数、原始 payload、动态 action |

```json
{"name":"cockpit_send","arguments":{"bot_hash":"<查询取得的bot_hash>","send_type":"private","target_id":"<用户确认的接收方ID>","message":"用户已确认的消息正文"}}
```

尖括号内容调用前替换；原生模式被拒绝时不换裸 API 或不安全字符串回退。

## 适配器专用文本工具

公开族如下（`bot_hash`、`message` 必填；下表只列额外必填参数）。不存在的专用工具不能猜名调用。

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_dingtalk_send_private` | `target_id` | 钉钉私聊 |
| `cockpit_dingtalk_send_group` | `target_id` | 钉钉群发 |
| `cockpit_discord_send_private` | `target_id` | Discord 私聊 |
| `cockpit_discord_send_group` | `target_id` | Discord 群发 |
| `cockpit_dodo_link_send_private` | `target_id` | DoDo link 私聊 |
| `cockpit_dodo_link_send_group` | `target_id` | DoDo link 群发 |
| `cockpit_dodo_poll_send_private` | `target_id`、`host_id` | DoDo poll 私聊；host_id 由用户确认 |
| `cockpit_dodo_poll_send_group` | `target_id` | DoDo poll 群发 |
| `cockpit_fanbook_send_private` | `target_id` | Fanbook 私聊 |
| `cockpit_fanbook_send_group` | `target_id` | Fanbook 群发 |
| `cockpit_kaiheila_send_private` | `target_id` | Kaiheila 私聊 |
| `cockpit_kaiheila_send_group` | `target_id` | Kaiheila 群发 |
| `cockpit_milky_send_private` | `target_id` | Milky 私聊；正十进制字符串原样传 |
| `cockpit_milky_send_group` | `target_id` | Milky 群发；submitted 只证明已进入控制队列 |
| `cockpit_red_send_private` | `target_id` | Red 私聊 |
| `cockpit_red_send_group` | `target_id` | Red 群发 |
| `cockpit_telegram_send_group` | `target_id` | Telegram 群发首选入口 |
| `cockpit_telegram_send` | `target_id` | Telegram 群发兼容别名，参数与群路由相同；一次发送只选一个工具 |
| `cockpit_telegram_send_private` | `target_id` | Telegram 私聊 |

- **Telegram**：群文本两个入口都可用时优先 `cockpit_telegram_send_group`；`cockpit_telegram_send` 是参数与群路由相同的兼容别名。一次发送只选一个工具，失败不换别名重发。
- **QQ Guild v2**：先确认目标是 QQ 群、QQ 用户 C2C 还是频道子频道。QQ 群用 `send_type:"group"`、`target_type:"qq_group"` 与群 openid；C2C 用 `send_type:"private"`、`target_type:"qq_private"` 与用户 openid；子频道用 `send_type:"group"`、`target_type:"guild_channel"` 与子频道 ID。省略 `target_type` 保留原频道路由，不从 ID 外观或历史猜。现场 schema 缺少所需枚举或宿主拒绝能力时停止，不省略字段、换路由或用裸 API 重发。
- **Milky**：标准自动适配器账号可用通用或专用工具；`target_id` 按正十进制字符串原样传，不转浮点。`submitted: true` 仅证明已进入 OlivOS 控制队列；队列不可用或已满是提交失败。
- **dodo_poll 私聊**：还需用户确认的 `host_id`。

## 结果边界

| 通用发送返回 | 含义 |
|---|---|
| `submitted: true`、`delivery: "unknown"` | 已提交，不证明平台接受或送达 |
| 明确本地拒绝 | 报告原因，不换另一条路径或裸 API 重放 |
| 超时、断线 | 提交结果未知：可能已发出，不自动重试；先读状态再取得新授权 |

如需送达证据，只使用目标平台实际提供且已授权的查询；一次查询只证明该时刻。
