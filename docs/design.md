# Podex 设计说明

本文记录 Podex v0.9.0 的结构、数据模型、接口与安全边界，供二次开发和排查问题参考。面向使用者的安装与部署步骤见 [README](../README.md)。

## 1. 目标与边界

- **个人自托管**：一份服务只服务一个人，使用本机已有的 Codex app-server 与 Codex 登录状态。
- **单进程、单用户**：一个 `python3 -m podex serve` 进程同时托管 HTTP API、WebSocket 事件流和内置 PWA；没有中心数据库，状态保存在本地 JSON 文件。
- **不启动 Agent**：只连接已有 app-server 的 Unix WebSocket，不拉起、不替换 Codex。
- **移动优先**：前端是无构建的 ES Modules PWA，可直接添加到主屏幕；`/api` 之外的路径都回退到 `index.html`，路由由 hash 完成。
- **Android 应用**：`android/` 提供原生 Android 壳（Java + WebView，Android 8.0+），自身不含前端业务代码，只提供原生配置页并承载服务器下发的 PWA（见第 10 节）。

## 2. 架构

```text
┌────────────── 手机浏览器 / PWA / Podex for Android ──────────────┐
│ index.html · app.js（路由） · pages/{pair,home,project,chat,files,settings} │
│ markdown.js · modelpicker.js · ws.js（自动重连） · push.js · theme.js · sw.js │
└───────────────────────────────┬───────────────────────────────────────┘
                     HTTPS / WebSocket（Bearer 令牌）
┌───────────────────────────────┴───────────────────────────────────────┐
│ podex/web.py        aiohttp 应用：API、WS、静态资源、CSP           │
│ podex/bridge.py     核心桥接：项目、线程、轮次、审批、通知、监控    │
│ podex/notifications.py  Web Push（VAPID / RFC 8291）与 ntfy       │
│ podex/assets.py     上传资产 + 本地图片签名 URL                     │
│ podex/normalize.py  app-server 原始 payload → 前端消息块           │
│ podex/app_server.py app-server Unix WebSocket JSON-RPC 客户端      │
│ podex/{auth,store,config,events}.py  鉴权、状态、配置、事件总线      │
└───────────────────────────────┬───────────────────────────────────────┘
                     Unix WebSocket（JSON-RPC）
                已有 Codex app-server（~/.codex/app-server-control/…）
```

| 模块 | 职责 |
| --- | --- |
| `config.py` | TOML 配置 + 环境变量 + 命令行覆盖；默认路径与端口。 |
| `store.py` | `state.json` 原子写（临时文件 + `fsync` + `os.replace`）与 `fcntl` 文件锁；每次读取按 mtime 重新加载，因此 CLI 生成的配对码无需重启服务即可生效。`snapshot()` 返回深拷贝供修改，`peek()` 为只读视图，鉴权、资产签名与通知状态读取不再深拷贝整份状态。 |
| `auth.py` | 配对码、设备令牌、令牌哈希、HMAC 签名、配对限流。 |
| `events.py` | 进程内发布/订阅总线，给每个 WebSocket 连接一个有界队列；队列满时丢弃最旧事件，慢客户端不会阻塞桥接。 |
| `app_server.py` | app-server JSON-RPC 客户端：校验 socket 属主与类型、自动重连、请求超时；对客户端未实现的服务端请求按失败关闭处理。 |
| `normalize.py` | 把线程、轮次、item 以及流式 delta 归一成稳定的前端块模型（文本、推理、命令、文件变更、搜索、计划等）。 |
| `assets.py` | 上传资产（图片与普通文件）的存储、去重、内容嗅探、安全文件名、类型/大小校验、签名 URL 校验；普通文件固定按附件下载。 |
| `bridge.py` | 核心业务：项目、线程列表/详情/历史分页、发送、steer、中断、重命名、审批、完成监控与通知去重；服务器文件列表、文件搜索（供 `@` 菜单）、技能/模型列表缓存、账号额度与本地会话快照回退、审查与上下文压缩、普通文件复制到项目 `.podex/uploads/`、发送时携带技能与模型/推理强度覆盖（限用户主目录）。 |
| `notifications.py` | Web Push 订阅与发送、ntfy 发布、测试通知；完成通知带摘要与跳转链接。 |
| `web.py` | 路由、鉴权中间件、Origin 校验、安全响应头、WebSocket、静态 PWA。 |
| `cli.py` | `serve` / `pair` / `devices` / `doctor`；手机可达地址推断（`suggest_base_urls`）、一键配对链接生成（`pair_link`）与配对目标打印（`print_pair_targets`）。 |

前端要点：

- `web/js/app.js` 负责启动、登录态检查、WebSocket 生命周期与全局连接状态条。
- `web/js/pages/chat.js` 负责消息流合并（按 item id 更新块）、流式节流渲染、向上滚动分页、附件上传（图片缩略图与普通文件 chip，v0.8.0 改为并发上传）、审批弹层、中断/steer、重命名与删除对话；v0.8.0 起流式期间只更新纯文本与光标，完成后统一渲染 Markdown 并保持底部滚动；v0.7.0 增加输入区弹层菜单：`/` 触发快捷命令与技能列表、`@` 防抖搜索项目文件、`/model` 模型与推理强度选择弹层，支持键盘与触控，组件卸载时清理计时器与事件监听；v0.9.0 起模型选择抽到 `web/js/modelpicker.js` 并持久化到本机，输入区始终显示当前模型 pill（未选择时显示 Codex 默认模型）；用户消息中的内部附件引用块与线程摘要会还原为干净的文件标签。
- `web/js/modelpicker.js` 统一首页与对话页的模型选择：`localStorage` 键 `podex.model.v1` 保存 `{id, displayName, effort}`，共享 `fetchModels()` 缓存与请求去重；`currentModelView()` 在未选择时结合模型缓存展示默认模型；`openModelPicker({ onSelect })` 渲染模型列表、推理强度 chips、「恢复默认」与「使用此模型」，选择后派发 `podex:model-changed` 事件并 toast 提示。
- `web/js/pages/home.js` 在列表上方独立渲染仪表盘容器 `#home-dashboard`（不随列表刷新重建）：当前模型卡片与 Codex 额度卡片。额度卡片将 `buckets` 中的 `primary` / `secondary` 映射为「5 小时额度」「每周额度」等窗口，显示剩余百分比、进度条、重置时间、额外额度与可用重置次数；实时额度失败时展示 `warning` 与最近更新时间。下拉刷新并行刷新列表与强制额度；监听 `account.updated` 与 `connection` 防抖刷新，`turn.completed` 后 1.5 秒强制静默刷新，前台每 120 秒静默刷新一次；已有数据时静默刷新不清空卡片。
- `web/js/pages/files.js` 提供服务器文件浏览器（`#/files?path=`）与文件查看页（`#/file?path=`）：目录列表、Markdown / 文本代码 / 图片预览、视频与音频内嵌播放、PDF/二进制「打开 / 下载」外部打开、所在目录跳转；首页右上角与项目页「文件」按钮是入口。目录列表在会话内缓存并后台静默刷新，返回目录时恢复滚动位置。
- `bridge.list_files` 使用 `os.scandir` 读取目录，先按「目录优先、名称不区分大小写」排序，再只对前 500 项执行 `stat()` 组装返回数据；普通文件不逐项 `resolve()`，仅符号链接会解析并校验是否仍在用户主目录内。
- `web/js/markdown.js` 使用本地 vendor（marked + DOMPurify + highlight.js），在严格 CSP 下渲染 Markdown 与 GFM 表格，并增强代码块复制、图片预览；对话中的本地文档链接（绝对路径、相对工作目录、`file://`）会改写为应用内 `#/file?path=` 路由，文件查看页内的相对链接按当前文件所在目录解析。
- `web/sw.js` 缓存应用外壳；`index.html` 与 `sw.js` 响应 `Cache-Control: no-cache`，发布新前端时浏览器会重新校验脚本。

## 3. 状态文件

默认位于 `~/.local/state/podex/`（目录权限 `0700`）：

```text
state.json     单用户状态
state.lock     跨进程互斥锁
assets/        上传图片与缓存的本地图片
```

`state.json` 主要字段：

| 字段 | 说明 |
| --- | --- |
| `secret` | 服务端随机密钥（首次生成），用于设备令牌哈希、资源 URL 签名。 |
| `server_name` | 服务器显示名，默认取主机名。 |
| `devices[]` | 已配对设备：`id`、`name`、令牌哈希、`created_at`、`last_seen_at`、`revoked_at`。 |
| `pair_codes[]` | 未使用/已过期的配对码记录（存哈希，带过期时间与备注）。 |
| `projects[]` | 用户添加的项目目录。 |
| `hidden_projects[]` | 用户从首页移除的项目路径（最多 100 条）；移除仅隐藏，重新添加目录时移出该列表。 |
| `settings.ntfy` | `enabled`、`url`、`topic`、`token`。 |
| `settings.webpush` | `enabled`。 |
| `vapid` | 首次需要时生成的 VAPID 公私钥。 |
| `push_subscriptions[]` | 浏览器 Web Push 订阅（endpoint、keys、UA 等）。 |
| `notified[]` | 已通知过的 `threadId:turnId` 键（有上限），用于监控轮询去重，并兼任首次启动时的基线。 |
| `meta` | 预留扩展。 |

## 4. HTTP API

除 `/api/info`、`/api/health`、`/api/pair` 外，所有 `/api/*` 都需要 `Authorization: Bearer <设备令牌>`；写操作额外校验 `Origin`（同源或缺失时放行）。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/info` | 应用名、版本、协议版本、服务器名、是否已有设备等公开信息。 |
| `GET /api/health` | `{ok, version, app_server:{connected}}`。 |
| `POST /api/pair` | 用一次性配对码换取设备令牌；失败限流。 |
| `GET /api/me` | 当前设备信息。 |
| `GET /api/devices` / `DELETE /api/devices/{id}` | 列出 / 撤销设备。 |
| `POST /api/logout` | 撤销当前设备令牌。 |
| `GET/POST/DELETE /api/projects` | 项目列表（同时返回跨项目最近 10 条对话 `threads`）、添加项目目录、移除项目（写入 `hidden_projects`，对话仍保留）。 |
| `GET /api/fs/dirs?path=` | 服务器目录浏览（受限于用户家目录与已配置目录）。 |
| `GET /api/files?path=` | 服务器目录列表：返回非隐藏的目录与文件条目（名称、绝对路径、类型、大小、修改时间），限制在用户主目录内，最多 500 项。 |
| `GET /api/files/read?path=` | 只读查看服务器文件：返回 `kind`（`dir` / `markdown` / `text` / `image` / `video` / `audio` / `pdf` / `binary`）、最多前 512 KB 文本内容或签名 URL；路径解析后必须位于用户主目录且属主匹配。 |
| `GET /api/files/search?cwd=&q=` | 项目文件模糊搜索（供 `@` 菜单）：调用 app-server `fuzzyFileSearch`，只返回相对项目目录路径、文件名与匹配类型，最多 30 项；`cwd` 必须是安全目录。 |
| `GET /api/skills?cwd=&refresh=1` | 当前项目可用技能列表（`skills/list`），按启用状态过滤并去重，缓存 120 秒，支持 `refresh=1` 强制刷新。 |
| `GET /api/models?refresh=1` | 可用模型与推理强度列表（`model/list`），缓存 300 秒，返回默认模型与各模型支持的 effort。 |
| `GET /api/account?refresh=1` | 当前 Codex 账号额度与套餐：并发读取 `account/rateLimits/read` 与 `account/read`（仅取账号类型与套餐，不返回邮箱）；实时额度失败时回退读取 `~/.codex/sessions` 最近的 `token_count` 额度快照并返回 `source:"session"`、`stale:true` 与 `warning`；都不可用时返回 `available:false` 与错误说明。实时结果缓存 30 秒、回退结果缓存 60 秒，`refresh=1` 绕过缓存。 |
| `GET /api/threads?cwd=&cursor=&limit=` | 线程列表（按项目目录过滤、分页）。 |
| `GET /api/threads/{tid}` | 线程详情与状态。 |
| `GET /api/threads/{tid}/turns?cursor=&limit=&lite=` | 历史轮次分页，返回 `items` 与 `next_cursor`（游标原样透传给 app-server）。`lite=1` 时命令输出先置空并带 `output_deferred`，推理条目省略原始正文，用于加快首屏加载；不传 `lite` 保持旧客户端兼容。 |
| `GET /api/threads/{tid}/items/{item_id}?turn_id=` | 按轮次与步骤编号获取单个步骤的完整详情（展开命令卡时按需拉取完整输出）；不存在的步骤返回 404。 |
| `POST /api/threads/{tid}/messages` | 发送消息：空闲时启动新轮次，运行中则作为补充要求（steer）；支持文本、已上传图片、普通文件（`files:[{id,name}]`，最多 4 个）、技能（`skills:[{name,path}]`，最多 4 个）以及可选的 `model` / `effort` 覆盖（仅启动新轮次时生效）。普通文件先复制到项目目录 `.podex/uploads/<时间戳>-<随机>-<安全文件名>`，并在消息末尾追加 `@` 引用；图片走 `localImage`，技能作为结构化 `skill` input；`.podex/` 自动写入项目 `.git/info/exclude`。 |
| `POST /api/threads/{tid}/interrupt` | 中断当前轮次。 |
| `POST /api/threads/{tid}/rename` | 重命名线程。 |
| `POST /api/threads/{tid}/review` | 对当前工作区启动 Codex 审查（`review/start`）。 |
| `POST /api/threads/{tid}/compact` | 压缩当前线程上下文（`thread/compact/start`）。 |
| `DELETE /api/threads/{tid}` | 永久删除对话（`thread/delete`），清除运行中标记并广播 `thread.removed`；不存在时返回 404。 |
| `GET /api/approvals` / `POST /api/approvals/{id}` | 待处理审批列表 / 提交决定（允许或拒绝）。 |
| `POST /api/uploads` | 上传任意文件（multipart，受 `max_upload_bytes` 限制），返回资产 id、签名 URL、原始安全文件名与 `kind`（`image` / `file`）；图片按内容嗅探识别，非图片文件固定保存为普通文件资产。 |
| `GET /api/assets/{id}?sig=…` | 读取上传资产（签名 URL）：图片内联返回，普通文件以 `application/octet-stream` + `Content-Disposition: attachment` 返回。 |
| `GET /api/local-image?path=…&sig=…` | 读取 Codex 生成的本地图片（签名绑定路径）。 |
| `GET /api/local-file?path=…&sig=…` | 读取用户主目录内的文件原始内容（签名绑定路径，供视频/音频播放与 PDF/二进制外部打开或下载）。 |
| `GET /api/notifications/status` | Web Push 订阅数、VAPID 公钥、ntfy 配置状态。 |
| `GET /api/notifications/vapid` | 获取 VAPID 公钥。 |
| `PUT /api/notifications/settings` | 保存 ntfy / Web Push 开关。 |
| `POST /api/notifications/subscribe` / `unsubscribe` | 注册 / 移除浏览器推送订阅。 |
| `POST /api/notifications/test` | 发送测试通知。 |

错误统一为 JSON：`{error, code}`，并带合适的状态码（`400`、`401`、`403`、`404`、`409`、`413`、`429` 等）。

## 5. WebSocket 事件流

连接 `GET /api/ws`，令牌可通过 `Authorization: Bearer`、`Sec-WebSocket-Protocol: podex.v1, token.<token>` 或 `?token=` 传递。服务端优先协商 `podex.v1`，同时兼容旧版客户端的 `pocketdex.v1` 与旧版 `pocketdex://` 深链。连接后服务端先发 `hello`：

```json
{"type":"hello","app":"podex","version":"0.9.0","protocol":1,"app_server_connected":true,"server_time":1730000000.0}
```

客户端可发送 `{"type":"ping"}`，服务端回 `{"type":"pong","ts":…}`。其余为服务端推送事件，前端按 `type` 分发：

| 事件 | 含义 |
| --- | --- |
| `connection` | app-server 连接状态变化。 |
| `thread.updated` / `thread.removed` / `thread.name` | 线程列表或标题变化。 |
| `thread.status` | 线程运行状态（`running`、`idle` 等）。 |
| `turn.started` / `turn.completed` / `turn.error` | 轮次生命周期；`turn.completed` 带归一化后的 `turn` 与最终状态。 |
| `item.started` / `item.completed` | 消息块出现或定稿（文本、命令、文件变更、搜索、推理等）。 |
| `item.delta` | 流式增量，`kind` 为 `text` / `reasoning` / `command_output`。 |
| `turn.plan` | 任务计划更新。 |
| `approval.requested` / `approval.resolved` | 审批请求与结果。 |
| `notify` | 应用内完成通知（与推送内容一致）。 |
| `account.updated` | 账号或额度信息可能变化（由 app-server 的 `account/rateLimits/updated` / `account/updated` 触发），前端据此刷新额度。 |

## 6. 对话与通知流程

1. **打开对话**：`GET /api/threads/{tid}` 取线程详情，`GET /api/threads/{tid}/turns?limit=8&lite=1` 取最近轮次；历史接口响应在客户端支持时由中间件做 gzip 压缩，命令输出通过 `GET /api/threads/{tid}/items/{item_id}?turn_id=` 在展开卡片时按需拉取。向上滚动时带 `next_cursor` 继续取更早轮次。归一化后的块渲染为 Markdown / 代码块 / 表格 / 图片 / 命令卡 / 搜索卡 / 推理块；同一轮内分散的 reasoning 条目合并为一张折叠卡（默认只显示「思考过程 · N 步」，展开显示去重后的步骤列表），折叠的工具卡不提前生成正文 DOM，首屏块列表一次性挂载。
2. **发送**：空闲时 `POST messages` 启动新轮次，前端从 `item.delta` 流式追加；运行中发送同一接口会转成 `turn/steer`，提示“补充要求，引导当前任务”。若轮次在该过程中结束，返回 `409 steer_failed`，前端提示重试。普通文件先复制到项目 `.podex/uploads/` 并追加 `@` 引用；技能作为结构化 `skill` input 发送；选择模型后随新轮次传入 `model` / `effort`，运行中 steer 不携带模型覆盖。
3. **中断**：`POST interrupt` 后由事件流送达 `turn.completed`（状态 `interrupted`），界面标注“已中断”。
4. **后台完成监控**：服务启动时把已有终态轮次记为基线（不重复通知）；之后每 `poll_interval` 秒只检查 `updatedAt` 变化且存在运行中轮次的线程，轮次转为终态时发通知，用 `threadId:turnId` 去重并持久化。通知内容包含线程标题、状态与 `notify_excerpt` 长度的摘要；`public_url` 存在时附绝对跳转链接。
5. **推送**：Web Push 走 VAPID（RFC 8291 加密），失效订阅（404/410）自动清理；ntfy 走 HTTP 发布，可带 Bearer 令牌。推送失败只记日志，不影响对话。

## 7. 安全边界

- 默认只绑定 `127.0.0.1`；远程访问交给 Tailscale / WireGuard / nginx+HTTPS / SSH 隧道，公网暴露需要额外 HTTPS。
- 配对码一次性、默认 10 分钟过期；配对失败按来源限流；设备令牌只在配对响应中出现一次，服务端仅存哈希；撤销即时生效。
- 上传资产与模型图片等资源不使用会话令牌，而是使用能力 URL：资产 id 不可枚举，`sig = HMAC(secret, 资产或规范化路径)`；签名长度固定校验，路径必须是规范化后的真实路径。普通文件资产固定按 `application/octet-stream` 附件下载，不内联为图片或脚本。
- 请求体大小上限：上传受 `max_upload_bytes` 限制（单条消息最多 8 张图片、4 个普通文件、4 个技能），WebSocket 单条消息 1 MB。
- 响应头：严格 CSP（`script-src 'self'`，无内联脚本；`img-src 'self' data:`）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Permissions-Policy`、`/api/*` `Cache-Control: no-store`。
- 连接 app-server 前检查 socket 属主为当前用户且为 Unix socket；未实现的服务端请求一律拒绝，避免被恶意或异常消息引导。

## 8. 部署

- `scripts/install.sh`：检查 Python ≥ 3.11 与依赖，写入 `~/.config/podex/config.toml`（如不存在），用仓库路径和 Python 路径替换 `contrib/podex.service` 占位符，`systemctl --user enable --now podex.service` 并自检 `/api/health`；支持 `--no-start`、`--uninstall` 与 `--lan`（把配置中的 `host` 设为 `"0.0.0.0"`，供同一 Wi-Fi / 内网的手机直连）。v0.11.0 起会自动迁移旧 `~/.config/pocketdex` 与 `~/.local/state/pocketdex` 到新路径，并停用旧的 `pocketdex.service`；`config.py` 在找不到新路径时也会回退读取旧目录与旧 `POCKETDEX_*` 环境变量。
- 服务单元为 systemd 用户服务（`WantedBy=default.target`），需要用户 linger 保持常驻：`loginctl enable-linger "$USER"`。
- 日志：`journalctl --user -u podex.service -f`。
- 升级：`git pull` 后 `systemctl --user restart podex.service`；前端文件变更时 Service Worker 会在下次加载校验 `sw.js` / 页面资源，必要时刷新一次页面。
- 备份：复制 `~/.local/state/podex/` 即可（含设备令牌、VAPID 密钥、上传资产）；`config.toml` 单独保存。

## 9. 测试策略

- `tests/fake_app_server.py`：进程内异步 WebSocket JSON-RPC 服务，模拟 app-server 的线程、轮次、流式 item、审批等；
- `tests/fake_codex.py`：可执行假 `codex`，支持线程列表/详情/发送/中断（含逐行输出用于中断测试）；
- 单元与集成测试覆盖：配对与令牌、状态锁与原子写、归一化与资产签名、通知（Web Push/ntfy 返回值与过期订阅清理）、app-server 客户端、桥接（分页、发送、中断、审批、监控基线与去重、文件列表与读取边界）、Web API（鉴权、Origin、上传、配对限流、文件接口、WS hello/ping、退出登录）、CLI 手机访问地址推断与一键配对链接（`tests/test_cli.py`）。
- `scripts/smoke.py` 对真实实例做端到端冒烟：只读检查（health/info/pair/me/projects/threads/turns 分页/目录浏览/WS hello+ping），可选 `--message` 创建真实廉价轮次并等待流式完成，`--interrupt-message` 验证中断，默认结束注销临时设备。
- 本地（非 POSIX）运行时，依赖 `fcntl` 的少数用例会跳过，其余照常运行。

## 10. Android 应用壳（v0.2.0）

`android/` 是独立的 Gradle 工程（namespace / applicationId `xyz.tidez.podex`，compileSdk 35、minSdk 26，`versionCode` 与下文版本记录同步，`versionName` 与 `podex.VERSION` 保持一致），**不含任何前端业务代码**，只负责把服务器下发的 PWA 装进 WebView，并提供原生配置入口。

| 组件 | 职责 |
| --- | --- |
| `SetupActivity` | 桌面启动入口，同时响应 `podex://setup`、`podex://pair` 深链（以及旧版 `pocketdex://` 深链）与「更换服务器」。表单填写服务器地址（可省略 `http://`，`ServerConfig.normalizeBaseUrl` 规范化）与可选 8 位配对码；右上角「粘贴」会把剪贴板内容交给 `applyPairLink()`：识别 `podex://pair?url=…&code=…` 与 `http(s)://host:port/#/pair?code=…` 两种服务器打印的配对链接，自动填入地址与配对码并直接发起连接；不是配对链接时按纯文本填入地址框。点「连接服务器」后请求 `GET /api/health`（连接 6 秒 / 读取 8 秒超时）确认服务可达，保存地址与待用配对码后进入 `MainActivity`。已配置地址时从桌面启动会直接进入应用；深链 `pair?url=…&code=…` 预填并自动连接，`setup?url=…` 只预填地址。v0.4.0 增加 SSH 模式（复选框 + 网关地址 / 端口 / 用户名 / 密码 / 密钥状态）：`applyPairLink()` 识别带 `ssh_host` 的 `podex://pair` 链接，解码 `ssh_key`（URL-safe Base64 的 PEM 私钥）、填好网关与用户名并自动勾选 SSH 模式；`attemptConnect()` 在 SSH 模式下先 `SshTunnel.ensureStarted()` 再探测 `http://127.0.0.1:<localPort>/api/health`，成功后把 SSH 配置与地址写入 `ServerConfig`。v0.5.0 在 SSH 区块新增「目标服务器」（主机 / 端口）与「目标服务器 SSH 用户名」字段：`applyPairLink()` 解析 `ssh_target_host / ssh_target_port / ssh_target_user`（缺失则清空），目标用户名留空时回退到网关用户名，目标端口留空默认 22，非数字或越界给出校验提示；成功后状态提示「（SSH 通道 · 经跳板机）」。 |
| `MainActivity` | 全屏 WebView 容器：开启 JavaScript / DOM Storage / Database，关闭文件与 content 访问，UA 追加 `PodexAndroid/<version>`；启动时加载 `baseUrl + "/"`，若存在一次性待用配对码则改为加载 `/#/pair?code=…`（读出即清除），由 PWA 配对页预填写入。同源导航留在 WebView，其他 http(s) 链接交给系统浏览器；主文档加载失败或 HTTP ≥ 400 时显示原生错误页（重试 / 更换服务器）；返回键在 `canGoBack()` 时走页面历史；实现 `onShowFileChooser`（v0.7.0 起读取网页 `accept` 类型：无类型时用 `*/*`，多类型传入 `EXTRA_MIME_TYPES`，选择器标题「选择文件」，因此可选择图片或任意普通文件）；向页面注入 `window.PodexAndroid` JS Bridge（同时以旧名 `window.PocketDexAndroid` 注册，并同时派发 `podex:visible` / `pocketdex:visible` 事件，兼容升级瞬间的旧缓存页面；v0.11.0 保持 applicationId `xyz.tidez.pocketdex` 与签名不变，源码命名空间改为 `xyz.tidez.podex`）。v0.4.0 在 `ServerConfig.isSshEnabled()` 时先经 `startTunnel()` 建好隧道再加载页面；错误页重试、从后台回到前台发现隧道断开时自动重连；Activity finishing 时若通知服务未运行则 `SshTunnel.stop()`。v0.5.0 把 `ssh_target_*` 传给 `SshTunnel.ensureStarted(...)`，错误页在两跳时同时显示目标服务器。v0.10.0 支持通知点击：`onCreate` / `onNewIntent` 读取 `EXTRA_THREAD_ID`，加载 `/#/chat?id=…`（SSH 场景先建隧道再加载），并在 `onResume` 启动原生通知服务与申请 Android 13+ 通知权限。 |
| `NotificationService` | v0.10.0 原生锁屏通知前台服务（`foregroundServiceType="remoteMessaging"`）：启动后以低优先级常驻通知保持前台，后台线程从 `ServerConfig` 读取设备令牌，直连模式下解析 `baseUrl`（http→ws / https→wss）连接 `/api/ws`，SSH 模式下先调用 `SshTunnel.ensureStarted(...)` 复用隧道再连本机转发端口；原生实现 RFC 6455 握手（`Sec-WebSocket-Protocol: podex.v1, token.<token>`、校验 `Sec-WebSocket-Accept`）与掩码帧收发，处理服务端 Ping/Pong 心跳与应用层 `{"type":"ping"}`，断线按 1s→15s 指数退避重连。收到 `notify` 事件（任务完成 / 失败 / 中断）后，在「任务完成通知」高优先级渠道发布系统通知（标题为 `项目 › 对话`，正文为摘要，点击通过 `PendingIntent` 打开 `MainActivity` 对应对话）；测试通知走同渠道。服务销毁时仅当 Activity 不在前台才关闭共享 SSH 隧道。 |
| `SshTunnel` | 可选的 SSH 隧道（JSch 2.28.10）：单跳时按 `ServerConfig` 的 SSH 配置登录网关，并用 `setPortForwardingL("127.0.0.1", localPort, "127.0.0.1", 8790)` 转发到服务器 Podex 端口；v0.5.0 两跳时先建立跳板机会话并用 `setPortForwardingL("127.0.0.1", 0, targetHost, targetPort)` 自动分配本地桥接端口，再建立到 `127.0.0.1:<bridgePort>` 的目标会话并在其上把 `127.0.0.1:<localPort>` 转发到 `127.0.0.1:8790`（同一受限密钥同时认证跳板机与目标）；同一参数下复用已有会话，参数变化/退出时关闭（先目标后跳板机）；`setServerAliveInterval(15s)`、`CountMax=3` 检测断网；TOFU 方式用 `HostKeyRepository` 校验主机指纹（按主机首次记录 SHA-256 于 SharedPreferences，变化即拒绝）；`describeError()` 把常见 JSch 异常转成中文提示。 |
| `ServerConfig` | `SharedPreferences`（文件名 `podex`，首次读取时自动从旧文件 `pocketdex` 迁移全部键值）保存 `base_url`、一次性 `pending_pair_code`、`last_version`，以及 v0.4.0 的 SSH 配置：`ssh_enabled`、`ssh_host`、`ssh_port`、`ssh_user`、`ssh_password`、`ssh_key`（PEM 私钥）、`ssh_local_port`（默认 18790）和按主机保存的主机指纹 `ssh_host_key_<host>`；v0.5.0 增加 `ssh_target_host`、`ssh_target_port`、`ssh_target_user`（空 / 0 表示单跳）；v0.10.0 增加 `auth_token`（由 WebView 通过 JS Bridge 同步的设备令牌，供后台通知服务鉴权）与 `native_notify_enabled`（原生锁屏通知开关，默认开启）；提供 `normalizeBaseUrl` 与同源判断 `originOf`。设备令牌仍以 WebView 的 `localStorage` 为准，桥接层仅在原生侧保留一份镜像。 |

JS Bridge（`window.PodexAndroid`，由 `web/js/pages/settings.js`、`web/js/api.js` 与 `web/js/pages/files.js` 调用；v0.11.0 同时以旧名 `window.PocketDexAndroid` 注册同一对象，PWA 侧两个名字都兼容）：

| 方法 | 说明 |
| --- | --- |
| `isAndroidApp()` | 恒为 `true`，供 PWA 判断运行在 Android 壳内。 |
| `getVersion()` | 返回应用 `versionName`（如 `0.11.0`）。 |
| `getServerUrl()` | 返回当前保存的服务器地址。 |
| `openServerSettings()` | 以 `EXTRA_CHANGE` 打开原生配置页（设置页「更换服务器」），返回后重新加载起始页。 |
| `reload()` | 重新加载当前页面。 |
| `setAuthToken(token)` | v0.10.0：把 `localStorage` 中的设备令牌（或空字符串）同步给原生壳，用于后台事件 WebSocket；令牌变化时重启通知服务连接。 |
| `getNativeNotificationsEnabled()` / `setNativeNotificationsEnabled(enabled)` | v0.10.0：读写原生锁屏通知开关，开启时启动前台服务并请求通知权限，关闭时停止服务。 |
| `areNativeNotificationsPermitted()` / `requestNativeNotificationPermission()` | v0.10.0：查询与申请系统通知权限（Android 13+ 运行时权限）。 |
| `testNativeNotification()` | v0.10.0：在本地立即发送一条测试通知，用于验证通知渠道与锁屏展示。 |

前端配合：

- 设置页检测到 `window.PodexAndroid` 时显示「Android 应用」区段（`Podex for Android vX.Y.Z`）与「更换服务器」按钮；
- `web/js/api.js` 在 `setSession` / `clearSession` 以及应用启动时把令牌同步给原生壳；
- Android v0.10.0+ 的设置页显示「原生锁屏通知」卡片（开关、测试通知、权限/后台限制提示），并隐藏浏览器 Web Push 与 ntfy 配置；旧版 APK 缺少桥接方法时提示更新 APK 并保留 ntfy 回退；
- 其余页面与移动浏览器共用同一套代码，因此服务端升级后应用内界面自动同步，无需重装 APK。

安全与限制：应用权限为 `INTERNET`、`ACCESS_NETWORK_STATE`、`POST_NOTIFICATIONS`、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_REMOTE_MESSAGING`（后三项仅用于原生锁屏通知），`allowBackup=false`；`usesCleartextTraffic=true` 用于 Tailscale / 局域网 / SSH 隧道等自托管明文场景（公网仍应使用 HTTPS）；WebView 关闭文件访问；JS Bridge 只暴露版本、服务器地址、配置页、刷新与通知相关操作，不暴露任意文件访问，令牌仅写入应用私有 `SharedPreferences`。图标与启动图由 `tools/make_android_icons.py` 生成（传统 48–192dp、自适应前景 108–432dp、启动图 512px），通知栏小图标为 `drawable/ic_stat_podex.xml`。

## 11. 手机直连与一键配对（v0.3.0）

每个使用者部署并连接**自己的**服务器，不依赖公共托管站或中转隧道。为了让「连上自己的服务器」尽量少步骤，v0.3.0 做了三件事：

- **自动推断手机可达地址**（`cli.suggest_base_urls(config)`）：`public_url` 非空时优先使用；`host` 为 `127.0.0.1` / `localhost` / `::1` 且无 `public_url` 时返回空列表（提示仅监听本机）；`host` 为 `0.0.0.0` / `::` 时取本机默认出口网卡的 IPv4（`primary_ipv4()`，通过 UDP connect 192.0.2.1:9 读取本地地址，不发送数据包）；`host` 为具体地址时直接用 `http://<host>:<port>`。候选按顺序去重，`public_url` 保留原样（去掉末尾 `/`），其余拼成 `http://<host>:<port>`。
- **打印配对目标**（`print_pair_targets(base, code)`）：`podex pair` 在生成配对码后打印 `手机访问地址`、`一键配对链接`（`podex://pair?url=<encodeURIComponent(base)>&code=<code>`）与 `网页配对链接`（`{base}/#/pair?code={code}`）；`--url` 可显式覆盖地址。`serve` 启动横幅追加 `phone url`，`doctor` 输出 `access: {listen, urls}`。配对码仍是一次性、默认 10 分钟有效，链接只是把「地址 + 配对码 + 打开应用配对页」打包在一起，不放宽任何服务端校验。
- **Android 端一键粘贴**：`SetupActivity.pasteFromClipboard()` 调 `applyPairLink()`，识别 `podex://pair?url=…&code=…` 与 `http(s)://…/#/pair?code=…`，填好地址与配对码后立即走 `attemptConnect()`（先 `/api/health` 探测再进入应用）；`scripts/install.sh --lan` 把 `host` 改为 `"0.0.0.0"`，同一 Wi-Fi / 内网的手机可直接访问服务器的内网 IP。

## 12. Android 内置 SSH 通道（v0.4.0 单跳 / v0.5.0 跳板机两跳）

针对「服务器在校园网 / 内网、手机只能访问 SSH 网关（如单端口映射 `192.144.128.48:33167` → 服务器 sshd）」，或目标 sshd 只能从跳板机访问（类似桌面 `~/.ssh/config` 的 `ProxyJump`）的场景，v0.4.0 把 SSH 端口转发放进 Android 应用内，v0.5.0 扩展为两跳，手机端无需 Termux / VPN / 额外中转，服务器端也不暴露新端口。

**服务端 `podex ssh-pair`**

- 参数：`--gateway HOST[:PORT]`（必填）、`--target HOST[:PORT]`（可选，经跳板机跳转后的目标 sshd 地址，省略即网关本身就是目标）、`--ssh-user`（默认当前用户）、`--target-user`（可选，默认同 `--ssh-user`）、`--local-port`（默认 `18790`）、`--authorized-keys`（默认 `~/.ssh/authorized_keys`）、`--ttl`（默认 600 秒）。
- 密钥：`cli.load_or_create_ssh_key(state_dir)` 在 `<state_dir>/ssh/id_ecdsa` 生成/复用 ECDSA P-256 私钥（PEM `EC PRIVATE KEY`，权限 0600，目录 0700），公钥注释 `podex-android`。
- 授权：`cli.ensure_authorized_key()` 找到注释为 `podex-android` 的行就原地更新 / 去重（v0.4 的单 `permitopen` 行会平滑升级为组合行）。单跳时为 `restrict,port-forwarding,permitopen="127.0.0.1:<config.port>",command="/bin/false" ecdsa-sha2-nistp256 … podex-android`；带 `--target` 时为目标主机上的组合授权：`permitopen="127.0.0.1:<config.port>",permitopen="<target_host>:<target_port>"`。若跳板机是独立机器（目标主机的 `authorized_keys` 不是跳板机的），`cmd_ssh_pair` 还会打印一条跳板机专用行 `restrict,port-forwarding,permitopen="<target_host>:<target_port>",command="/bin/false" … podex-android-jump` 供手动加入跳板机；若跳板机与目标为同一台机器 / 同一账号，组合行已自动生效。所有行均禁止 shell / pty / agent 转发，只能转发到被允许的地址。
- 链接：`cli.ssh_pair_link()` 生成 `podex://pair?url=http%3A%2F%2F127.0.0.1%3A<local_port>&code=<code>&ssh_host=<host>&ssh_port=<port>&ssh_user=<user>&ssh_key=<base64url(PEM)>`（私钥去掉 `=` 填充）；带 `--target` 时追加 `&ssh_target_host=<target_host>&ssh_target_port=<target_port>&ssh_target_user=<target_user>`；配对码仍通过 `create_pair_code()` 生成，一次性、默认 10 分钟有效，服务端校验不变。
- 说明：重复运行复用同一密钥；删除 `authorized_keys` 中该行即可收回（同一服务器生成的链接共用这把密钥，手机设备令牌仍可逐台在设置页撤销）。

**Android 端**

- `SetupActivity`：新增 SSH 复选框与字段（网关地址、端口、用户名、密码、密钥状态）；v0.5.0 在用户名后增加「目标服务器（可选：网关是跳板机时填写）」主机 + 端口行及「目标服务器 SSH 用户名」输入框；`applyPairLink()` 识别 `ssh_host` 并解码 `ssh_key`，自动勾选并填入，同时解析 `ssh_target_host / ssh_target_port / ssh_target_user`（缺失则清空）；无链接时可手动填网关 + 密码或手动填目标服务器。`attemptConnect()` 在 SSH 模式下要求网关 / 端口 / 用户名有效，密钥或密码至少一项；填写 target host 时端口留空默认 22、非法提示 `setup_ssh_invalid_target_port`，只填 target 端口不填 host 提示 `setup_ssh_invalid_target_host`，target user 留空默认等于网关用户名；后台线程先 `SshTunnel.ensureStarted(...)`，再请求 `http://127.0.0.1:<localPort>/api/health`；成功后 `ServerConfig.saveSshConfig(...)`（含 `ssh_enabled=true` 与 target 字段）并保存 `base_url`；任一步失败则关闭隧道并显示中文错误。
- `SshTunnel`：JSch 2.28.10，`addIdentity("podex", pemBytes, null, null)` 或 `setPassword()`；`StrictHostKeyChecking=yes` + 自定义 `HostKeyRepository` 实现 TOFU（按主机记录 SHA-256 指纹到 `ssh_host_key_<host>`，首次见到即记录，之后不一致返回 CHANGED）；单跳时在 `session` 上 `setPortForwardingL("127.0.0.1", localPort, "127.0.0.1", 8790)`。两跳（`targetHost` 非空且 `targetPort>0`）：先打开到跳板机的 `jumpSession`，在跳板机会话上 `setPortForwardingL("127.0.0.1", 0, targetHost, targetPort)` 让 JSch 自动分配本地桥接端口 `bridgePort`（JSch 的 `direct-tcpip` 通道），再打开到 `127.0.0.1:<bridgePort>` 的 `session`（目标会话，`hostKeyId` 用 `targetHost`），最后在目标会话上 `setPortForwardingL("127.0.0.1", localPort, "127.0.0.1", 8790)`；同一把受限密钥用于跳板机与目标认证。`setServerAliveInterval(15000)`、`setServerAliveCountMax(3)`；`ensureStarted()` 按 gateway + target + localPort + 凭据哈希签名复用已连会话，参数变化时先断开再新建；`stop()` 先断目标会话再断跳板机会话；`describeError()` 把认证失败、超时、主机密钥变化、端口占用、`administratively prohibited` / `open failed`（跳板机未授权转发）等转为中文提示。
- `MainActivity`：启动（`loadStartUrl()`）、错误页「重试」、从后台回前台发现隧道已断（`onResume`）时在后台线程 `startTunnel()` 重连（传 gateway + target 参数）；`onDestroy()` 仅在 `isFinishing()` 时 `SshTunnel.stop()` 释放本地端口；错误页附加显示当前 SSH 网关 `user@host:port`（两跳时同时显示目标服务器）。
- 存储与安全：SSH 配置与 PEM 私钥存于应用私有 `SharedPreferences`（`podex`），WebView 只访问 `http://127.0.0.1:<localPort>`；配对链接含仅可端口转发的私钥，应视同密码保管；应用仍仅申请 `INTERNET` 与 `ACCESS_NETWORK_STATE` 权限。

## 13. 输入区菜单与通用附件（v0.7.0）

目标是让手机输入区尽量贴近桌面端 Codex：能上传任意文件、用 `/` 调出快捷命令与技能、用 `@` 引用项目文件；同时避免在移动端引入高开销能力（例如不做完整文件树面板、不做流式全文搜索），只保留高频且轻量的交互。

**后端**

- 上传：`POST /api/uploads` 接收任意文件；`AssetStore.save_bytes(data, filename)` 按内容嗅探图片，非图片（包括伪装成图片后缀的二进制）按普通文件保存并使用安全文件名，返回 `kind: "file"`；普通资产读取时固定 `application/octet-stream` + `Content-Disposition: attachment`。单文件大小仍受 `max_upload_bytes` 限制。
- 发送：`POST /api/threads/{tid}/messages` 新增 `files`（`[{id,name}]`，≤ 4）、`skills`（`[{name,path}]`，≤ 4）、`model`、`effort`。`Bridge.send_message` 启动新轮次时把普通文件复制到项目目录的 `.podex/uploads/<YYYYMMDD-HHMMSS>-<4位随机>-<安全文件名>`，并向文本末尾追加：
  ```text
  [已上传附件，请直接读取]
  @.podex/uploads/<...>-<原文件名>
  ```
  同时把 `.podex/` 追加到项目 `.git/info/exclude`（若存在 `.git`）；技能作为 app-server 的结构化 `skill` input 发送（校验技能路径位于允许目录）；`model` / `effort` 随 `thread/start` 或 `turn/start` 传入，运行中 steer 不携带模型覆盖。
- 菜单数据：`GET /api/files/search?cwd=&q=` 调用 `fuzzyFileSearch`，返回最多 30 项相对路径，`cwd` 经过安全目录校验；`GET /api/skills?cwd=&refresh=1` 缓存 120 秒并在返回前过滤禁用项与去重；`GET /api/models?refresh=1` 缓存 300 秒。缓存按进程内保存，`refresh=1` 强制刷新。
- 命令：`POST /api/threads/{tid}/review` 调用 `review/start` 并把线程标记为运行中；`POST /api/threads/{tid}/compact` 调用 `thread/compact/start`。两者在无对话或任务运行中时由前端禁用并提示原因。
- 展示清理：`normalize.thread_summary` 的预览会移除末尾内部附件引用块；前端渲染用户消息时同样剥离该引用块并还原为文件 chip，显示原始文件名（去掉时间戳与随机前缀）。

**前端（`web/js/pages/chat.js`）**

- 附件：最多 8 个附件、其中普通文件最多 4 个、单文件 10 MB；图片显示缩略图，普通文件显示文件 chip；发送 payload 携带 `images`、`files`、`skills`、`model`、`effort`。
- `/` 菜单：展示 `/model`、`/review`、`/compact`、`/mention` 与按项目懒加载的技能列表（首次打开时才请求），可继续输入过滤（如 `/pdf` 过滤技能并选中）。`/model` 打开模型与推理强度弹层，模型列表限高 `min(42vh, 340px)` 内部滚动，使推理强度与底部按钮始终可见；选中后输入区显示模型 pill，下一条新轮次生效。
- `@` 菜单：检测到 `@` 前缀后 160ms 防抖请求文件搜索，用请求序列号丢弃过期响应；最多显示 30 项，选中插入 `@相对路径`。
- 交互：菜单支持点击、键盘上下 / Enter / Tab / Esc，点击菜单外部关闭；根节点监听在组件卸载时移除，空闲与运行中状态决定 `/review`、`/compact` 是否可用。
- 缓存：`web/sw.js` 的缓存版本更新为 `podex-v0.7.0`，前端文件有所变更。

**验证**

- `tests/fake_codex.py` 补充 `skills/list`、`model/list`、`fuzzyFileSearch`、`review/start`、`thread/compact/start` 的假 RPC；`tests/test_web.py` 新增 `test_composer_menus_skills_search_models_review_compact`，覆盖搜索、技能、模型、技能与普通文件发送、审查与压缩；`tests/test_normalize_assets.py` 覆盖普通文件上传与线程预览清理；167 上 108 项测试全部通过。
- 实机验证：167 上 live API 确认技能列表 115 项、搜索返回 30 项、模型 9 个；MuMu 模拟器覆盖 `/` 命令与技能过滤、`/model` 选择、`@` 搜索与插入、Android 文件选择器选择 `probe-note.txt` 上传并发送、Codex 实际读取 `.podex/uploads/` 附件并回复 `FILE_OK`；另用临时项目验证 `model/effort` 覆盖与 `skill` input 被真实 app-server 接受（测试线程与临时项目随后已删除）。

## 14. 首页最近对话、对话删除与性能优化（v0.8.0）

目标是在不引入重依赖的前提下，补齐日常管理入口并降低移动端流式与列表页开销。

**后端**

- 最近对话与项目隐藏：`GET /api/projects` 额外返回 `threads`（跨项目按活跃时间排序的前 10 条，带项目名与运行中覆盖）；`remove_project` 将路径写入 `hidden_projects` 并从 `projects[]` 移除，`get_projects` 过滤隐藏项目及其线程，`add_project` 重新添加时解除隐藏；`get_threads(cwd=...)` 仍可直接按路径访问。目录校验在同一次请求内按 cwd 去重。
- 对话删除：`Bridge.delete_thread(tid)` 调用 app-server `thread/delete`，清理 `_active_turns`、使列表缓存失效并广播 `thread.removed`；HTTP 路由 `DELETE /api/threads/{tid}` 需要设备令牌与 Origin 校验，重复删除返回 404。
- 列表缓存：`_catalog_raw()` 增加 1.5 秒 TTL 与异步锁合并并发请求；`send_message`、重命名、审查、压缩、删除以及 app-server 的 thread/turn 生命周期事件都会立即让缓存失效；监控轮询与基线仍强制刷新。
- 目录与存储：`browse_dirs` 只对排序后的候选目录逐个解析，收集到 200 个有效结果即停止；`_ensure_git_exclude` 解析 `.git` 文件与 `commondir`，支持 worktree / submodule；`AssetStore` 缓存资产路径，状态读取改为 `Store.peek()` 只读视图，避免每次验签、鉴权与通知状态查询深拷贝 `state.json`；普通文件名保留 `.gitignore` 这类前导点。

**前端**

- 首页：直接使用 `/api/projects` 返回的最近对话，渲染跨项目列表（带项目名）；新建对话复用已加载项目列表，首次加载失败不闪空；加载进行中收到实时事件会排队补刷一次。
- 对话页：流式文本增量只更新纯文本节点与光标，完成后一次性 `marked` + `DOMPurify` 渲染；移除每个增量触发的额外滚动与命令输出 DOM 写入，统一在 80ms 合批里更新并自动贴底，`turn.completed` 重排后若原本在底部则保持底部；附件上传并发执行，发送时的乐观图片使用已上传签名 URL；支持粘贴文件，更多菜单新增「删除对话」，退出/其他设备删除时通过 `thread.removed` 同步。
- Markdown：`normalizeCjkEmphasis` 在非代码区域把 `**注意：**不要…` 这类紧邻中文标点的闭合标记调整为 `**注意**：不要…`，避免 CommonMark 将星号按字面显示。
- 缓存与升级：静态资源响应设置 `Cache-Control: no-cache`（依靠 ETag 协商），Service Worker 更新为 `podex-v0.8.0`；`push.js` 使用 `updateViaCache: 'none'` 主动检查更新；`app.js` 监听 `controllerchange`，首页等非聊天页自动刷新、聊天页只提示；`sw.js` 激活时若检测到 ≤ v0.7 的旧缓存（旧前端不会监听 `controllerchange`）直接 `client.navigate` 刷新已打开页面。设置页避免重复请求推送状态。

**验证**

- `tests/test_bridge.py` 覆盖最近对话顺序、隐藏项目及恢复；`tests/test_web.py` 覆盖 `/api/projects` 返回 `threads`、移除/恢复项目、`DELETE /api/threads/{tid}`（含重复删除 404）与静态资源 `Cache-Control: no-cache`；`tests/test_normalize_assets.py` 覆盖 worktree `gitdir`/`commondir` 的 exclude 写入与点文件命名。167 上 111 项测试全部通过。
- 实机验证：167 上 live API 实测新建临时对话、最近对话包含新线程、`DELETE /api/threads/{tid}` 后返回 404 并从列表消失；MuMu 模拟器实测首页展示跨项目最近对话、长回复流式输出与完成后 Markdown 渲染、更多菜单删除确认并跳转项目页；临时线程、项目目录、设备与 token 已清理。

## 15. 额度显示与全局模型切换（v0.9.0）

目标是在首页直接看到当前模型与 Codex 剩余额度，并让模型选择脱离单个对话页面、在整台设备上持久生效。

**后端（`podex/bridge.py` / `podex/web.py`）**

- 实时额度：`Bridge.get_account_status(refresh=False)` 并发调用 `account/rateLimits/read`（`excludeResetCreditDetails: true`，超时 4 秒）与 `account/read`（只提取 `account.type` 与 `planType`，不返回邮箱）；解析同时兼容 camelCase 与 snake_case，`rateLimitsByLimitId` 优先、`rateLimits` 回退，`codex` bucket 排前、最多 4 个；每个窗口归一为 `used_percent / window_minutes / resets_at`，另带 `credits`、`rate_limit_reached_type`、`limit_id / limit_name / plan_type`。
- 本地快照回退：实时请求失败或返回空时，按年月日目录倒序读取 `~/.codex/sessions` 下最近 8 个 `rollout-*.jsonl`，每个文件只读尾部 2 MB 并逆序查找 `payload.type == "token_count"` 且含 `rate_limits` 的记录；命中时返回 `available:true`、`source:"session"`、`stale:true`、`warning:"实时额度暂时无法获取，显示最近一次记录"` 与快照时间 `updated_at`。实时与回退都不可用时返回 `available:false`、`error_code:"rate_limits_unavailable"` 以及可读的失败说明。
- 缓存与事件：live 结果缓存 30 秒、回退结果缓存 60 秒，`refresh=1` 绕过缓存；同一把 `_account_lock` 内复用缓存结果；收到 app-server 的 `account/rateLimits/updated` 或 `account/updated` 通知时清空缓存并广播 `account.updated`。
- 接口：`GET /api/account` 返回 `available / plan_type / plan_label / account_type / buckets / reset_credits / ordinary_usage_allowed / source / updated_at / fetched_at / stale / warning / error / error_code / cached`；计划名映射为 `Free / Plus / Pro / Team / Enterprise / Edu` 等可读标签。

**前端（`web/js/modelpicker.js` / `web/js/pages/home.js` / `web/js/pages/chat.js`）**

- 模型选择：`podex.model.v1` 保存 `{id, displayName, effort}`；首页模型卡片与对话输入区模型 pill 共用 `modelpicker.js` 的 `openModelPicker()`、`currentModelView()` 与带请求去重的 `fetchModels()`；未选择时展示模型缓存中的默认模型（缓存未就绪时显示「默认模型」）；切换后 toast 提示并持久化，恢复默认会删除本地记录；对话页仍按原有 `model` / `effort` 字段发送，仅对新轮次生效。对话页的模型 pill 位于输入框容器（`.composer-box`）左侧，与发送按钮处于同一行，不再单独占用输入框上方一行；≤460px 时隐藏推理强度小标签、保留模型名，保证窄屏输入空间。
- 首页仪表盘：`#home-dashboard` 独立于 `#home-content`，列表刷新不会重建卡片；宽屏两列（模型卡 + 额度卡），≤720px 单列。额度窗口按 `window_minutes` 显示「5 小时额度」「每周额度」「每日额度」等，展示剩余百分比、已用进度条、重置时间（小于 1 小时显示「N 分钟后重置」、当天「今天 HH:mm 重置」、次日「明天 HH:mm 重置」、已过期显示「重置时间已过」）；剩余 ≤30% 变琥珀色、≤10% 变红色；附带额外额度与可用重置次数；错误态显示说明与重试按钮。
- 刷新策略：首次加载显示骨架屏；已有数据时静默刷新不清空卡片；手动刷新按钮与下拉刷新强制刷新（下拉同时并行刷新列表与额度）；监听 `account.updated` / `connection` 防抖刷新，`turn.completed` 1.5 秒后强制静默刷新；前台每 120 秒静默刷新，页面不可见时跳过，卸载时清理定时器与监听。
- 缓存：`web/sw.js` 预缓存新增 `modelpicker.js`，版本更新为 `podex-v0.9.0`；静默刷新与防抖避免闪烁和重复请求。

**验证**

- 本地 `python3 -m unittest discover -s tests -t .`：115 项通过（Windows 跳过 54 项仅 Unix 平台测试）；167 上 115 项全部通过。新增 `test_account_rate_limits_live_and_cache`、`test_account_rate_limits_session_fallback`、`test_account_rate_limits_unavailable`、`test_account_rate_limits_endpoint`，覆盖实时缓存、会话快照回退与跳过无额度文件、不可用错误、接口鉴权与 `refresh=1` 绕缓存。
- 167 实测：`GET /api/account` 返回 `plan_label:"Plus"`、`source:"session"`、`stale:true`，主窗口 27% / 5 小时、次窗口 16% / 每周及 `updated_at`（实时请求因该机 app-server 代理网络超时按设计回退）；`GET /api/models` 返回默认 `gpt-6.3-astra` 与 9 个模型。
- MuMu 实测：首页额度卡片与当前模型卡片正确显示；打开模型弹层选择 `GPT-6.2-Astra` + 推理强度「高」并应用，toast 与首页卡片同步更新；进入对话页输入框内左侧 pill 显示 `GPT-6.2-Astra · 高`（与发送按钮同一行），点开弹层为选中状态；点「恢复默认」后 pill 恢复 `GPT-6.3-Astra · 默认`。最终版输入框内模型 pill 显示 `GPT-6.3-Astra 默认`，切换 `GPT-6.2-Sol` + 高后显示 `GPT-6.2-Sol 高`。