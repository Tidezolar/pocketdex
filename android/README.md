# Podex for Android

Podex 的原生 Android 应用壳：首次启动是原生配置页（服务器地址 + 可选的一次性配对码），之后由 WebView 加载服务器下发的 Podex 界面，再次启动直接进入应用。界面与 PWA 同源，服务器升级后应用内自动同步；原生层只负责配置、启动与少量桥接。

- 应用 ID（applicationId）：`xyz.tidez.pocketdex`（为支持从 v0.10.0 及更早版本直接覆盖升级而保留；源码命名空间为 `xyz.tidez.podex`）
- 版本：与仓库根目录 `podex/__init__.py` 的 `VERSION` 保持一致（当前 0.11.0，versionCode 14）
- 系统要求：Android 8.0+（minSdk 26），targetSdk / compileSdk 35
- 权限：`INTERNET`、`ACCESS_NETWORK_STATE`、`POST_NOTIFICATIONS`、`FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_REMOTE_MESSAGING`（后三项用于原生锁屏通知）
- 依赖：仅 `com.github.mwiede:jsch`（SSH 通道，可选的服务器 SSH 转发）

## 使用

1. 在服务器上生成一次性配对码：`python3 -m podex pair`（默认 10 分钟内有效），并打印**手机访问地址**、**一键配对链接**（`podex://pair?url=…&code=…`）与**网页配对链接**（`http://<地址>/#/pair?code=…`）。若服务器只监听 `127.0.0.1`：同一 Wi-Fi/内网直连用 `./scripts/install.sh --lan` 让手机可访问服务器内网 IP，或改用 `--url` 指定公网 / Tailscale 地址。
2. 把「一键配对链接」复制到手机剪贴板，首次打开应用后在原生配置页点右上角「粘贴」：应用自动识别链接、填好**服务器地址**和**配对码**并直接连接。也可以手动填写**服务器地址**（如 `http://192.168.1.10:8790`、`https://dex.example.com`，可省略 `http://`）与**配对码**（可留空，进入应用后在配对页输入）；「粘贴」不识别为配对链接时按纯文本填入地址框。
3. 点「连接服务器」，应用请求 `GET /api/health` 验证服务器可达后进入应用；已填配对码时会自动打开应用内配对页并预填，默认设备名「Android 手机」，点「配对并连接」进入首页。
4. 之后打开应用直接进入主界面；在「设置 → Android 应用」可查看版本，或点「更换服务器」回到原生配置页（已预填当前地址）。

### SSH 通道（服务器在校园网 / 内网 / 跳板机后）

服务器只监听 `127.0.0.1:8790`、手机只能访问一个 SSH 网关时，用内置 SSH 隧道，无需在手机上安装 Termux 或 VPN：

1. 在服务器上运行 `python3 -m podex ssh-pair --gateway <host:port> --ssh-user <SSH 用户名>`。命令会生成/复用 `~/.local/state/podex/ssh/id_ecdsa`，向 `~/.ssh/authorized_keys` 追加一条受限公钥（`restrict,port-forwarding,permitopen="127.0.0.1:8790",command="/bin/false"`，不能登录 shell），并打印含 `ssh_host / ssh_port / ssh_user / ssh_key` 的一键配对链接。
2. 把整条链接复制到手机剪贴板，在配置页点「粘贴」：自动勾选「通过 SSH 通道连接」、填入网关地址/端口/用户名并载入专用密钥，随后应用在本机 `127.0.0.1:18790` 建立到服务器 `127.0.0.1:8790` 的端口转发，探测 `/api/health` 后进入配对页。
3. 不粘贴链接时也可手动勾选 SSH 模式并填写网关、端口、SSH 用户名与密码（服务器允许密码登录 SSH 时）；配对链接或密码二选一即可。
4. **跳板机（ProxyJump 两跳，v0.5.0+）**：目标 sshd 只能从跳板机访问时，在目标服务器上运行 `python3 -m podex ssh-pair --gateway <跳板机:端口> --target <目标sshd:端口> --ssh-user <用户名>`（必要时 `--target-user` 指定目标用户名）。链接额外携带 `ssh_target_host / ssh_target_port / ssh_target_user`，粘贴后配置页的「目标服务器」字段自动填入；应用先登录跳板机，再从跳板机打开到目标 sshd 的转发通道，最后在目标会话上把本机 `127.0.0.1:18790` 转发到目标服务器 `127.0.0.1:8790`。目标服务器的受限公钥行会升级为组合 `permitopen`（`127.0.0.1:8790` + 目标 sshd）；若跳板机是独立机器，把命令额外打印的 `podex-android-jump` 行加入跳板机 `~/.ssh/authorized_keys`。

说明：

- 隧道由 `SshTunnel` 使用 JSch 维护：启动、错误页重试、从后台回到前台且连接已断时自动重连；退出应用（Activity finishing）时在通知服务未运行时关闭隧道。
- 首次连接会记住 SSH 主机指纹（TOFU，SHA-256 存于私有 SharedPreferences），之后指纹变化会拒绝连接；清除应用数据可重置。
- 应用允许明文 `http://`，方便配合 Tailscale / 局域网 / SSH 隧道使用；公网访问请使用 HTTPS。
- **原生锁屏通知（v0.10.0+）**：无需 ntfy 等额外 App。`NotificationService` 以前台服务（`remoteMessaging`）在后台维持到服务器 `/api/ws` 的原生 WebSocket（SSH 场景自动复用内置隧道并断线重连），监听 `notify` 事件并在任务完成 / 失败 / 中断时弹出系统通知，点击通知直接进入对应对话（`EXTRA_THREAD_ID` → `#/chat?id=…`）。Web 端启动或登录时通过 `PodexAndroid.setAuthToken` 把设备令牌同步到原生私有存储；设置页「完成通知」提供开关、权限申请与测试通知。通知渠道分为低优先级常驻后台通知与高优先级任务完成通知；Android 13+ 首次启动会申请 `POST_NOTIFICATIONS`。若系统清理后台导致收不到通知，请在系统设置中允许 Podex 后台运行 / 关闭电池优化。
- WebView 已适配文件选择器：v0.7.0 起按网页 `accept` 类型打开系统文档选择器（不限定类型时可选任意文件），输入区可同时选择图片与普通文件附件；返回键优先走页面历史（对话 → 首页），在首页再按返回退出；服务器不可达时显示原生错误页，可重试或更换服务器。
- 深链：`podex://setup?url=…` 打开配置页并预填地址；`podex://pair?url=…&code=…` 预填地址和配对码并自动连接；带 `ssh_host / ssh_port / ssh_user / ssh_key` 的 `podex://pair?...` 会同时启用 SSH 通道，带 `ssh_target_host / ssh_target_port / ssh_target_user` 时启用跳板机两跳。旧版 `pocketdex://` 深链仍被兼容识别。
- 升级兼容（v0.11.0）：应用 ID 与签名不变；`ServerConfig` 首次读取时自动把旧 `pocketdex` SharedPreferences 中的服务器地址、SSH 配置与令牌迁移到 `podex`；通知渠道沿用原渠道 ID 以保留系统通知设置；新原生壳同时注入 `PodexAndroid` 与旧 `PocketDexAndroid` 桥接名、派发新旧事件名，以兼容升级瞬间可能残留的旧缓存页面。

## 工程结构

```text
android/
├── settings.gradle / build.gradle / gradle.properties
├── gradlew / gradlew.bat / gradle/wrapper/        Gradle Wrapper（8.11.1）
└── app/
    ├── build.gradle                               Android 应用模块（AGP 8.9.1）
    └── src/main/
        ├── AndroidManifest.xml
        ├── java/xyz/tidez/podex/
        │   ├── ServerConfig.java                  SharedPreferences 保存服务器地址、SSH 通道配置、令牌镜像与通知开关
        │   ├── SshTunnel.java                    内置 SSH 隧道（JSch 端口转发 / ProxyJump 两跳 + TOFU 主机指纹）
        │   ├── NotificationService.java          原生锁屏通知前台服务（后台事件 WebSocket + 系统通知）
        │   ├── SetupActivity.java                 原生配置页（桌面入口 + 深链入口）
        │   └── MainActivity.java                  WebView 容器 + JS Bridge（PodexAndroid）+ 通知点击路由
        └── res/
            ├── layout/                            原生配置页与 WebView 布局
            ├── drawable/ · drawable-nodpi/        按钮/卡片背景、启动图、通知栏小图标
            ├── mipmap-*/ · mipmap-anydpi-v26/     启动图标（传统 + 自适应）
            └── values*/ · values-night/ · values-v31/  颜色、字符串、主题（含深色与 Android 12+ 启动屏）
```

## 构建

要求 JDK 17+ 与 Android SDK（Platform 35、Build-Tools 35.0.0），无需 Android Studio：

```bash
cd android
./gradlew assembleDebug     # 产物：app/build/outputs/apk/debug/app-debug.apk
```

`android/local.properties`（`sdk.dir=...`）指向本机 SDK，已在 `.gitignore` 中，不要提交。

图标与启动图由根目录脚本生成（依赖 Pillow）：

```bash
python3 tools/make_android_icons.py
```

会重写 `res/mipmap-*` 下的启动图标和 `res/drawable-nodpi/splash_icon.png`。

### Release 签名

仓库默认不配置签名：`./gradlew assembleRelease` 产出未签名的 `app/build/outputs/apk/release/app-release-unsigned.apk`。自用可直接安装 debug 包，或以自建 keystore 用 `apksigner` 签名（keystore 与密码不要提交）：

```bash
keytool -genkeypair -keystore ~/.android/podex-release.jks \
  -alias podex -keyalg RSA -keysize 2048 -validity 10000
cd android && ./gradlew assembleRelease
"$ANDROID_HOME/build-tools/35.0.0/apksigner" sign \
  --ks ~/.android/podex-release.jks --ks-key-alias podex \
  --out Podex-0.11.0.apk app/build/outputs/apk/release/app-release-unsigned.apk
```

## JS Bridge

`MainActivity` 通过 `addJavascriptInterface` 注入 `window.PodexAndroid`（同时以旧名 `window.PocketDexAndroid` 注册同一对象，兼容旧缓存页面）：

| 方法 | 说明 |
| --- | --- |
| `isAndroidApp()` | 恒为 `true` |
| `getVersion()` | 应用 `versionName`（如 `0.11.0`） |
| `getServerUrl()` | 当前服务器地址 |
| `openServerSettings()` | 打开原生配置页（更换服务器） |
| `reload()` | 重新加载当前页面 |
| `openExternalUrl(url)` | 用系统浏览器打开 `http/https` 链接（用于 PDF/二进制文件「打开 / 下载」） |
| `setAuthToken(token)` | 同步设备令牌给原生通知服务（空字符串表示已退出） |
| `getNativeNotificationsEnabled()` / `setNativeNotificationsEnabled(enabled)` | 读取 / 修改原生锁屏通知开关 |
| `areNativeNotificationsPermitted()` / `requestNativeNotificationPermission()` | 查询 / 申请系统通知权限 |
| `testNativeNotification()` | 立即发送一条本地测试通知 |

PWA 设置页检测到该对象时会显示「Android 应用」区段；Android v0.10.0+ 同时显示「原生锁屏通知」卡片并隐藏 Web Push / ntfy 配置，旧版 APK 自动回退。其他页面与移动浏览器共用同一套代码。

## 许可

[MIT](../LICENSE)