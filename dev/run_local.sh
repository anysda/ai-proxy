#!/usr/bin/env bash
# Run the API and generated panel with local relay, browser and systemd stubs.
# Usage: ./dev/run_local.sh [--e2e]
set -Eeuo pipefail
cd "$(dirname "$0")/.."
REPO=$PWD
umask 077
E2E=0
[[ "${1:-}" == "--e2e" ]] && E2E=1

if [[ ! -f app/.output/public/index.html ]]; then
  echo "panel bundle missing: run (cd app && pnpm install --frozen-lockfile && pnpm generate)" >&2
  exit 1
fi
if [[ -n ${AIP_DEV_ROOT:-} ]]; then
  mkdir -m 700 -- "$AIP_DEV_ROOT" || { echo 'AIP_DEV_ROOT must be a new directory' >&2; exit 1; }
  ROOT=$(realpath -- "$AIP_DEV_ROOT")
else
  ROOT=$(mktemp -d -- "${TMPDIR:-/tmp}/ai-proxy-dev.XXXXXXXX")
  ROOT=$(realpath -- "$ROOT")
fi
echo "stack directory: $ROOT"
mkdir -p "$ROOT"/{etc,data,opt,state,fakebin,log}

echo "== virtualenv"
python3 -m venv "$ROOT/venv"
"$ROOT/venv/bin/pip" install -q --upgrade pip
if [[ -f api/requirements.lock ]]; then
  "$ROOT/venv/bin/pip" install -q --require-hashes -r api/requirements.lock
else
  "$ROOT/venv/bin/pip" install -q fastapi "uvicorn[standard]" argon2-cffi httpx pyyaml
fi
cp dev/fake_systemctl.sh "$ROOT/fakebin/systemctl"
chmod +x "$ROOT/fakebin/systemctl"

export PYTHONPATH="$REPO/api/src"
export AI_PROXY_IP=127.0.0.1
export AI_PROXY_ETC="$ROOT/etc"
export AI_PROXY_DATA="$ROOT/data"
export AI_PROXY_OPT="$ROOT/opt"
export AI_PROXY_DB="$ROOT/data/panel.db"
export AI_PROXY_PANEL_ORIGIN="${AIP_PANEL_ORIGIN:-http://127.0.0.1:4901}"
export AI_PROXY_ALLOWED_HOSTS="127.0.0.1,127.0.0.1:4901,127.0.0.1:8090${AIP_EXTRA_ALLOWED_HOSTS:+,$AIP_EXTRA_ALLOWED_HOSTS}"
export AI_PROXY_COOKIE_SECURE=0
export AI_PROXY_STREAM_URL="${AIP_STREAM_URL:-ws://127.0.0.1:8444/websockify}"
export AI_PROXY_CLAUDE_RELAY_URL="http://127.0.0.1:8317"
export AI_PROXY_CLAUDE_SECRET_FILE="$ROOT/data/secrets/relay-claude.key"
export AI_PROXY_OPENAI_RELAY_URL="http://127.0.0.1:8318"
export AI_PROXY_OPENAI_SECRET_FILE="$ROOT/data/secrets/relay-openai.key"
export AI_PROXY_BROWSER_UNIT=ai-proxy-browser
export AI_PROXY_BROWSER_PORT="${AIP_BROWSER_PORT:-8444}"
export AI_PROXY_BROWSER_URL_FILE="$ROOT/data/browser-url"
export AI_PROXY_BROWSER_IDLE_SECONDS=300
export AI_PROXY_BROWSER_CDP_URL="http://127.0.0.1:${AIP_CDP_PORT:-19222}"
export AI_PROXY_LOG_LEVEL=info
export FAKE_SYSTEMCTL_STATE="$ROOT/state"
export PATH="$ROOT/fakebin:$PATH"

echo "== init (renders configs, database, password)"
INIT_OUT=$("$ROOT/venv/bin/python" -m ai_proxy_api init)
PASSWORD=$(sed -n 's/^PASSWORD=//p' <<<"$INIT_OUT")
if [[ -z "$PASSWORD" ]]; then
  echo "init did not print a password; cannot continue" >&2
  exit 1
fi
printf '%s' "$PASSWORD" >"$ROOT/password"
chmod 600 "$ROOT/password"
[[ -p "$ROOT/data/browser-action" ]] || mkfifo "$ROOT/data/browser-action"

cleanup() {
  trap - EXIT INT TERM
  for pidfile in "$ROOT"/run/*.pid; do
    if [[ -f "$pidfile" ]]; then
      kill "$(cat "$pidfile")" 2>/dev/null || true
    fi
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM
mkdir -p "$ROOT/run"

start_bg() {
  local name=$1
  shift
  "$@" >"$ROOT/log/$name.log" 2>&1 &
  echo $! >"$ROOT/run/$name.pid"
}

wait_http() {
  local url=$1 name=$2 tries=${3:-60}
  for _ in $(seq 1 "$tries"); do
    if curl -fsS -o /dev/null --max-time 1 "$url"; then
      echo "   $name ready"
      return 0
    fi
    sleep 0.5
  done
  echo "   $name did not start; last log:" >&2
  tail -40 "$ROOT/log/$name.log" >&2 || true
  return 1
}

echo "== stubs and services"
start_bg relay-claude "$ROOT/venv/bin/python" dev/stub_relay.py --port 8317 --provider claude \
  --secret-file "$ROOT/data/secrets/relay-claude.key" --public-port 8444
start_bg relay-openai "$ROOT/venv/bin/python" dev/stub_relay.py --port 8318 --provider codex \
  --secret-file "$ROOT/data/secrets/relay-openai.key" --public-port 8444
start_bg stream node dev/stub_stream.mjs
start_bg cdp env ROOT="$ROOT" PORT="${AIP_CDP_PORT:-19222}" node dev/stub_cdp.mjs
start_bg api "$ROOT/venv/bin/python" -m ai_proxy_api serve
wait_http "http://127.0.0.1:8090/api/session" api
start_bg panel "$ROOT/venv/bin/python" dev/serve_panel.py --panel-dir app/.output/public \
  --api-port 8090 --port 4901
wait_http "http://127.0.0.1:4901/" panel

cat >"$ROOT/dev-info.txt" <<EOF
panel:    http://127.0.0.1:4901/
password: see $ROOT/password (0600)
api:      http://127.0.0.1:8090/
logs:     $ROOT/log/
EOF
chmod 600 "$ROOT/dev-info.txt"
echo
cat "$ROOT/dev-info.txt"
echo
if [[ "$E2E" == 1 ]]; then
  echo "== e2e"
  ( cd app && export REPO ROOT && node "$REPO/dev/e2e.mjs" )
  echo "== e2e passed"
  exit 0
fi
echo "stack is running; Ctrl-C stops it"
while true; do sleep 3600; done
