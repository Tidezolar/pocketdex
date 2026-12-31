#!/usr/bin/env bash
# Podex 安装脚本：准备配置、安装 systemd 用户服务并启动。
# 用法：
#   ./scripts/install.sh            # 安装并立即启动（enable --now）
#   ./scripts/install.sh --lan      # 同上，并把 host 设为 0.0.0.0（同一局域网/内网的手机可直连）
#   ./scripts/install.sh --no-start # 只写配置文件与 unit，不启动
#   ./scripts/install.sh --uninstall
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/podex"
CONFIG_FILE="$CONFIG_DIR/config.toml"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT_FILE="$UNIT_DIR/podex.service"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/podex"
SERVICE_NAME="podex.service"
# PocketDex locations from before the rename; migrated automatically when present.
LEGACY_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/pocketdex"
LEGACY_STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/pocketdex"
LEGACY_UNIT_FILE="$UNIT_DIR/pocketdex.service"
LEGACY_SERVICE_NAME="pocketdex.service"
PYTHON_BIN="${PODEX_PYTHON:-$(command -v python3)}"
NO_START=0
LAN=0

for arg in "$@"; do
  case "$arg" in
    --no-start) NO_START=1 ;;
    --lan) LAN=1 ;;
    --uninstall)
      systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
      rm -f "$UNIT_FILE"
      systemctl --user daemon-reload 2>/dev/null || true
      echo "已移除 systemd 用户服务 $SERVICE_NAME（配置 $CONFIG_FILE 与状态 $STATE_DIR 保留）"
      exit 0
      ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

if [[ -z "$PYTHON_BIN" || ! -x "$PYTHON_BIN" ]]; then
  echo "未找到 python3，请先安装 Python 3.11+" >&2
  exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "需要 Python 3.11+（当前: $("$PYTHON_BIN" --version 2>&1)）" >&2
  exit 1
fi
if ! "$PYTHON_BIN" -c 'import aiohttp, cryptography' 2>/dev/null; then
  echo "缺少依赖（aiohttp、cryptography）。请先执行："
  echo "  $PYTHON_BIN -m pip install --user aiohttp cryptography"
  echo "或创建虚拟环境："
  echo "  $PYTHON_BIN -m venv \"$REPO_DIR/.venv\" && \"$REPO_DIR/.venv/bin/pip\" install aiohttp cryptography"
  echo "然后用 PODEX_PYTHON=\"$REPO_DIR/.venv/bin/python\" 重新运行本脚本。"
  exit 1
fi

echo "[1/4] 检查运行环境"
echo "  python     : $PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))"
echo "  repo       : $REPO_DIR"
echo "  state      : $STATE_DIR"
echo "  config     : $CONFIG_FILE"

# Upgrade from PocketDex: stop the old unit before copying its state, then carry it over.
if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet "$LEGACY_SERVICE_NAME" 2>/dev/null; then
  echo "  发现旧服务 $LEGACY_SERVICE_NAME，正在停止以便迁移数据"
  systemctl --user disable --now "$LEGACY_SERVICE_NAME" 2>/dev/null || true
fi
if [[ ! -f "$CONFIG_FILE" && -f "$LEGACY_CONFIG_DIR/config.toml" ]]; then
  mkdir -p "$CONFIG_DIR"
  cp -p "$LEGACY_CONFIG_DIR/config.toml" "$CONFIG_FILE"
  echo "  已迁移旧配置 $LEGACY_CONFIG_DIR/config.toml -> $CONFIG_FILE"
fi
if [[ ! -d "$STATE_DIR" && -d "$LEGACY_STATE_DIR" ]]; then
  mkdir -p "$(dirname "$STATE_DIR")"
  cp -a "$LEGACY_STATE_DIR" "$STATE_DIR"
  echo "  已迁移旧状态目录 $LEGACY_STATE_DIR -> $STATE_DIR"
fi

mkdir -p "$CONFIG_DIR" "$STATE_DIR"
chmod 700 "$STATE_DIR"
if [[ ! -f "$CONFIG_FILE" ]]; then
  cat > "$CONFIG_FILE" <<'EOF'
# Podex 配置文件（TOML）。
# 默认只监听本机 127.0.0.1:8790，通过 Tailscale / WireGuard / SSH 隧道 / 反向代理访问。
host = "127.0.0.1"
port = 8790

# 对外访问地址：用于通知点击链接与配对链接，例如 https://pdex.example.ts.net
# public_url = "https://pdex.example.ts.net"

# 后台轮询（捕获其他客户端完成的 turn 并推送通知），单位秒，最小 2。
poll_interval = 10

# Codex app-server 的 Unix socket；默认是 ~/.codex/app-server-control/app-server-control.sock
# socket_path = "/home/you/.codex/app-server-control/app-server-control.sock"

# 审批请求超时（秒），超时自动 cancel。
approval_timeout = 300

# 单张上传图片大小上限（字节），默认 10 MB。
# max_upload_bytes = 10485760

# 通知正文摘要长度上限。
notify_excerpt = 160

# 是否启用后台完成轮询。
# monitor_enabled = true

# 位于反向代理之后时可设为 true（仅影响日志/来源判断的辅助信息）。
# trust_proxy = false
EOF
  chmod 600 "$CONFIG_FILE"
  echo "[2/4] 已写入默认配置 $CONFIG_FILE"
else
  echo "[2/4] 保留已有配置 $CONFIG_FILE"
fi

if [[ "$LAN" == "1" ]]; then
  if grep -qE '^[[:space:]]*host[[:space:]]*=' "$CONFIG_FILE"; then
    sed -i -E 's|^[[:space:]]*host[[:space:]]*=.*|host = "0.0.0.0"|' "$CONFIG_FILE"
  else
    printf '\nhost = "0.0.0.0"\n' >> "$CONFIG_FILE"
  fi
  echo "  --lan      : 已将 host 设为 0.0.0.0（同一局域网/内网的手机可直连；公网使用请加 HTTPS 反向代理）"
fi

echo "[3/4] 安装 systemd 用户服务 $UNIT_FILE"
mkdir -p "$UNIT_DIR"
sed -e "s|__REPO_DIR__|$REPO_DIR|g" -e "s|__PYTHON__|$PYTHON_BIN|g" "$REPO_DIR/contrib/podex.service" > "$UNIT_FILE"

if [[ "$NO_START" == "1" ]]; then
  systemctl --user daemon-reload 2>/dev/null || true
  echo "已写入 unit（--no-start：未启动）"
  exit 0
fi

if ! command -v systemctl >/dev/null 2>&1; then
  echo "未找到 systemctl，无法安装用户服务。可直接手动运行："
  echo "  cd \"$REPO_DIR\" && $PYTHON_BIN -m podex serve --config \"$CONFIG_FILE\""
  exit 0
fi
systemctl --user daemon-reload
systemctl --user enable --now "$SERVICE_NAME"
if [[ -f "$LEGACY_UNIT_FILE" ]]; then
  systemctl --user disable "$LEGACY_SERVICE_NAME" 2>/dev/null || true
  rm -f "$LEGACY_UNIT_FILE"
  systemctl --user daemon-reload 2>/dev/null || true
  echo "  已停用并移除旧服务 $LEGACY_SERVICE_NAME"
fi
sleep 1
systemctl --user --no-pager --lines=5 status "$SERVICE_NAME" || true

echo "[4/4] 自检"
if "$PYTHON_BIN" -c "import urllib.request, json; d=json.load(urllib.request.urlopen('http://127.0.0.1:8790/api/health', timeout=5)); print('  health:', d)"; then
  echo
  echo "安装完成。下一步："
  echo "  1) 生成配对码（同时打印手机访问地址与一键配对链接）： cd \"$REPO_DIR\" && $PYTHON_BIN -m podex pair"
  echo "  2) 手机安装 Podex Android 应用（或浏览器打开访问地址），填入地址与配对码；应用里点「粘贴」可识别一键配对链接"
  echo "  3) 手机连不上时：确认 config.toml 的 host 为 \"0.0.0.0\"（./scripts/install.sh --lan），或通过 Tailscale / HTTPS 反向代理访问"
  echo "  查看日志： journalctl --user -u $SERVICE_NAME -f"
else
  echo "服务未在 127.0.0.1:8790 响应，请查看： journalctl --user -u $SERVICE_NAME -n 50" >&2
  exit 1
fi