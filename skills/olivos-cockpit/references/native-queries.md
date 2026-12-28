# native-queries

原生账号只读查询（经宿主 Event API 联系适配器）。需要真实账号读权限（Lite 默认关闭）。只对当前任务的目标账号按需调用，不在初查时遍历所有账号扇出。

`bot_hash` 只从 `cockpit_bots` 实际返回的 `bots[].hash` 原样取得；群/用户/消息/文件夹 ID 来自用户授权范围或对应清单。schema 校验通过不等于适配器查询成功；返回 unsupported、failed safely 或 `isError` 时保留不确定性，不当作空列表、离线或成功。下表只列必填参数；可选 `no_cache`/`host_id`/`count`/`file_count` 等按现场 schema，ID 类型以 schema 为准。

通用 Event 查询会关闭本次合成事件的回调日志；事件构造、适配器和 Cockpit 审计仍可能产生日志，不保证无痕。

## 账号自身

遇到能力不明或查询失败时先用预检，不能靠“方法存在”判断适配器支持。原生查询的 `no_native_result` 与 `native_call_failed` 分别表示未得结果与调用异常；都不是离线证明。

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_capabilities` | 可选 bot_hash、tool | 真实读权限；按当前档位列工具权限／原生方法存在性及有限适配器声明。无网络探测，runtime_verified=false；supported 不是运行成功，unknown 保留，不把预检当在线查询 |
| `cockpit_account_connection_status` | `bot_hash` | 适配器在线状态查询；不确定时保留未知 |
| `cockpit_account_login_info` | `bot_hash` | 原生登录信息 |
| `cockpit_protocol_version` | `bot_hash` | 账号适配器的原生版本信息，不是 MCP 协议协商 |
| `cockpit_send_capabilities` | `bot_hash` | 图片与语音能力；不能确认文本路由或送达 |

标准 Milky 自动账号（`onebot / qq` 下的 `milky_default`、`llonebot_milky`、`lagrange_milky`、`yogurt_milky`）可分别查登录信息和协议版本。先按目标工具做预检，`api_available` 只表示 SDK 接口存在；缺少自动适配器、控制队列或响应时停止，不换账号或走发送接口试探。Milky 在线状态查询不受支持，`connection: unknown` 不是离线；登录或版本查询成功也不是持续在线证明。

## 好友与用户

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_friend_list` | `bot_hash` | 好友清单 |
| `cockpit_friend_doubt_requests` | `bot_hash` | 好友验证请求 |
| `cockpit_user_info` | `bot_hash`、`user_id` | 用户资料 |

## 群与成员

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_group_list` | `bot_hash` | 群清单 |
| `cockpit_group_info` | `bot_hash`、`group_id` | 单群信息；1.0.9 起 qqGuildv2 群 openid 经宿主 fake_event 路由到 QQ 群信息接口 |
| `cockpit_group_member_list` | `bot_hash`、`group_id` | 群成员清单 |
| `cockpit_group_member_info` | `bot_hash`、`group_id`、`user_id` | 单个成员 |
| `cockpit_group_notice_list` | `bot_hash`、`group_id` | 群公告；1.0.9 起 qqGuildv2 经宿主标准接口，可能自动翻页并由有界响应/等待预算拒绝超限 |
| `cockpit_group_system_msg` | `bot_hash` | 群系统消息 |
| `cockpit_group_ignored_requests` | `bot_hash` | 群忽略的请求 |
| `cockpit_group_essence_list` | `bot_hash`、`group_id` | 精华消息 |

## 群文件

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_group_file_stats` | `bot_hash`、`group_id` | 群文件系统统计 |
| `cockpit_group_file_list` | `bot_hash`、`group_id` | 根目录文件 |
| `cockpit_group_folder_list` | `bot_hash`、`group_id`、`folder_id` | 子文件夹 |

群文件查询返回原生信息，不授权下载任意 URL 或读取宿主任意文件。

## 消息与主机

| 工具 | 参数 | 行为与边界 |
|---|---|---|
| `cockpit_message_get` | `bot_hash`、`message_id` | 单条消息 |
| `cockpit_message_forward_get` | `bot_hash`、`message_id` | 合并转发消息 |
| `cockpit_host_list` | `bot_hash` | 联机主机清单 |
| `cockpit_host_info` | `bot_hash`、`host_id` | 单主机信息 |

报告 SDK 查询结论时保留来源（如“该适配器查询报告在线”），不把它推广为全部账号在线，也不用一次查询证明历史时刻的状态。
