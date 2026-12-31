<p align="center">
  <img src="assets/icon.png" width="112" alt="Podex">
</p>

<h1 align="center">Podex</h1>

<p align="center">个人自托管的 Codex 移动端应用 —— 在手机上直接使用你 Linux 服务器上的 Codex。</p>

<p align="center">
  <a href="README.en.md">English</a> · 简体中文
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-v0.11.0-2b2b2b">
  <img alt="python" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="android" src="https://img.shields.io/badge/android-8.0%2B-3ddc84">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

Podex 是一个单用户、自托管的 Web 应用（PWA）：服务跑在你的 Linux 服务器上，直接连接本机已有的 **Codex app-server**，把项目、对话线程、流式输出、历史记录、图片和通知搬进手机浏览器。每个人部署自己的实例、使用自己的服务器和 Codex 账号，不依赖公共后端，也没有共享工作区。

同时提供原生 Android 应用 **Podex for Android**（`android/`）：原生配置页 + WebView 承载服务器下发的界面，开箱即用，也能随服务器一并升级。

---

## 功能

- **单用户配对**：`podex pair` 生成一次性配对码，手机输入配对码即绑定设备；每台设备有自己的访问令牌，可在设置页或 CLI 随时撤销。
- **项目与对话**：首页展示跨项目「最近对话」（最多 10 条，带项目名、预览与运行中状态）和项目列表；可从服务器目录选择器添加项目目录；移除项目只从首页隐藏，服务器上的对话与文件仍保留，重新添加同一目录即可恢复。对话页右上角菜单可重命名、查看项目，或永久删除对话（二次确认）。
- **原生对话体验**：顶部为 `项目 › 对话标题` 面包屑与运行状态；中部消息流；底部固定输入区（多行自适应、发送中状态）。
- **流式输出**：通过 WebSocket 实时接收增量文本、推理摘要、命令执行、文件变更、Web 搜索等事件，完成/失败/中断状态清晰标注；流式期间以轻量纯文本刷新，完成后一次性渲染 Markdown，长回复更顺滑。
- **中断与补充要求**：运行中可一键中断当前任务；也可以继续在输入框发送补充要求（`turn/steer`）引导当前任务。
- **历史分页**：打开长对话时先加载最近几轮，向上滚动按需加载更早记录；保留原始 Markdown。
- **原生渲染**：Markdown、GFM 表格（横向滚动）、代码块高亮与复制、引用、任务列表、链接、内嵌图片（点开预览）；对话里的本地 Markdown 文档链接（绝对路径、相对项目目录或 `file://`）点击后在应用内直接打开，文档之间的相对链接与相对图片同样可用。
- **服务器文件浏览**：首页右上角文件夹按钮或项目页「文件」按钮进入服务器文件浏览器（限当前用户主目录，默认隐藏点文件），支持逐级浏览目录、查看 Markdown / 文本与代码 / 图片，以及直接播放视频/音频；PDF 与其他二进制文件提供「打开 / 下载」入口（Android 应用内调用系统浏览器）。目录与文件大小、修改时间一目了然，文件查看页可直接跳到所在目录。
- **附件上传**：底部输入区可上传图片（最多 8 张）与任意普通文件（最多 4 个，单个文件上限 10 MB）；普通文件上传后复制到项目目录的 `.podex/uploads/`，自动以 `@.podex/uploads/…` 引用随消息发送，并在对话气泡中显示为文件标签。模型生成的本地图片通过带签名的能力 URL 内嵌在原文位置。
- **输入区菜单（v0.7.0）**：输入 `/` 打开快捷命令与技能菜单，支持 `/model`（切换模型与推理强度）、`/review`、`/compact`、`/mention`（等同 `@`）以及直接筛选、选中技能；输入 `@` 搜索并引用当前项目文件。菜单支持键盘上下键 / Enter / Tab / Esc 与触屏点击；文件搜索防抖 160ms、最多返回 30 项，技能与模型列表在服务端缓存，技能列表按项目懒加载，过期响应会被丢弃，避免输入卡顿。
- **额度与模型切换（v0.9.0）**：首页顶部展示当前模型卡片与 Codex 额度卡片，显示 5 小时 / 每周额度剩余百分比、进度条、重置时间与可用重置次数；额度在任务完成、账号事件与下拉刷新时自动更新，实时额度暂时无法获取时回退显示最近一次本地记录并标注更新时间。模型与推理强度的选择保存在本机、首页与对话页共用，也可在对话输入区的模型 pill 或 `/model` 中切换，下一条新对话轮次生效，支持一键恢复 Codex 默认模型。
- **命令审批**：Codex 发起审批请求时以底部弹层展示命令与原因，可直接允许或拒绝。
- **完成通知**：Web Push（VAPID，无第三方服务）、ntfy 与 Android 原生锁屏通知三通道；Android 应用无需安装 ntfy 等额外 App，任务完成/失败/中断时直接弹出系统通知；iOS 需先把 PWA 添加到主屏幕才能收到 Web Push。
- **外观与设置**：跟随系统 / 浅色 / 深色主题；服务器状态、已配对设备、通知设置集中在一个页面。
- **PWA**：可添加到主屏幕，Service Worker 缓存应用外壳（离线打开界面）；静态资源走 `no-cache` 协商缓存，升级后旧版缓存页面会自动刷新；断线自动重连并在顶部提示。
- **Android 应用**：`android/` 下的原生 Android 壳（Android 8.0+）：首次启动在原生配置页填写服务器地址与配对码（可留空稍后在应用内配对），之后由 WebView 加载服务器下发的界面，再次启动直接进入应用；设置页提供「更换服务器」，支持 `podex://pair` / `podex://setup` 深链；**内置 SSH 通道**：服务器在校园网 / 内网、只开放 SSH 网关，或需要先登录跳板机时，用 `podex ssh-pair` 生成配对链接，粘贴后自动经 SSH 端口转发连接（跳板机场景用 `--target` 指定目标 sshd，应用内自动完成两跳）；**原生锁屏通知（v0.10.0）**：前台服务在后台维持事件 WebSocket（SSH 场景复用内置隧道），监听完成/失败/中断事件并弹出系统通知，点击通知直达对应对话，无需安装任何额外 App。

## 界面

| 首页 · 项目 | 对话（浅色） |
| --- | --- |
| ![首页](docs/screenshots/home.png) | ![对话](docs/screenshots/chat.png) |

| 对话（深色） | 新建对话 |
| --- | --- |
| ![深色对话](docs/screenshots/chat-dark.png) | ![新建对话](docs/screenshots/new-chat.png) |

> 截图为演示实例中的合成数据，不代表真实对话。

Android 应用（Android 15 模拟器实测，见下文「Android 应用」）：

| 原生配置页 | 应用内配对 |
| --- | --- |
| ![Android 配置页](docs/screenshots/android-setup.png) | ![Android 配对](docs/screenshots/android-pair.png) |

设置页 · Android 应用区段与 SSH 通道配置如下：

| 设置 · Android 应用区段 | 对话（流式回复） | 配置页 · SSH 通道 |
| --- | --- | --- |
| ![Android 设置](docs/screenshots/android-settings.png) | ![Android 对话](docs/screenshots/android-chat.png) | ![Android SSH 通道配置](docs/screenshots/android-ssh.png) |

> 勾选「通过 SSH 通道连接」后填写（或由 `podex ssh-pair` 配对链接自动填入）SSH 网关、用户名与密钥，由应用内置的 SSH 隧道连接校园网 / 内网服务器。Android 截图中的一次性配对码仅用于测试，已失效。

v0.7.0 输入区菜单实测（MuMu 模拟器）：

| `/` 快捷命令与技能 | `/model` 模型与推理强度 | `@` 项目文件搜索 |
| --- | --- | --- |
| ![快捷命令](docs/screenshots/composer-slash.png) | ![模型选择](docs/screenshots/composer-model.png) | ![文件搜索](docs/screenshots/composer-at.png) |

v0.5.0 新增跳板机（ProxyJump 两跳）支持：配置页在 SSH 区块中增加「目标服务器」字段，连接时先登录跳板机，再从跳板机转发到目标 sshd。

| 配置页 · 跳板机目标服务器 |
| --- |
| ![Android 跳板机配置](docs/screenshots/android-ssh-jump.png) |

## 快速开始

**环境要求**：Linux，Python 3.11+，[`aiohttp`](https://docs.aiohttp.org/) 与 [`cryptography`](https://cryptography.io/)，以及本机已经登录并可用的 Codex app-server（默认 socket：`~/.codex/app-server-control/app-server-control.sock`）。Podex 只连接已有 app-server，不会替你启动或替换它。

```bash
git clone https://github.com/Tidezolar/podex.git
cd podex

# 1. 安装依赖（任选其一）
python3 -m pip install --user aiohttp cryptography
# 或者：python3 -m venv .venv && .venv/bin/pip install aiohttp cryptography

# 2. 首次启动（默认监听 127.0.0.1:8790）
python3 -m podex serve
# 前台确认可用后 Ctrl-C，改用常驻服务：
./scripts/install.sh            # 生成配置、安装并启动 systemd 用户服务 podex.service
# 想让同一 Wi-Fi / 内网的手机直连：./scripts/install.sh --lan（把 host 设为 0.0.0.0）
python3 -m podex doctor     # 自检：app-server 连接、状态目录、静态资源、手机访问地址

# 3. 生成一次性配对码（10 分钟内有效），同时打印手机访问地址与一键配对链接
python3 -m podex pair
```

然后在浏览器或 Android 应用里打开 Podex（见下文「从手机访问」与「Android 应用」），输入**配对码**（或直接粘贴一键配对链接）即可开始使用。

### 从旧版 PocketDex 升级

- **服务端**：拉取新代码后命令改为 `python3 -m podex ...`；`./scripts/install.sh` 会自动把旧的 `~/.config/pocketdex`、`~/.local/state/pocketdex` 迁移到 `podex` 路径，并停用旧的 `pocketdex.service`。直接手动运行时会自动回退读取旧配置目录、旧状态目录和旧的 `POCKETDEX_*` 环境变量，原有配对设备与令牌继续有效。
- **Android**：直接安装新版 `Podex-0.11.0.apk` 覆盖升级即可（保留原 applicationId 与签名，服务器地址、SSH 隧道配置和通知开关会自动迁移）；旧版 `pocketdex://` 配对链接仍可识别。
- 历史版本中上传到项目目录 `.pocketdex/uploads/` 的附件仍可正常显示；新上传的文件改存到 `.podex/uploads/`。

### 从手机访问

每个人部署自己的服务器，手机直接连自己的服务器即可，不需要额外的中转服务。服务默认只监听 `127.0.0.1:8790`，按你的网络条件任选一种方式让手机能访问到它：

| 方式 | 做法 |
| --- | --- |
| **同一 Wi-Fi / 内网直连** | `./scripts/install.sh --lan`（或 `config.toml` 里把 `host` 改为 `"0.0.0.0"`）后重启服务；手机与服务器在同一网络时访问 `http://<服务器内网 IP>:8790`。`podex pair` 会自动检测并打印这个地址。 |
| **公网 IP / 域名** | 服务器有公网 IP 或已解析域名时，把 `host` 设为 `"0.0.0.0"` 并在 `config.toml` 设置 `public_url = "https://dex.example.com"`；公网务必用 HTTPS 反向代理。 |
| **Tailscale（推荐）** | 服务器和手机加入同一个 tailnet，`config.toml` 里把 `host` 改为 `"0.0.0.0"` 或用 `tailscale serve` 代理本机端口；手机访问 `http://<服务器 tailscale IP>:8790` 或分配的 HTTPS 域名。 |
| **nginx + HTTPS** | 用 nginx 反向代理到 `127.0.0.1:8790`，并开启 HTTPS（Web Push 需要）。转发 `/` 与 `/api/ws`（WebSocket）即可，不需要额外配置 CSRF。 |
| **SSH 隧道（临时）** | `ssh -N -L 8790:127.0.0.1:8790 <server>`，随后在电脑浏览器打开 `http://127.0.0.1:8790`。 |
| **SSH 通道（校园网 / 跳板机，Android 应用内置）** | 服务器没有公网地址、只开放了 SSH 网关，或需要先登录跳板机时：在服务器运行 `python3 -m podex ssh-pair --gateway <跳板机地址:端口> --target <目标 sshd 地址:端口>`（单跳省略 `--target`），把打印的一键配对链接复制到手机，在 Podex Android 应用配置页点「粘贴」即可。App 用专用受限密钥建立 SSH 端口转发（两跳时先登录跳板机，再转发到目标 sshd），手机无需安装 Termux / VPN，也不需要额外中转服务。 |

> 手机访问推荐 Tailscale、内网直连或 HTTPS 域名；公网暴露时务必套上 HTTPS。Web Push 在 iOS 上要求站点为 HTTPS 且把应用**添加到主屏幕**后才会收到推送。如果服务器只能经 SSH 网关访问（例如校园网内的服务器），直接用 Android 应用内置的 SSH 通道即可。

## Android 应用

除了把 PWA 添加到主屏幕，也可以安装原生 Android 应用 **Podex for Android**（应用 ID 沿用 `xyz.tidez.pocketdex` 以支持覆盖升级，源码命名空间 `xyz.tidez.podex`，Android 8.0+）。应用只做两件事：提供原生配置页（服务器地址 + 配对码），并用 WebView 承载服务器下发的界面；对话界面与 PWA 同源，服务器升级后应用内界面自动同步，无需重新安装 APK。

1. 在 [Releases](https://github.com/Tidezolar/podex/releases) 下载 APK（`Podex-0.11.0.apk`）并安装；首次安装需允许「安装未知来源应用」。原生锁屏通知需要 Android 端 v0.10.0 及以上（推荐 v0.11.0，仅更新一次 APK，之后界面仍随服务器自动升级）。
2. 在服务器上运行 `python3 -m podex pair`：生成一次性配对码（10 分钟内有效），并同时打印**手机访问地址**、**一键配对链接**（`podex://pair?url=…&code=…`）和网页配对链接（`http://<地址>/#/pair?code=…`）。如果只提示「仅监听 127.0.0.1」，用 `./scripts/install.sh --lan` 让手机可直连（或改用 `--url` 指定公网/Tailscale 地址）。
3. 把「一键配对链接」复制到手机剪贴板，打开 **Podex** 点右上角「粘贴」：应用会自动识别链接、填好服务器地址与配对码并直接连接。也可以手动填写：**服务器地址**（如 `http://192.168.1.10:8790`、`https://dex.example.com`，可省略 `http://`），**配对码**可填可不填（留空则进入应用后在配对页输入），点「连接服务器」。
4. 应用请求 `GET /api/health` 确认服务器可达后进入应用：已填配对码时自动预填到应用内配对页，默认设备名「Android 手机」（可修改），点「配对并连接」进入首页。之后再次打开应用会直接进入主界面；需要换服务器时，在「设置 → Android 应用 → 更换服务器」回到原生配置页（已预填当前地址）。

**服务器在校园网 / 内网（只能经 SSH 网关访问）**：不用改服务器监听地址，也不用装 Termux 或 VPN，在服务器上运行：

```bash
python3 -m podex ssh-pair --gateway 192.144.128.48:33167 --ssh-user <你的 SSH 用户名>
```

（`--gateway` 换成手机能访问的 SSH 入口；端口为 22 时可只写主机名。`--local-port` 默认 `18790`。）命令会：

- 在 `~/.local/state/podex/ssh/id_ecdsa` 生成（或复用）专用 ECDSA 密钥，并把受限公钥追加到 `~/.ssh/authorized_keys`：`restrict,port-forwarding,permitopen="127.0.0.1:8790",command="/bin/false"` —— 只能转发到 Podex 端口，不能登录 shell；
- 生成一次性配对码与**含 SSH 配置的一键配对链接**（`podex://pair?url=…&code=…&ssh_host=…&ssh_port=…&ssh_user=…&ssh_key=…`）。

把整条链接复制到手机剪贴板 → 打开 Podex 点「粘贴」：应用会自动勾选「通过 SSH 通道连接」、填好网关地址 / 端口 / 用户名并载入专用密钥，随后在本机建立 SSH 隧道（`127.0.0.1:18790` → 服务器 `127.0.0.1:8790`）、探测 `/api/health` 并进入配对页；完成配对后首页与对话都走这条加密通道。之后每次打开应用或从后台返回都会自动重连，无需任何操作。

没有配对链接时也可以手动勾选「通过 SSH 通道连接」，填写网关地址、端口、SSH 用户名和密码（服务器允许密码登录 SSH 时）后点「连接服务器」。

**需要先登录跳板机（ProxyJump 两跳）**：如果手机只能连跳板机，目标服务器的 sshd 只能从跳板机访问（例如本机 `~/.ssh/config` 里 `Host aibox-167` 配了 `ProxyJump`），在目标服务器上运行 `ssh-pair` 时加 `--target`：

```bash
python3 -m podex ssh-pair \
  --gateway 192.144.128.48:33167 \
  --target 183.174.228.167:5102 \
  --ssh-user <SSH 用户名>
```

（`--gateway` 是手机能直连的跳板机；`--target` 是最终运行 Podex 的服务器 sshd 地址:端口；`--ssh-user` 默认跳板机与目标服务器使用同一用户名，需要不同时用 `--target-user` 单独指定目标用户名。）应用内会自动完成两跳：先登录跳板机，在跳板机上打开到目标 sshd 的转发通道，再从目标 sshd 会话把本机 `127.0.0.1:18790` 转发到目标服务器的 `127.0.0.1:8790`。链接会额外携带 `ssh_target_host / ssh_target_port / ssh_target_user`，粘贴后配置页的「目标服务器」字段自动填好。

> - 目标服务器 `authorized_keys` 中该受限密钥的 `permitopen` 会同时允许 `127.0.0.1:8790` 与 `--target` 的 `HOST:PORT`（v0.4 的单跳行会原地升级为组合行）。
> - 如果跳板机与目标服务器是同一台机器 / 同一个账号（如单端口映射到本机 sshd），目标服务器上的授权已自动生效，无需额外操作；如果跳板机是**另一台独立机器**，`ssh-pair` 会额外打印一条注释为 `podex-android-jump` 的跳板机专用受限公钥行，把它加入跳板机的 `~/.ssh/authorized_keys` 即可（只允许转发到目标 sshd，不能登录 shell）。

> - 配对链接内含只允许端口转发的专用私钥，请像密码一样保管、不要公开分享；应用把密钥与密码保存在私有 `SharedPreferences` 中。首次连接会记住 SSH 主机指纹（TOFU），后续指纹变化会拒绝连接。
> - 同一台服务器重复运行 `ssh-pair` 会复用同一密钥；不再需要 SSH 通道时，删除 `~/.ssh/authorized_keys` 中注释为 `podex-android` 的那一行即可收回密钥（该密钥供所有用此服务器 `ssh-pair` 链接配对过的手机共用，另可在设置页逐台撤销设备令牌）。
> - 手机需要能访问 `--gateway` 指定的地址；单跳 `ssh-pair` 链接需要 Podex Android v0.4.0 及以上，带 `--target` 的跳板机链接需要 v0.5.0 及以上。

> - 应用权限：`INTERNET`、`ACCESS_NETWORK_STATE`、`POST_NOTIFICATIONS`、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_REMOTE_MESSAGING`（后三项仅用于常驻后台连接与锁屏通知）；允许明文 `http://`（适合 Tailscale / 局域网 / SSH 隧道），公网访问请用 HTTPS。
> - 锁屏通知：Android v0.10.0+ 默认启用「原生锁屏通知」，在「设置 → 完成通知」可开关、授权并发送测试通知，无需安装 ntfy 等额外 App。首次启动会请求系统通知权限；应用通知栏会出现一条低优先级的「Podex 后台通知已开启」常驻通知，这是 Android 保持后台连接所必需的。若手机系统清理后台导致收不到通知，请在系统设置中允许 Podex 后台运行 / 关闭电池优化。旧版本 APK 仍可在设置页使用 ntfy 回退。
> - WebView 已适配文件选择器：v0.7.0 起按网页 `accept` 类型打开系统文档选择器（不限定类型时可选任意文件，支持图片与普通文件附件）；返回键优先走页面历史（对话 → 首页），在首页再按返回退出；服务器不可达时显示原生错误页，可「重试」或「更换服务器」。
> - USB 调试临时连接：`adb reverse tcp:8790 tcp:8790`，服务器地址填 `http://127.0.0.1:8790`。
> - 深链（`adb shell am start -a android.intent.action.VIEW -d "<链接>"`）：
>   - `podex://pair?url=http://127.0.0.1:8790&code=<配对码>` 预填地址和配对码并自动连接；
>   - `podex://setup?url=http://127.0.0.1:8790` 打开配置页并预填地址。

**自行构建**（JDK 17+，Android SDK Platform 35 + Build-Tools 35.0.0，无需 Android Studio）：

```bash
cd android
./gradlew assembleDebug     # 产物：app/build/outputs/apk/debug/app-debug.apk
```

应用纯 Java + Android Framework，仅引入 JSch（`com.github.mwiede:jsch`）用于可选的 SSH 通道；图标与启动图由 `python3 tools/make_android_icons.py` 生成。签名发布、JS Bridge 与工程结构见 [android/README.md](android/README.md)。

## 配置

配置文件默认为 `~/.config/podex/config.toml`（可用 `--config` 或 `PODEX_CONFIG` 指定），所有字段都可省略：

```toml
host = "127.0.0.1"          # 监听地址
port = 8790                 # 监听端口
# socket_path = "~/.codex/app-server-control/app-server-control.sock"
# state_dir = "~/.local/state/podex"
public_url = ""             # 对外访问地址，如 https://dex.example.com（通知/配对链接使用）
poll_interval = 10          # 后台完成状态轮询间隔（秒，最小 2）
approval_timeout = 300      # 审批请求超时（秒）
max_upload_bytes = 10485760 # 单个上传文件大小上限（字节）
notify_excerpt = 160        # 通知正文摘要长度（字符）
monitor_enabled = true      # 关闭后不再后台轮询线程完成状态，也就不会发出完成通知
```

同名环境变量 `PODEX_HOST`、`PODEX_PORT`、`PODEX_SOCKET`、`PODEX_STATE`、`PODEX_WEB_DIR`、`PODEX_PUBLIC_URL`、`PODEX_POLL_INTERVAL` 优先级高于配置文件；命令行参数优先级最高。旧版 `POCKETDEX_*` 环境变量仍可识别。

> `public_url` 留空时，通知点击后的跳转链接为相对路径（`/#/chat?id=…`），由浏览器按当前站点补全。

## 命令行

| 命令 | 说明 |
| --- | --- |
| `python3 -m podex serve` | 启动 HTTP/WebSocket 服务并托管内置 PWA；`--host`、`--port`、`--socket`、`--public-url`、`--poll-interval`、`--quiet` 可临时覆盖配置；启动横幅会打印手机访问地址。 |
| `python3 -m podex pair` | 生成一次性配对码（默认 600 秒，`--ttl` 可调，最大 1800），并自动推断手机可达地址，打印**手机访问地址**、**一键配对链接** `podex://pair?url=…&code=…` 与**网页配对链接** `http://…/#/pair?code=…`；`--url https://你的地址` 可指定对外地址。 |
| `python3 -m podex devices` | 列出已配对设备；`--revoke <DEVICE_ID>` 撤销某台设备。 |
| `python3 -m podex doctor` | 输出 JSON 自检报告：app-server 是否连通、状态目录设备/项目数、PWA 静态目录是否存在，以及监听地址与建议的手机访问地址（`access`）。 |
| `python3 -m podex --version` | 打印版本号。 |

## 通知

- **Android 原生锁屏通知（v0.10.0+）**：无需配置服务器，也无需安装额外 App。Android 应用在后台以前台服务保持一条事件 WebSocket 连接（SSH 场景自动复用内置 SSH 隧道并自动重连），收到任务完成 / 失败 / 中断事件后直接弹出系统通知，点击通知打开对应对话。设置页可开关、授予通知权限并发送测试通知；有任务完成时才会弹出高优先级提醒，平时仅保留一条低优先级常驻通知。有些手机系统（如 MIUI / HyperOS、ColorOS、OriginOS 等）默认限制后台，建议在系统设置中允许 Podex 后台运行。
- **Web Push**：服务端自动生成 VAPID 密钥（保存在状态目录）；在设置页点击「开启浏览器通知」订阅，可发送测试通知。iOS 需先「添加到主屏幕」；Android Chrome、桌面浏览器直接可用。
- **ntfy**：手机锁屏时的替代通道，支持自建或官方 ntfy.sh。在设置页填写服务器地址、Topic 和可选访问令牌即可保存并测试（Android v0.10.0+ 已默认改用原生锁屏通知，无需配置）。
- 无论是否开启推送，任务完成/失败/需要审批时都会通过应用内 WebSocket 实时更新状态。

## 安全设计

- **只监听本机**：默认 `127.0.0.1:8790`，由你决定如何对外暴露（VPN / 反代 / 隧道）。
- **配对与令牌**：配对码一次性、默认 10 分钟过期，配对尝试有频率限制；设备令牌只在配对响应中返回一次，服务端仅保存哈希；撤销立即生效。
- **签名能力 URL**：浏览器的 `<img>` 无法携带 `Authorization` 头，因此上传图片、普通文件资产与模型本地图片通过「不可猜测 ID + HMAC 签名」的 URL 访问，签名绑定资源与路径，不暴露服务器任意文件；普通文件资产固定以附件方式下载，不会被当作图片或脚本内联执行。
- **跨站防护**：写操作校验 `Origin`；页面下发严格 CSP（`script-src 'self'`，无内联脚本）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Permissions-Policy` 最小化；`/api/*` 响应 `Cache-Control: no-store`。
- **最小信任边界**：校验 app-server Unix socket 的路径与对端进程属主，不实现或默认拒绝未知的服务端请求。
- **数据留在自己的服务器**：状态全部在 `~/.local/state/podex`（`state.json` + `assets/`），不引入中心数据库；CLI 与服务通过文件锁安全共享状态。

## 工作原理

```text
Codex app-server（本机 Unix WebSocket）
        ↕
Podex 核心服务（Python / aiohttp，单用户）
        ├─ 配对鉴权 · 设备管理 · 签名资源 URL
        ├─ 核心桥接：项目 / 线程 / 轮次 / 审批 / 通知
        ├─ HTTP API + WebSocket 事件流（/api/ws）
        ├─ 通知：Web Push（VAPID）+ ntfy + Android 原生锁屏通知
        └─ 内置 PWA（无构建、原生 ES Modules + Service Worker）
        ↕  HTTPS / WebSocket
手机浏览器 / 添加到主屏幕的 PWA / Android 应用（WebView）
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
python3 tools/make_android_icons.py   # Android 启动图标与启动图

# 构建 Android 应用（JDK 17+ 与 Android SDK 35，产物在 android/app/build/outputs/apk/）
cd android && ./gradlew assembleDebug
```

项目结构：

```text
podex/                后端（config / store / auth / app_server / normalize / assets / bridge / notifications / web / cli）
web/                  PWA 前端（index.html、css、js 页面与组件、vendor、icons、manifest、sw.js）
android/              Android 应用（原生 Java WebView 壳 + 原生配置页，Gradle 工程）
tests/                测试与 Fake app-server / Fake Codex
scripts/              install.sh（systemd 安装脚本）、smoke.py（端到端冒烟）
contrib/              podex.service 模板
assets/               项目标志（README 首图）
docs/                 设计文档与界面截图
tools/                图标生成脚本（PWA 与 Android）
```

## 版本

| 版本 | 更新内容 |
| --- | --- |
| v0.11.0 | 品牌更名为 **Podex**（原 PocketDex）：界面、文档、APK、命令（`python3 -m podex`）、配置/状态目录（`~/.config/podex`、`~/.local/state/podex`）、systemd 服务 `podex.service`、深链 `podex://` 与仓库地址同步更新；服务端兼容旧配置/状态目录、旧环境变量、旧 `pocketdex://` 链接与旧版 WebSocket 协议，`install.sh` 自动迁移旧安装；Android 保留原 applicationId 与签名，支持直接覆盖升级并自动迁移服务器地址、SSH 隧道配置与通知开关；旧项目中的 `.pocketdex/uploads/` 附件仍可正常显示。 |
| v0.10.0 | Android 原生锁屏通知：新增前台服务 `NotificationService`（`remoteMessaging` 类型），在后台维持到服务器的原生 WebSocket（支持直连 WebSocket 与 wss，SSH 场景自动复用内置隧道并断线重连），监听 `notify` 事件并弹出高优先级系统通知，点击通知通过 `MainActivity` 的 `EXTRA_THREAD_ID` 直达对应对话 `#/chat?id=…`；通知渠道分为低优先级常驻后台通知与任务完成通知。Web 端把设备令牌同步给原生壳（`PodexAndroid.setAuthToken`），设置页新增「原生锁屏通知」开关、权限申请与测试通知按钮，Android 下隐藏 Web Push 与 ntfy 配置（旧版 APK 自动回退提示）。Android 13+ 自动申请 `POST_NOTIFICATIONS` 权限。需安装一次 v0.10.0 APK，之后界面仍随服务器自动更新。 |
| v0.9.0 | 首页新增当前模型卡片与 Codex 额度卡片：展示 5 小时 / 每周额度剩余百分比、进度条、重置时间、额外额度与可用重置次数，任务完成、账号事件、下拉刷新与定时静默刷新时自动更新；模型选择改为全设备持久化，首页与对话输入区共用同一选择并可恢复 Codex 默认模型。新增 `GET /api/account?refresh=1`：实时读取 `account/rateLimits/read` 与 `account/read`（不暴露邮箱），实时请求失败时回退读取 `~/.codex/sessions` 中最近一次 `token_count` 额度快照并标注更新时间；live 结果缓存 30 秒、回退结果缓存 60 秒，监听 `account/rateLimits/updated` / `account/updated` 推送 `account.updated` 事件。 |
| v0.8.0 | 首页展示跨项目最近对话（最多 10 条，含项目名与运行中状态）；移除项目会真正隐藏（保留对话与文件，重新添加目录恢复）；对话页支持永久删除对话（二次确认，`DELETE /api/threads/{tid}`）。性能与体验：流式回复期间仅做纯文本增量更新，完成后渲染 Markdown 并保持底部滚动；附件并发上传；项目/线程列表加 1.5 秒合并缓存与目录校验去重，目录选择器只解析前 200 个有效子目录，状态与资产签名读取不再深拷贝整份状态；支持 Git worktree / submodule 的 `.git/info/exclude` 隔离上传目录；修复中文标点紧邻 `**` 时粗体显示为字面星号的问题。PWA 静态资源改为 `no-cache` 协商缓存，Service Worker 升级时自动刷新旧版（≤ v0.7）缓存页面。 |
| v0.7.0 | 对齐桌面端 Codex 的输入区体验并控制性能开销：上传支持任意普通文件（最多 4 个，单个上限 10 MB），普通文件存入资产库后发送时复制到项目目录 `.podex/uploads/` 并以 `@` 路径随消息引用，图片仍走 `localImage`；聊天输入 `/` 打开快捷命令与技能菜单（`/model`、`/review`、`/compact`、`/mention` 及技能筛选），`@` 搜索并引用项目文件；`/model` 可切换模型与推理强度，`/review`、`/compact` 直接触发审查与上下文压缩；选中技能以结构化 `skill` input 发送。新增 `GET /api/files/search`、`GET /api/skills`、`GET /api/models`、`POST /api/threads/{tid}/review`、`POST /api/threads/{tid}/compact`；技能缓存 120 秒、模型缓存 300 秒、文件搜索限制 30 项，前端搜索防抖 160ms 并丢弃过期响应，模型列表限高滚动避免操作区被挤出屏幕。对话气泡与列表摘要会把附件引用块还原为干净的文件标签；Android 文件选择器按网页 `accept` 类型选择任意文件。 |
| v0.6.1 | 文件列表性能优化：服务端改用 `os.scandir`，只对排序后展示的前 500 项执行 `stat()`，普通条目跳过逐项 `resolve()`（仅符号链接解析并校验主目录边界）；实测 316 项目录耗时由约 29ms 降至 3ms，3000 项目录由约 186ms 降至 8ms。前端目录列表增加会话内缓存与后台静默刷新、返回目录时恢复滚动位置，长列表使用 `content-visibility` 降低渲染开销，手动刷新时按钮显示加载动画。Web 静态资源缓存版本更新为 `podex-v0.6.1`。 |
| v0.6.0 | 支持在应用内查看服务器文件：新增 `GET /api/files?path=` 目录列表与 `GET /api/files/read?path=` 文件读取接口（限用户主目录，Markdown 文件内相对图片自动改写为本地图片签名 URL）；首页右上角与项目页新增文件浏览器入口，可查看 Markdown、文本/代码（语法高亮）、图片，直接播放视频/音频，PDF 与其他二进制文件通过签名 `GET /api/local-file` 链接在系统浏览器中打开或下载。目录列表跳过隐藏文件并展示大小与修改时间。对话消息里的本地 Markdown 文档链接（绝对路径、相对项目目录或 `file://`）点击后直接在应用内打开，文档之间的相对链接按当前文件所在目录解析。Web 静态资源缓存版本同步更新。 |
| v0.5.2 | 优化对话加载与思考过程展示：打开对话时历史接口使用 `lite=1` 精简载荷，命令输出改为展开时按需获取（新增 `GET /api/threads/{tid}/items/{item_id}?turn_id=` 详情接口），折叠的命令/文件/工具卡片不再预先渲染正文，首屏批量挂载 DOM；API JSON 响应支持 gzip 压缩。同一轮内零散的思考条目合并成一张「思考过程 · N 步」折叠卡片，默认只显示步数，展开后按去重后的简洁步骤列表展示，不再直接展示原始推理正文。Web 静态资源缓存版本同步更新。 |
| v0.5.1 | 修复首页顶部「下拉刷新」指示器一直显示并旋转的问题：指示器默认隐藏，只有从顶部下拉时才出现，拉过阈值显示「松开刷新」，松手刷新时显示「刷新中…」，完成后隐藏；同时让首页加载返回可等待的 Promise，避免刷新指示器提前消失。Web 静态资源缓存版本同步更新，服务端更新后手机刷新/重开应用即可生效。 |
| v0.5.0 | 跳板机（ProxyJump 两跳）支持：`podex ssh-pair` 新增 `--target HOST:PORT` 与 `--target-user`；目标服务器 `authorized_keys` 中的受限公钥升级为组合 `permitopen`（Podex 端口 + 目标 sshd 地址），独立跳板机另打印一条只允许转发到目标 sshd 的 `podex-android-jump` 公钥行；配对链接追加 `ssh_target_host / ssh_target_port / ssh_target_user`。Android 应用内实现两跳 SSH 隧道：先登录跳板机并从跳板机打开到目标 sshd 的转发通道，再在目标会话上把本地 `127.0.0.1:18790` 转发到 `127.0.0.1:8790`；配置页 SSH 区块新增「目标服务器」主机 / 端口与用户名，粘贴链接自动填入，启动、重试与回前台自动重连。适用于与电脑 `~/.ssh/config` 相同、需要 `ProxyJump` 才能连到服务器 sshd 的场景。 |
| v0.4.0 | Android 内置 SSH 通道：新增 `podex ssh-pair --gateway host:port`，生成/复用专用受限 ECDSA 密钥（仅允许转发到 `127.0.0.1:8790`，不能登录 shell）、追加到 `authorized_keys` 并打印含 `ssh_host / ssh_port / ssh_user / ssh_key` 的一键配对链接；Android 配置页识别该链接后自动勾选「通过 SSH 通道连接」并填好网关、用户名与密钥（也支持手动填写网关与密码）；应用内用 JSch 建立 SSH 端口转发（本地 `127.0.0.1:18790` → 服务器 `127.0.0.1:8790`），启动、重试与回前台自动重连，首次连接以 TOFU 记住主机指纹。面向服务器在校园网 / 内网、只能经 SSH 网关访问的场景，手机无需 Termux 或额外中转。 |
| v0.3.0 | 让每个人各自部署的服务器直连更简单：`podex pair` 自动推断手机可达地址并打印手机访问地址、一键配对链接（`podex://pair?…`）与网页配对链接；`serve` 启动横幅与 `doctor` 增加手机访问地址；`install.sh --lan` 一键把监听地址设为 `0.0.0.0` 供同一 Wi-Fi/内网直连；Android 应用配置页「粘贴」支持识别上述配对链接并自动填好地址与配对码后直接连接。 |
| v0.2.0 | 新增 Android 应用 Podex for Android：原生配置页（服务器地址 + 配对码，先验证服务器可达再跳转）、WebView 承载服务器下发的 PWA、设置页「Android 应用」区段与「更换服务器」、`podex://pair` / `podex://setup` 深链、文件选择器与返回键适配、应用内引导使用 ntfy 推送；自适应启动图标与启动图；纯 Android Framework 实现，无第三方依赖。 |
| v0.1.0 | 初始发布：单用户配对与设备管理；项目与对话列表；对话流式输出、历史分页、中断与补充要求；Markdown / GFM 表格 / 代码块 / 图片渲染；图片上传与本地图片签名 URL；命令审批；Web Push 与 ntfy 通知；明暗主题；PWA 离线外壳与断线重连；systemd 用户服务安装脚本与端到端冒烟脚本。 |

## 后续计划

- 重新发送、复制整条回复、会话搜索与筛选。
- 通知免打扰、按事件类型开关。
- 可选的 QQ 适配器等额外入口（核心不再依赖 QQ）。
- Android 应用的系统级推送与分享入口。

## 许可证

[MIT](LICENSE)