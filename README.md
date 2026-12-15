# OlivOS Cockpit

以 OPK 插件形式运行在 [OlivOS](https://github.com/OlivOS-Team/OlivOS) 插件加载器内的 MCP 调试入口，把宿主状态和受控操作暴露给 MCP 客户端。

## 使用前必读：危险警告

> [!WARNING]
> **只在隔离的沙箱/测试实例中调试使用。不要部署到生产环境，不要把服务暴露到公网或不受信任的网络。** 本项目不提供 TLS，`api_key` 与数据以明文 HTTP 传输，传输路径上的节点可能窃取凭据和数据。默认回环地址用于限制可达范围；跨机访问优先通过 SSH 隧道保护传输，仍应只用于隔离的调试环境。
>
> **授予 AI 权限的后果由使用者承担。** 工具可以读取宿主数据、发送消息、管理 QQ 群成员与审批入群申请、修改配置与账号、安装、替换或删除插件包、重启插件加载器。使用者必须理解自己授予或放任 AI 使用的能力，并对授权操作造成的后果负责，包括数据泄露或丢失、账号与消息影响、服务或业务中断，以及执行第三方 OPK 代码。授权前确认目标、内容和影响；只开启完成当前调试所必需的最小权限。
>
> **脱敏可能漏掉未知业务秘密。** 只让受信任的客户端接入。**安装校验不是沙箱。** `cockpit_plugin_install` 检查包结构、清单、目标路径和覆盖边界，不验证插件代码是否安全或能正常初始化。被安装的 OPK 不是被隔离运行的：它在后续加载时以 OlivOS 宿主进程权限执行，即使这次重启由宿主自动策略或外部操作触发。只安装你信任的代码。

## 快速开始

1. 从 GitHub Releases 下载一个 OPK，放到宿主实际使用的插件包目录（默认 `<宿主运行目录>/plugin/app/`），按宿主常规方式加载。两版 namespace 相同，**只能装一个**。需要 Python 3.11 和宿主环境可导入的 `aiohttp`，不依赖其他 OPK。
2. 首次启动会自动创建 `<插件数据根>/OlivOSCockpit/control/config.json`，生成随机 `server.api_key`（`OlivOS-` 加 48 位字母数字）并默认 `enabled: false`，不会自行监听。已有配置中的空或缺失 key 会自动补随机 key 并保持 `enabled: false`；有效 key 保留，但缺 `enabled` 同样默认为 `false`。旧配置请先等自动迁移到 `version: 3`，再在本地把顶层 `enabled` 设为 `true`；日常开停也用这个开关，或经下文可选的 WebUI 管理页。下载的 [config.json 模板](docs/examples/config.example.json) 含 `enabled: false` 和空 key，直接使用会补 key 并保持停用，需本地启用，不要覆盖已有配置。参见[配置指南](docs/configuration.md)了解密钥格式、`enabled`、权限依赖、目录屏蔽、字段脱敏与旧版迁移，以及 [redaction.json 模板](docs/examples/redaction.example.json)。
3. 从本地 `control/config.json` 取得 key，只放进客户端私密配置，不要粘贴到对话或日志。把 `enabled` 设为 `true` 后看宿主日志中的 `Service listening on …`，用实际监听端点连接客户端。以下示例使用同机默认端点 `http://127.0.0.1:8767/mcp`。若发生端口回退，以日志为准；`<api_key>` 替换为本地配置中的密钥。

| 产物 | 工具数 | 适用场景 |
| --- | --- | --- |
| `OlivOSCockpit.opk` | 82 | Full：默认可受限读取真实账号，按需启用写入、插件安装/删除和底层调试 |
| `OlivOSCockpitLite.opk` | 48 | Lite：默认关闭真实账号读，不含 Full 专用写模块；支持虚拟终端和自身优先级覆盖 |

两版均可经 MCP 显式自更新，也可在可选 WebUI 管理页主动查询、升级、回退或跨档（含同版跨档）；没有后台查询或自动更新。只支持根目录扁平包的历史更新器无法直接安装含 WebUI 的新版，可能需要手工替换。OPK 不分 CPU 架构；Linux、Windows、macOS 的 CI 结果不等同于实际宿主发行包或容器的运行验收。

## WebUI 控制台页面（可选）

同时安装 Cockpit 和 [OlivaDiceWebUI 官方接入版 OPK](https://github.com/OlivOS-Team/OlivaDiceWebUI/releases)，确认两者由同一加载器加载，然后登录 **OlivOS WebUI → 插件页面 → OlivOS Cockpit**。只安装独立服务版 `OlivaDiceWebUIStandalone`、解包源码或直接打开 HTML 都不能使用控制台。入口可能仍在，但页面会提示不可用。无需另开端口；不装 WebUI 也能独立使用 MCP。

- **服务概览**：启停 Cockpit、修改监听 IP 和端口、核对实际监听端点。两版都可控制输出脱敏；Full 可管理真实写入、插件管理和底层访问，Lite 可控制真实账号读取。
- **访问密钥**：不能查看现有密钥。确认重置后，旧密钥失效，新密钥只显示 **15 秒**。关闭弹窗或离开页面也会清除显示。请及时更新客户端；错过展示时可在宿主本地配置中查找。
- **版本管理**：点击「查询官方版本」，选择升级或回退的版本和目标档位。默认保持当前档位，也可在同一版本之间切换 Full / Lite。核对版本、档位及 SHA-256 后点击「更新并重载」。重载会中断所有插件，重连后请核实运行版本。旧版可能不支持 WebUI 或现有配置，回退前请阅读[配置指南](docs/configuration.md#热更新迁移与回退)。
- **插件活动**：查看最近 256 条 Cockpit 活动，按来源、类别和结果筛选。每条记录按浏览器本地时区显示完整日期和时间，精确到毫秒。只显示操作摘要，不含参数、IP、密钥或响应原文；加载器重启后清空。

**请将宿主 WebUI 登录权限视为 Cockpit 管理权限。** 即使 MCP 已停用，已登录的管理者仍能修改有效配置、开启写入、重置密钥，或替换 Cockpit OPK 并请求重载加载器。插件加载信息不是签名，同进程插件之间没有隔离。一次性展示不能保护明文传输或清空剪贴板，请使用受保护的连接。详见[管理入口与安全边界](docs/configuration.md#webui-管理入口)。

## 客户端接入（Streamable HTTP）

**[Claude Code](https://code.claude.com/docs/en/mcp-quickstart)**：在终端执行：

```sh
claude mcp add --transport http --scope user olivos-cockpit http://127.0.0.1:8767/mcp --header "Authorization: Bearer <api_key>"
```

**[Codex](https://developers.openai.com/codex/mcp)**：添加到 `~/.codex/config.toml`：

```toml
[mcp_servers.olivos-cockpit]
url = "http://127.0.0.1:8767/mcp"
http_headers = { Authorization = "Bearer <api_key>" }
```

**[DSH（DeepSeek Harness）](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.zh.md)**：追加到配置目录下的 `cordis.patch.yml`（默认 `~/.dsh/cordis.patch.yml`，保留原有配置）：

```yaml
- insert:
    - id: olivos-cockpit-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: olivos-cockpit
        transport: streamable-http
        url: http://127.0.0.1:8767/mcp
        headers: { Authorization: "Bearer <api_key>" }
```

配置后重开客户端；Claude Code / Codex 中输入 `/mcp` 查看连接状态。

**可选 skill**：从同一 Release 下载 `olivos-cockpit-skill.zip`，按客户端的技能机制安装完整 `olivos-cockpit/` 目录（包括 `references/`）。skill 指导 agent 使用已发布工具，不授予服务端权限。

## 常用操作

- [虚拟终端调试](docs/reference.md#6-虚拟终端调试账号2026-11-08-契约变更)：先在宿主账号编辑器启用使用整数 ID 的“虚拟终端”，再重启宿主。虚拟终端不是沙箱，被触发的插件仍可能产生真实副作用。
- [Cockpit 自更新、换档与回退](docs/reference.md#自更新与回退两版) · [其他 OPK 的安装与删除](docs/reference.md#4-受限写入与入站规则) · [优先级覆盖](docs/reference.md#插件优先级覆盖更新cockpit_plugin_priority_update两版同名范围不同)。重载影响整个插件加载器；写操作超时不意味着没有副作用，不要自动重试。
- [加载、重复包与调度诊断](docs/reference.md#插件开发诊断) · [日志检索与客户端活动](docs/reference.md#日志与客户端活动) · [协议与接入细节](docs/reference.md#客户端接入)。调度只读，不手动执行任务；预检不执行待安装代码；终端测试结果只提供加载器进出证据，不捕获回复。

## 参考项目

- [OlivOS](https://github.com/OlivOS-Team/OlivOS)：运行宿主；本项目通过其插件机制与 API 工作。
- [OlivaDiceCore](https://github.com/OlivOS-Team/OlivaDiceCore)：发布与插件样式参考。
- [OlivOSPluginTemplate](https://github.com/OlivOS-Team/OlivOSPluginTemplate) / [OlivOSDoc](https://github.com/OlivOS-Team/OlivOSDoc)：插件结构与开发文档参考。
- [MCP 规范](https://github.com/modelcontextprotocol/modelcontextprotocol) / [python-sdk](https://github.com/modelcontextprotocol/python-sdk)：协议与实现参考；本项目未引入其代码或依赖。

## 授权许可

本项目代码与 `skills/olivos-cockpit/` 采用 **AGPL-3.0-or-later**，完整条款见根目录 [`LICENSE`](LICENSE)。两个 OPK 与 skill ZIP 均携带该文件。源码：https://github.com/cary17/OlivOS-Cockpit 。

本项目使用 [OlivOS](https://github.com/OlivOS-Team/OlivOS)，上游以 AGPL-3.0-or-later 发布并要求衍生项目声明来源；本项目未包含 OlivOS 源码。OlivOS 的形象图、图标及相关介绍文字的权利不属于本项目许可范围。

参考项目仍适用其各自 LICENSE；若后续复制其代码或文档，需保留相应版权、许可与归属声明。
