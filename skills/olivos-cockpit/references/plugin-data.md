# plugin-data

读其他插件的数据 namespace 与受限写回。从已知目标 namespace 开始，不猜安装目录或绝对路径。

## 读取与续读

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_data` | namespace 必填；可选 mode（list/read）、path、cursor | 列目录或读相对路径文件；只读文本/目录，不接受任意 offset。自动返回全文或首个安全分页；`paged: true` 且有顶层 `next_cursor` 时保持同一 namespace/path/mode 原样传回游标按顺序续读，不从正文提取同名字段、不自行生成、不并行跳页。清洗安全预算超限时返回错误而非可续读页；即使 JSONL 文件小于 1 MiB 也可能发生。停止续读，请维护者离线按完整记录拆分，不尝试关闭脱敏 |

```json
{"name":"cockpit_data","arguments":{"namespace":"target_plugin","mode":"read","path":"config.json","cursor":"<上一页返回的next_cursor原值>"}}
```

游标约 5 分钟过期；文件修订、namespace/path、配置代次或清洗上下文变化后拒绝续读，从头重读，不混用两次读取的片段。

- 分页片段（含末页）与被脱敏改写的全文都**不返回可用作整文件回写的原 `sha256`**；拼接得到的是脱敏视图，不一定是磁盘原文。
- 目录列举超过单次上限会截断并标记；控制目录和本插件 namespace 永久拒绝。

## 更新其他插件已有配置文件（仅 Full）

### `cockpit_plugin_file_update`

必填 `namespace/path/expected_sha256/content`；需 Full 真实写授权。

1. `cockpit_data` 读目标：只有正文**完整、未分页、未被脱敏改写**时才返回原 `sha256`。无 `sha256`、正文被遮盖或截断、只有分页片段时停止整文件回写；服务端拒绝 `[REDACTED]` 占位符，不对脱敏正文另算摘要或复用旧摘要，改由维护者本地安全编辑。
2. 只按用户要求编辑已有 UTF-8 配置；后缀限 `.json/.ini/.toml/.yaml/.yml/.conf/.cfg`。不创建新文件，不写源码、可执行文件、OPK 或本插件控制数据。OPK 安装/删除是 `cockpit_plugin_install` / `cockpit_plugin_delete` 的专用例外，普通文件工具始终不写插件包。
3. `expected_sha256` 必须来自同次完整读取；修订冲突后先重读、重新核对改动，不是换新 SHA 重发旧内容。
4. `persisted: true` 只说明持久化，目标插件是否热加载需额外证据；目录 fsync 失败可能返回 `durability: unknown`。
5. “替换可能完成、最终状态无法确认”时：不报“原文件未变”，不自动回滚，不扫描删除同前缀 `.cockpit-*.tmp`；重新读取完整目标与原 patch 上下文再判定，新 SHA 不构成重放授权。预先存在的同前缀临时文件不会被清理。

## 读取插件配置缓存（Full/Lite）

### `cockpit_plugin_config_get`

必填 namespace、key，可选 scope（仅 basic）。需真实读权限；仅返回宿主缓存内精确键的有界原生标量，值放在 `entry` 的原键名下参与脱敏。不打开 SQLite 或反序列化二进制。`source=host_cache`，`cache_hit=false` 只表示未缓存，不能推断磁盘不存在；`value_available=false` 不当作空值，`persistence=unknown` 不证明持久化或生效。不通过其他工具读数据库或尝试 pickle。

## 更新插件配置数据库（仅 Full）

### `cockpit_plugin_config_set`

必填 namespace、key、value，作用于宿主配置数据库，不是任意文件更新。

- value 只支持 null、布尔、63-bit 范围整数、有限浮点与 ≤64 KiB 字符串；不接受对象/数组、SQL、pickle 或路径操作。
- 只写原生标量键；旧值是二进制序列化存储值或无法核实时停止，不改走其他入口。
- 提交后报错且 `persistence: unknown` 时，宿主可能已改缓存，数据库仍可能稍后写入。报告结果未确认，不自动重试或回滚。缓存命中或提交成功都不能证明磁盘已核验或业务已生效。

## 插件优先级覆盖（Lite 仅自身）

调整已加载插件的运行优先级（含 Cockpit 自身）时走 `cockpit_plugin_priority_update` 专用入口，不通过 `cockpit_plugin_file_update` 改宿主优先级文件——普通文件工具只作用于其他插件数据 namespace，不能写 `conf/plugin_priority.json`。参数、热重排与失败边界见 [opk-admin.md](opk-admin.md)；要点：

- 必填 `namespace`（当前已加载清单中的精确名称）、`operation`（`set`/`reset`）与 `confirm: true`；`set` 另必填 `priority`（0..2**31 两端含真整数），`reset` 不收 `priority`。权限直接使用 Full 真实写开关，无需额外配置。
- `persisted` 只是落盘，`priority_effective` 要以 `cockpit_plugin_loaded_list` 复核；落盘后热重排失败保留 persisted 并报错，不自动重试。
- 覆盖按 namespace 稀疏持久化于宿主 `conf/plugin_priority.json`：删除插件时默认保留覆盖，未清理就重装会复用残留项（见 [opk-admin.md](opk-admin.md) 的 opt-in `reset_priority`）。
