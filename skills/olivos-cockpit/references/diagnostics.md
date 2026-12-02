# diagnostics

初查、日志、原始事件与底层读取。先按主 skill 确认接入与最小权限；现场 schema 与实际返回值始终优先。

## 排障流程

1. 明确症状、涉及的插件/账号、发生时间与希望验证的行为；信息不足时只问会改变排查路径的最小问题。
2. `cockpit_status` 初查，再看当前加载清单；`connection='unknown'` 是未知，不是在线或离线。配置账号存在不等于已连接。
3. 取目标插件最近少量日志：

```json
{"name":"cockpit_log","arguments":{"namespace":"target_plugin","lines":100}}
```

4. 需判断“事件是否进入插件加载器”时再取少量 raw；仅“排查不响应”不等于授权注入命令、发消息或重载。

## 工具

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_status` | 无 | 宿主/加载器总览：`cockpit_version`、`profile`（full/lite）、Python/OlivOS 版本（`unknown` 表示拿不到）、已加载 namespace、配置账号数、`debug_terminal` 状态、初始化时的宿主运行目录（不是插件数据根）。权限不足的字段可能 unknown |
| `cockpit_plugins` | 无 | 已安装 OPK/解包目录的安全元数据；扫描到达预算会截断，清单不证明已加载 |
| `cockpit_meta` | namespace 或 filename 选一 | 读 `app.json`，不整体解包；精确 `.opk` 文件名查询另返回整个包的 `sha256` 和 `size`。按 namespace 不能完成完整扫描不等于未安装，改用已核实的精确 filename |
| `cockpit_plugin_loaded_list` | 无 | 当前加载清单 + 可取得的插件详情；注意 `available/unknown_fields` 与独立的 `details_truncated`（详情截断不改名称清单与计数） |
| `cockpit_log` | 可选 filename、lines、level、namespace | 只读宿主已落盘的日志，最多 2000 行；先读少量尾部，`lines` 返回按换行拼接的字符串。插件数据 namespace 内的 `.log` 用 `cockpit_data` 读。审查 MCP 行为按下节解读 |
| `cockpit_raw_events` | 可选 limit（1–8） | 加载器 `run_plugin` 转换前的白名单字段快照；有界缓存约 5 分钟。不覆盖适配器接缝前丢弃的帧、控制面/菜单/WebUI，也不记录插件出站调用——不是网络抓包或全流量。Lite 真实读关闭时只保留选中虚拟终端范围 |
| `cockpit_proc_get` | `path` 仅限 `plugin_names`/`bot_hashes`/`olivos_version`/`olivos_svn` | 加载器内存白名单读取；需 Full 写 + `permissions.full.real_account_write.low_level_access` 双授权。空数组要检查截断/采样，不等同于“全局没有账号” |

## 审查 MCP 操作与会话

- `audit.tool_call` 是逐调用的服务端记录。报告 `tool`、`access`、`outcome` 和 `duration_ms`；`success` 不证明送达或回执后的动作已生效，`timeout_unknown` 表示工具可能仍在运行。宿主可能丢弃日志，查不到记录不等于操作未发生。
- `client.legacy_established` 表示服务端写出了初始化响应，`client.legacy_closed` 表示客户端通过 DELETE 主动结束传统会话，`client.legacy_invalidated` 表示服务端使会话失效；这三者都不证明任务完成。`client.modern_activity` 只是去重后的请求活动，不从静默推断断开。产品标签和自报版本不是身份凭证；会话终止和重连由客户端处理，不用 MCP 工具试探。

## 平台与端口错误

- 文件工具的平台/路径错误按结构化错误解读，不是空目录或文件不存在。Windows 未解析的 DOS 短名拒绝项会保守拒绝同父目录叶子的写入发布（含已有目标替换），但不额外拒绝读取或其他父目录；请维护者本地核对 `privacy.denied_paths`，停止该路径，不换短名/别名/绝对路径重试。
- Full/Lite OPK 不按 CPU 架构拆包，宿主须 Python 3.11；不建议按架构换包或据 CI 矩阵断言某宿主已验收。
- 控制目录与本插件 namespace 永久拒绝；普通读取限于允许根内的日志、包元数据与其他插件数据。POSIX/macOS 与 Windows 使用各自安全文件后端，符号链接越界、FIFO/设备/socket 均拒绝。
- 接入端口：8767 只是示例；端口被占用会回退到有界范围内的后续正整数端口，IPv4/IPv6 用同一实际端口，真实绑定成功才把 `server.listen_port` 写回 `config.json`（不承诺与并发编辑 CAS）。连接失败但宿主已运行时，按监听成功日志的实际绑定端口更新客户端 URL（本机也可看 `config.json`，但不要通过 MCP 读控制文件）；容器回环不等于宿主回环，跨机优先 SSH 隧道。
