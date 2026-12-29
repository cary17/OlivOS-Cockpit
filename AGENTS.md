# OlivOS Cockpit（开发指引）

OlivOS 的 MCP 调试工具。以 OPK 插件形态运行在 OlivOS 插件加载器内，把 OlivOS 的运行状态与操作能力暴露给 AI 客户端。

**文档分工**：README.md 面向真人使用者（安装、接入、风险提示与许可）；[配置指南](docs/configuration.md) 承接字段、模板、屏蔽规则和迁移；skills/olivos-cockpit/ 面向通过 MCP 使用插件的 agent，指导使用全部已发布功能；docs/reference.md 承接协议接入、工具行为、深度安全机制与失败边界；interfaces.json 是固定上游版本的静态阅读台账。**本文件是开发 agent 的唯一指令来源**；与源码不一致时以源码为准，并顺手更正本文件。用户用法、逐工具参数表和接口台账数字不在本文件复述——以 registry 导出、`tools/list` schema 与 interfaces.json 为准，这里只留指针。

设计覆盖源码运行、打包二进制和容器部署；不依赖容器入口脚本或固定安装位置。目标平台矩阵为 Linux x64/ARM64、Windows x86/x64/ARM64、macOS x64/ARM64，Full/Lite OPK 不按 CPU 架构拆包；Python 运行时要求仍为 3.11。自动化矩阵结果不代替对应 OlivOS 发行包、容器或真实宿主的运行验收，兼容性声明以已验证的宿主版本、平台与运行环境为准。

同时支持 MCP 的两个时代：**现代**（2026-07-28，无握手、无状态）与**传统**（2025-11-25 及更早，`initialize` 握手）。同一端口、同一份代码，按请求自动分派。

**开发源码基线**：每次开始开发前，按 §8.0 自动查询上游最新公开 Release；正式版和测试版一起按发布时间选择，以对应 commit 的源码为本次开发基线，不能把下面的历史审阅版本当作永久开发目标。

**完整静态审阅基线**：OlivOS Release **1.0.2-beta.3**，commit [`c6a99fc2a3b4`](https://github.com/OlivOS-Team/OlivOS/tree/c6a99fc2a3b4cc7dd1ea8e7b6fe762b7bee7c7d4)。对该版本的完整静态阅读台账为仓库根目录的 `interfaces.json`（分区与计数见 docs/reference.md §1）。

**增量源码核查**：2026-12-06 按 §8.0 核实最新公开版为 **1.0.7-beta.1**，固定 commit [`fcea31802e3d`](https://github.com/OlivOS-Team/OlivOS/tree/fcea31802e3d12444769561b5f0b9c9ee1456ba5)。本次按该源码核对发送路由、加载来源、调度与重载接缝；这不代表新版全部接口审阅或真实宿主验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-12）**：按 §8.0 核实最新公开版为 **1.0.8-beta.1**，固定 commit [`0001a88bd884`](https://github.com/OlivOS-Team/OlivOS/tree/0001a88bd8843bfd0d569a1b28d8dbb87cfe2174)。本次按该源码核对 QQ 兼容门面、Markdown 图片尺寸、账号校验器、虚拟终端事件绑定与生命周期接缝；这不代表实机验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-13）**：按 §8.0 核实最新公开版 **1.0.8-beta.7**，固定 commit [`f53a901f66e4`](https://github.com/OlivOS-Team/OlivOS/tree/f53a901f66e450bec1472772f51c1821734878bb)。其中 Python 包与 `webUI/static/app.js` 按 Git blob 比对，核对 OPK 校验、初始化与调度、Milky 查询、回调日志、WebUI 插件页面消息桥和配置缓存；不代表实机验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-15）**：按 §8.0 核实最新公开版 **1.0.8-beta.8**，固定 commit [`5081924ec17c`](https://github.com/OlivOS-Team/OlivOS/tree/5081924ec17cc1001f1449e8a5743dd7811b42d9)。核对构建身份、整实例更新与加载器排空、配置库初始化和 WebUI 消息桥；不代表实机验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-16）**：按 §8.0 复核最新公开版仍为 **1.0.8-beta.8**，固定 commit [`5081924ec17c`](https://github.com/OlivOS-Team/OlivOS/tree/5081924ec17cc1001f1449e8a5743dd7811b42d9)。对七个关键文件按 Git blob 比对，核对 WebUI 消息桥与重载接缝；不代表实机验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-28）**：按 §8.0 核实最新公开版 **1.0.9-beta.1**，固定 commit [`fb6bcebd8d5f`](https://github.com/OlivOS-Team/OlivOS/tree/fb6bcebd8d5f6147a8af2f641cdb318c24529dc1)。核对插件分派 support 单条目三维匹配、qqGuildv2 额外接受配置账号 model、`conf/plugin_accounts.json` 分账号禁用与 `plugin_accounts_reload`、`platform_event` 事件、qqGuildv2 群信息/公告/机器人状态与未映射事件接口、`API.Event` 的 QQ 群路由；`compatible_svn`、`plugin_priority_path`、`getBotHash`、`set_restart`、调度与 OPK 校验未变。不代表实机验收，历史台账的 `source` 不重标。

**增量源码核查（2026-12-29）**：按 §8.0 核实最新公开版 **1.1.0**，固定 commit [`f17b13c5`](https://github.com/OlivOS-Team/OlivOS/tree/f17b13c53a769b38f4a607817b7524bf0e8ef8c0)。核对版本/SVN 常量、本地化与语言探测、插件分派与 OPK 校验错误文本、qqGuildv2 WAL `fetchall()` 修复；加载器 `Proc`/调度/WebUI 桥接/事件分发结构未变。只做源码核查，不代表实机验收，历史台账的 `source` 不重标。

**发布版本约定**：Full / Lite 两个 OPK 与配套 skill 使用同一发布版本；`OlivOSCockpit/app.json` 的整数 `svn` 是插件自身清单字段，`compatible_svn` 是独立的宿主兼容闸门，二者不互相推导。任何插件能力、工具 schema、权限或失败语义变更，必须在同一变更中同步 skill 的功能路由与使用指引（`skills/olivos-cockpit/`），并保持现有构建/测试中的版本一致性与 Lite 物理剔除校验。

## 开发约定

- 基线语言为 Python 3.11，与上游项目（https://github.com/OlivOS-Team/OlivOS）保持一致。
- 兼容性以实测为准：只宣称已在指定 OlivOS 版本 / SVN 或 commit 上验证的结论；版本范围未验收前不声明最小支持版本。
- 代码兼容性优先于美观；优先使用已核实的稳定 API，非稳定属性做能力探测，缺失能力保留工具并安全失败；对上游未来版本尽力兼容，不做无限承诺。
- MCP 开发严格按规范标准实现，复用宿主框架现有组件，尽量减少额外依赖。
- 插件启动与 MCP 不依赖其他 OPK；仅可选 WebUI 页面要求检查官方接入版 OPK 加载记录（§3.2、§3.3）。
- 权限开关最小化：新增工具或能力时，优先沿用与所需授权语义实质相同的既有权限开关，不默认增设子开关；确需新增开关时，说明该授权为何实质上不同于被复用的开关（如不可逆性、不同副作用面），禁止静默放宽任何既有权限的语义。
- 交付形态：`OlivOSCockpit.opk` / `OlivOSCockpitLite.opk`，另有同版本 `olivos-cockpit-skill.zip`；发布归档文件名不带版本号。数量由静态注册表导出并由构建与测试核对。工具清单与行为细节见 registry 导出与 docs/reference.md；本文件不复述。

---

## 1. 项目介绍

### 1.1 要解决的问题

OlivOS 是 Python 机器人框架，插件是一堆被宿主动态加载的模块。出问题时，排查手段只有翻日志、看宿主运行状态、逐个 opk 解包看 `app.json`。AI 拿不到结构化入口。

本项目提供一层 MCP 接口，让 AI 能直接读日志、读插件数据、查账号信息，必要时主动发消息或请求重启插件加载器。

### 1.2 为什么是插件而不是独立进程

OlivOS 的关键状态（`Proc` 对象：`bot_info_dict`、`plugin_models_dict`、插件实例）位于**插件加载器子进程**的内存中，不在总控进程；外部进程拿不到。

```
独立进程   只能读文件（日志、数据、配置、opk 元数据）
插件内     文件 + 加载器内存状态，两者都能拿
```

要访问这些内存状态，插件必须被加载器加载（进程结构见 §3.1）。

### 1.3 核心矛盾

同进程意味着插件缺陷可能拖垮其所在的插件加载器子进程，并中断 OlivOS 的插件运行。这是本项目最重要的设计约束，也是所有技术选择的出发点（见 §2）。

---

## 2. 约束（始终生效的硬规则）

### 2.1 不得拖垮 OlivOS

OlivOS 对插件回调做了 `except Exception` 兜底（`core/core/pluginAPI.py`），但不覆盖：

```
BaseException         SystemExit / KeyboardInterrupt 会穿透
插件自建的线程        OlivOS 不管，线程内异常自己承担
```

兜底边界与做法：

```
宿主回调入口        捕获 BaseException，记录安全日志（不记录凭据或敏感值），不上抛
后台线程顶层        捕获 BaseException，转入结构化错误或安全日志，线程不因未处理异常退出
调用宿主 SDK 处     对可能抛出的调用单独捕获 BaseException，转成工具的结构化错误
```

`asyncio.CancelledError` 是例外，不作为错误吞掉：它必须在 `finally` 完成清理后继续传播到本服务私有的 asyncio 事件循环，遵循 Python 3.11 取消语义，不跨越宿主回调边界传出。同步宿主观察路径（raw 观察器）没有可传播的 asyncio 任务，其自身异常（含构造期取消）转为 drop 计数，原宿主调用仍恰好执行一次；两条取消语义不可混用。捕获异常只能避免未处理异常逃逸，不能停止已阻塞的线程，也不能保证避免 OOM。

### 2.2 进程级禁令

以下操作会破坏 OlivOS 的运行假设，一律禁止：

```
signal.signal()                      覆盖宿主信号处理，干扰优雅退出
sys.exit() / os._exit()               前者可结束当前线程或加载器；后者立即终止加载器进程
sys.excepthook / threading.excepthook  影响加载器内所有插件的异常行为
修改 logging 根 logger 的 handler    改动宿主的日志处理
os.chdir()                           其他插件可能依赖相对路径
重定向 sys.stdout / sys.stderr        污染 OlivOS 日志
```

### 2.3 资源

内存耗尽可能使加载器或宿主相关进程异常或被终止；容器部署还受容器内存限额约束。请求体之外，日志、文件、目录、OPK 等读取也必须先有界再序列化，使用以下保守设计常量（非用户配置，发布前须验收；权威定义在 `OlivOSCockpit/contracts.py` 与各模块）：

```
单请求体                 ≤ 1 MiB
日志扫描总量             ≤ 8 MiB，单次返回 ≤ 2000 行
单次文件源读取           ≤ 1 MiB；数据续读不提高单次读取与响应预算
数据续读游标             ≤ 1024 字符、签发后 5 分钟到期、无状态签名，不缓存正文
目录条目                 ≤ 500 条/次，超出截断并标记
OPK 包体 / 中央目录      ≤ 8 MiB / 256 KiB，最多 1024 项；拒绝 ZIP64、多卷和加密
OPK app.json 实际解压量   ≤ 64 KiB，超限报错，仅读元数据，不 extractall
插件安装包               ≤ 8 MiB；原始分块 ≤ 512 KiB（base64 ≤ 699052 字符）
插件安装待上传           全局至多 1 个，固定 5 分钟过期，绑定请求 owner 与配置代次
响应 UTF-8 序列化后大小   ≤ 1 MiB
并发在途调用             ≤ 8，达到上限立即返回 503，不排队
                          （两套独立 8 名额：全部 HTTP 请求占入口名额；
                          tools/call 另占 worker 名额；超时释放 HTTP 等待
                          不代表尚未结束的 worker 名额已归还）
工具调用等待预算         ≤ 10 秒
legacy 会话              TTL 30 分钟，最多 256 个，先清过期，再淘汰最旧
cockpit_proc_get 嵌套深度 ≤ 8 层
原始事件缓存             ≤ 256 条、单条 ≤ 64 KiB、总量 ≤ 4 MiB、保留 5 分钟、单次返回 ≤ 8 条
配置 / 脱敏文件          v2 / v3 配置 ≤ 64 KiB + 256 字节；旧平铺配置 / 脱敏文件 ≤ 64 KiB
                          privacy.denied_paths ≤ 256 条；脱敏规则各 ≤ 256 条、字段 ≤ 128 字符
插件优先级文件           单文件 ≤ 64 KiB、条目 ≤ 500；损坏 / 未知版本拒绝，不整文档覆盖
原生调度诊断             注册 / 运行任务各 ≤ 128 条；保存时区文件 ≤ 64 KiB，只读不触发
QQ 图片传输              上传 / 下载各 ≤ 512 KiB（Base64 ≤699052 字符），轴长≤4096、像素≤4194304
原始事件单次读取         ASCII JSON ≤ 256 KiB
终端测试证据             ≤ 32 条、总量 ≤ 256 KiB、5 分钟、每次最多 8 条；不存消息或回复
日志检索                 完整源文件 ≤ 1 MiB、单行 ≤ 64 KiB、正文 ≤ 128 KiB、清洗后检索分页
插件目录发现             全树 ≤ 500 项、深度 ≤ 10、累计源读取仍 ≤ 64 MiB
脱敏单串匹配/转义片段    各 ≤ 20000
账号存档                 文件 ≤ 1 MiB、账号 ≤ 500、单页 ≤ 50
入站拦截                 ≤ 16 条规则、单文本 ≤ 64 KiB、规则总量 ≤ 256 KiB
脱敏遍历                 深度 ≤ 16，节点 ≤ 20000
脱敏单串 / 累计扫描      ≤ 1048576 / 4194304 字符
脱敏匹配工作预算         ≤ 67108864 字符单位（扫描计数，不是耗时保证）
已知凭据快照             ≤ 500 账号、256 条非空唯一字符串
凭据单条 / 总量          ≤ 4096 / 65536 字符，逐次快照、不缓存历史值
WebUI 活动记录            ≤ 256 条、仅内存、仅本插件、非持久审计
WebUI 新密钥展示          仅一次、15 秒；掩码展示不等于传输加密
```

先做有界读与内容截断，再对待发送副本脱敏并序列化；最终响应超限时裁剪工具内容、标记截断并重新序列化，保留完整 JSON-RPC 信封，不能截断已编码的 JSON 字节。`cockpit_data` 在最终边界清洗完整有界源内容后，按完整响应预算分页其干净视图；不能安全确认记录边界时拒绝，不按裸字节独立脱敏。脱敏预算按单次清理遍历/凭据快照计，文本由同一份干净的结构化结果生成。会话只保存协商与到期处理所需的有限元数据，不保存请求或响应全文；数据续读无服务端页面缓存。

SDK 调用优先使用其自身超时；等待预算耗尽时返回明确错误，不保证撤销已发出的写操作。超时或取消只结束等待，未真正结束的调用继续占用并发名额，不能强杀线程、补开线程或无界提交 `to_thread`；未安全绑定的宿主能力仅内部登记，不发布占位工具；已绑定工具在目标运行时能力缺失时安全失败。

```
内存缓存         不存日志全文、不存媒体文件
初始化           init_after 只起线程，不做阻塞 I/O
```

### 2.4 网络

```
监听             config.json 的 server.listen_host / server.listen_port（默认 127.0.0.1:8767）
认证             Authorization: Bearer <api_key>；顶层 enabled 为 false、api_key 为空或配置无效时不监听
Origin 校验      存在时必须与 server.listen_host 一致，否则 403（DNS rebinding 防护，规范 MUST）
```

监听地址可配置，包括非回环地址，但本项目不提供 TLS：Bearer key 与数据以明文 HTTP 传输，跨网络使用等于把凭据和数据暴露给路径上的所有节点。默认保持回环；推荐跨机访问走能到达该回环端点的 SSH 隧道，而不是放宽 `server.listen_host`。容器部署时回环属于容器自己的网络命名空间，不能默认与容器外宿主相同。

`8767` 只是默认示例值。绑定遇到地址占用时，在有限范围内依次尝试后续正整数端口，IPv4/IPv6 保持同一个实际端口；不接受用户配置端口 0。只有真实绑定成功后，manager 才把实际 `server.listen_port` 写回 `config.json`，并保留其他本地配置；这不构成与并发外部编辑的 compare-and-swap。候选绑定失败或配置已过期时关闭候选；实际端点写入监听成功日志，客户端必须改用实际端口；使用者也可查看本地 `config.json` 的 `server.listen_port`，不要通过 MCP 读取控制文件。

### 2.5 协议合规

```
两代版本均须满足各自规范中的 MUST 条款
现代：逐请求 _meta、HTTP 头校验、resultType、ttlMs/cacheScope
传统：initialize 握手、会话 ID、宽松头处理
```

### 2.6 配置与权限

配置和脱敏规则是宿主插件数据目录中的本地文件，**不通过环境变量提供，也不通过 MCP 暴露**：

```
<插件数据根>/OlivOSCockpit/control/config.json
<插件数据根>/OlivOSCockpit/control/redaction.json
```

`<插件数据根>` 由 `OlivOS.infoAPI.OlivOS_plugin_data_path` 解析：绝对路径直接用，相对路径（基线 `./plugin/data`）按初始化时保存的宿主 cwd 拼接（§3.1）。

```
首次轮询        自动创建缺失模板；仅新建 config.json 生成随机 server.api_key
                 （OlivOS- + 48 位含大小写与数字）并默认 enabled: false；配置字段见配置指南
自动写入        已有空/缺省 api_key（含 enabled: true）补随机 key 并强制 enabled: false，不开启；
                 有效非空 key 保留，但缺 enabled 一律写 false（含合法 key，不自动启用）；非法 key/flag 拒绝不覆盖
                 新建 config.json 同样生成 key 但 enabled false，维护者设为 true 才启用
                 补写前两次稳定有效读取，原子落盘后再次稳定才发布；不改 redaction / 其他权限，
                 不记 key、不备份密钥
                 旧平铺与 v2 禁止顶层 enabled；有效配置两次稳定读取后原子迁移到 version: 3；
                 迁移/补写同指纹失败时保持撤权，间隔 10 次轮询重试，不反复发布同一错误；
                 新版两次读取一致后才发布，不改 redaction.json，不自动另存密钥副本
                 端口回退真实绑定成功后只回写 server.listen_port；其余由维护者编辑
热更新          1 秒轮询；指纹变化先撤权（verifying），连续两次一致后发布
                 enabled 控制整个 Cockpit：false 停止 MCP、撤权会话、停用观察/拦截/虚拟终端，
                 留配置监督可热开启；不承诺撤销已发出的宿主调用
删除 / 损坏      不重建、不沿用旧快照；服务停止监听并清空会话（fail-closed）
MCP 读写         本插件数据 namespace（含 control 目录及两份文件）永久拒绝；不因其他插件使用同名文件而放宽或误禁路径
Lite / Full     互斥安装，若共用同一数据根则共享同一组文件
```

默认权限（配置有效、`enabled: true` 且 `server.api_key` 非空才谈得上放行）：

```
Full 真实账号读      默认允许；仍受路径、字段白名单与资源上限约束
Full 真实账号写      默认关闭；发送、QQ 单成员管理/逐条审批、重载、插件配置/文件更新、账号存档更新与插件优先级覆盖需要 permissions.full.real_account_write.enabled
Full OPK 管理        安装、覆盖与删除共用一个开关，默认关闭；需要 permissions.full.real_account_write.enabled + permissions.full.real_account_write.plugin_manage 同时开启
Full 底层能力        需要 permissions.full.real_account_write.enabled + permissions.full.real_account_write.low_level_access 同时开启
Lite 真实账号读      默认关闭；开启 permissions.lite.real_account_read 后才允许文件与账号读取
两版显式自更新       cockpit_self_update 与 WebUI 版本管理，仅从官方 Release 替换自身 OPK，
                     不受上述开关约束；默认当前档，显式跨档含同版
Lite 另一写入口      cockpit_terminal_input（虚拟终端输入）、cockpit_self_update
                     与 cockpit_plugin_priority_update（严格限定自身 namespace），不受上述开关约束
```

**WebUI 管理入口（独立于 MCP）**：宿主已认证 WebUI 的插件页面可打开 Cockpit 管理页，另加同一加载器已加载官方接入版 OPK `OlivaDiceWebUI` 的条件；解包源码、`OlivaDiceWebUIStandalone` 不满足，登记与 OPK 元数据不证明签名。条件不满足时页面声明可能存在，但只显示不可用，不读取配置、活动或密钥。已认证管理者可在有效稳定配置上修改 `enabled`、监听地址/端口、脱敏与当前档位权限（Full 写/插件管理/底层，或 Lite 真实读），即使 MCP `enabled: false` 也可用；不能直接切换档位或开启另一档开关，只允许经显式 OPK 更新跨档（含同版），跨档不改配置文件或 MCP 授权，切到 Full 后配置中已有 Full 权限开关可能生效；不能读回既有 key。版本管理页只在用户主动查询时读取官方 GitHub Releases（10 条/页，区分正式/预发布，显示有合格 SHA-256 附件的档位），复用自更新校验并额外允许固定路径 `webui/index.html`、兼容旧扁平包，仅原地替换唯一现有官方文件名并保留，有并发保护，不接受路径/URL；页面确认版本/档位/摘要，浏览器收到正确回执后才请求整加载器重载，失败或超时不自动重试，需检查磁盘与重连；回退到缺 WebUI 或配置不兼容的旧版需说明。无新工具、无自动更新；历史只支持根目录的旧更新器无法直接安装含 WebUI 的新版，可能需手工替换。写入经 manager 白名单原子修改并由配置监督稳定发布，不提供外部并发 CAS，报错/断线不自动重试；key 只能经确认后重置，新 key 仅展示一次 15 秒，旧 key 立即失效。

发送（含受限 QQ 富文本）、QQ 单成员管理/逐条审批、重载、插件配置/配置文件更新、账号存档更新与插件优先级覆盖更新绑定 `real_account_write`；插件安装与插件删除共用同一独立开关 `permissions.full.real_account_write.plugin_manage`（缺省 `false`；v2 的 `plugin_install` / `plugin_delete` 与平铺 `full_plugin_install` / `full_plugin_delete` 按迁移说明合并，单侧开启迁移为关闭并记安全警告），不与底层开关合并。插件优先级覆盖不新增独立开关：Full 直接使用既有 `permissions.full.real_account_write.enabled` 且接受任一已加载 namespace；Lite 是第三个窄写入口，无额外开关与真实读要求，严格限定自身 `OlivOSCockpit`。`cockpit_proc_get` 与 `cockpit_intercept_rules` 绑定 `low_level_access`，同时要求 Full 写与底层开关。敏感 handler 内与提交前均复核权限/请求代次，不将 `readOnlyHint` 当授权。`cockpit_terminal_input` 不使用真实写开关。虚拟终端不是沙箱：被触发插件仍可能写真实文件/数据库、访问网络或产生其他副作用。两版共用 `cockpit_release_info`（只读发行查询）和 `cockpit_self_update`（显式 `confirm: true`，只有明确指定不同的 `target_profile` 才允许跨档）；连接、查询和生命周期回调不触发更新。

控制目录、`privacy.denied_paths`、OlivOS 运行数据范围之外的路径及宿主源码写入属于最高禁令。普通文件读取限于日志、插件包元数据与其他插件数据 namespace；Full 文件更新另限已有非执行文本配置，账号存档另从磁盘启动配置解析。宿主源码与本插件控制数据始终不可写；普通文件工具也不写插件包。Full 专用的两个窄例外是 `cockpit_plugin_install`（安装新包或替换**同 namespace** 的现有包）和 `cockpit_plugin_delete`（删除顶层 OPK，可选清理 `数据根/<清单 namespace>`）。均拒绝路径外目标、控制数据与 Cockpit 自身包。Full 的第三个窄例外是 `cockpit_plugin_priority_update` 与删除的 opt-in 覆盖清理（`reset_priority: true`）：只写宿主运行目录下 `conf/plugin_priority.json` 的单目标覆盖（原生 `version: 1, plugins: {...}` 文档），无客户端路径，读兼容旧式裸整数；损坏或未知版本拒绝，不整文档覆盖，仅在真正缺失时首次创建。两版的 `cockpit_self_update` 与 WebUI 版本管理是仅写自身现有 OPK 的独立窄例外，固定 GitHub 仓库、目标档位附件和宿主包根，保留唯一现有 OPK 文件名，不接受上传字节、客户端路径或 URL；复用校验并额外允许固定路径 `webui/index.html`、兼容旧扁平包；MCP 只在已验证落盘、完整回执且授权仍有效后尝试重载，WebUI 在浏览器收到正确回执后才请求整加载器重载，失败或超时不自动重试。数据根与插件包根只来自受信任宿主上下文，MCP 请求不能扩根。写入格式、提交后核验与运行生效边界见 [受限写入与入站规则](docs/reference.md#4-受限写入与入站规则)。

### 2.7 出站脱敏

两版默认开启（`privacy.redaction_enabled: true`），但这是用户可关闭的配置项，不是不可绕过的强制层。关闭后仍校验 JSON 形状、有限浮点、深度/节点/扫描预算。字段规则按完整字段名 case-insensitive 精确匹配，优先级为**用户 allow_fields > 用户 redact_fields > 内置凭据字段**；内置规则只覆盖已核实的凭据字段及分隔符变体，不含泛化的手机号、邮箱、IP、路径、证件号或账号 ID 猜测。

图片下载的有界 Base64 也先做应用值清洗，再按服务端预期的大小、SHA-256 与 MIME 校验；改写或超限只能失败，不回退原字节。校验后以 MCP 图片内容块仅输出一份，文本与结构化结果共用清洗后的元数据，不缓存媒体、不做像素/OCR脱敏。

数据续读的 `next_cursor` 在应用值清洗后生成，作为签名操作句柄保留；文件正文中的同名字段没有豁免，仍执行用户字段规则。游标绑定文件修订、namespace/path、配置代次及清洗上下文，变更后拒绝续读。

`cockpit_raw_events` 的观察范围仅为加载器 `proc.run_plugin` 转换前、经白名单投影的数据面事件，不覆盖适配器在接缝前丢弃的帧、控制面/菜单/WebUI 事件，也不拦截插件主动出站调用。因此不得宣称"原始流量全覆盖"。详细规则与协议保留项见 [客户端输出脱敏](docs/reference.md#5-客户端输出脱敏)。

---

## 3. 技术路线

### 3.1 运行形态

```
运行环境（源码 / 二进制；可选容器）
└── OlivOS 总控进程
    └── 插件加载器子进程（按上游设计启动/重启）
        └── OlivOSCockpit 插件
            ├── 配置监督 daemon 线程（1 秒轮询本地文件）
            └── 服务 daemon 线程 ── <listen_host>:<listen_port>/mcp（默认 127.0.0.1:8767）
```

插件在 `init_after` 里起配置监督线程；配置首次有效后，由同一个监督线程启动服务线程。线程均为 daemon，随加载器进程退出，不单独增加停服机制。加载器重启会结束本服务，重载范围见 §3.2，客户端恢复规则见 §3.4。

可选 WebUI 管理页复用 OlivOS 宿主的已认证 WebUI 插件页面消息桥，由浏览器打开同一加载器中的本插件页面；它不是独立进程、独立 HTTP 服务或 MCP 工具，条件与边界见 §3.2。

生命周期闭合要求：

- init 在第一个可能失败的操作前捕获旧 context/manager/thread；init 失败与 save 共用逐步拆除序列（manager 撤权停止 → 服务停止 → raw 卸载 → registry.detach 清规则），每步独立兜底并按对象身份去重。失败清 `_context/_manager/_target/_pending`；活 `_thread` 引用保留，由线程退出边缘按身份释放监督归属，不能清引用后补开另一个监督器。
- `Context` 保持冻结。同 Proc、root/data_root、OlivOS 引用及同一未停止 manager 全部相同才复用原 Context；来源变化走新 owner 并撤销旧 manager，不原地刷新路径字段。`_target` 只保留最新监督目标，旧循环返回后在同一把锁内决定接替或退出；旧 owner 的回调不能发布新状态。`ConfigManager.stop()` 清 pending、发布无 key 的失效快照并递增 generation，拒绝迟到发布。
- 验证中或配置失效时撤权、停监听而不拆池；显式停用才关闭服务。`_pending` 仅保存资源占位造成的待接替目标（包括同 owner 已关闭但尚未退出的服务）；健康 tick 只读检查终端，不反复 apply/reconcile。旧 refresh/SDK 阻塞时不承诺接替时延。服务在建池前保留唯一 `_STARTING` 启动位，旧池 `drained` 前不建新池；关闭的池拒绝新任务，不能把清 `_ACTIVE` 当成 worker 已退出。
- 托管发布前重查 manager 停止/快照失效；`request_stop` 先记住关闭再通知 loop。`_run_loop` 在 runner.setup 后才发布 loop，已停则不监听；首轮与后续轮次统一走 `_kick → _job`，不直接 reconcile。

**路径以宿主实际 I/O 上下文为准，不以部署形态或程序安装位置推断。** 优先复用经核实存在且语义匹配的 OlivOS 路径接口或资源配置，各类资源可有不同的允许根。宿主提供绝对路径时直接使用；相对路径才按其运行数据基准解析。仅在已确认宿主按 cwd 解析相对路径时，才在插件初始化阶段保存当时的 cwd 作为解析基准；不要求它等于源码目录或可执行文件目录。

在参考版本 `c6a99fc2a3b4` 中，`OlivOS/core/info/infoAPI.py` 的版本与路径常量为 `OlivOS_Version='1.0.2'`、`OlivOS_SVN=300`、`OlivOS_SVN_Compatible=190`、`OlivOS_plugin_data_path='./plugin/data'`。这是**相对路径常量，不是绝对根查询 API**；插件只把它当作相对运行数据基准的默认值，缺失或非法时相关工具安全失败。`Proc.get_main_root()` 返回 GUI 根对象，不是文件系统目录，不能拿来解析路径。

不凭 `__file__`、`sys.executable`、`argv[0]`、打包临时目录（如 `sys._MEIPASS`）或 Docker `WORKDIR` 猜数据根，不调用 `os.chdir()` 或全盘搜索补救。使用标准库原生路径语义处理 Windows / POSIX 路径、空格和非 ASCII 名称；存在性、权限及边界检查等 I/O 在服务线程内完成。根目录只能来自受信任的宿主上下文，不能由 MCP 请求指定。插件安装的服务端根是宿主 `OlivOS.pluginAPI.plugin_path`（相对初始化上下文根解析），客户端不能传任意绝对路径或扩大该根。

### 3.2 能力分层

**文件层** — 普通工具只读；Full 配置/账号存档更新采用受限原子替换加提交后核验，不声称立即更新 OlivOS 运行时；路径根按 §3.1 从宿主上下文确定。

以下是参考版本的默认布局，仅用于宿主仍采用该布局时的回退；不是固定安装路径，不能覆盖宿主实际资源配置：

```
日志      <cwd>/logfile/*.log
数据      <插件数据根>/<namespace>/
包元数据  <cwd>/plugin/app/*.opk（或已解包目录的 app.json）
控制文件  <插件数据根>/OlivOSCockpit/control/（本插件 namespace 整体永久禁止工具访问，见 §2.6）
```

只读所需的 `app.json` 元数据，不整体解包 OPK；默认目录不存在也不切换到其他猜测目录或为读取而创建目录。

`cockpit_data.read` 自动返回全文或首个安全分页，客户端显式用 `cursor` 顺序续读；不增加开关、不提供任意 offset。末页仍标为 `paged`；分页片段和正文被清洗改写的全文均不带原 `sha256`，不能当作原文回写。文件修订核验是尽力检测而非跨请求快照；支持格式及拒绝边界见 [插件数据自动续读](docs/reference.md#3-插件数据自动续读cockpit_data)。

文件安全（所有文件工具的公共前置）：

```
namespace 只允许单个目录名；拒绝绝对路径、"."、".."、路径分隔符
文件相对路径允许正常子目录，但拒绝绝对路径及任意 ".." 组件
按目录 fd 逐组件打开并校验位于对应允许根内，不用字符串前缀判断
只读普通文件与目录；拒绝 FIFO / 设备 / socket 等特殊文件
符号链接不得越界，路径校验与实际打开之间的链接替换也不得绕过边界
```

文件操作由 `fs.py` 按平台选择安全后端：POSIX 使用目录句柄逐组件打开，Windows 使用句柄相对的原生打开与提交操作；两者都拒绝越界链接替换及根祖先中的链接/reparse point，不以 `resolve` 后 `open` 降级。句柄在 Windows 上是不透明值，所有操作必须经 `fs` 门面，不假设句柄是整数或可直接传给 `os.*`。基础后端不可用且影响控制文件/配置初始化时，配置 fail-closed，服务不监听，客户端也无法取得工具列表；只有服务已就绪而个别文件操作能力缺失时，才保留相应工具并返回结构化错误。跨平台与宿主兼容范围按测试和实际部署验收声明。

**插件安装层（仅 Full）** — `cockpit_plugin_install` 是普通文件写入禁令的专用窄例外：

```
权限         permissions.full.real_account_write.enabled ∧ permissions.full.real_account_write.plugin_manage（独立开关，默认 false；安装与删除共用）
上传         单工具必填 operation=begin/write/validate/commit/cancel；单包 ≤ 8 MiB；原始分块 ≤ 512 KiB
             begin: filename/namespace/size；write: upload_id/offset/chunk
             commit: upload_id/新包完整 sha256(64 hex)；cancel: upload_id
             全局至多 1 个待上传；固定 5 分钟过期；绑定 owner 与配置代次
             过期/撤销/取消关闭；他 owner 请求不清除持有者上传
             通过会话/归属校验的 commit 消费上传（含失败）；外层校验拒绝可能保留
目标         宿主 plugin_path（相对 ctx.root）；新 namespace 或同 namespace 覆盖
             拒绝客户端绝对路径、控制数据、宿主源码、路径外目标与 Cockpit 自身包
覆盖         同 namespace 覆盖明确允许；不需要旧包 SHA-256 或旧内容修订门槛
             旧包可能丢失；外部写入方由使用者协调；不保证跨进程 CAS
完整性       commit 携带新包完整 SHA-256 供上传/落盘核验，不匹配拒绝
             结果返回同一新包 SHA-256；该值不是旧包前提；结构校验通过才提交
生效         只持久化并校验，不自动 reload；reload 是单独授权的整加载器动作
```

包格式与客户端边界：官方 OPK 是 ZIP 根部直接放置插件目录内容（`app.json`、`__init__.py`、`main.py` 及 `resources` 等），无外层文件夹，`app.json` 为 UTF-8 无 BOM；已有 `.opk` 保持字节不变。实现复用现有 MCP 上传与标准库 ZIP，不引入通用 HTTP 客户端或新依赖。客户端本地文件读取/打包权限由客户端环境决定，与服务端 MCP 路径无关；从源码打包不得导入或执行被安装源码/构建脚本，并排除本地密钥、VCS、缓存、虚拟环境和构建产物。结构校验不是沙箱：包内代码在后续加载时以宿主进程权限执行，包括自动或外部触发的重启。

**插件删除层（仅 Full）** — `cockpit_plugin_delete` 是包删除的专用窄例外：

```
权限         permissions.full.real_account_write.enabled ∧ permissions.full.real_account_write.plugin_manage（独立开关，默认 false；安装与删除共用）
参数         filename（精确顶层 OPK basename）/ namespace（精确安全清单 namespace）
             expected_sha256（64 hex，须来自 cockpit_meta(filename=...)）
             delete_data（布尔；默认仅删包，true 时清除 数据根/<清单 namespace>）
确认         须明确用户对精确目标与是否擦除数据的确认；expected_sha256 即目标锁定
预检         有界（合计 ≤512 条目 / 10 层）；先核验包身份再预检数据
             数据范围仅 数据根/<清单 namespace>；拒绝其他包与宿主源码
             策略拒绝、链接/hardlink/reparse/mount/特殊文件或无法安全核验时 fail-closed
顺序         先删包，再尝试删数据；包删除不等于卸载，不自动 reload
结果         package_removed（true 或 null=未知）；data（kept/not_attempted/
             absent/removed/partial_or_unknown）；currently_loaded（bool/null）
             removed 包且结果确定时 requires_loader_restart: true
失败边界     partial_or_unknown 或包结果未知是明确失败：无回滚、无自动重试、
             不承诺无副作用；数据缺失不算失败；不提供外部 CAS；仍加载的
             插件可在数据删除后写回或重建数据
优先级清理   可选 reset_priority（布尔，默认 false）：省略或 false 时不
             读取也不写优先级文件，回执 priority_override='not_requested'；
             true 时按既有删除授权清理该精确 namespace 的原生优先级覆盖
             （任何来源），独立于 delete_data，不新增配置开关；先核对
             配置与覆盖归属（含同 namespace 覆盖的目标锁定），再删包，
             后持久化清除覆盖；清除不发插件重排控制消息，仍靠删除后
             原本必需的整加载器重启生效；opt-in 时回执 priority_override
             为 not_attempted/absent/removed/partial_or_unknown，删除成功后
             清理失败是明确错误：无回滚、无自动重试、其他 namespace 不动；
             覆盖配置损坏或不安全时在删包前整体拒绝；宿主按 namespace
             稀疏持久化覆盖，未 opt-in 清理时重装同名包会复用残留覆盖
```

**插件优先级覆盖层（两版同名，权限范围不同）** — `cockpit_plugin_priority_update` 是宿主优先级文件写入的专用窄例外：

```
权限         permissions.full.real_account_write.enabled（沿用既有 Full 写开关，不新增独立开关）
参数         namespace（当前已加载的精确 namespace，含 OlivOSCockpit 自身）
             operation = set | reset
             set 必填 priority：0..2**31（两端含）的真整数
             reset 不接受 priority：删除该 namespace 的用户覆盖，
             恢复宿主清单默认值
             confirm: true（两操作均须显式确认）
写入         宿主运行目录 conf/plugin_priority.json 的单目标覆盖
             按原生 version: 1, plugins: {...} 文档修改：set 写
             plugins[namespace].priority，reset 删除整条覆盖条目；
             保留其他字段与条目；读兼容旧式裸整数文档；损坏/未知版本
             拒绝，不以空文档覆盖；真正缺失时才首次创建；已是目标值
             且运行态也匹配时不重写文件、不重发通知
前置         确认宿主 plugin_priority_path 归一化后仍在允许根内，活
             加载器支持原生优先级热更新且有可用控制队列；缺失或不匹配
             结构化失败，不写文件
生效         落盘核验后经 Proc.sendControlEvent('send', …) 发送与桌面端/
             WebUI 一致的 plugin_priority_reload 控制消息
             （target.type='plugin'，target.fliter='control_only'），由宿主
             控制线程重读、重排并广播；不直接改内存表、不重启加载器
回执         namespace、priority_user、persisted（true/null）、changed
             （true/false）、durability（如适用）、reload_requested
             （true/false/null）；持久化成功不等于已生效
失败边界     落盘后通知失败保留 persisted 状态并报错；不自动回滚、不自动
             重试；无跨进程 CAS，外部写入方（桌面端/WebUI）由使用者协调；
             同磁盘值但运行未生效时，经重新授权的调用可仅补发通知；
             set 等于默认值仍表示显式覆盖，与 reset 区分；已在处理的事件
             可能继续使用旧顺序；以 cockpit_plugin_loaded_list 复核
```

**运行时层** — 需要 `Proc`，仅在加载器进程内可用

```
配置账号             Proc.Proc_data['bot_info_dict']（配置启用的账号，不等于在线）
已加载插件           Proc.get_plugin_list()（已加载的 namespace 清单）
原始事件观察        包装 proc.run_plugin，在 API.Event 转换前复制白名单字段
主动发消息          构造 sdk event → event.send()，或适配器文本发送（§4）
重载插件             Proc.set_restart()（队列请求，见下）
属性读取             白名单路径（cockpit_proc_get）
```

**WebUI 管理页（可选，非 MCP）** — 只经 OlivOS 宿主已认证 WebUI 的插件页面/消息桥提供，与 MCP、插件加载及静态工具表独立：

```
条件         宿主 WebUI 消息桥可用 ∧ 同一加载器已加载官方接入版 OPK OlivaDiceWebUI
             解包源码、OlivaDiceWebUIStandalone 不满足；登记/元数据不证明签名
失败         页面声明可能仍被投影，但只显示不可用，不读取配置、活动或密钥
授权         已认证 WebUI 管理者独立于 MCP enabled；有效稳定配置可改 enabled、
             监听地址/端口、脱敏、当前档 Full 写/插件管理/底层或 Lite 真实读；
             不能直接切换档位或开启另一档开关，只允许显式 OPK 更新（含同版跨档），
             跨档不改配置/MCP 授权，已有权限可能生效；不能读回既有 api_key
版本管理     仅用户主动查询官方 GitHub Releases；10 条/页，明确标记正式/预发布，
             显示有合格 SHA-256 附件的可选档位；Full/Lite 共用，默认当前档，
             含同版跨档；页面确认版本/档位/摘要；沿用自更新校验并额外允许固定
             webui/index.html、兼容旧扁平包；只原地替换唯一现有官方文件名并保留
             文件名；防并发、不接受路径/URL；浏览器收到正确回执后才请求整加载器
             重载，失败或超时不自动重试，需检查磁盘并重连；旧版缺 WebUI 或配置
             不兼容需说明；无新工具、无自动更新；旧根目录更新器可能需手工替换
写入         manager 白名单原子修改 → 监督两次稳定读取后发布；无外部并发 CAS，
             报错或断线不自动重试；不新增配置字段
密钥         确认后重置，旧 key 立即失效；新 key 仅一次展示 15 秒，临时随机掩码
             与 XOR 拆分独立请求/回包避免明文进入宿主缓存；不等于加密传输，
             不能清除剪贴板、抓包或宿主缓存副本，丢失回执从本地配置找回
活动         最近 256 条仅内存、仅本插件；客户端动作/WebUI 更改/本地配置/自动；
             不含参数、IP、key、响应原文；随加载器重启清空，不是持久审计
安全         无 TLS；非回环监听明文暴露 key 与数据；宿主校验 WebUI 会话；
             同加载器插件不是隔离边界，不得把同进程或元数据当互信/签名
```

OlivOS 框架已有接口覆盖所需语义时直接复用，不另写同功能实现。`Proc.get_plugin_list()` 只提供已加载插件的 namespace，不能替代已安装 OPK 的元数据、历史日志或任意插件文件读取；这些未被接口覆盖的内容仍按文件层约束有界读取。

`cockpit_raw_events` 只包装当前 `Proc` 实例的 `run_plugin`：先复制已核实字段，再恰好调用原方法一次；观察失败不会改变宿主调用结果，也不消费队列、不改 Event、不建线程。无法用当前账号字典唯一确认归属的事件直接丢弃；持有账号字典超过 500 项按专门 `bot_limit` 原因丢弃。

`cockpit_reload` 的准确契约：上游 `Proc.set_restart()` 是把重启请求入队，效果是重启整个插件加载器并重载全部插件，不是单插件热重载。Cockpit 自身、HTTP 服务与所有内存会话一并结束，响应不承诺重启完成。

```
1. HTTP 响应完整发送、授权仍有效时，才尝试调用 set_restart()，避免连接被提前切断
2. 回执只表示 Cockpit 已安排尝试，不确认宿主入队或重载完成；支持原生调度的宿主可能因忙碌或任务排空超时拒绝重载
3. 账号更新、配置变化或宿主自动重启策略也可能打断服务，调用方按断线处理
```

新版宿主托管整实例 restart/update/stop 在任一插件 `save` 异常或保存阶段超时即取消；若 Cockpit 已执行 save、加载器随后因保存失败/超时被拒绝且未重 init，MCP 可能保持离线，`enabled: true` 也不代表服务恢复，需维护者显式重新初始化/重载整个插件加载器或重启宿主。该边界只适用于已 save 但未重 init 的加载器，不改变 `cockpit_reload` 的 loader 级语义；详见 [reference §8](docs/reference.md#新版托管重启更新与停止的降级边界)。

传统会话只存内存，不持久化；会话有效性、协商版本与安全客户端标签在 `_Sessions.lookup` 单锁内一次查询（过期、淘汰、owner 不符都按未知会话 404）。服务重启后的断线与失效会话处理统一见 §3.4。

`cockpit_bots` 从 `Proc.Proc_data['bot_info_dict']` 读取加载器账号，而不是执行在线探测；没有可靠适配器状态时 `connection` 取 `"unknown"`，不把字典成员报告为已连接。

**调试终端账号（2026-11-08 契约变更：由使用者预置，本插件零突变）**：Cockpit **从不在运行期或 init 期对宿主 `bot_info_dict` 做键级增删**（不 setdefault、不 pop、不建内存账号；BUG-16 的突变路径由此消除）。调试终端账号由使用者在宿主账号配置中自行创建（三元组严格 `terminal_link / terminal / default`，`enable` 未禁用，ID 为真整数；postapi/ff14 等模型不被选中），重启宿主后由原生启动流程创建。Cockpit 只读发现：仅在配置就绪时，init、配置发布边缘与每秒监督 tick 才验证当前选择（活映射成员身份、键与 hash 一致、三元组、整数 ID），失效则有界重选（每次至多 2×500 项，状态最后一次性发布）；多个合格账号按 hash 确定性选择。没有任何合格账号时明确停用（`debug_terminal` 返回可操作的固定错误），只读工具不受影响，tick 持续重试，账号出现后自动发现。配置中**没有** `terminal_bot_id` 字段（2026-11-08 移除；旧配置残留该字段会被按未知字段拒绝，需手动删除）。

变更终端注册策略前，读取[启动注册安全验证](docs/startup-account-safety.md)，按其中的实测范围与重新评估条件判断，不仅凭启动回调名称认定安全。

`cockpit_bots` / `cockpit_status` 的配置账号数量为字典全部账号（不再扣减内存账号）；两者另带脱敏的 `debug_terminal` 状态（`selected`、`connection='unknown'` 及错误，无 `memory_created` 字段）。`cockpit_proc_get` 的 `bot_hashes` 只返回 hash 字符串，不含凭据。

`cockpit_terminal_input` 固定使用当前选中账号：必填 `message`（UTF-8 ≤64 KiB），可选 `user_id`（默认 `-1`）与 `group_id`（省略为私聊），不接受 bot_hash、平台或原始 payload。开始与提交前都复核对象身份/hash/平台/enable/ID/当前选择；包与 SDK 事件在私有提交临界区外构造，构造后核对 `sdk_event.base_info.self_id` 等于捕获目标（覆盖 ID 变化又还原的 ABA），最终用短小的 Cockpit 私有临界区协调"选择未切换、活映射/对象/ID、配置代次复核、非阻塞 put"。该锁只协调本插件自己的发布与提交窗口，不代表宿主或第三方参与同步。`queued: true` 只表示已入队，processing 恒为 unknown。队列满、代次变化、API 缺失或 SDK 异常返回结构化 `isError`。虚拟终端不是沙箱，被触发的插件仍可能产生真实副作用。

### 3.3 协议栈

```
传输      Streamable HTTP
端点      POST /mcp（JSON-RPC）；传统会话另可用 DELETE /mcp 显式终止
格式      JSON-RPC 2.0（单请求单响应，不批量）
编码      JSON（不实现 SSE）
```

**插件独立性是硬约束。** 运行依赖仅限 OlivOS 框架本身、标准库及宿主发行环境本身提供的 `aiohttp`。各工具不得导入或调用其他 OPK 的模块、API 或辅助服务，不能依靠其他插件的加载顺序、初始化副作用或其捆绑的依赖；插件清单也不得声明其他 OPK 为必需依赖。其他插件可作为调试对象或 WebUI 入口的加载条件，不是代码依赖；经宿主 API 查询或重载它们不构成对其代码的依赖。其缺失、禁用或卸载不得影响 Cockpit 启动及静态工具注册；目标不存在时只返回对应的结构化结果或错误。本项目也不依赖 OlivOS-Docker 或任何容器入口脚本。

**不引入官方 SDK。** 官方 `mcp` 2.3.0 会带入一批额外强依赖，与插件"挂上即用"的目标冲突。不新增依赖，源码与二进制发行版均须独立核验依赖可用性；缺少 `aiohttp` 时仅禁用 Cockpit 服务并记录安全错误，不自动安装依赖，也不借助其他插件补齐。

参考 SDK 的数据结构与分派逻辑，不引入 SDK 的代码与依赖。

### 3.4 双时代分派

分派分两阶段：**先分类**（决定语义时代），**再校验**（按该时代的 MUST 校验头与 `_meta`）。不靠版本号大小推断。

分类阶梯（本服务在规范判据上的具体化）：

```
1. method == "initialize"                                    → 传统语义
2. params._meta 含 io.modelcontextprotocol/protocolVersion   → 现代语义
3. 请求头 mcp-session-id 存在                                 → 验证会话：
     命中已知会话                                            → 传统语义
     未知或已过期                                            → HTTP 404
4. 完全无时代依据                                             → 400 Bad Request
```

注意：第 3 条中"header 存在即验证、未知会话回 404"是本服务的会话回落规则，不与规范的判据混为一谈。

现代校验中，头错误优先于版本不支持错误，其余按对应规范处理：

```
MCP-Protocol-Version 缺失或与 _meta protocolVersion 不一致    → 400 / -32020
Mcp-Method 缺失或与 method 不一致                             → 400 / -32020
tools/call 的 Mcp-Name 缺失或与 params.name 不一致             → 400 / -32020
请求版本不在现代支持集中                                      → 400 / -32022（data.supported 见 §3.5）
缺少必需 _meta 字段（protocolVersion、clientCapabilities）     → 400 / -32602
未实现的 method                                               → 404 / -32601
```

传统头处理按已协商的会话判断，不套用现代必填头规则；有有效传统会话且缺版本头时，按该会话协商的版本处理，完全没有时代依据时仍按分类阶梯第 4 条返回 400。传统服务端必须实现 `initialize` 并接受 `notifications/initialized`：初始化校验成功后才分配会话，通知接受后返回 HTTP 202 且无 body。传统客户端可对 `/mcp` 发 `DELETE` 显式终止活会话：认证与 Origin 校验通过且会话头命中活会话时返回 204 无 body，未知/过期会话回 404，DELETE 成功与 TTL 失效分开记录（`client.legacy_closed` / `client.legacy_invalidated`）。会话 TTL 与存储上限见 §2.3，过期或淘汰按未知会话处理；服务恢复后，旧会话收到 404 时客户端不带旧 ID 重新 `initialize`。轮换 `server.api_key` 也会使旧会话失效。

现代服务端必须实现 `server/discover`，客户端可不调用；现代请求无需会话或握手，断线重试仍逐请求携带 `_meta`，不要求 `initialize`。两者共用 `tools/list`、`tools/call`；`ping` 属于传统核心方法，不列为现代核心方法或依赖。

代次变化窗口的响应边界：已成功接受的通知保留 202 空正文；错误响应保留既有 HTTP 状态、头与已知 Reject 错误码，不把 4xx/5xx 改成 200/202；普通有 id 的工具成功结果替换为固定安全错误且 `after_send` 不执行。响应 `prepare()` 后不可再改写。

### 3.5 版本支持

总接受集为五个。按时代划分实际承载范围：

```
传统  2024-11-05、2025-03-26、2025-06-18、2025-11-25
现代  2026-07-28（仅此一个）
```

```
传统  未知版本 → 协商回落 2025-11-25
现代  任何非现代支持集内的版本 → 400 / -32022，data.supported 为 ["2026-07-28"]
```

现代信封携带传统版本号也返回上述版本错误，不切回传统语义。`2024-11-05` 仅承载其消息与握手语义，通过本服务的 POST 绑定实现；原生 HTTP+SSE 旧客户端不在支持范围。本项目不实现 SSE。`-32022` 错误中仅 `supported` 字段精确等于服务端固定版本列表时按 schema 保留；`requested` 与其他字段仍走普通脱敏。

### 3.6 明确排除

```
CLI 形态              本项目交付 OPK，不接管宿主的 stdin/argv
独立进程 / 容器       Proc 内存不能直接跨进程读取，不另设独立服务形态
官方 SDK 依赖         与"挂上即用"冲突
SSE / MRTR            调试场景无需求，纯 POST 足够
OAuth / JWT           单 key + 可配置监听地址，不提供多用户认证
resources / prompts   无需求
sampling / elicitation 无需求
独立 WebUI 服务       不另设 HTTP、不接管登录；仅允许 §3.2 的宿主插件页
HTTP+SSE 传输         仅在 Streamable HTTP 上支持两代版本
TLS 终止              本项目不做；需要时由外部反向代理承担
```

---

## 4. 工具集契约

开发诊断的新增边界：包目录可只读递归发现和用 `package_path` 精确取清单，安装／删除仍限定顶层；加载登记不等于 `init` 健康；仅匹配运行记录的 `schedule_init_failed is True` 可判初始化失败，否则未知。插件声明的路由、菜单、回调与 WebUI 资源只解释声明；support 按单条条目三维匹配；分账号禁用配置 `conf/plugin_accounts.json` 只读诊断、不提供写入口；Cockpit 自己的可选管理页见 §3.2，不是工具。配置读取仅查有界原生缓存标量，不用无界数据库读取或 pickle；能力预检不发网络请求。终端测试证据仅为自身提交的加载器进出，逐插件异常与输出归属未安全绑定，不猜测；原生调度只读投影已注册任务与运行状态，沿用真实读权限，不触发任务或写时区，缺能力安全失败。日志检索必须完整源先清洗再选片，游标绑定修订、配置与清洗上下文。service 状态只报自身有界计数；随机 operation_id 只关联结果／响应／after_send 阶段，不证明送达或运行生效。行为说明与调用路由分别以 reference 和 skill 为准。

完整工具清单、参数与权限元数据以 `OlivOSCockpit/registry.py`（Full）/ `profiles/lite_registry.py`（Lite）导出和 `tools/list` 静态 schema 为准；逐工具行为细节见 docs/reference.md。要点：

- QQ 专用查询与单成员管理/逐条审批、受限富文本按已核实原生接缝绑定；共享读取沿用真实读，Full 写入沿用真实写，管理/审批均 confirm。不开放自动审批策略、批量或本地媒体路径；图片上传/删除仅 Full 写，预览下载共享真实读，源字节各限512KiB，按当前账号单页素材记录取得HTTPS预览，不接受任意URL；单页超预算拒绝，不裁片后继续游标；SDK 回执不替代运行效果验证。写模块必须在 Lite 物理剔除，参数与流程见 reference 和配套 skill。
- 静态工具表：现代规范要求 `tools/list` 不随连接变化且顺序确定。运行时拿不到某个能力也不从列表删工具，调用返回 `isError: true`；未完成安全绑定的接口只在内部台账登记，二者不可混淆。全部工具名以 `cockpit_` 开头，定义按名称确定性排序。
- `interfaces.json` 的 candidate 是固定源码审阅分类，不等于公开执行表。只有实际安全绑定进入 `tool_bindings` / registry 的名称对客户端可见；未绑定项不展示、不接受猜名调用，不发布永久失败的候选占位工具。hidden/blocked/internal（进程终止、线程强停、账号保存、消息反射等）只内部分类。
- `catalog_tools.py` 是历史/审计候选快照，**永不并入运行注册表**，两个构建都不导入。
- Lite 物理剔除：Lite 归档不含 `full_only.py`、`adapter_tools.py`、`file_write.py`、`account_write.py`、`intercept.py`、`plugin_install.py`、`plugin_delete.py`、`qqguild_write.py`、`qqguild_richtext.py`、`qqguild_media_write.py` 及插件安装/删除实现，不通过运行时开关隐藏 Full 实现；共享的 `cockpit_terminal_input`、`cockpit_self_update` 与 `cockpit_plugin_priority_update` 是 Lite 仅有的非只读工具。`cockpit_plugin_install` 仅 Full，且需 `permissions.full.real_account_write.enabled` 与独立默认关闭的 `permissions.full.real_account_write.plugin_manage` 双授权；`cockpit_plugin_delete` 仅 Full，且需同一组双授权，优先级清理另由 opt-in `reset_priority` 指定；`cockpit_plugin_priority_update` 两版同名：Full 需 `permissions.full.real_account_write.enabled` 且接受任一已加载 namespace，Lite 无额外开关与真实读要求，严格限定自身 `OlivOSCockpit`。
- 日志与插件数据只在 §3.2 的允许路径和 §2.3 的资源上限内读取，截断必须标记。所有发往客户端的应用值在统一响应构造边界按 §2.7 脱敏，两版同策略、无绕过参数；覆盖工具结果、正文、错误和降级路径。
- 脱敏仅生成副本，不能改变宿主数据、文件或 SDK 原始参数；工具的文本与结构化结果必须来自同一份干净数据。必须区分应用值与协议信封/schema，保留必要的请求 ID、错误码、会话头及操作句柄。已知凭据只从 `server.api_key` 和宿主字段白名单有界采集，不反射补搜或记录原值。脱敏失败、超限或编码失败只能返回固定安全错误/截断并禁止 after_send，不得回退原文；CancelledError 继续按 §2.1 传播。
- 用户选择保留规则脱敏后的正文，而非隐藏全部未知内容。不能把未命中规则等同于无敏感信息：无标签或未知格式的个人信息、业务秘密仍可能漏识别，原始磁盘内容也未被修改。

---

## 5. 文献

### 5.1 MCP 规范

**传统时代**

```
https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle
https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
https://modelcontextprotocol.io/specification/2025-11-25/server/tools
```

**现代时代**

```
https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning
https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
https://modelcontextprotocol.io/specification/2026-07-28/server/discover
https://modelcontextprotocol.io/specification/2026-07-28/server/tools
https://modelcontextprotocol.io/specification/2026-07-28/changelog
```

**规范仓库与 schema**

```
https://github.com/modelcontextprotocol/modelcontextprotocol
https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/schema/2026-07-28/schema.ts
```

### 5.2 SDK

```
https://github.com/modelcontextprotocol/python-sdk/tree/v2.3.0
https://py.sdk.modelcontextprotocol.io/
https://pypi.org/project/mcp-types/
```

重点关注：

```
src/mcp/shared/inbound.py                      双时代分派阶梯
src/mcp/server/_streamable_http_modern.py      现代 HTTP 层语义
src/mcp/server/streamable_http.py              传统 HTTP 层语义
src/mcp-types/mcp_types/_types.py              字段定义
```

### 5.3 OlivOS

```
https://github.com/OlivOS-Team/OlivOS
https://github.com/OlivOS-Team/OlivOSPluginTemplate
https://github.com/OlivOS-Team/OlivOSDoc
```

修改路径解析前，须对照目标宿主源码或发行版核实，不能把已读源码当作所有部署的运行验收。参考版本为 [1.0.2-beta.3 / c6a99fc2a3b4](https://github.com/OlivOS-Team/OlivOS/tree/c6a99fc2a3b4cc7dd1ea8e7b6fe762b7bee7c7d4)：

- infoAPI 版本与路径常量：`OlivOS/core/info/infoAPI.py`（`OlivOS_plugin_data_path='./plugin/data'`，`OlivOS_SVN=300` / `OlivOS_SVN_Compatible=190`）
- 插件路径与默认布局：`OlivOS/core/core/pluginAPI.py`
- 日志默认路径：`OlivOS/core/core/diagnoseAPI.py`（`./logfile/`）
- WebUI 插件页面与消息桥：`OlivOS/webUI/static/app.js`（iframe、`olivos:plugin_event` / `plugin_reply` / `plugin_auth_required`）、`OlivOS/webUI/pageAPI.py`（插件页声明与静态资源）
- 可选管理页还要求加载器内加载官方接入版 OPK `OlivaDiceWebUI`；它不在 OlivOS 仓库内，独立服务版 `OlivaDiceWebUIStandalone` 不是同一条件
- 接口台账：仓库根目录 `interfaces.json`（docs/reference.md §1）

插件开发需对照上游 `docs/DevPlugin/`（template/event/api/message/webui）。

### 5.4 相关规范条款

```
JSON-RPC 2.0                     https://www.jsonrpc.org/specification
RFC 9110（HTTP 语义、头字段）       https://www.rfc-editor.org/rfc/rfc9110.html
SSE                              https://html.spec.whatwg.org/multipage/server-sent-events.html
OAuth 2.1（本项目不实现，仅备查）    https://datatracker.ietf.org/doc/html/draft-ietf-oauth-v2-1
```

### 5.5 治理与背景

```
MCP 由 Anthropic 提出（2024-09），现由 Linux Foundation 托管
治理文档  https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/GOVERNANCE.md
SEP 索引  https://modelcontextprotocol.io/seps
```

---

## 6. 已知残余风险

以下无法通过本项目的代码规避，与 OlivOS 原生崩溃同源：

```
OlivOS 内部 API 的 C 级缺陷      → 段错误，加载器进程死
C 扩展死循环占满 GIL            → 加载器进程卡死
宿主或容器内存耗尽              → 加载器或相关进程可能异常或被终止
```

§2.1 的兜底与 §2.3 的有界读取降低概率，不构成保证，也不能终止已阻塞的调用或线程。

协议侧风险：现代时代仍在演进，客户端实现可能超前或滞后于规范文本。分派必须依赖判据而非版本号，也不能假定客户端会主动调用 `server/discover`。

配置侧风险：配置文件是可编辑的本地状态，写错端口/地址会让服务停止监听；改为非回环地址会以明文 HTTP 暴露 key 与数据；关闭脱敏会返回未清理的应用值，未知业务秘密仍无法识别。

WebUI 侧风险：管理页的信任来自宿主已认证 WebUI 会话与已加载的 `OlivaDiceWebUI`，不验证 OPK 签名；同一加载器内插件不是隔离边界。页面同等暴露敏感配置能力、替换自身 OPK 与请求整加载器重载；被替换的 OPK 代码在重载后以宿主进程权限执行；非回环监听仍为明文 HTTP。一次性 key 展示无法清除剪贴板、抓包或宿主缓存副本，丢失回执需从本地配置找回。

---

## 7. 验收要点

以下是实现完成后、发布前必须执行的验收项；列出清单不表示已运行或通过：

```
双时代隔离     initialize 走传统；_meta 现代键走现代；未知 session-id 回 404
               现代必填头缺失/不一致返回 400/-32020，优先于版本不支持错误
               现代信封携带传统或未知版本时，-32022 的 supported 仅含现代版本
               传统 notifications/initialized 返回 202 无 body；会话过期/淘汰回 404
               传统认证后 DELETE 活会话 204 无 body，旧 ID 与重复 DELETE 回 404；
               未认证/坏 Origin/无会话头不删除，GET 保持 405（Allow: POST, DELETE）
               现代无会话可直接调用工具，重连不要求 initialize 或 server/discover
               audit.tool_call 逐条记录已认证可识别 tools/call（成功/参数错误/
               权限拒绝/超时 unknown/错误），独立于活动限流；不写参数、响应、
               会话 ID、key 或来源；自报版本按形状校验，不符记 unknown
生命周期       init 失败按对象身份执行完整拆除序列，旧钩子/服务/规则不存活
               manager.stop 撤权后迟到轮询不能恢复授权或监听
               托管发布前重查停止/失效；request_stop 先记停止再通知 loop
               启动交错峰值最多一个 reconcile，最终只监听最新合法地址或停用，池不重建
               代次变化：已接受通知保持 202 空正文；错误保留状态/头/码；成功结果被替换且 after_send 不执行
配置           首次加载创建两份模板，为新建 config.json 生成合法随机 key 且 enabled 默认 false
               已有空/缺省 key 补随机 key 并强制 enabled false，不开启；有效非空 key 保留，缺 enabled 一律写 false；
               补写两次稳定读取后原子落盘、再稳定发布；非法 key/flag 拒绝不覆盖
               enabled false 停止 MCP、撤销会话、停用观察/拦截/虚拟终端，监督仍可热开启；
               旧 OPK 不识别 enabled 会 fail-closed；无 key 或 enabled false 不监听
               修好配置后自动监听；改端口/地址会先停旧监听再绑定
               端口占用时有界回退后续正整数端口；IPv4/IPv6 同一实际端口；拒绝端口 0
               仅真实绑定成功后由 manager 写回 server.listen_port、保留其他配置；候选失败/过期即关闭
               回退后实际端点可从监听成功日志确认（或本地 config.json 的 server.listen_port，不经 MCP）；客户端改用实际端口；不承诺并发编辑器 CAS
               permissions.full.real_account_write.plugin_manage 缺省 false，旧配置缺该字段仍有效；与 permissions.full.real_account_write.enabled 双门控
               v2 嵌套 plugin_install/plugin_delete 与平铺 full_plugin_install/full_plugin_delete 按迁移说明合并；
               两旧开关同为 true 迁移为 true；单侧 true 迁移为 false 并在重写成功后记 config.opk_permission_reduced 警告
               删除或写坏任一文件后 fail-closed；恢复才重新放行
               key 轮换使旧传统会话失效；配置热更新先撤权再发布
               config.json / redaction.json 与本插件 namespace（含 control）对所有文件工具不可读
配置格式       旧平铺与 v2 配置稳定迁移到 v3，保留值和权限；两种旧格式不混用 schema，
               v3 写旧别名按未知字段拒绝；未知版本与无效文件不覆盖
               非 OlivOS- 前缀、长度越界、缺大小写/数字的 api_key 被拒绝；enabled 非布尔被拒绝
               未知字段、重复键、非布尔开关、越界端口、超长列表被拒绝
               非回环 listen_host 被接受，且 Origin 必须与之一致，否则 403
reload         HTTP 响应完成后才尝试 set_restart；回执不确认入队；原生 None 返回不报失败
               整个插件加载器与 Cockpit 重启，传统旧会话回 404 后重新 initialize
bots           无可靠适配器状态时 connection 为 'unknown'，断线账号不能伪报在线
文件安全       namespace 含分隔符、路径含 .. 组件、绝对路径、越界链接、FIFO 均拒绝
               正常子目录可读；链接替换不能绕过允许根，其他特殊文件同样拒绝
               控制目录、控制文件、privacy.denied_paths 在脱敏关闭时同样拒绝
数据续读       Full/Lite、两时代、OPK 清理后首次调用及真实加载器顺序续读
               完整上下文脱敏后分页；字段/认证前缀、PEM、已知值不跨裸片漏洗
               篡改/过期/修订与配置或清洗上下文变化拒绝；分页与正文被改写的全文不发原文 SHA
受限写入       提交前授权与写入使用同一目录句柄；拒绝脱敏占位符以及覆盖数据库二进制值
               提交后核验失败不报成功 SHA、不回滚、不删外部对象；目录 fsync 失败如实 durability=unknown
               预先存在的同前缀临时文件在成功与失败路径都不被扫描删除
部署与路径     分别验证源码、目标二进制发行版及容器，不把单种部署结果推广到其他形态
               程序目录与启动 cwd 不同、空格/非 ASCII 路径、目标平台路径规则均须覆盖
               数据路径来自 infoAPI 相对常量 + 宿主 cwd；不猜 Docker WORKDIR，不全盘搜索
资源限制       超限返回截断标记或结构化错误；响应始终是完整、有效的 JSON-RPC
               元数据扫描累计源读取 ≤64 MiB；列举截断标记，namespace 扫描不完整拒绝
               并发满立即 503；超时调用未结束前仍占名额，不额外补开线程
取消           CancelledError 在 finally 清理后传播，不转成工具错误
               同步宿主观察边界转 drop 计数且原调用一次；读侧取消继续传播
出站脱敏       两版、两时代、结果/错误/日志/文件正文均适用；文本与结构化内容一致
               用户 allow > redact > 内置，完整字段名 case-insensitive
               -32022 固定 supported 按 schema 保留，requested 仍脱敏
               关闭脱敏仍做 JSON/限额校验；未知业务秘密可能漏识别
               原始事件仅覆盖 run_plugin 转换前白名单字段，不宣称流量全覆盖
               异常/超限无原文降级、不执行 after_send；静态协议响应不依赖宿主凭据快照
工具集         Full 82 个、Lite 48 个（以注册表导出为准）；全部以 cockpit_ 开头
               Lite 与 Full 共享虚拟终端、自更新和自身优先级覆盖，但不含 Full 专用的安装、删除和其他写模块
               未安全绑定的 candidate 及 hidden/blocked 只内部登记，不列出且猜名调用失败
               tool_bindings 与 Full/Lite registry、handler、测试文件一致；动态声明不遗漏
               运行时能力缺失时工具仍在表中，调用返回 isError: true
Cockpit 自更新 两代连接元数据公开档位；cockpit_status 区分 Cockpit 与宿主软件版本
               同版本同档位无操作；显式跨档含同版本；指定旧版本才可回退；无后台更新或查询写入
               仅替换宿主已存在的唯一 OPK；核对运行清单与固定仓库目标档位附件，失败关闭
               下载/校验/落盘失败分阶段返回；完整回执之后才尝试重载并在重连后核实
权限           Full 真实写默认关闭；适配器发送被拒，开启 permissions.full.real_account_write.enabled 后放行
               low_level 需要 permissions.full.real_account_write.enabled + permissions.full.real_account_write.low_level_access 同时开启
               插件安装需要 permissions.full.real_account_write.enabled + permissions.full.real_account_write.plugin_manage 同时开启；Lite 无实现
               插件删除需要 permissions.full.real_account_write.enabled + permissions.full.real_account_write.plugin_manage 同时开启；Lite 无实现
               Lite 真实账号读默认关闭，开启 permissions.lite.real_account_read 后才可读
               cockpit_terminal_input 在 Lite 可用；虚拟终端非沙箱已文档化
WebUI 管理页   条件为宿主已认证 WebUI 消息桥 ∧ 同一加载器官方接入版 OlivaDiceWebUI；
               解包源码、Standalone 或替身只显示不可用且不读取配置、活动、密钥
               MCP enabled=false 时仍可管理有效稳定配置；不能直接切换档位或开启
               另一档开关，只允许显式 OPK 更新（含同版跨档），跨档不改配置/MCP 授权
               版本管理仅主动查询官方 Releases（10 条/页，正式/预发布、合格 SHA-256
               附件档位），Full/Lite 共用、默认当前档、含同版跨档；确认版本/档位/摘要；
               只替换唯一现有官方文件名并保留，防并发、不接受路径/URL；沿用自更新校验
               并额外允许 webui/index.html、兼容旧扁平包；浏览器收到正确回执后才请求
               整加载器重载；失败/超时不自动重试，需检查磁盘与重连；旧版缺 WebUI 或
               配置不兼容需说明；无新工具、无自动更新；旧根目录更新器可能需手工替换
               写入经 manager 白名单原子修改并稳定发布；无外部 CAS，报错/断线不自动重试
               新 key 仅一次展示 15 秒、旧 key 失效；明文不入宿主缓存回包，但不等于加密传输
               活动仅本插件最近 256 条内存记录；无参数/IP/key/响应原文，不是持久审计
               不新增工具数、不改变 MCP/加载/工具表独立性；无 TLS 与非回环风险已披露
               宿主校验 WebUI 会话；同加载器插件非隔离，OPK 元数据不证明签名
终端账号       运行期与 init 期对宿主账号字典零增删；无合格账号明确停用并可操作
               用户预置账号（任意 ID）被发现并复用；多个按 hash 确定性选择
               扫描超限、选择失效有界重选（≤2×500 项）；status 失效写回并可自愈
终端输入       私聊/群聊字段正确；postapi/ff14、替换对象、ID 缺失或非整数均拒绝
               构造后核对 self_id；代次变化、队列满或 SDK 异常返回 isError；成功只表示已入队
独立性         宿主依赖满足时，分别只安装 Full 或 Lite、无其他 OPK，服务可启动并注册完整工具集
               禁用/移除调试目标插件不影响服务；目标缺失仅产生对应结构化结果或错误
               清单不声明其他 OPK 必需依赖，代码不导入其模块，也不借用其捆绑依赖
               不依赖 OlivOS-Docker；无 aiohttp 时仅禁用服务并记录安全错误
配置写入       仅已有非执行文本配置；完整原文 SHA-256、最终路径/身份/权限复核
               账号存档按原生 boot/patch 路径解析，停用/未知字段保留，禁脱敏占位符回写
               持久化与运行生效分开报告；需要完整宿主重启，不假报加载器重载即可生效
优先级覆盖     Full 需 permissions.full.real_account_write.enabled（无新开关）且接受任一已加载 namespace；
               Lite 无额外开关与真实读要求，严格限定自身 OlivOSCockpit；两版 set/reset 均 confirm
               set 0..2**31 含端点；reset 不收 priority；单目标精确 namespace
               写 conf/plugin_priority.json 单目标；保留其他字段与条目；读兼容旧式裸整数
               损坏/未知版本拒绝；缺失才首次创建；同值不重写；有界读取与序列化
               落盘核验后经原生 sendControlEvent 发 plugin_priority_reload；不直接改内存表、不重启
               persisted/changed/durability/reload_requested 如实回报；落盘后通知失败保留 persisted 并报错
               同磁盘值但运行未生效时可在重新授权后仅补发通知；不自动重试；无跨进程 CAS
               以 cockpit_plugin_loaded_list 复核 priority_user；持久化成功不假报已生效
入站规则       写∧底层双授权；旧请求不能清新规则；配置代次变化清空
               原调用次数、drop/replace_text、一致字段及非全流量覆盖均需验证
插件安装       写∧permissions.full.real_account_write.plugin_manage 双授权；Lite 物理不含实现；缺省 false 且旧配置仍有效
               单包 ≤8 MiB、分块 ≤512 KiB、单待上传、5 分钟过期、owner/代次绑定
               服务端根仅 plugin_path；拒绝绝对路径、控制数据、宿主源码、路径外目标、自身包
               同 namespace 覆盖无需旧包 SHA 或替代修订门槛；旧包可能丢失
               commit 必须携带新包 SHA-256 校验上传/落盘，成功结果返回该值供核验
               ZIP 根部为插件目录内容、无外层文件夹、app.json UTF-8 无 BOM；已有 OPK 保字节
               缺少宿主必填清单字段或 support 条目无效时拒绝，旧包不变
               提交后不自动 reload；单独授权的整加载器 reload 才加载；结构校验非沙箱
               客户端本地打包/路径权限与服务器 MCP 权限分开；不上传本地任意路径、不泄露完整 base64
插件删除       写∧permissions.full.real_account_write.plugin_manage 双授权；Lite 物理不含实现；缺省 false 且旧配置仍有效
               精确顶层 filename、精确清单 namespace、cockpit_meta 取得的 64 hex expected_sha256
               数据预检有界（≤512 条目/10 层）且仅限 数据根/<清单 namespace>；fail-closed 边界
               先删包后删数据；结果区分 package_removed/data 状态；partial_or_unknown 是失败
               无回滚、无自动重试、无外部 CAS；包删除不卸载、不自动 reload
               可选 reset_priority opt-in 才清理该 namespace 的优先级覆盖（独立于
               delete_data，不发重排通知）；省略/false 回执 not_requested 且不读不写文件；
               opt-in 时 priority_override 按 not_attempted/absent/removed/partial_or_unknown 回报；
               清理失败是明确错误，不回滚、不重试；覆盖损坏或不安全时删包前整体拒绝；
               覆盖按 namespace 稀疏持久化，未清理时重装复用残留项
文档一致性     README / AGENTS 的工具数与 registry 导出一致，统一使用 cockpit_ 前缀
               任何功能/schema/权限/失败语义变更同步 skill 使用指引与 evaluator 场景
               README 使用固定发布包名（不带版本号），不写死具体发布版本
               app.json 保留整数 svn；compatible_svn 独立；构建版本一致性守卫不削弱
               interfaces.json 的 tool_bindings 随 handler 移动同步首行号，上游静态审阅区不重写
发布说明       仅明确标记的插件/skill 功能变更进入说明，内部维护与未知标题不收录
许可分发       根 LICENSE 与两个 OPK、skill ZIP 中的许可证副本一致
兼容性弃用     service.start 弃用为固定失败 stub 属外部兼容性变化，须单独披露
```

---

## 8. 开发流程

本节给出修改本插件的开发触达清单与验收命令。任务是通过已连接的 Cockpit MCP 排障、读取数据或执行受控操作时，读取 [AI 代理使用 skill](skills/olivos-cockpit/SKILL.md)；该 skill 面向工具调用，不承担源码开发流程。

### 8.0 开发前识别最新上游源码

每次开始源码开发时，先查询 `OlivOS-Team/OlivOS` 全部分页 Release，排除草稿和未发布项，正式版与 prerelease 不分优先级，按 `published_at` 选最新。不能用仅返回正式版的 `/releases/latest`、GitHub 的 Latest 标记、版本号大小或 main 分支 HEAD 替代这个选择；被删除或转回草稿的版本不再作为开发目标。

使用 GitHub CLI，例如：

```bash
upstream_tag="$(gh api repos/OlivOS-Team/OlivOS/releases --paginate --slurp | jq -er '
  [.[][] | select(.draft == false and .published_at != null)]
  | max_by([.published_at, .id])
  | .tag_name // error("No published OlivOS release")')" &&
gh api "repos/OlivOS-Team/OlivOS/commits/$upstream_tag" --jq '{sha, html_url}'
```

读取或检出该 tag 对应的固定 commit 源码，核实本次变更涉及的宿主 API、事件、路径和依赖，并记录 tag、完整 SHA 与核查日期。可复用 SHA 一致的本地检出；不能仅凭旧文档、相同 SVN 或 tag 名认定源码一致。查询失败时如实说明无法确认最新版本，不把缓存版本冒充最新。

遇到新 Release，应先核对与现有审阅基线的差异，再按新源码开发和验收。`interfaces.json` 继续标明实际审阅的固定版本；未完成对应审阅，不得只替换 source.commit 或放宽库存断言来伪造新基线台账。历史运行实验保留其实际版本，兼容性仍按实测范围声明。本规则属于开发流程，发布 Actions 不自动追踪或安装上游最新源码。

### 8.1 修改触达清单

```
改一个工具          handler → ToolSpec(schema/permission/read_only) → registry.TOOLS
                    → Lite 剔除判断 → 测试 → interfaces.json tool_bindings
                    → reference 工具行为 + skill 功能路由与使用指引（涉及安装/配置时同步 README）→ 计数核对
改路径/写入         fs.py 安全打开原语 → files.py / file_write.py / account_write.py
                    → path_policy 回归 → 上游基线核实（§5.3）
改插件安装          install handler / registry ToolSpec + 双权限门 → profiles/lite_registry.py 物理剔除
                    → 上传/zip/路径/覆盖测试 → interfaces.json → reference + skill 操作指引
                    → 构建确认 Full/Lite 包不含对方实现
改协议              protocol.py 纯值层 → service.py 分派/边界 → test_protocol / test_service
                    → 两时代回归 + AGENTS §3.4 与 reference 同步
改生命周期          main.py → config.py → service.py → test_entry / test_config_service / test_service_core
改 WebUI 管理页     宿主消息桥/条件探测 → 页面资源与活动缓存 → manager 白名单写入
                    → 版本管理（主动查询/自更新校验/重载）
                    → 定点测试 → reference + configuration + README + skill 使用指引
```

### 8.2 本地定点检查与 CI 全量

本地只做低配置快速定点检查：用现成可用的 Python 3.11 从仓库根目录按 §8.1 触达清单选对应的 `test_*.py` 运行，不为每个条目跑整套，也不要求本地跑全量，不要求先装齐宿主运行时或容器依赖；HTTP 集成测试依赖 `aiohttp`，缺失时本机跳过。

```bash
# 定点回归（按改动文件选择）
python -m unittest discover -s tests -p 'test_service_core.py'
```

全量验证由 CI 承担：`.github/workflows/test.yml` 在每次 push 到永久分支 `testing` 时主动运行，也可通过 `workflow_dispatch` 手动触发，运行完整测试、临时目录 Full/Lite/skill 构建及 Lite 剔除核对，矩阵为 Linux x64/ARM64、Windows x86/x64/ARM64 与 macOS x64/ARM64 七个平台。手动触发可传入最终版本号（`vX.Y.Z` 或预发布版本），留空则沿用自动算号规则；仅 `refs/heads/testing` 上的 bump job 执行版本提交。工作流只读仓库，不发布归档；七平台测试通过后，`testing` 上的 bump job 在需要时提交仅含版本字段的 `chore(release)` 子提交并推回 `testing`，随后主动 `workflow_dispatch` 触发该版本提交的测试（`GITHUB_TOKEN` 推送本身不触发 push 事件）；CI 通过结果不替代真实 OlivOS 宿主、目标发行包或容器验收。自动发布复用已在 `testing` 通过的 commit 的 CI 结果，不在 `main` 重跑测试，也不再在 `main` 生成版本提交（见 §8.5）。

手动合入 main：把 `testing` 上已通过 CI 的同一 commit 用 fast-forward（`--ff-only`）推进到 main，不 squash；若 main 与 `testing` 已分叉，先把 main 合入 `testing` 并等 CI 重新通过，再推进该新 SHA。`testing` 为永久分支，不删除。

可选：`OLIVOS_COCKPIT_UPSTREAM_SOURCE` 指向核实的固定 Release 源码后运行上游 AST 签名检查（只解析签名，不等于运行验收）；`OLIVOS_COCKPIT_TEST_REAL_LOADER=1` 在隔离环境启用真实加载器测试，不能在生产宿主上执行。必须记录实际通过/失败/跳过数，不把 OK/skipped 写成全部验收通过。

### 8.3 新增工具的完整层清单

handler（模块内，含权限/只读元数据）→ ToolSpec（schema、required_permission、read_only）→ 加入对应 TOOLS 元组 → registry.TOOLS（Full）与 Lite 剔除判断（`profiles/lite_registry.py` 不含写模块；Lite 可用的共享工具单独确认）→ 定点测试（单元 + HTTP + 必要时真实加载器，见 §8.2）→ interfaces.json tool_bindings（handler、首行号、权限、profile、测试映射）→ docs/reference.md 行为细节 + skill 功能路由与使用指引（涉及安装/配置时同步 README）→ push 到 `testing` 由 CI 全量核对计数与排序。

### 8.4 常见陷阱

- 在 helper 前插行、改模块 docstring 会移动 handler 首行：同步 tool_bindings 的 `handler_line`（`test_inventory.py` 会拦住），但不要重写上游静态审阅区。
- 无 aiohttp 的本机环境会跳过 HTTP 集成测试；七平台全量由 CI 在 `testing` 承担，本地只做定点检查。
- 无 manager 的服务 `_policy().generation` 为 `None`，测试注入代次变化时按 `0` 起步，不要直接 `+1`。
- 同步宿主回调边界与服务私有 loop 的取消语义不同（§2.1）；不要在 BaseException 前统一加取消透传。
- 写工具的报告口径：超时/失败不承诺"没有副作用"，提交后核验失败明确"可能已替换"。

### 8.5 自动发布与版本同步

1. **版本规则。** 自动算号取最近仍公开的 Release 为基线，且该版须为正式 `vX.Y.Z`。用 `feat(plugin)` 或 `feat(skill)` 标记功能增删，升 `Y` 并重置 `Z`；没有功能增删但有 `fix(plugin)` 或 `fix(skill)` 时升 `Z`；仅 `perf` 或内部维护不产生候选版本，不发布。确需升 `X` 时在 `testing` 上使用非合并的 `chore(release)!: <标题>` 提交，升 `X` 并重置 `Y` 和 `Z`；该提交不进发布说明，普通 `feat!` 不升主版本。插件整数 `svn` 与宿主 `compatible_svn` 均独立于发布版本。
2. **testing 测试与手动版本，main 只发版。** 每次向 GitHub `testing` 推送都会由 `test.yml` 主动触发七平台 CI；也可在 **Actions → Cross-platform tests → Run workflow** 手动触发并提供可选 `version` 输入。输入非空时按该版本号作为最终版本（须为合法且高于源码当前版本的 `vX.Y.Z` 或预发布版本，与当前版本相同则跳过），留空则沿用上述自动算号规则。七平台 CI 全部通过后，位于 `testing` 的 bump job 才生成仅更新 `app.json`、`contracts.VERSION` 和 skill `metadata.version` 的 `chore(release): vX.Y.Z` 子提交，以受租约保护的 fast-forward 推回 `testing`（`testing` 已移动则拒绝），并主动调用 `workflow_dispatch` 触发新版本提交的全量测试；无候选版本、已到候选版本或手动版本与当前一致时跳过。
3. **手动快进，自动发布。** 按 §8.2 把 `testing` 上已通过 CI 的同一 SHA 快进推到 `main`（通常是版本子提交本身，或无需升版的普通提交）。`release.yml` 只核验，不再修改版本号或写回分支：确认 fast-forward、存在候选版本或合法的手动版本子提交、源码版本匹配、且对应测试通过的提交有 `test.yml` 成功记录（版本子提交则校验其唯一父提交为仅含版本字段的合法子提交并核验父提交的 CI；手动版本须高于上一个公开 Release）；无候选版本则跳过。核验通过后直接为该 commit 预留草稿、构建并发布；`main` 已推进到其他提交时停止，不覆盖。
4. **手动恢复入口。** 首版、预发布（源码或基线为预发布版）或需人工恢复时，使用 **Actions → Release → Run workflow** 选择 `main`。手动入口不算号、不写回分支，有独立全量测试预检，按已经写入源码的版本发布。

发布只附 `scripts/build_opk.py` 生成的 Full OPK、Lite OPK 和完整 skill ZIP。构建输出用临时目录，不提交归档、dist 或缓存，不捆绑宿主或其他插件。根 `LICENSE` 为 `AGPL-3.0-or-later` 完整许可证文本，三份归档必须携带同一副本。README 首次提及 OlivOS 时链接上游以声明来源；第三方项目及素材仍遵循各自许可。

`scripts/release.py` 在打包前为固定 commit 预留草稿，上传前后检查原 Release ID，并只发布这份草稿；已公开版本或 tag 指向不同 commit 时拒绝覆盖。测试或构建失败保留草稿，已推送到 `testing` 或 `main` 的版本提交不回滚。临时故障可在草稿仍存在时重跑原任务；源码修正需删除旧草稿，从更新后的分支发起新运行（已有同名 tag 必须指向本次 commit）。旧任务重跑不得重建被删除的草稿；`main` 已包含版本提交但没有草稿时，走手动恢复入口。

发布说明只写插件与 skill 的功能性新增、优化、修复；首版简述已有功能。后续比较起点来自仍公开的 Release，不能以最近 tag、被撤回版本或草稿代替，撤回版本中的功能变化继续计入下次增量。若上一公开 Release 的 tag 无法解析或不能证实是本次 commit 的祖先，停止发布；先核对并恢复正确的 tag 或历史，再重跑，不改用其他基线。

仅 `feat(plugin):` / `fix(plugin):` / `perf(plugin):` 及相同的 `(skill)` scope 收录为新增、修复、优化，允许 Conventional Commit 的 `!`，标题用面向用户的一句话描述功能变化。例如 `feat(plugin): 支持插件数据续读`、`fix(skill): 修正游标失效后的处理指引`。scope 是明确的功能声明，不是改动路径：混合提交只描述其中用户可见的功能，不罗列伴随的内部维护。README、许可、开发流程、CI、构建、测试、接口台账、纯重构或单纯版本整理不使用这些功能标记；其他类型、scope、无 scope 与未知标题均忽略，不自动归为优化。没有功能条目时说明为空，不用内部改动补齐。
