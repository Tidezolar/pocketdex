<p align="center">
  <img src="assets/icon.png" width="112" alt="Podex">
</p>

<h1 align="center">Podex</h1>

<p align="center">A self-hosted, single-user mobile app for Codex on your own Linux server.</p>

<p align="center">
  English · <a href="README.md">简体中文</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-v0.11.0-2b2b2b">
  <img alt="python" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="android" src="https://img.shields.io/badge/android-8.0%2B-3ddc84">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

Podex is a single-user, self-hosted PWA that runs on your Linux server and talks directly to the **Codex app-server** already running there. Projects, threads, streaming replies, history, images and notifications are presented in a mobile-first, native-Codex-like interface. Everyone deploys their own instance with their own server and Codex account: no shared backend, no shared workspace.

A native Android shell, **Podex for Android** (`android/`), is included too: a native setup screen plus a WebView that hosts the UI served by your server.

---

## Features

- **Single-user pairing**: `podex pair` prints a one-time pairing code; enter it on the phone to bind the device. Every device has its own access token and can be revoked from Settings or the CLI.
- **Projects & threads**: the home page lists recent conversations across projects (up to 10, with project name, preview and running state) plus the project list; add project directories from the built-in server directory picker. Removing a project only hides it from the home page — its threads and files stay on the server and adding the directory again restores it. The chat overflow menu can rename, open the project, or permanently delete a thread after confirmation.
- **Native chat experience**: breadcrumb (`project › thread title`) and run status at the top, message stream in the middle, fixed composer at the bottom.
- **Streaming output**: incremental text, reasoning summaries, command runs, file changes and web searches arrive over WebSocket; states such as running / completed / failed / interrupted are clearly labelled. While streaming, deltas are rendered as lightweight plain text and Markdown is applied once on completion, keeping long replies smooth.
- **Interrupt & steer**: stop a running turn with one tap, or keep typing in the composer to steer the current turn (`turn/steer`).
- **History paging**: long threads load the latest turns first and fetch earlier ones on scroll, preserving original Markdown.
- **Native rendering**: Markdown, GFM tables (horizontal scroll), syntax-highlighted code blocks with copy, quotes, task lists, links and inline images (tap to preview). Local Markdown document links in chat (absolute paths, paths relative to the project directory, or `file://`) open directly inside the app; relative links and images between documents work as well.
- **Server file browser**: open it from the folder button on the home page or the “文件” (Files) button on a project page (restricted to the current user's home directory, dotfiles hidden by default). Browse directories and preview Markdown, text/code (with syntax highlighting) and images, and play video/audio inline; PDF and other binary files offer an “打开 / 下载” (Open / Download) action that hands off to the system browser in the Android app. Sizes and modification times are shown, and the file viewer can jump to its containing directory.
- **Attachments**: attach up to 8 images and up to 4 arbitrary files (10&nbsp;MB per file) from the composer. Files are uploaded to the asset store, copied into `.podex/uploads/` in the project directory when sent, referenced in the message as `@.podex/uploads/…`, and shown as clean file chips in the conversation bubble. Locally generated images are embedded in place through signed capability URLs.
- **Composer menus (v0.7.0)**: type `/` for quick commands and skills, including `/model` (switch model and reasoning effort), `/review`, `/compact`, `/mention` (same as `@`) and skill filtering/selection; type `@` to search and reference files in the current project. Menus work with keyboard Up/Down, Enter, Tab, Esc and touch; file search is debounced at 160&nbsp;ms and limited to 30 results, skills and models are cached on the server, the skills list loads lazily per project, and stale search responses are discarded to keep typing responsive.
- **Quota & model switching (v0.9.0)**: the top of the home page shows the current model card and a Codex quota card with 5-hour / weekly remaining percentages, progress bars, reset times and available rate-limit resets. Quota refreshes on turn completion, account events, pull-to-refresh and a silent timer; when the live quota request fails it falls back to the latest local Codex session snapshot and marks how old it is. The selected model and reasoning effort persist on the device and are shared by the home page and the chat composer's model pill or `/model` picker; changes apply to the next new turn and can be reset to the Codex default in one tap.
- **Command approvals**: approval requests from Codex appear as a bottom sheet with the command and reason; allow or decline directly.
- **Completion notifications**: Web Push (VAPID, no third-party service), ntfy and native Android lockscreen notifications. The Android app needs no extra app such as ntfy: completion, failure and interruption events pop up a system notification directly. On iOS, Web Push requires adding the PWA to the Home Screen first.
- **Appearance & settings**: follow system / light / dark themes; server status, paired devices and notification settings live on one page.
- **PWA**: install to the home screen; a Service Worker caches the app shell, static assets revalidate with `no-cache`, and pages running an older cached shell (≤ v0.7) reload automatically after an upgrade; the UI reconnects automatically with a banner if the connection drops.
- **Android app**: a native shell under `android/` (Android 8.0+): the first launch shows a native setup screen for the server URL and pairing code (the code may be left blank to pair inside the app); afterwards a WebView hosts the UI served by your server and later launches go straight into the app. Settings offers “更换服务器” (Change server) and `podex://pair` / `podex://setup` deep links work; **built-in SSH tunnel**: when the server sits behind a campus network / jump host, `podex ssh-pair` prints a pair link that makes the app forward a local port over SSH automatically (for a jump-host / ProxyJump setup, pass `--target host:port` so the app performs both SSH hops internally); **native lockscreen notifications (v0.10.0)**: a foreground service keeps the event WebSocket alive in the background (reusing the built-in SSH tunnel when enabled), listens for completion/failure/interruption events and posts a system notification; tapping it opens the matching conversation, with no extra app required.

## Screenshots

| Home · projects | Chat (light) |
| --- | --- |
| ![Home](docs/screenshots/home.png) | ![Chat](docs/screenshots/chat.png) |

| Chat (dark) | New chat |
| --- | --- |
| ![Dark chat](docs/screenshots/chat-dark.png) | ![New chat](docs/screenshots/new-chat.png) |

> Screenshots show synthetic data from a demo instance, not a real conversation.

Android app (captured on an Android 15 emulator; see “Android app” below):

| Native setup screen | In-app pairing |
| --- | --- |
| ![Android setup](docs/screenshots/android-setup.png) | ![Android pair](docs/screenshots/android-pair.png) |

| Settings · Android section | Chat (streamed reply) |
| --- | --- |
| ![Android settings](docs/screenshots/android-settings.png) | ![Android chat](docs/screenshots/android-chat.png) |

> The one-time pairing code shown in the Android screenshots was used for testing only and has expired.

v0.5.0 adds jump-host (ProxyJump, two-hop) support: the setup screen's SSH section gains a “目标服务器” (target server) field, and the app first logs into the jump host, then forwards through it to the target sshd.

| Setup screen · jump-host target server |
| --- |
| ![Android jump-host setup](docs/screenshots/android-ssh-jump.png) |

v0.7.0 composer menus, captured on the MuMu emulator:

| `/` commands and skills | `/model` model & effort | `@` project file search |
| --- | --- | --- |
| ![Slash menu](docs/screenshots/composer-slash.png) | ![Model picker](docs/screenshots/composer-model.png) | ![File search](docs/screenshots/composer-at.png) |

## Quick start

**Requirements**: Linux, Python 3.11+, [`aiohttp`](https://docs.aiohttp.org/) and [`cryptography`](https://cryptography.io/), plus a logged-in Codex app-server on the same machine (default socket: `~/.codex/app-server-control/app-server-control.sock`). Podex only connects to an existing app-server; it never starts or replaces one.

```bash
git clone https://github.com/Tidezolar/podex.git
cd podex

# 1. Install dependencies (pick one)
python3 -m pip install --user aiohttp cryptography
# or: python3 -m venv .venv && .venv/bin/pip install aiohttp cryptography

# 2. First run (listens on 127.0.0.1:8790 by default)
python3 -m podex serve
# Once it works, Ctrl-C and switch to the resident user service:
./scripts/install.sh            # writes config, installs and starts podex.service (systemd --user)
# Want phones on the same Wi-Fi / LAN to connect directly? ./scripts/install.sh --lan (sets host to 0.0.0.0)
python3 -m podex doctor     # self-check: app-server connection, state dir, static assets, phone URL

# 3. Create a one-time pairing code (valid for 10 minutes); also prints the phone URL and a one-tap pair link
python3 -m podex pair
```

Open Podex in a browser or the Android app (see below), enter the **pairing code** (or paste the one-tap pair link) and you are in.

### Upgrading from PocketDex

- **Server**: after pulling the new code use `python3 -m podex ...`; `./scripts/install.sh` automatically migrates `~/.config/pocketdex` and `~/.local/state/pocketdex` to the `podex` paths and stops the old `pocketdex.service`. When running manually, the old config directory, state directory and `POCKETDEX_*` environment variables are still read as fallbacks, so existing paired devices and tokens keep working.
- **Android**: simply install `Podex-0.11.0.apk` over the old app (the original applicationId and signing key are kept; server URL, SSH tunnel settings and notification preferences migrate automatically). Legacy `pocketdex://` pair links are still recognised.
- Attachments uploaded by older versions to `.pocketdex/uploads/` keep rendering normally; new uploads go to `.podex/uploads/`.

### Reaching it from your phone

Everyone runs their own server and the phone connects to it directly — no relay service is involved. The service binds `127.0.0.1:8790` by default; pick whichever fits your network to make it reachable from your phone:

| Option | How |
| --- | --- |
| **Same Wi-Fi / LAN** | Run `./scripts/install.sh --lan` (or set `host = "0.0.0.0"` in `config.toml`) and restart the service; open `http://<server LAN IP>:8790`. `podex pair` detects and prints this address automatically. |
| **Public IP / domain** | Set `host = "0.0.0.0"` and `public_url = "https://dex.example.com"` in `config.toml`; always put HTTPS in front for public exposure. |
| **Tailscale (recommended)** | Join the server and phone to the same tailnet; either set `host = "0.0.0.0"` or proxy the local port with `tailscale serve`, then open `http://<tailscale-ip>:8790` or the HTTPS name Tailscale assigns. |
| **nginx + HTTPS** | Reverse-proxy to `127.0.0.1:8790` with HTTPS enabled (required for Web Push). Forward `/` and `/api/ws` (WebSocket); no extra CSRF setup is needed. |
| **SSH tunnel (temporary)** | `ssh -N -L 8790:127.0.0.1:8790 <server>` and open `http://127.0.0.1:8790` on your computer. |
| **SSH tunnel (campus network / jump host, built into the Android app)** | When the server has no public address and only an SSH gateway is reachable, or the target sshd is only reachable through a jump host: run `python3 -m podex ssh-pair --gateway <gateway-or-jump-host:port> --target <target-sshd:port>` on the server (omit `--target` for a single hop), copy the one-tap pair link to your phone and tap “粘贴” (Paste) on the Podex Android setup screen. The app opens an SSH port forward with a dedicated restricted key — for two hops it logs into the jump host first and forwards through it to the target sshd. No Termux, VPN or extra relay needed. |

> Tailscale, LAN direct access or an HTTPS domain is recommended for phones; if you expose it publicly, always put HTTPS in front. On iOS, Web Push only works over HTTPS after adding the PWA to the Home Screen. If the server is only reachable through an SSH gateway (e.g. a campus-network machine), use the Android app's built-in SSH tunnel.

## Android app

Besides installing the PWA to your home screen, you can install the native Android app **Podex for Android** (application ID kept as `xyz.tidez.pocketdex` for in-place upgrades, source namespace `xyz.tidez.podex`, Android 8.0+). The app only provides a native setup screen (server URL + pairing code) and a WebView hosting the UI served by your server; the chat UI is the same PWA code, so it updates with the server without reinstalling the APK.

1. Download the APK from [Releases](https://github.com/Tidezolar/podex/releases) (`Podex-0.11.0.apk`) and install it (allow installing from unknown sources on first install). Native lockscreen notifications require Android app v0.10.0 or newer (v0.11.0 recommended; a one-time APK update, the UI still updates with the server afterwards).
2. On the server run `python3 -m podex pair`: it creates a one-time pairing code (valid for 10 minutes) and prints the **phone URL**, a **one-tap pair link** (`podex://pair?url=…&code=…`) and a browser pair link (`http://<host>/#/pair?code=…`). If it only says the server is listening on 127.0.0.1, run `./scripts/install.sh --lan` to make it reachable on your network (or pass `--url` with your public/Tailscale address).
3. Copy the one-tap pair link to your phone clipboard, open **Podex** and tap “粘贴” (Paste): the app recognises the link, fills in the server URL and pairing code and connects straight away. Or fill the fields manually: **server URL** (e.g. `http://192.168.1.10:8790`, `https://dex.example.com`; `http://` may be omitted) and **pairing code** (optional — leave it blank to enter it on the in-app pair page), then tap “连接服务器” (Connect).
4. The app probes `GET /api/health` to confirm the server is reachable, then enters the app: if a pairing code was given it is pre-filled on the in-app pair page with the default device name “Android 手机” (editable); tap “配对并连接” (Pair & connect) to reach the home screen. Later launches go straight into the app; to switch servers use *Settings → Android 应用 → 更换服务器* (pre-filled with the current address).

**Server behind a campus network / jump host (SSH gateway only)**: keep the server bound to `127.0.0.1` and run on the server:

```bash
python3 -m podex ssh-pair --gateway 192.144.128.48:33167 --ssh-user <your-ssh-user>
```

(`--gateway` is the SSH entry your phone can reach; omit `:port` for port 22. `--local-port` defaults to `18790`.) The command:

- generates (or reuses) a dedicated ECDSA key at `~/.local/state/podex/ssh/id_ecdsa` and appends a restricted public key to `~/.ssh/authorized_keys`: `restrict,port-forwarding,permitopen="127.0.0.1:8790",command="/bin/false"` — forwarding only to the Podex port, no shell access;
- creates a one-time pairing code and a **one-tap pair link carrying the SSH settings** (`podex://pair?url=…&code=…&ssh_host=…&ssh_port=…&ssh_user=…&ssh_key=…`).

Copy the whole link to the phone clipboard and tap “粘贴” on the Podex setup screen: the app ticks “通过 SSH 通道连接” (Connect via SSH tunnel), fills in the gateway, port and user, loads the dedicated key, forwards local `127.0.0.1:18790` to the server's `127.0.0.1:8790`, probes `/api/health` and opens the in-app pair page. Every later launch and return from the background reconnects the tunnel automatically.

Without a pair link you can tick the SSH option manually and enter the gateway, port, SSH user and password (when the server allows SSH password login).

**Behind a jump host (ProxyJump, two SSH hops)**: if the phone can only reach a jump host and the target server's sshd is only reachable from that jump host (just like `ProxyJump` in a desktop `~/.ssh/config`), run `ssh-pair` on the target server with `--target`:

```bash
python3 -m podex ssh-pair \
  --gateway 192.144.128.48:33167 \
  --target 183.174.228.167:5102 \
  --ssh-user <your-ssh-user>
```

(`--gateway` is the jump host the phone can reach; `--target` is the sshd of the server actually running Podex; `--ssh-user` applies to both hops, and `--target-user` overrides the user on the target when they differ.) Internally the app performs both hops: it logs into the jump host, opens a forwarding channel from the jump host to the target sshd, then forwards local `127.0.0.1:18790` on that target session to the target server's `127.0.0.1:8790`. The link additionally carries `ssh_target_host / ssh_target_port / ssh_target_user`, and pasting it fills the “目标服务器” fields on the setup screen automatically.

> - On the target server, the restricted key's `permitopen` is extended in place to allow both `127.0.0.1:8790` and the `--target` `HOST:PORT` (an existing v0.4 single-hop line is upgraded to the combined line).
> - If the jump host and the target server are the same machine / same account (e.g. a single port mapping to the local sshd), the target's `authorized_keys` entry is all that is needed. If the jump host is a **separate machine**, `ssh-pair` also prints a jump-host-only restricted key line commented `podex-android-jump`; add it to the jump host's `~/.ssh/authorized_keys` (it can only forward to the target sshd, with no shell access).

> - The pair link contains a port-forwarding-only private key; treat it like a password and do not share it. The app keeps it in private `SharedPreferences`. The first connection remembers the SSH host fingerprint (TOFU) and rejects later changes.
> - Re-running `ssh-pair` on the same server reuses the key; to revoke SSH access entirely, delete the `podex-android` line from `~/.ssh/authorized_keys` (the key is shared by every phone paired with a `ssh-pair` link from this server; individual device tokens can still be revoked in Settings).
> - The phone must be able to reach `--gateway`; single-hop `ssh-pair` links require Podex for Android v0.4.0 or newer, and jump-host links with `--target` require v0.5.0 or newer.

> - Permissions: `INTERNET`, `ACCESS_NETWORK_STATE`, `POST_NOTIFICATIONS`, `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_REMOTE_MESSAGING` (the last three are only for the background connection and lockscreen notifications); cleartext `http://` is allowed (for Tailscale / LAN / SSH tunnels) — use HTTPS when exposed publicly.
> - Lockscreen notifications: Android v0.10.0+ enables native lockscreen notifications by default; toggle, grant permission and send a test notification under *Settings → 完成通知*. No ntfy app is needed. On first launch the app requests notification permission, and a low-priority ongoing “Podex 后台通知已开启” notification stays in the notification shade (required by Android to keep the background connection alive). If your phone's battery manager kills background apps and notifications stop arriving, allow Podex to run in the background / disable battery optimization in system settings. Older APKs still fall back to ntfy in Settings.
> - The WebView handles file choosers: since v0.7.0 it opens the system document picker based on the page's `accept` types (any file when no type is specified), so both images and ordinary files can be attached; the Back button follows page history first (chat → home) and exits only from the home screen; if the server is unreachable a native error screen offers Retry or Change server.
> - For temporary USB debugging: `adb reverse tcp:8790 tcp:8790` and use `http://127.0.0.1:8790` as the server URL.
> - Deep links (`adb shell am start -a android.intent.action.VIEW -d "<link>"`):
>   - `podex://pair?url=http://127.0.0.1:8790&code=<pair-code>` pre-fills the URL and code and connects automatically;
>   - `podex://setup?url=http://127.0.0.1:8790` opens the setup screen pre-filled with the URL.

**Build it yourself** (JDK 17+, Android SDK Platform 35 + Build-Tools 35.0.0, no Android Studio needed):

```bash
cd android
./gradlew assembleDebug     # output: app/build/outputs/apk/debug/app-debug.apk
```

The app is plain Java on the Android Framework; the only third-party dependency is JSch (`com.github.mwiede:jsch`) for the optional SSH tunnel. Icons and splash art are generated by `python3 tools/make_android_icons.py`. See [android/README.md](android/README.md) for release signing, the JS bridge and the project layout.

## Configuration

The config file defaults to `~/.config/podex/config.toml` (override with `--config` or `PODEX_CONFIG`). Every field is optional:

```toml
host = "127.0.0.1"          # bind address
port = 8790                 # bind port
# socket_path = "~/.codex/app-server-control/app-server-control.sock"
# state_dir = "~/.local/state/podex"
public_url = ""             # public URL, e.g. https://dex.example.com (used in notification/pair links)
poll_interval = 10          # background completion polling interval in seconds (min 2)
approval_timeout = 300      # approval request timeout in seconds
max_upload_bytes = 10485760 # max upload size per file, bytes
notify_excerpt = 160        # notification excerpt length, chars
monitor_enabled = true      # set false to disable background completion polling and notifications
```

Environment variables `PODEX_HOST`, `PODEX_PORT`, `PODEX_SOCKET`, `PODEX_STATE`, `PODEX_WEB_DIR`, `PODEX_PUBLIC_URL` and `PODEX_POLL_INTERVAL` override the file; CLI flags override both. Legacy `POCKETDEX_*` environment variables are still honoured.

> When `public_url` is empty, notification links are relative (`/#/chat?id=…`) and resolved against the current origin by the browser.

## CLI

| Command | Description |
| --- | --- |
| `python3 -m podex serve` | Start the HTTP/WebSocket service and serve the bundled PWA. `--host`, `--port`, `--socket`, `--public-url`, `--poll-interval`, `--quiet` override config; the startup banner prints the phone URL. |
| `python3 -m podex pair` | Create a one-time pairing code (600 s by default, `--ttl` up to 1800), infer a phone-reachable address, and print the **phone URL**, a **one-tap pair link** `podex://pair?url=…&code=…` and a **browser pair link** `http://…/#/pair?code=…`; `--url https://your-host` overrides the address. |
| `python3 -m podex devices` | List paired devices; `--revoke <DEVICE_ID>` revokes one. |
| `python3 -m podex doctor` | Print a JSON self-check: app-server connectivity, devices/projects in state, PWA directory, plus the bind address and suggested phone URLs (`access`). |
| `python3 -m podex --version` | Print the version. |

## Notifications

- **Native Android lockscreen notifications (v0.10.0+)**: no server configuration and no extra app. The Android app keeps a background event WebSocket through a foreground service (reusing the built-in SSH tunnel when enabled and reconnecting automatically), and posts a system notification when a turn completes, fails or is interrupted; tapping it opens the matching conversation. Settings lets you toggle it, grant notification permission and send a test notification. Only completed/failed/interrupted turns post a high-priority alert; otherwise just a low-priority ongoing notification stays. Some phones (MIUI / HyperOS, ColorOS, OriginOS, etc.) restrict background apps by default — allow Podex to run in the background.
- **Web Push**: the server generates a VAPID key pair (stored in the state directory). Tap “Enable browser notifications” in Settings to subscribe and send a test notification. iOS requires adding the PWA to the Home Screen; Android Chrome and desktop browsers work directly.
- **ntfy**: alternative channel for a locked phone screen; works with ntfy.sh or a self-hosted server. Fill in server URL, topic and an optional access token in Settings, save and test (Android v0.10.0+ uses native lockscreen notifications instead, so no setup is needed).
- In-app notifications always flow over the WebSocket regardless of these channels.

## Security

- **Loopback by default**: `127.0.0.1:8790`; exposing it is your deliberate choice (VPN / reverse proxy / tunnel).
- **Pairing & tokens**: pairing codes are single-use, expire after 10 minutes by default, and pairing attempts are rate-limited. Device tokens are returned once at pairing and stored only as hashes; revocation takes effect immediately.
- **Signed capability URLs**: browser `<img>` requests cannot carry an `Authorization` header, so uploaded images, ordinary file assets and generated images are served via unguessable IDs plus an HMAC signature bound to the asset and path — no arbitrary file access. Ordinary file assets are always served as downloads and never inlined as images or scripts.
- **Cross-site protection**: write requests check `Origin`; pages ship a strict CSP (`script-src 'self'`, no inline scripts), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, a minimal `Permissions-Policy`, and `/api/*` responses use `Cache-Control: no-store`.
- **Minimal trust boundary**: verifies the owner of the app-server Unix socket and fails closed for unknown server-initiated requests.
- **Your data stays on your server**: everything lives in `~/.local/state/podex` (`state.json` and `assets/`); no central database. The CLI and service share state safely through file locks.

## How it works

```text
Codex app-server (local Unix WebSocket)
        ↕
Podex core service (Python / aiohttp, single user)
        ├─ pairing auth · device management · signed asset URLs
        ├─ core bridge: projects / threads / turns / approvals / notifications
        ├─ HTTP API + WebSocket event stream (/api/ws)
        ├─ notifications: Web Push (VAPID) + ntfy
        └─ bundled PWA (no build step, native ES modules + Service Worker)
        ↕  HTTPS / WebSocket
phone browser / installed PWA / Android app (WebView)
```

See [docs/design.md](docs/design.md) (Chinese) for the data model, API list, event formats, deployment and testing details.

## Development & testing

```bash
# Unit / integration tests (no real Codex needed; uses the bundled FakeAppServer + FakeCodex)
python3 -m unittest discover -s tests -t .

# End-to-end smoke test against a running instance (creates a temporary device and logs it out)
python3 scripts/smoke.py --code <pair-code>
python3 scripts/smoke.py --code <pair-code> --message "只回复：pong" --cwd ~/workspace
python3 scripts/smoke.py --code <pair-code> --message "..." --interrupt-message "..."

# Regenerate icons (needs Pillow and rsvg-convert)
python3 tools/make_icons.py
python3 tools/make_android_icons.py   # Android launcher icon and splash icon

# Build the Android app (JDK 17+ and Android SDK 35; output under android/app/build/outputs/apk/)
cd android && ./gradlew assembleDebug
```

Layout:

```text
podex/                  backend (config / store / auth / app_server / normalize / assets / bridge / notifications / web / cli)
web/                  PWA frontend (index.html, css, js pages/components, vendor, icons, manifest, sw.js)
android/              Android app (native Java WebView shell + setup screen, Gradle project)
tests/                tests plus Fake app-server / Fake Codex
scripts/              install.sh (systemd installer), smoke.py (end-to-end smoke)
contrib/              podex.service template
assets/               project logo (README hero)
docs/                 design notes and UI screenshots
tools/                icon generators (PWA and Android)
```

## Versions

| Version | Changes |
| --- | --- |
| v0.11.0 | Renamed **PocketDex** to **Podex**: UI, docs, APK, CLI (`python3 -m podex`), config/state directories (`~/.config/podex`, `~/.local/state/podex`), systemd service `podex.service`, `podex://` deep links and repository URL updated together. The server keeps compatibility with old config/state directories, old environment variables, `pocketdex://` links and the previous WebSocket subprotocol; `install.sh` migrates existing installs automatically. Android keeps the original applicationId and signing key so it upgrades in place and migrates server URL, SSH tunnel settings and notification preferences; `.pocketdex/uploads/` attachments in existing projects still render. |
| v0.10.0 | Native Android lockscreen notifications: new `NotificationService` foreground service (`remoteMessaging` type) keeps a native WebSocket to the server alive in the background (plain WebSocket and wss, reusing the built-in SSH tunnel with auto-reconnect when enabled), listens for `notify` events and posts a high-priority system notification; tapping it opens the matching conversation (`#/chat?id=…`) through `MainActivity`'s `EXTRA_THREAD_ID`. Separate low-priority ongoing and high-priority completion channels. The web app mirrors the device token into the shell (`PodexAndroid.setAuthToken`); Settings adds a native lockscreen notification switch, permission request and test button, hiding Web Push and ntfy setup on Android (older APKs fall back with an update hint). Android 13+ requests `POST_NOTIFICATIONS` at runtime. Requires a one-time v0.10.0 APK install; the UI still updates with the server afterwards. |
| v0.9.0 | New home dashboard cards for the current model and Codex quota: 5-hour / weekly remaining percentage, progress bars, reset times, extra credits and available resets, refreshed on turn completion, account events, pull-to-refresh and a silent timer. Model selection is now persisted on the device and shared between the home page and the chat composer, with one-tap reset to the Codex default. New `GET /api/account?refresh=1`: reads `account/rateLimits/read` and `account/read` live (without exposing the email) and falls back to the latest `token_count` quota snapshot under `~/.codex/sessions`, marking its update time; live results are cached for 30&nbsp;s and fallback results for 60&nbsp;s, and `account/rateLimits/updated` / `account/updated` notifications publish an `account.updated` event. |
| v0.8.0 | Home now shows recent conversations across projects (up to 10, with project name and running state). Removing a project really hides it while keeping its threads and files; adding the directory again restores it. Threads can be permanently deleted from the chat overflow menu after confirmation (`DELETE /api/threads/{tid}`). Performance and polish: streaming replies update as lightweight plain text and render Markdown once on completion, staying pinned to the bottom; attachments upload concurrently; project/thread catalog gets a 1.5&nbsp;s coalescing cache, per-request directory resolution dedupe, directory picker stops after 200 valid entries, and read-only state/asset signing avoids deep-copying the whole state; uploads are excluded via `.git/info/exclude` in Git worktrees and submodules too. Fixed Chinese bold text such as `**注意：**不要…` rendering as literal asterisks. Static assets revalidate with `no-cache`, and the Service Worker reloads pages still on a ≤ v0.7 cached shell. |
| v0.7.0 | Desktop-Codex parity for the composer, with performance kept in check: any ordinary file can be uploaded (up to 4, 10&nbsp;MB each), stored as an asset, copied into `.podex/uploads/` of the project directory when sent, referenced as an `@` path in the message and shown as a clean file chip; images still use `localImage`. Typing `/` opens quick commands and skills (`/model`, `/review`, `/compact`, `/mention` and skill filtering); `@` searches and references project files; `/model` switches model and reasoning effort; `/review` and `/compact` trigger review and context compaction; selected skills are sent as structured `skill` input items. New APIs: `GET /api/files/search`, `GET /api/skills`, `GET /api/models`, `POST /api/threads/{tid}/review`, `POST /api/threads/{tid}/compact`. Skills cache for 120&nbsp;s, models for 300&nbsp;s, file search returns at most 30 results; the composer debounces search by 160&nbsp;ms and drops stale responses; the model list scrolls within a capped height so effort and action buttons stay visible. Conversation bubbles and thread previews render attachments without the internal upload marker; the Android file chooser uses the page's `accept` types so any file can be picked. |
| v0.6.1 | Faster file listings: the server now uses `os.scandir`, `stat()`s only the first 500 entries after sorting, and skips per-entry `resolve()` for regular files (symlinks are still resolved and checked against the home directory). Measured on a 316-entry directory: ~29 ms → ~3 ms; on a 3000-entry directory: ~186 ms → ~8 ms. The front end caches directory listings for the session with silent background refresh, restores scroll positions when returning to a directory, uses `content-visibility` for long lists, and animates the refresh button while loading. Web asset cache version is bumped to `podex-v0.6.1`. |
| v0.6.0 | View server files inside the app: new `GET /api/files?path=` directory listing and `GET /api/files/read?path=` file reader (restricted to the user's home directory; relative images in Markdown files are rewritten to signed local-image URLs). File browser entries on the home page and project page let you browse directories and preview Markdown, text/code (syntax highlighted) and images, play video/audio inline, and open or download PDF and other binary files in the system browser through signed `GET /api/local-file` links. Listings skip hidden files and show sizes and modification times. Local Markdown document links in chat (absolute paths, paths relative to the project directory, or `file://`) open in the in-app viewer, and relative links between documents resolve from the current file's directory. Web asset cache version is bumped. |
| v0.5.2 | Faster conversation loading and a more compact reasoning view: history requests from the chat page use `lite=1`, command output is fetched on demand when a command card is expanded (new `GET /api/threads/{tid}/items/{item_id}?turn_id=` detail endpoint), collapsed command/file/tool cards render no body up front, and the initial block list is mounted in one DOM batch; API JSON responses are gzip-compressed. Scattered reasoning entries within a turn are merged into one collapsed “思考过程 · N 步” card that only shows the step count by default and a deduplicated clean step list when expanded, instead of dumping raw reasoning text. The web asset cache version is bumped. |
| v0.5.1 | Fixed the home screen's “下拉刷新” (pull-to-refresh) indicator being permanently visible and spinning: the indicator is hidden by default and only appears while pulling down from the top; dragging past the threshold shows “松开刷新”, releasing shows “刷新中…” while refreshing, and it hides when done. Home loading now returns an awaitable Promise so the refresh indicator stays until loading completes. The web asset cache version is bumped, so the fix takes effect after the server is updated and the phone reloads or reopens the app. |
| v0.5.0 | Jump-host (ProxyJump two-hop) support: `podex ssh-pair` gains `--target HOST:PORT` and `--target-user`; the target server's restricted authorized key becomes a combined `permitopen` (Podex port + target sshd address), and a separate jump host gets a printed `podex-android-jump` key line that can only forward to the target sshd; the pair link carries `ssh_target_host / ssh_target_port / ssh_target_user`. The Android app implements a two-hop SSH tunnel: log into the jump host, open a forwarding channel from it to the target sshd, then forward local `127.0.0.1:18790` on the target session to `127.0.0.1:8790`; the setup screen's SSH section adds “目标服务器” host/port and user fields filled automatically from the pasted link, and reconnects on launch, retry and resume. Fits setups that need `ProxyJump` like a desktop `~/.ssh/config` to reach the server sshd. |
| v0.4.0 | Built-in SSH tunnel in the Android app: new `podex ssh-pair --gateway host:port` generates/reuses a dedicated restricted ECDSA key (forwarding to `127.0.0.1:8790` only, no shell), appends it to `authorized_keys` and prints a one-tap pair link carrying `ssh_host / ssh_port / ssh_user / ssh_key`; the Android setup screen recognises that link (ticks “Connect via SSH tunnel”, fills gateway, user and key) or accepts gateway + password manually; the app uses JSch to forward local `127.0.0.1:18790` to the server's `127.0.0.1:8790` and reconnects on launch, retry and resume, remembering the host key on first use (TOFU). Meant for servers behind a campus network / jump host — no Termux or extra relay on the phone. |
| v0.3.0 | Simpler direct connection to everyone's own server: `podex pair` infers a phone-reachable address and prints the phone URL, a one-tap pair link (`podex://pair?…`) and a browser pair link; `serve` banner and `doctor` show phone URLs; `install.sh --lan` switches the bind address to `0.0.0.0` for same-Wi-Fi / LAN access; the Android setup screen's “粘贴” (Paste) button recognises those pair links, fills in the URL and code and connects automatically. |
| v0.2.0 | Added Podex for Android: native setup screen (server URL + pairing code, verifies the server is reachable before continuing), WebView hosting the server-delivered PWA, an Android section in Settings with “Change server”, `podex://pair` / `podex://setup` deep links, file chooser and Back-button handling, in-app guidance to use ntfy; adaptive launcher icon and splash icon; plain Android Framework with no third-party dependencies. |
| v0.1.0 | Initial release: single-user pairing and device management; project and thread lists; streaming replies, history paging, interrupt and steer; Markdown / GFM tables / code blocks / images; image upload and signed local-image URLs; command approvals; Web Push and ntfy notifications; light/dark themes; PWA app shell with offline cache and auto-reconnect; systemd installer and end-to-end smoke script. |

## Roadmap

- Resend, copy whole reply, conversation search and filters.
- Do-not-disturb windows and per-event notification toggles.
- Optional extra entry points such as a QQ adapter (the core no longer depends on QQ).
- System-level push and share targets for the Android app.

## License

[MIT](LICENSE)