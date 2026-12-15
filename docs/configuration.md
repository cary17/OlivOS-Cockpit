# 配置指南

## 找到本地配置

首次启动 Cockpit 时会在 `<插件数据根>/OlivOSCockpit/control/` 创建 `config.json` 和 `redaction.json` 的缺失模板。新建的 `config.json` 自动生成随机 `server.api_key`（`OlivOS-` 加 48 位 ASCII 字母数字），顶层 `enabled` 默认 `false`，不会自行监听；需维护者在本地设为 `true` 后按正常启动流程尝试监听（端口仍可能回退）。已有配置文件的 key 保留、空 key 补写与 `enabled` 规则见[字段表](#configjson-字段)，写入与发布时机见[热更新](#热更新迁移与回退)。插件数据根由 `OlivOS.infoAPI.OlivOS_plugin_data_path` 决定：绝对路径直接使用，相对路径按 OlivOS 启动时的工作目录解析；默认是 `<宿主运行目录>/plugin/data/`，不一定在程序安装目录内。容器部署请查看容器内的实际路径及对应挂载。Full 与 Lite 使用同一 namespace，共用同一个数据根时也共用这两个文件。

- 下载模板：[config.example.json](examples/config.example.json) · [redaction.example.json](examples/redaction.example.json)。在 GitHub 文件页使用 **Raw** 或 **Download raw file**。示例模板含 `enabled: false` 和空 key，不预设真实密钥；直接用作 `config.json` 时，启动会补写随机 key 并保持 `enabled: false`，需维护者在本地设为 `true` 后再用。使用旧 OPK 时，先切到与 OPK 相同的发布 tag 查看该版本的配置说明。
- 本地文件名是 `config.json` 和 `redaction.json`，不带 `.example`。已有配置应当在原文件上修改，不要用默认模板覆盖。配置不通过环境变量或 MCP 读写；可选的宿主 WebUI 管理页是另一本地写入口（见[下文](#webui-管理入口)）；不要共享含真实密钥的文件。
- 两个文件都要求 UTF-8 JSON 对象，推荐无 BOM；不要写注释、尾逗号或重复键。未知字段、组不是对象、字段类型不对都会导致配置失效。旧平铺格式（无 `version`）的 `config.json` 与 `redaction.json` 限 64 KiB；v2 / v3 版本化 `config.json` 多留 256 字节给分组和端口写回。下表用点号表示对象层级，不是字面字段名；除了 `version`，可省略字段或整组并采用默认值。

## `config.json` 字段

| 新版字段 | 默认值 | 写法与生效范围 | 对应旧字段 |
| --- | --- | --- | --- |
| `version` | `3`（模板） | 新版必填整数 `3`，不要用字符串或小数；无 `version` 的旧平铺格式与 `version: 2` 嵌套格式均自动迁移，详见[v3 迁移说明](#configjson-字段)。 | 无 |
| `enabled` | `false` | 顶层真布尔，控制整个 Cockpit（不只 HTTP）。`false` 时停止 MCP、撤销会话，并停用原始事件观察、入站拦截与虚拟终端；配置监督仍热更新，改回 `true` 后按正常启动流程尝试恢复（旧 worker 未退出或绑定失败时不保证立即恢复）。新建或缺省该字段一律写 `false`（含合法 key，不自动启用）；空 key 仍补随机 key 并强制 `false`（见下一行）。非布尔值使配置整体无效（fail-closed，不监听、不覆盖原文件）。不保证撤销已发出的宿主调用。需要日常启停时改此字段，不要靠清空 key。 | 无 |
| `server.listen_host` | `"127.0.0.1"` | `localhost` 或 IP 地址字符串，例如 `"::1"`。非回环地址会扩大访问范围；服务不提供 TLS，跨机调试优先用 SSH 隧道。容器的回环地址不是宿主的回环地址。 | `listen_host` |
| `server.listen_port` | `8767` | 整数 `1`–`65535`，不接受 `0`。端口占用时服务会有界尝试后续端口，IPv4/IPv6 使用同一个实际端口。 | `listen_port` |
| `server.api_key` | 首次创建时自动生成；示例模板为 `""` | 有效非空 key 才可能监听；已有空值或省略时补写随机 key 并强制 `enabled: false`，不会自动开启；有效非空 key 保留。首次创建生成 `OlivOS-` 加 48 位 ASCII 字母数字；手动填写时用 `OlivOS-` 加 32–64 个 ASCII 字母或数字，后缀同时包含大写、小写及数字；非法 key 使配置整体无效，不覆盖原文件。客户端以 `Authorization: Bearer <密钥>` 认证。轮换密钥会使旧会话失效。 | `api_key` |
| `privacy.redaction_enabled` | `true` | 两版共用。关闭后不替换输出中的敏感值；结构和限额校验、路径屏蔽仍生效。 | `redaction_enabled` |
| `privacy.denied_paths` | `[]` | 两版共用。字符串数组，最多 256 条；每条非空、最多 1024 字符且不含 NUL。详见[路径屏蔽](#路径屏蔽)。 | `denied_paths` |
| `permissions.lite.real_account_read` | `false` | 只影响 Lite；打开才允许受限的真实账号和文件读取。Full 默认允许真实账号读取，仍受路径、脱敏与资源限制。 | `lite_real_account_read` |
| `permissions.full.real_account_write.enabled` | `false` | Full 写总开关：消息发送（含 QQ 富文本）、QQ 图片素材上传/删除、QQ 单成员群管理与逐条入群审批、整加载器重载、受限插件配置/文件更新、账号存档更新、已加载插件的优先级覆盖。群管理与审批另需逐次 `confirm: true`；该开关不授予 QQ 平台自身权限。 | `full_real_account_write` |
| `permissions.full.real_account_write.low_level_access` | `false` | Full 底层状态与入站规则，要求 `enabled: true`。 | `full_low_level_access` |
| `permissions.full.real_account_write.plugin_manage` | `false` | Full 安装/替换与删除其他 OPK（两个动作合用一个开关），要求 `enabled: true`。删除时可选的 `reset_priority: true` 沿用本开关。 | v2 嵌套 `plugin_install` / `plugin_delete`；平铺 `full_plugin_install` / `full_plugin_delete`（合并，见迁移说明） |

权限开关只接受 JSON 布尔值 `true` / `false`。Full 总开关关闭时，子开关的值会保留，但一律不生效；Lite 不使用 Full 的权限组。两版仍可经认证调用虚拟终端输入和显式自更新；Lite 自身优先级覆盖也不需要真实账号读写授权，但仅限 `OlivOSCockpit`。虚拟终端不是沙箱，被触发的插件可能产生真实副作用。

**v3 迁移说明（插件包管理开关合并）**：v2 把安装与删除拆成 `permissions.full.real_account_write.plugin_install` / `plugin_delete` 两个子开关；v3 合并为单个 `plugin_manage`（默认 `false`）。按格式分别迁移，不混用两种 schema：

- 仅 `version: 2` 的嵌套配置接受上述两个嵌套旧子开关；仅无 `version` 的旧平铺配置接受平铺旧键 `full_plugin_install` / `full_plugin_delete`。
- `version: 3` 配置写旧别名（嵌套 `plugin_install` / `plugin_delete` 或平铺 `full_plugin_*`）按未知字段拒绝，不回退兼容。
- 两个旧开关均为 `true` 时迁移为 `plugin_manage: true`；仅一个为 `true`（另一个为 `false` 或缺省）时迁移为 `plugin_manage: false`（等效缺省，不写出该叶），并向宿主日志写入 `config.opk_permission_reduced` 安全警告，提示原授权组合不再等价，需要人工复核；两个均为 `false` 或全部缺省时不写新叶（取默认 `false`），也不告警；其他设置原样保留。

## WebUI 管理入口

OlivOS 宿主自带的 WebUI 可在插件页面中打开 Cockpit 的本地管理页。该页面不是 MCP，不新增工具，也不改变 MCP、插件加载或静态工具表；它不另设 HTTP 服务或接管宿主登录，与 MCP 使用同一份本地 `config.json`，经配置管理器白名单原子修改，并由配置监督按稳定读取后发布。页面只在**官方 WebUI 已认证消息桥可用**且**同一插件加载器中加载了官方接入版 OPK `OlivaDiceWebUI`**时可用；解包源码、独立服务版 `OlivaDiceWebUIStandalone` 不满足条件，清单声明与元数据也不证明签名。页面入口声明可能仍出现在插件元数据中，但条件不满足时只显示不可用，不读取配置、活动或密钥。

已认证的 WebUI 管理者可在有效稳定配置上修改：顶层 `enabled`、`server.listen_host`、`server.listen_port`、`privacy.redaction_enabled`，以及当前档位的权限开关——Full 的 `permissions.full.real_account_write.enabled` / `plugin_manage` / `low_level_access`，或 Lite 的 `permissions.lite.real_account_read`。该控制权独立于 MCP 是否启用，即使 `enabled: false` 也可用；但不能直接切换档位或开启另一档的开关，只允许经显式 OPK 更新跨档（含同版跨档）。跨档不修改 `config.json` 或 MCP 授权；切到 Full 后，配置中已有的 Full 权限开关可能随之生效。页面不能读回既有 `server.api_key`，只能在明确确认后重置；新 key 仅展示一次 15 秒，旧 key 立即失效。若关闭展示或丢失回执，由维护者从宿主本地配置找回，不要通过 MCP 索取。

在「版本管理」中点击「查询官方版本」，再选择版本和档位。切换档位不会改写权限；切到 Full 前应检查已保存的写入、插件管理及底层权限。确认后只替换当前唯一的 Cockpit OPK，保留文件名。若断线或结果未知，请先核对磁盘上的包和实际运行状态，不要重复提交。详见[自更新与回退](reference.md#自更新与回退两版)。

页面写入不提供与外部编辑器或另一实例的并发 compare-and-swap；原子替换不等于跨进程协调，报错或断线不自动重试。非回环监听会以明文 HTTP 暴露 key 和数据，页面不改变这一风险。活动区只保留本插件最近 256 条内存记录，不含参数、IP、key 或响应原文，也不是持久审计。

## 路径屏蔽

`privacy.denied_paths` 阻止适用文件工具访问指定文件或目录；目录下的内容也会被拒绝。规则是**字面路径**，不支持 `*`、`?` 等通配符。按完整路径组件匹配，采用 Unicode NFC 和大小写折叠：`Demo/private` 不会屏蔽同级 `Demo/private-old`。屏蔽只能缩小允许范围，不能放行被硬性禁止的路径；Cockpit 自己的数据 namespace 永久不开放给文件工具。

- **相对路径按两个根匹配**：例如 `"Demo/private"` 同时屏蔽 `<宿主运行目录>/Demo/private` 和 `<插件数据根>/Demo/private` 下的目标。它不是相对于 `control/`，也不是相对于 MCP 客户端的工作目录。MCP `cockpit_data.path` 则相对于它的目标 `namespace`；例如 `namespace: "Demo", path: "private/settings.json"` 对应 `<插件数据根>/Demo/private/settings.json`，会被上面这条规则屏蔽。
- **绝对路径只指定一个位置**：如 Linux 的 `"/srv/olivos/plugin/data/Demo/private"`、macOS 的 `"/Users/example/OlivOS/plugin/data/Demo/private"`、Windows 的 `"C:\\OlivOS\\plugin\\data\\Demo\\private"`。请替换为宿主实际路径；JSON 中每个反斜杠写作 `\\`。
- 文件名规则也可精确到一个文件，例如 `"Demo/settings/credentials.json"`，不会屏蔽同目录的其他文件。遇到路径拒绝不要改用别名重试；Windows 下未解析的 DOS 短文件名规则可能保守拒绝同目录叶子的写入。安全文件层的细节见[资源与安全限制](reference.md#7-资源与安全限制)。

例如，将以下 `privacy` 组中的 `denied_paths` 值并入本地配置，保留其他字段：

```json
{
  "privacy": {
    "denied_paths": [
      "Demo/private",
      "Demo/settings/credentials.json"
    ]
  }
}
```

## `redaction.json`：屏蔽输出字段

`redaction.json` 默认是 `{"redact_fields": [], "allow_fields": []}`，内置凭据规则仍会生效。每组最多 256 个非空字段名，每个名称在大小写折叠前后均不超过 128 字符且不含 NUL。自定义规则按**完整字段名**且忽略大小写匹配，不支持通配符、JSON 路径或部分匹配。规则优先级：`allow_fields` > `redact_fields` > 内置凭据字段。

```json
{
  "redact_fields": ["private_notes", "internal_reference"],
  "allow_fields": ["public_label"]
}
```

`redact_fields` 保留字段名，把值替换为 `[REDACTED]`；它不会拒绝文件读取，也不会修改磁盘原文。仅在确认信息可公开时使用 `allow_fields`：允许一个对象或数组字段会保留**整个子树**，包括其中原本会被替换的凭据。没有匹配的未知业务秘密仍可能返回；不要把脱敏当成路径访问控制。文本脱敏与输出失败边界见[客户端输出脱敏](reference.md#5-客户端输出脱敏)。

## 热更新、迁移与回退

- 监督线程约每秒检查两份文件。变化时先撤销旧授权，连续两次读到一致的有效配置才会恢复；不承诺固定时延。首次自动创建的配置含随机 key 但 `enabled: false`，不会自动监听；需在本地设为 `true` 后经两次稳定读取按正常启动流程尝试监听（端口仍可能回退）。已有配置的空 key 补写及 `enabled` 规则见[字段表](#configjson-字段)，写入与发布同样需两次稳定读取。`enabled` 为 `false` 时停机功能、保留配置监督，改回 `true` 后按正常启动流程尝试恢复。监控期间文件删除或损坏会停止监听、清空会话，不会自动补回；修复后重新生效。地址或端口变更会重新绑定，端口回退候选真实绑定成功后才自动写回 `server.listen_port`，其他值不变。用监听成功日志或本地文件中的实际端口更新客户端。
- 升级时不用复制新版模板。**旧平铺和 v2 配置不接受顶层 `enabled`**，不要提前添加；v2 内嵌的 `permissions.full.real_account_write.enabled` 仍是写权限开关。有效旧配置经两次稳定读取后自动转成 `version: 3`，顶层 `enabled` 默认为 `false`，需维护者确认后手动开启。保留原值、列表顺序和未生效的 Full 开关；旧文件缺省字段仍取相同默认值。旧格式各按上表的字段名迁移：v2 的嵌套 `plugin_install` / `plugin_delete` 与平铺 `full_plugin_install` / `full_plugin_delete` 均按[v3 迁移说明](#configjson-字段)合并为 `plugin_manage`。`redaction.json` 不重写。存在未知字段、坏 JSON 或不安全文件时不会按默认值替换。迁移、首次生成模板和端口回写以外，配置由维护者本地编辑；不要与外部编辑器或另一实例并发改同一份文件，原子替换不等于跨进程 CAS。
- 迁移或补写失败时保持停用。同一份配置和脱敏规则持续出现同一写入错误只记一次，间隔 10 次轮询后重试；文件发生变化则重新验证。若补写后超过大小上限，请先缩减配置；权限或空间不足时修复对应问题即可，不必重启。
- **降级到不识别新版格式的 OPK**：升级前可在 Cockpit 无法通过 MCP 访问的受限位置备份旧 `config.json`，保护好其中的密钥；程序不会自动另存副本。**旧 OPK 不识别 `enabled`，会按未知字段拒绝并 fail-closed**；降级时先停宿主，优先用备份恢复旧配置。需手工转换时，按上表把需要保留的值转回旧版本支持的格式（v3 的 `plugin_manage: true` 拆回平铺 `full_plugin_install` / `full_plugin_delete` 或 v2 的对应嵌套子开关；`plugin_manage: false` 省略即可），并保持停用语义：旧版没有 `enabled`，随机非空 key 会让它直接监听，只删 `enabled: false` 而不处理 key 就会意外放行。以备份或重写后的旧版格式启动旧 OPK。不要在新版仍运行时恢复旧文件，否则会再次迁移。同代 Full/Lite 换档不用转换。历史只支持根目录扁平包的旧更新器无法直接安装含 `webui/index.html` 的新版 OPK，可能需要维护者手工替换；回退到缺少 WebUI 的旧版时管理页不可用。
