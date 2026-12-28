<p align="center">
  <img src="assets/icon.png" width="112" alt="PocketDex">
</p>

<h1 align="center">PocketDex</h1>

<p align="center">A self-hosted, single-user mobile app for Codex on your own Linux server.</p>

<p align="center">
  English · <a href="README.md">简体中文</a>
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-v0.1.0-2b2b2b">
  <img alt="python" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
</p>

PocketDex is a single-user, self-hosted PWA that runs on your Linux server and talks directly to the **Codex app-server** already running there. Projects, threads, streaming replies, history, images and notifications are presented in a mobile-first, native-Codex-like interface. Everyone deploys their own instance with their own server and Codex account: no shared backend, no shared workspace.

---

## Features

- **Single-user pairing**: `pocketdex pair` prints a one-time pairing code; enter it on the phone to bind the device. Every device has its own access token and can be revoked from Settings or the CLI.
- **Projects & threads**: the home page lists projects with their recent conversations; add project directories from the built-in server directory picker, or remove them.
- **Native chat experience**: breadcrumb (`project › thread title`) and run status at the top, message stream in the middle, fixed composer at the bottom.
- **Streaming output**: incremental text, reasoning summaries, command runs, file changes and web searches arrive over WebSocket; states such as running / completed / failed / interrupted are clearly labelled.
- **Interrupt & steer**: stop a running turn with one tap, or keep typing in the composer to steer the current turn (`turn/steer`).
- **History paging**: long threads load the latest turns first and fetch earlier ones on scroll, preserving original Markdown.
- **Native rendering**: Markdown, GFM tables (horizontal scroll), syntax-highlighted code blocks with copy, quotes, task lists, links and inline images (tap to preview).
- **Image attachments**: attach multiple images from the composer (up to 10&nbsp;MB each) and send them to Codex; locally generated images are embedded in place through signed capability URLs.
- **Command approvals**: approval requests from Codex appear as a bottom sheet with the command and reason; allow or decline directly.
- **Completion notifications**: Web Push (VAPID, no third-party service) and ntfy. On iOS, Web Push requires adding the PWA to the Home Screen first.
- **Appearance & settings**: follow system / light / dark themes; server status, paired devices and notification settings live on one page.
- **PWA**: install to the home screen; a Service Worker caches the app shell, and the UI reconnects automatically with a banner if the connection drops.

## Screenshots

| Home · projects | Chat (light) |
| --- | --- |
| ![Home](docs/screenshots/home.png) | ![Chat](docs/screenshots/chat.png) |

| Chat (dark) | New chat |
| --- | --- |
| ![Dark chat](docs/screenshots/chat-dark.png) | ![New chat](docs/screenshots/new-chat.png) |

> Screenshots show synthetic data from a demo instance, not a real conversation.

## Quick start

**Requirements**: Linux, Python 3.11+, [`aiohttp`](https://docs.aiohttp.org/) and [`cryptography`](https://cryptography.io/), plus a logged-in Codex app-server on the same machine (default socket: `~/.codex/app-server-control/app-server-control.sock`). PocketDex only connects to an existing app-server; it never starts or replaces one.

```bash
git clone https://github.com/Tidezolar/pocketdex.git
cd pocketdex

# 1. Install dependencies (pick one)
python3 -m pip install --user aiohttp cryptography
# or: python3 -m venv .venv && .venv/bin/pip install aiohttp cryptography

# 2. First run (listens on 127.0.0.1:8790 by default)
python3 -m pocketdex serve
# Once it works, Ctrl-C and switch to the resident user service:
./scripts/install.sh            # writes config, installs and starts pocketdex.service (systemd --user)
python3 -m pocketdex doctor     # self-check: app-server connection, state dir, static assets

# 3. Create a one-time pairing code (valid for 10 minutes)
python3 -m pocketdex pair
```

Open PocketDex in a browser (see below), enter the **pairing code**, give the device a name, and you are in.

### Reaching it from your phone

The service binds `127.0.0.1:8790` by default and is never exposed to the public internet. Pick whichever fits your network:

| Option | How |
| --- | --- |
| **Tailscale (recommended)** | Join the server and phone to the same tailnet; either set `host = "0.0.0.0"` or proxy the local port with `tailscale serve`, then open `http://<tailscale-ip>:8790` or the HTTPS name Tailscale assigns. |
| **WireGuard / LAN** | Connect to your VPN and open port 8790 on the server's private IP. |
| **nginx + HTTPS** | Reverse-proxy to `127.0.0.1:8790` with HTTPS enabled (required for Web Push). Forward `/` and `/api/ws` (WebSocket); no extra CSRF setup is needed. |
| **SSH tunnel (temporary)** | `ssh -N -L 8790:127.0.0.1:8790 <server>` and open `http://127.0.0.1:8790` on your computer. |

> Tailscale or an SSH tunnel is recommended for phones; if you expose it publicly, always put HTTPS in front. On iOS, Web Push only works over HTTPS after adding the PWA to the Home Screen.

## Configuration

The config file defaults to `~/.config/pocketdex/config.toml` (override with `--config` or `POCKETDEX_CONFIG`). Every field is optional:

```toml
host = "127.0.0.1"          # bind address
port = 8790                 # bind port
# socket_path = "~/.codex/app-server-control/app-server-control.sock"
# state_dir = "~/.local/state/pocketdex"
public_url = ""             # public URL, e.g. https://dex.example.com (used in notification/pair links)
poll_interval = 10          # background completion polling interval in seconds (min 2)
approval_timeout = 300      # approval request timeout in seconds
max_upload_bytes = 10485760 # max upload size per image, bytes
notify_excerpt = 160        # notification excerpt length, chars
monitor_enabled = true      # set false to disable background completion polling and notifications
```

Environment variables `POCKETDEX_HOST`, `POCKETDEX_PORT`, `POCKETDEX_SOCKET`, `POCKETDEX_STATE`, `POCKETDEX_WEB_DIR`, `POCKETDEX_PUBLIC_URL` and `POCKETDEX_POLL_INTERVAL` override the file; CLI flags override both.

> When `public_url` is empty, notification links are relative (`/#/chat?id=…`) and resolved against the current origin by the browser.

## CLI

| Command | Description |
| --- | --- |
| `python3 -m pocketdex serve` | Start the HTTP/WebSocket service and serve the bundled PWA. `--host`, `--port`, `--socket`, `--public-url`, `--poll-interval`, `--quiet` override config. |
| `python3 -m pocketdex pair` | Create a one-time pairing code (600 s by default, `--ttl` up to 1800). With `--url https://your-host` it also prints a pair link. |
| `python3 -m pocketdex devices` | List paired devices; `--revoke <DEVICE_ID>` revokes one. |
| `python3 -m pocketdex doctor` | Print a JSON self-check: app-server connectivity, devices/projects in state, PWA directory. |
| `python3 -m pocketdex --version` | Print the version. |

## Notifications

- **Web Push**: the server generates a VAPID key pair (stored in the state directory). Tap “Enable browser notifications” in Settings to subscribe and send a test notification. iOS requires adding the PWA to the Home Screen; Android Chrome and desktop browsers work directly.
- **ntfy**: alternative channel for a locked phone screen; works with ntfy.sh or a self-hosted server. Fill in server URL, topic and an optional access token in Settings, save and test.
- In-app notifications always flow over the WebSocket regardless of these channels.

## Security

- **Loopback by default**: `127.0.0.1:8790`; exposing it is your deliberate choice (VPN / reverse proxy / tunnel).
- **Pairing & tokens**: pairing codes are single-use, expire after 10 minutes by default, and pairing attempts are rate-limited. Device tokens are returned once at pairing and stored only as hashes; revocation takes effect immediately.
- **Signed capability URLs**: browser `<img>` requests cannot carry an `Authorization` header, so uploaded and generated images are served via unguessable IDs plus an HMAC signature bound to the asset and path — no arbitrary file access.
- **Cross-site protection**: write requests check `Origin`; pages ship a strict CSP (`script-src 'self'`, no inline scripts), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, a minimal `Permissions-Policy`, and `/api/*` responses use `Cache-Control: no-store`.
- **Minimal trust boundary**: verifies the owner of the app-server Unix socket and fails closed for unknown server-initiated requests.
- **Your data stays on your server**: everything lives in `~/.local/state/pocketdex` (`state.json` and `assets/`); no central database. The CLI and service share state safely through file locks.

## How it works

```text
Codex app-server (local Unix WebSocket)
        ↕
PocketDex core service (Python / aiohttp, single user)
        ├─ pairing auth · device management · signed asset URLs
        ├─ core bridge: projects / threads / turns / approvals / notifications
        ├─ HTTP API + WebSocket event stream (/api/ws)
        ├─ notifications: Web Push (VAPID) + ntfy
        └─ bundled PWA (no build step, native ES modules + Service Worker)
        ↕  HTTPS / WebSocket
phone browser / installed PWA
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
```

Layout:

```text
pocketdex/            backend (config / store / auth / app_server / normalize / assets / bridge / notifications / web / cli)
web/                  PWA frontend (index.html, css, js pages/components, vendor, icons, manifest, sw.js)
tests/                tests plus Fake app-server / Fake Codex
scripts/              install.sh (systemd installer), smoke.py (end-to-end smoke)
contrib/              pocketdex.service template
assets/               project logo (README hero)
docs/                 design notes and UI screenshots
tools/                icon generator
```

## Versions

| Version | Changes |
| --- | --- |
| v0.1.0 | Initial release: single-user pairing and device management; project and thread lists; streaming replies, history paging, interrupt and steer; Markdown / GFM tables / code blocks / images; image upload and signed local-image URLs; command approvals; Web Push and ntfy notifications; light/dark themes; PWA app shell with offline cache and auto-reconnect; systemd installer and end-to-end smoke script. |

## Roadmap

- Resend, copy whole reply, conversation search and filters.
- Do-not-disturb windows and per-event notification toggles.
- Optional extra entry points such as a QQ adapter (the core no longer depends on QQ).
- Optional native shell with system-level push.

## License

[MIT](LICENSE)