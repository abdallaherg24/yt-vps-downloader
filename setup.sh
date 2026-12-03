#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${VENV_DIR:-$APP_DIR/.venv}"
POT_DIR="${POT_DIR:-/opt/bgutil-ytdlp-pot-provider}"
SERVICE_NAME="bgutil-pot-provider"
SERVICE_USER="${SERVICE_USER:-${SUDO_USER:-$(id -un)}}"
NODE_MAJOR="${NODE_MAJOR:-20}"
POT_REPO="https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git"
export DEBIAN_FRONTEND=noninteractive

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
trap 'die "setup failed at line $LINENO"' ERR

run_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo "$@"
  fi
}

check_system() {
  [ -r /etc/os-release ] || die "cannot detect operating system"
  . /etc/os-release
  case "${ID:-}:${ID_LIKE:-}" in
    *ubuntu*|*debian*) ;;
    *) die "this script supports Ubuntu/Debian only" ;;
  esac
  [ -n "$POT_DIR" ] && [ "$POT_DIR" != "/" ] || die "POT_DIR is invalid"
  if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null 2>&1 || die "sudo is required when not running as root"
  fi
}

install_base_packages() {
  log "Installing base packages and FFmpeg"
  run_root apt-get update -y
  run_root apt-get install -y --no-install-recommends \
    ca-certificates curl git gnupg unzip ffmpeg software-properties-common
  ffmpeg -version | head -n 1
}

install_python() {
  log "Installing Python 3.11"
  if ! apt-cache show python3.11 >/dev/null 2>&1; then
    run_root add-apt-repository -y ppa:deadsnakes/ppa
    run_root apt-get update -y
  fi
  run_root apt-get install -y python3.11 python3.11-venv
  python3.11 --version
}

install_deno() {
  log "Installing Deno"
  curl -fsSL https://deno.land/install.sh | run_root env DENO_INSTALL=/usr/local sh
  /usr/local/bin/deno --version | head -n 1
}

install_node() {
  local major=0
  if command -v node >/dev/null 2>&1; then
    major="$(node -p 'process.versions.node.split(".")[0]')"
  fi
  if [ "$major" -lt 18 ]; then
    log "Installing Node.js ${NODE_MAJOR}"
    curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | run_root bash -
    run_root apt-get install -y nodejs
  fi
  node --version
}

install_python_deps() {
  log "Installing yt-dlp nightly and the PO token plugin"
  python3.11 -m venv "$VENV_DIR"
  "$VENV_DIR/bin/pip" install -U pip wheel
  "$VENV_DIR/bin/pip" install -U --pre "yt-dlp[default]"
  "$VENV_DIR/bin/pip" install -U bgutil-ytdlp-pot-provider
  "$VENV_DIR/bin/yt-dlp" --version
}

build_pot_server() {
  local version
  version="$("$VENV_DIR/bin/pip" show bgutil-ytdlp-pot-provider | awk '/^Version:/ {print $2}')"
  log "Building the PO token server (plugin ${version})"
  run_root rm -rf "$POT_DIR"
  if ! run_root git clone --depth 1 --branch "$version" "$POT_REPO" "$POT_DIR"; then
    run_root git clone --depth 1 "$POT_REPO" "$POT_DIR"
  fi
  run_root bash -c "cd '$POT_DIR/server' && npm ci && npx tsc"
  [ -f "$POT_DIR/server/build/main.js" ] || die "PO token server build output is missing"
  run_root chown -R "$SERVICE_USER": "$POT_DIR"
}

install_pot_service() {
  local node_bin
  node_bin="$(command -v node)"
  if [ -d /run/systemd/system ]; then
    log "Installing systemd service ${SERVICE_NAME}"
    run_root tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<EOF
[Unit]
Description=bgutil YouTube PO token provider
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${POT_DIR}/server
ExecStart=${node_bin} build/main.js
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
    run_root systemctl daemon-reload
    run_root systemctl enable "$SERVICE_NAME"
    run_root systemctl restart "$SERVICE_NAME"
  else
    log "systemd not available; starting the PO token server in the background"
    local pid_file="$APP_DIR/.pot-provider.pid"
    local log_file="$APP_DIR/.pot-provider.log"
    if [ -f "$pid_file" ] && kill -0 "$(cat "$pid_file")" 2>/dev/null; then
      kill "$(cat "$pid_file")" || true
      sleep 1
    fi
    (
      cd "$POT_DIR/server"
      nohup "$node_bin" build/main.js >"$log_file" 2>&1 &
      echo $! >"$pid_file"
    )
  fi
}

wait_for_provider() {
  log "Waiting for the PO token server on 127.0.0.1:4416"
  local attempt
  for attempt in $(seq 1 30); do
    if curl -fsS --max-time 2 http://127.0.0.1:4416/ping >/dev/null 2>&1; then
      echo "PO token server is up"
      return 0
    fi
    sleep 1
  done
  die "PO token server did not respond on port 4416 (journalctl -u ${SERVICE_NAME} or ${APP_DIR}/.pot-provider.log)"
}

prepare_project() {
  log "Preparing project files"
  [ -f "$APP_DIR/.env" ] || cp "$APP_DIR/.env.example" "$APP_DIR/.env"
  chmod 600 "$APP_DIR/.env"
  mkdir -p "$APP_DIR/downloads"
  if [ "$(id -u)" -eq 0 ] && [ "$SERVICE_USER" != "root" ]; then
    chown -R "$SERVICE_USER": "$VENV_DIR" "$APP_DIR/downloads" "$APP_DIR/.env"
  fi
}

final_check() {
  log "Running connectivity check"
  "$VENV_DIR/bin/python" "$APP_DIR/cli.py" --check || echo "check reported problems; see output above" >&2
}

main() {
  check_system
  install_base_packages
  install_python
  install_deno
  install_node
  install_python_deps
  build_pot_server
  install_pot_service
  prepare_project
  wait_for_provider
  final_check
  log "Done. Usage: $VENV_DIR/bin/python $APP_DIR/cli.py --url <youtube-url>"
}

main "$@"