<p align="center">
  <img src="assets/icon.png" width="112" alt="PocketDex">
</p>

<h1 align="center">PocketDex</h1>

<p align="center">个人自托管的 Codex 移动端应用 —— 在手机上直接使用你 Linux 服务器上的 Codex。</p>

<p align="center">
  <a href="README.en.md">English</a> · 简体中文
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-v0.1.0-2b2b2b">
  <img alt="python" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

PocketDex 是一个单用户、自托管的 Web 应用（PWA）：服务跑在你的 Linux 服务器上，直接连接本机已有的 **Codex app-server**，把项目、对话线程、流式输出、历史记录、图片和通知搬进手机浏览器。每个人部署自己的实例、使用自己的服务器和 Codex 账号，不依赖公共后端，也没有共享工作区。

---

## 功能

- **单用户配对**：`pocketdex pair` 生成一次性配对码，手机输入配对码即绑定设备；每台设备有自己的访问令牌，可在设置页或 CLI 随时撤销。
- **项目与对话**：首页按项目展示最近对话和预览；可从服务器目录选择器添加项目目录，也可移除项目。
- **原生对话体验**：顶部为 `项目 › 对话标题` 面包屑与运行状态；中部消息流；底部固定输入区（多行自适应、发送中状态）。
- **流式输出**：通过 WebSocket 实时接收增量文本、推理摘要、命令执行、文件变更、Web 搜索等事件，完成/失败/中断状态清晰标注。
- **中断与补充要求**：运行中可一键中断当前任务；也可以继续在输入框发送补充要求（`turn/steer`）引导当前任务。
- **历史分页**：打开长对话时先加载最近几轮，向上滚动按需加载更早记录；保留原始 Markdown。
- **原生渲染**：Markdown、GFM 表格（横向滚动）、代码块高亮与复制、引用、任务列表、链接、内嵌图片（点开预览）。
- **图片附件**：底部输入区上传图片（可多张，单张上限 10 MB），随消息发送给 Codex；模型生成的本地图片通过带签名的能力 URL 内嵌在原文位置。
- **命令审批**：Codex 发起审批请求时以底部弹层展示命令与原因，可直接允许或拒绝。
- **完成通知**：Web Push（VAPID，无第三方服务）与 ntfy 双通道；iOS 需先把 PWA 添加到主屏幕才能收到 Web Push。
- **外观与设置**：跟随系统 / 浅色 / 深色主题；服务器状态、已配对设备、通知设置集中在一个页面。
- **PWA**：可添加到主屏幕，Service Worker 缓存应用外壳（离线打开界面）；断线自动重连并在顶部提示。

## 界面

| 首页 · 项目 | 对话（浅色） |
| --- | --- |
| ![首页](docs/screenshots/home.png) | ![对话](docs/screenshots/chat.png) |

| 对话（深色） | 新建对话 |
| --- | --- |
| ![深色对话](docs/screenshots/chat-dark.png) | ![新建对话](docs/screenshots/new-chat.png) |

> 截图为演示实例中的合成数据，不代表真实对话。

## 快速开始

**环境要求**：Linux，Python 3.11+，[`aiohttp`](https://docs.aiohttp.org/) 与 [`cryptography`](https://cryptography.io/)，以及本机已经登录并可用的 Codex app-server（默认 socket：`~/.codex/app-server-control/app-server-control.sock`）。PocketDex 只连接已有 app-server，不会替你启动或替换它。

```bash
git clone https://github.com/Tidezolar/pocketdex.git
cd pocketdex

# 1. 安装依赖（任选其一）
python3 -m pip install --user aiohttp cryptography
# 或者：python3 -m venv .venv && .venv/bin/pip install aiohttp cryptography

# 2. 首次启动（默认监听 127.0.0.1:8790）
python3 -m pocketdex serve
# 前台确认可用后 Ctrl-C，改用常驻服务：
./scripts/install.sh            # 生成配置、安装并启动 systemd 用户服务 pocketdex.service
python3 -m pocketdex doctor     # 自检：app-server 连接、状态目录、静态资源

# 3. 生成一次性配对码（10 分钟内有效）
python3 -m pocketdex pair
```

然后在浏览器打开 PocketDex（见下文「从手机访问」），输入**配对码**并为设备起个名字即可开始使用。

### 从手机访问

服务默认只监听 `127.0.0.1:8790`，不直接暴露到公网。按你的网络条件任选一种方式访问：

| 方式 | 做法 |
| --- | --- |
| **Tailscale（推荐）** | 服务器和手机加入同一个 tailnet，`config.toml` 里把 `host` 改为 `"0.0.0.0"` 或用 `tailscale serve` 代理本机端口；手机访问 `http://<服务器 tailscale IP>:8790` 或分配的 HTTPS 域名。 |
| **WireGuard / 内网** | 通过 VPN 回到内网后访问服务器 IP 的 8790 端口。 |
| **nginx + HTTPS** | 用 nginx 反向代理到 `127.0.0.1:8790`，并开启 HTTPS（Web Push 需要）。转发 `/` 与 `/api/ws`（WebSocket）即可，不需要额外配置 CSRF。 |
| **SSH 隧道（临时）** | `ssh -N -L 8790:127.0.0.1:8790 <server>`，随后在电脑浏览器打开 `http://127.0.0.1:8790`。 |

> 手机访问推荐 Tailscale 或 SSH 隧道；公网暴露时务必套上 HTTPS。Web Push 在 iOS 上要求站点为 HTTPS 且把应用**添加到主屏幕**后才会收到推送。

## 配置

配置文件默认为 `~/.config/pocketdex/config.toml`（可用 `--config` 或 `POCKETDEX_CONFIG` 指定），所有字段都可省略：

```toml
host = "127.0.0.1"          # 监听地址
port = 8790                 # 监听端口
# socket_path = "~/.codex/app-server-control/app-server-control.sock"
# state_dir = "~/.local/state/pocketdex"
public_url = ""             # 对外访问地址，如 https://dex.example.com（通知/配对链接使用）
poll_interval = 10          # 后台完成状态轮询间隔（秒，最小 2）
approval_timeout = 300      # 审批请求超时（秒）
max_upload_bytes = 10485760 # 单张上传大小上限（字节）
notify_excerpt = 160        # 通知正文摘要长度（字符）
monitor_enabled = true      # 关闭后不再后台轮询线程完成状态，也就不会发出完成通知
```

同名环境变量 `POCKETDEX_HOST`、`POCKETDEX_PORT`、`POCKETDEX_SOCKET`、`POCKETDEX_STATE`、`POCKETDEX_WEB_DIR`、`POCKETDEX_PUBLIC_URL`、`POCKETDEX_POLL_INTERVAL` 优先级高于配置文件；命令行参数优先级最高。

> `public_url` 留空时，通知点击后的跳转链接为相对路径（`/#/chat?id=…`），由浏览器按当前站点补全。

## 命令行

| 命令 | 说明 |
| --- | --- |
| `python3 -m pocketdex serve` | 启动 HTTP/WebSocket 服务并托管内置 PWA；`--host`、`--port`、`--socket`、`--public-url`、`--poll-interval`、`--quiet` 可临时覆盖配置。 |
| `python3 -m pocketdex pair` | 生成一次性配对码（默认 600 秒，`--ttl` 可调，最大 1800）；带 `--url https://你的地址` 会同时打印配对链接。 |
| `python3 -m pocketdex devices` | 列出已配对设备；`--revoke <DEVICE_ID>` 撤销某台设备。 |
| `python3 -m pocketdex doctor` | 输出 JSON 自检报告：app-server 是否连通、状态目录设备/项目数、PWA 静态目录是否存在。 |
| `python3 -m pocketdex --version` | 打印版本号。 |

## 通知

- **Web Push**：服务端自动生成 VAPID 密钥（保存在状态目录）；在设置页点击「开启浏览器通知」订阅，可发送测试通知。iOS 需先「添加到主屏幕」；Android Chrome、桌面浏览器直接可用。
- **ntfy**：手机锁屏时的替代通道，支持自建或官方 ntfy.sh。在设置页填写服务器地址、Topic 和可选访问令牌即可保存并测试。
- 无论是否开启推送，任务完成/失败/需要审批时都会通过应用内 WebSocket 实时更新状态。

## 安全设计

- **只监听本机**：默认 `127.0.0.1:8790`，由你决定如何对外暴露（VPN / 反代 / 隧道）。
- **配对与令牌**：配对码一次性、默认 10 分钟过期，配对尝试有频率限制；设备令牌只在配对响应中返回一次，服务端仅保存哈希；撤销立即生效。
- **签名能力 URL**：浏览器的 `<img>` 无法携带 `Authorization` 头，因此上传图片与模型本地图片通过「不可猜测 ID + HMAC 签名」的 URL 访问，签名绑定资源与路径，不暴露服务器任意文件。
- **跨站防护**：写操作校验 `Origin`；页面下发严格 CSP（`script-src 'self'`，无内联脚本）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Permissions-Policy` 最小化；`/api/*` 响应 `Cache-Control: no-store`。
- **最小信任边界**：校验 app-server Unix socket 的路径与对端进程属主，不实现或默认拒绝未知的服务端请求。
- **数据留在自己的服务器**：状态全部在 `~/.local/state/pocketdex`（`state.json` + `assets/`），不引入中心数据库；CLI 与服务通过文件锁安全共享状态。

## 工作原理

```text
Codex app-server（本机 Unix WebSocket）
        ↕
PocketDex 核心服务（Python / aiohttp，单用户）
        ├─ 配对鉴权 · 设备管理 · 签名资源 URL
        ├─ 核心桥接：项目 / 线程 / 轮次 / 审批 / 通知
        ├─ HTTP API + WebSocket 事件流（/api/ws）
        ├─ 通知：Web Push（VAPID）+ ntfy
        └─ 内置 PWA（无构建、原生 ES Modules + Service Worker）
        ↕  HTTPS / WebSocket
手机浏览器 / 添加到主屏幕的 PWA
```

更多设计细节（数据模型、接口清单、事件格式、部署与测试）见 [docs/design.md](docs/design.md)。

## 开发与测试

```bash
# 单元 / 集成测试（不需要真实 Codex，使用内置 FakeAppServer + FakeCodex）
python3 -m unittest discover -s tests -t .

# 对运行中的实例做端到端冒烟（会创建一台临时设备，默认结束即注销）
python3 scripts/smoke.py --code <配对码>
python3 scripts/smoke.py --code <配对码> --message "只回复：pong" --cwd ~/workspace
python3 scripts/smoke.py --code <配对码> --message "..." --interrupt-message "..."

# 重新生成图标（需要 Pillow 与 rsvg-convert）
python3 tools/make_icons.py
```

项目结构：

```text
pocketdex/            后端（config / store / auth / app_server / normalize / assets / bridge / notifications / web / cli）
web/                  PWA 前端（index.html、css、js 页面与组件、vendor、icons、manifest、sw.js）
tests/                测试与 Fake app-server / Fake Codex
scripts/              install.sh（systemd 安装脚本）、smoke.py（端到端冒烟）
contrib/              pocketdex.service 模板
assets/               项目标志（README 首图）
docs/                 设计文档与界面截图
tools/                图标生成脚本
```

## 版本

| 版本 | 更新内容 |
| --- | --- |
| v0.1.0 | 初始发布：单用户配对与设备管理；项目与对话列表；对话流式输出、历史分页、中断与补充要求；Markdown / GFM 表格 / 代码块 / 图片渲染；图片上传与本地图片签名 URL；命令审批；Web Push 与 ntfy 通知；明暗主题；PWA 离线外壳与断线重连；systemd 用户服务安装脚本与端到端冒烟脚本。 |

## 后续计划

- 重新发送、复制整条回复、会话搜索与筛选。
- 通知免打扰、按事件类型开关。
- 可选的 QQ 适配器等额外入口（核心不再依赖 QQ）。
- 可选的原生应用壳与系统级推送。

## 许可证

[MIT](LICENSE)