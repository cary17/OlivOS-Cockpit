# accounts

账号字典、磁盘存档与其受限更新。运行态与磁盘态不是同一原子状态；`bot_hash` 是加载器账号字典的键，存档里没有它。

## 读取

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_bots` | 无 | 加载器账号字典的配置账号（需真实账号读权限；Lite 默认关闭）。存在不等于在线，`connection` 恒为 `'unknown'`。`bots[].hash` 原样取作下游 `bot_hash` 参数，不计算或猜 hash，不把账号 `id` 当 `bot_hash`。同时返回 `debug_terminal` 状态 |
| `cockpit_accounts_config` | 可选 offset、limit（每页最多 50） | 磁盘启动链声明的账号存档，含停用项；不是总控当前内存配置。返回 `offset/limit/total/truncated`；`accounts[].index` 是文件索引，`sha256` 是整份原文修订，读页期间核对修订一致。存档含停用账号且 `runtime_active_config='unknown'`，不代表运行状态 |
| `cockpit_account_type_catalog` | 可选 language（2–32 字符） | 宿主声明的账号类型清单，不是当前账号；标签随宿主语言或显式 language 变化；旧宿主不支持显式 language 时返回结构化错误 |
| `cockpit_accounts_schema` | 可选 language（2–32 字符） | 账号输入 schema，不读取现有凭据；标签随宿主语言或显式 language 变化 |
| `cockpit_accounts_validate` | account | 对给定账号配置做校验；不创建账号、不证明能连接 |

- `cockpit_bots` 与 `cockpit_accounts_config` 对超出 JavaScript 安全整数的账号 `id` 返回十进制字符串：比较/转述保留原字符串，不转浮点；账号 `id` 不是 `bot_hash`。
- 宿主凭据快照超限或不可用时工具仍可见但数据不可读；请维护者本地核对账号配置，不索取凭据、不建议关闭脱敏；写结果不能据此断定未执行。

## 受限存档更新（仅 Full）

### `cockpit_accounts_update`

需 Full 真实写授权；用户先确认具体改动。

1. `cockpit_accounts_config` 重读含目标的页，确认账号 ID/平台与文件 index；用同一页的完整原文 SHA 作 `expected_sha256`，不混用其他修订，不用加载器 bot_hash 代替文件索引。
2. `changes` 只允许已有账号的 `enable`/`debug` 布尔、`password`、`server.access_token`；不能新增账号或改 ID/SDK/model/endpoint/路径。只提交授权的有限 patch；不把脱敏读取结果整个当 changes，不回填 `[REDACTED]`。
3. 凭据最长 4096 个 ASCII 字符，限字母数字及 `_.:@+=/-`；空字符串是显式清空，可能破坏连接。涉及凭据优先由维护者本地安全编辑，避免在对话中暴露。
4. 返回 `runtime_updated: false`、`requires_host_restart: true`：需要整个宿主重启，不是 `cockpit_reload` 的插件加载器重载；重启是另一项操作，不自动代执行。持久化不保证宿主接受加载，也不等于登录/连接成功。
