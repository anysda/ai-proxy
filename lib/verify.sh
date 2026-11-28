# shellcheck shell=bash
# Step: verify. Prove that the installation actually works: units, trusted
# certificate, panel, health, unauthorized responses, relays, the on-demand
# browser through the API, ports and database integrity.

# shellcheck disable=SC2034 # consumed by the report step
AIP_CERT_NOT_AFTER=""
# shellcheck disable=SC2034
AIP_VERIFY_BROWSER_STARTED=0
# shellcheck disable=SC2034
AIP_VERIFY_SESSION_TOKEN=""
# shellcheck disable=SC2034
AIP_VERIFY_COOKIE_JAR=""
# shellcheck disable=SC2034
AIP_CURL_TLS_OPTS=()

aip_verify_http_code() {
  local url=$1
  shift
  curl --silent --show-error --location --max-time 30 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --output /dev/null --write-out '%{http_code}' "$@" "$url" 2>/dev/null || printf '000'
}

# The session token, the cookie jar and the Origin header travel in a 0600 file
# in the installer temp directory: curl's argv is visible in /proc to every
# local user.
aip_verify_curl_config() {
  local path=$1
  local ip=$2
  install -m 0600 /dev/null "$path"
  {
    if [ -n "$AIP_VERIFY_SESSION_TOKEN" ]; then
      printf 'header = "Cookie: ai_proxy_session=%s"\n' "$AIP_VERIFY_SESSION_TOKEN"
    elif [ -n "$AIP_VERIFY_COOKIE_JAR" ]; then
      printf 'cookie = "%s"\n' "$AIP_VERIFY_COOKIE_JAR"
    fi
    printf 'header = "Origin: https://%s:%s"\n' "$ip" "$AIP_PORT_PANEL"
  } > "$path"
}

aip_expect_code() {
  local expected=$1
  local url=$2
  local label=$3
  shift 3
  local code
  code="$(aip_verify_http_code "$url" "$@")"
  if [ "$code" != "$expected" ]; then
    aip_fail "$label: expected HTTP $expected from $url, got $code" \
      "check the service logs (journalctl -u caddy -u $AIP_API_UNIT), then run ./install.sh again"
  fi
  aip_log "$label: HTTP $expected"
}

aip_verify_units() {
  local unit
  for unit in caddy "$AIP_API_UNIT" "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT" "$AIP_REALITY_UNIT"; do
    if ! systemctl is-active --quiet "$unit" 2>/dev/null; then
      aip_fail "systemd unit $unit is not active" \
        "inspect it with journalctl -u $unit and run ./install.sh again"
    fi
  done
  aip_log "units active: caddy, $AIP_API_UNIT, $AIP_CLAUDE_UNIT, $AIP_OPENAI_UNIT, $AIP_REALITY_UNIT"
}

aip_verify_browser_inactive() {
  if systemctl is-active --quiet "$AIP_BROWSER_UNIT" 2>/dev/null; then
    aip_fail "the browser unit $AIP_BROWSER_UNIT is still running after verification" \
      "stop it with systemctl stop $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
}

aip_certificate_once() {
  local ip=$AIP_PUBLIC_IP
  local tmp cert_out not_after
  tmp="$(aip_mktempdir)/cert"
  install -d -m 0700 "$tmp"
  if ! openssl s_client -4 -connect "${ip}:${AIP_PORT_PANEL}" -servername "$ip" \
    -verify_return_error -verify_ip "$ip" </dev/null >"$tmp/sclient.out" 2>"$tmp/sclient.err"; then
    return 1
  fi
  if ! not_after="$(openssl x509 -in "$tmp/sclient.out" -noout -enddate 2>/dev/null)"; then
    return 1
  fi
  case "$not_after" in
    notAfter=*) ;;
    *) return 1 ;;
  esac
  AIP_CERT_NOT_AFTER="$(date -u -d "${not_after#notAfter=}" +%F 2>/dev/null)" || return 1
  return 0
}

aip_verify_certificate() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: skipping the trusted-certificate check"
    return 0
  fi
  if ! aip_have_cmd openssl; then
    aip_fail "openssl is missing, the certificate cannot be verified" \
      "install openssl (apt-get install -y openssl) and run ./install.sh again"
  fi
  aip_log "waiting up to 60 s for a trusted certificate with SAN $AIP_PUBLIC_IP"
  if ! aip_retry 60 5 aip_certificate_once; then
    aip_fail "no trusted certificate with SAN $AIP_PUBLIC_IP within 60 seconds" \
      "check that port 80 is reachable from the internet and inspect the ACME log (journalctl -u caddy), then run ./install.sh again"
  fi
  aip_log "certificate valid until $AIP_CERT_NOT_AFTER"
}

aip_verify_healthz() {
  local url="https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/healthz"
  local body
  if ! body="$(curl --silent --show-error --fail --max-time 15 "${AIP_CURL_TLS_OPTS[@]}" "$url" 2>/dev/null)"; then
    aip_fail "$url did not answer with HTTP 200" \
      "check caddy (journalctl -u caddy) and the Caddyfile, then run ./install.sh again"
  fi
  if ! printf '%s' "$body" | grep -Eq '"status"[[:space:]]*:[[:space:]]*"ok"'; then
    aip_fail "$url did not return {\"status\":\"ok\"} (got: $body)" \
      "check the /healthz handler in the rendered Caddyfile and run ./install.sh again"
  fi
  aip_log "/healthz: ok"
}

aip_verify_panel() {
  local url="https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/"
  local body
  local code
  code="$(aip_verify_http_code "$url")"
  if [ "$code" != "200" ]; then
    aip_fail "the panel did not answer with HTTP 200 at $url (got $code)" \
      "check that $AIP_OPT/web contains the panel bundle and caddy is running, then run ./install.sh again"
  fi
  body="$(curl --silent --show-error --fail --max-time 15 "${AIP_CURL_TLS_OPTS[@]}" "$url" 2>/dev/null | head -c 4096 || true)"
  if [ -z "$body" ]; then
    aip_fail "the panel answered 200 but the response body is empty" \
      "redeploy the panel bundle (run ./install.sh again) and check the OCI image workflow"
  fi
  aip_log "panel: HTTP 200"
}

# The API may still be starting when verification begins; wait for it.
aip_verify_api_ready_once() {
  local code
  code="$(aip_verify_http_code "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/api/browser")"
  [ "$code" = "401" ]
}

aip_verify_api_ready() {
  aip_log "waiting for the panel API to answer"
  if ! aip_retry 60 3 aip_verify_api_ready_once; then
    aip_fail "the panel API did not answer within 60 seconds" \
      "inspect journalctl -u $AIP_API_UNIT and run ./install.sh again"
  fi
  aip_log "panel API is answering"
}

aip_verify_api_unauthorized() {
  aip_expect_code 401 "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/api/browser" "/api/browser without a session"
  aip_expect_code 401 "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/api/providers/anthropic" "/api/providers without a session"
  local code
  code="$(aip_verify_http_code "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/api/session")"
  if [ "$code" != "200" ]; then
    aip_fail "/api/session should answer 200 without a session, got $code" \
      "check the session endpoint in the API (journalctl -u $AIP_API_UNIT) and run ./install.sh again"
  fi
}

aip_verify_forbidden_paths() {
  aip_expect_code 404 "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/anthropic/v8/management/credentials" "relay management path"
  aip_expect_code 404 "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/openai/v8/management/credentials" "OpenAI relay management path"
}

aip_verify_relays_once() {
  local port code
  for port in "$AIP_PORT_CLAUDE_RELAY" "$AIP_PORT_OPENAI_RELAY"; do
    if ! aip_port_listening "$port"; then
      return 1
    fi
    code="$(curl --silent --show-error --max-time 10 --output /dev/null \
      --write-out '%{http_code}' "http://127.0.0.1:$port/v1/models" 2>/dev/null)" || return 1
    # An empty token list must not disable relay authentication.
    [ "$code" = 401 ] || return 1
  done
  return 0
}

aip_verify_relays() {
  if ! aip_retry 30 2 aip_verify_relays_once; then
    aip_fail "the relays did not start listening on 8317 and 8318 within 30 seconds" \
      "inspect journalctl -u $AIP_CLAUDE_UNIT -u $AIP_OPENAI_UNIT and run ./install.sh again"
  fi
  aip_log "relays: alive on 8317 and 8318"
}

aip_verify_stream_unauthorized() {
  aip_expect_code 401 "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/websockify" "browser websocket without a session"
}

aip_verify_stream_authenticated_once() {
  local code
  local curl_config
  curl_config="$(aip_mktempdir)/stream-auth.curl"
  aip_verify_curl_config "$curl_config" "$AIP_PUBLIC_IP"
  code="$(curl --silent --show-error --http1.1 --max-time 5 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --config "$curl_config" \
    --header 'Connection: Upgrade' \
    --header 'Upgrade: websocket' \
    --header 'Sec-WebSocket-Version: 13' \
    --header 'Sec-WebSocket-Key: YWlQcm94eUluc3RhbGxlcg==' \
    --header 'Sec-WebSocket-Protocol: binary' \
    --output /dev/null --write-out '%{http_code}' \
    "https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/websockify" 2>/dev/null || true)"
  [ "$code" = "101" ]
}

aip_verify_chrome_process() {
  pgrep -u browser -f 'google-chrome|/opt/google/chrome' >/dev/null 2>&1
}

aip_verify_chrome_profile() {
  local profile="$AIP_DATA/browser/profile"
  if [ ! -d "$profile" ]; then
    return 1
  fi
  [ -n "$(ls -A "$profile" 2>/dev/null)" ]
}

aip_verify_chrome_running() {
  if ! aip_retry 20 2 aip_verify_chrome_process; then
    aip_fail "Chrome is not running as the browser user after starting the browser" \
      "inspect journalctl -u $AIP_BROWSER_UNIT and the current URL file, then run ./install.sh again"
  fi
  if ! aip_retry 20 2 aip_verify_chrome_profile; then
    aip_fail "the Chrome profile $AIP_DATA/browser/profile is empty or missing" \
      "check the directory permissions and journalctl -u $AIP_BROWSER_UNIT, then run ./install.sh again"
  fi
}

aip_verify_browser_tabs() {
  local output=$1
  local curl_config=$2
  local ip=$AIP_PUBLIC_IP
  local code
  code="$(curl --silent --show-error --location --max-time 15 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --config "$curl_config" \
    --output "$output" --write-out '%{http_code}' \
    "https://$ip:$AIP_PORT_PANEL/api/browser/tabs" 2>/dev/null || printf '000')"
  if [ "$code" != "200" ]; then
    return 1
  fi
  python3 - "$output" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        payload = json.load(handle)
    tabs = payload["tabs"]
except (OSError, ValueError, KeyError, TypeError):
    raise SystemExit(1)
if not payload["active"] or not tabs:
    raise SystemExit(1)
if not all(tab["title"] and tab["url"] for tab in tabs):
    raise SystemExit(1)
PY
}

aip_verify_browser_session() {
  local ip=$AIP_PUBLIC_IP
  local out
  if [ -n "$AIP_NEW_PASSWORD" ]; then
    AIP_VERIFY_COOKIE_JAR="$(aip_mktempdir)/cookies.txt"
    local body config
    body="$(aip_mktempdir)/login.json"
    config="$(aip_mktempdir)/login.curl"
    install -m 0600 /dev/null "$body"
    install -m 0600 /dev/null "$config"
    printf '%s' "$AIP_NEW_PASSWORD" |
      python3 -c 'import json,sys; sys.stdout.write(json.dumps({"password": sys.stdin.read()}))' > "$body"
    {
      printf 'header = "Content-Type: application/json"\n'
      printf 'header = "Origin: https://%s:%s"\n' "$ip" "$AIP_PORT_PANEL"
    } > "$config"
    if ! curl --silent --show-error --fail --max-time 30 \
      "${AIP_CURL_TLS_OPTS[@]}" \
      --cookie-jar "$AIP_VERIFY_COOKIE_JAR" \
      --config "$config" \
      --request POST \
      --data @"$body" \
      "https://$ip:$AIP_PORT_PANEL/api/login" >/dev/null 2>&1; then
      return 1
    fi
    aip_log "authenticated as the panel owner with the new password"
    return 0
  fi
  if out="$(aip_api_cli verify-session 2>/dev/null)"; then
    case "$out" in
      SESSION=*)
        AIP_VERIFY_SESSION_TOKEN="${out#SESSION=}"
        aip_log "created a short-lived installer session for the authenticated checks"
        return 0
        ;;
    esac
  fi
  return 2
}

aip_verify_browser_cleanup() {
  local ip=$AIP_PUBLIC_IP
  local rc=0
  if [ "$AIP_VERIFY_BROWSER_STARTED" = 1 ]; then
    if aip_service_active "$AIP_BROWSER_UNIT"; then
      systemctl stop "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || rc=1
    fi
    AIP_VERIFY_BROWSER_STARTED=0
  fi
  if [ -n "$AIP_VERIFY_SESSION_TOKEN" ]; then
    aip_api_cli verify-session --revoke >/dev/null 2>&1 || true
    AIP_VERIFY_SESSION_TOKEN=""
  fi
  if [ -n "$AIP_VERIFY_COOKIE_JAR" ] && [ -f "$AIP_VERIFY_COOKIE_JAR" ]; then
    local curl_config
    curl_config="$(aip_mktempdir)/logout.curl"
    aip_verify_curl_config "$curl_config" "$ip"
    curl --silent --show-error --output /dev/null --max-time 15 \
      "${AIP_CURL_TLS_OPTS[@]}" \
      --config "$curl_config" \
      --request POST \
      "https://$ip:$AIP_PORT_PANEL/api/logout" >/dev/null 2>&1 || true
  fi
  return "$rc"
}

aip_verify_browser_api() {
  local ip=$AIP_PUBLIC_IP
  local curl_config
  local response tabs_response code
  curl_config="$(aip_mktempdir)/browser-auth.curl"
  aip_verify_curl_config "$curl_config" "$ip"
  response="$(aip_mktempdir)/browser-start.json"
  AIP_VERIFY_BROWSER_STARTED=1
  code="$(curl --silent --show-error --location --max-time 45 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --config "$curl_config" \
    --request POST \
    --output "$response" --write-out '%{http_code}' \
    "https://$ip:$AIP_PORT_PANEL/api/browser/start" 2>/dev/null || printf '000')"
  if [ "$code" != "200" ]; then
    aip_verify_browser_cleanup || true
    aip_fail "POST /api/browser/start did not answer 200 (got $code)" \
      "inspect journalctl -u $AIP_API_UNIT -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  if ! grep -Eq '"state"[[:space:]]*:[[:space:]]*"running"' "$response"; then
    aip_verify_browser_cleanup || true
    aip_fail "POST /api/browser/start did not report a running browser" \
      "inspect journalctl -u $AIP_API_UNIT -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  aip_verify_chrome_running
  aip_verify_browser_upstreams
  tabs_response="$(aip_mktempdir)/browser-tabs.json"
  if ! aip_retry 15 2 aip_verify_browser_tabs "$tabs_response" "$curl_config"; then
    aip_verify_browser_cleanup || true
    aip_fail "GET /api/browser/tabs did not report an active tab with a title and URL" \
      "inspect journalctl -u $AIP_API_UNIT -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  if ! aip_retry 15 2 aip_verify_stream_authenticated_once; then
    aip_verify_browser_cleanup || true
    aip_fail "the authenticated browser websocket on $AIP_PORT_PANEL did not upgrade with HTTP 101" \
      "inspect journalctl -u caddy -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  aip_log "browser started through the API; tabs and the authenticated RFB websocket verified"

  code="$(curl --silent --show-error --location --max-time 30 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --config "$curl_config" \
    --request POST \
    --output /dev/null --write-out '%{http_code}' \
    "https://$ip:$AIP_PORT_PANEL/api/browser/stop" 2>/dev/null || printf '000')"
  if [ "$code" != "200" ]; then
    aip_verify_browser_cleanup || true
    aip_fail "POST /api/browser/stop did not answer 200 (got $code)" \
      "inspect journalctl -u $AIP_API_UNIT -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  AIP_VERIFY_BROWSER_STARTED=0
  if ! aip_retry 20 2 aip_verify_browser_inactive_soft; then
    aip_fail "the browser unit did not stop after /api/browser/stop" \
      "inspect journalctl -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  aip_log "browser stopped after the authenticated check"
  aip_verify_browser_cleanup || true
}

aip_verify_browser_inactive_soft() {
  ! aip_service_active "$AIP_BROWSER_UNIT"
}

aip_verify_browser_direct() {
  aip_warn "verify-session is not available in this API build; checking the browser stack directly instead"
  systemctl reset-failed "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || true
  systemctl start "$AIP_BROWSER_UNIT"
  AIP_VERIFY_BROWSER_STARTED=1
  if ! aip_retry 25 2 aip_verify_websockify_tcp; then
    aip_verify_browser_cleanup || true
    aip_fail "the browser did not open 127.0.0.1:8444 within 25 seconds" \
      "inspect journalctl -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  aip_verify_chrome_running
  aip_verify_browser_upstreams
  systemctl stop "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || true
  AIP_VERIFY_BROWSER_STARTED=0
  if ! aip_retry 20 2 aip_verify_browser_inactive_soft; then
    aip_fail "the browser unit did not stop after the direct check" \
      "inspect journalctl -u $AIP_BROWSER_UNIT and run ./install.sh again"
  fi
  aip_log "browser stack started, Chrome and the profile verified, browser stopped"
}

aip_verify_websockify_tcp() {
  aip_port_listening "$AIP_PORT_WEBSOCKIFY" >/dev/null 2>&1
}

aip_verify_loopback_listener() {
  local port=$1
  ss -H -ltn "sport = :$port" 2>/dev/null | awk -v expected="127.0.0.1:$port" '
    $4 != expected { invalid = 1 }
    END { exit NR == 0 || invalid }
  '
}

aip_verify_browser_upstreams() {
  local port
  for port in "$AIP_PORT_X11VNC" "$AIP_PORT_WEBSOCKIFY"; do
    if ! aip_verify_loopback_listener "$port"; then
      aip_verify_browser_cleanup || true
      aip_fail "browser upstream port $port is not listening exclusively on 127.0.0.1" \
        "inspect the browser unit and run ./install.sh again"
    fi
  done
}

aip_verify_browser() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: checking the browser stack directly instead of through the API"
    aip_verify_browser_direct
    return 0
  fi
  local session_rc=0
  aip_verify_browser_session || session_rc=$?
  if [ "$session_rc" = 2 ]; then
    aip_verify_browser_direct
    return 0
  fi
  if [ "$session_rc" != 0 ]; then
    aip_fail "could not authenticate to the panel API for the browser check" \
      "check the API logs, the panel password and the database, then run ./install.sh again"
  fi
  aip_verify_browser_api
}

aip_verify_ports() {
  local entry port expected name
  local -a checks=(
    "$AIP_PORT_HTTP:caddy"
    "$AIP_PORT_REALITY:xray"
    "$AIP_PORT_PANEL:caddy"
  )
  for entry in "${checks[@]}"; do
    port="${entry%%:*}"
    expected="${entry##*:}"
    if ! aip_port_listening "$port"; then
      aip_fail "port $port is not listening after the install" \
        "check the service that owns it (journalctl -u caddy -u $AIP_REALITY_UNIT) and run ./install.sh again"
    fi
    name="$(aip_port_owner_name "$port" 2>/dev/null || true)"
    if [ -n "$name" ] && [ "$name" != "${AIP_OWNED_PORT_PROC:-$expected}" ]; then
      aip_fail "port $port is held by '$name', not by $expected" \
        "stop the foreign service and run ./install.sh again"
    fi
  done
  aip_log "ports listening: $AIP_PORT_HTTP and $AIP_PORT_PANEL caddy, $AIP_PORT_REALITY xray"
}

aip_verify_database() {
  local db=$AIP_DB
  local mode owner
  if [ ! -f "$db" ]; then
    aip_fail "the database $db is missing" \
      "run ./install.sh again so the API creates and migrates the database"
  fi
  mode="$(stat -c '%a' "$db" 2>/dev/null || true)"
  owner="$(stat -c '%U' "$db" 2>/dev/null || true)"
  if [ "$mode" != "600" ] || [ "$owner" != "root" ]; then
    aip_fail "the database $db must be 0600 root, found ${mode:-unknown} ${owner:-unknown}" \
      "fix the permissions (chmod 600 $db; chown root:root $db) and run ./install.sh again"
  fi
  if ! PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" - "$db" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    result = connection.execute("PRAGMA integrity_check").fetchone()
finally:
    connection.close()
raise SystemExit(0 if result and result[0] == "ok" else 1)
PY
  then
    aip_fail "the SQLite database failed its integrity check" \
      "restore the previous snapshot (ai_proxy_api restore <path>) and run ./install.sh again"
  fi
  aip_log "database: 0600 root, integrity check ok"
}

aip_verify_stopped_memory() {
  local available
  local meminfo="${AIP_MEMINFO_FILE:-/proc/meminfo}"
  available="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' "$meminfo" 2>/dev/null || true)"
  if [ -z "$available" ]; then
    aip_fail "cannot read MemAvailable for the stopped-browser memory check" \
      "check /proc/meminfo and run ./install.sh again"
  fi
  if [ "$available" -lt 1200 ]; then
    aip_fail "only ${available} MiB is available with the browser stopped; at least 1200 MiB is required" \
      "stop unrelated memory-intensive processes and run ./install.sh again"
  fi
  aip_log "memory with browser stopped: ${available} MiB available"
}

aip_verify_oidc_methods() {
  local ip=$AIP_PUBLIC_IP
  local body code
  body="$(aip_mktempdir)/auth-methods.json"
  code="$(curl --silent --show-error --max-time 30 \
    "${AIP_CURL_TLS_OPTS[@]}" \
    --output "$body" --write-out '%{http_code}' \
    "https://$ip:$AIP_PORT_PANEL/api/auth/methods" 2>/dev/null || printf '000')"
  if [ "$code" != "200" ]; then
    aip_fail "GET /api/auth/methods did not answer 200 (got $code)" \
      "inspect journalctl -u $AIP_API_UNIT and run ./install.sh again"
  fi
  if ! python3 - "$body" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    methods = json.load(handle)
raise SystemExit(0 if methods == {"password": False, "oidc": True, "oidc_label": "OIDC"} else 1)
PY
  then
    aip_fail "the API does not report OIDC as the only panel sign-in method" \
      "check $AIP_OIDC_CONFIG and the API logs (journalctl -u $AIP_API_UNIT), then run ./install.sh again"
  fi
  aip_log "sign-in verified: OIDC only, the panel password is off"
}

aip_verify_reality() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: skipping the Reality checks"
    return 0
  fi
  if [ ! -x "$AIP_XRAY_BIN" ]; then
    aip_fail "the xray binary $AIP_XRAY_BIN is missing" \
      "run ./install.sh again so the components step installs it"
  fi
  if [ ! -s "$AIP_REALITY_SERVER_JSON" ]; then
    aip_fail "the Reality server key $AIP_REALITY_SERVER_JSON is missing" \
      "run ./install.sh again so the reality step generates it"
  fi
  if [ ! -s "$AIP_REALITY_CONFIG" ]; then
    aip_fail "the Reality config $AIP_REALITY_CONFIG is missing" \
      "run ./install.sh again so the API renders it"
  fi
  if ! systemctl is-active --quiet "$AIP_REALITY_UNIT" 2>/dev/null; then
    aip_fail "the Reality unit $AIP_REALITY_UNIT is not active" \
      "inspect it with journalctl -u $AIP_REALITY_UNIT and run ./install.sh again"
  fi
  if ! aip_port_listening "$AIP_PORT_REALITY"; then
    aip_fail "TCP port $AIP_PORT_REALITY is not listening after starting $AIP_REALITY_UNIT" \
      "inspect journalctl -u $AIP_REALITY_UNIT and run ./install.sh again"
  fi
  aip_log "reality: $AIP_REALITY_UNIT active, xray listening on TCP $AIP_PORT_REALITY"
}

aip_step_verify() {
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    AIP_CURL_TLS_OPTS=(--insecure)
  fi
  aip_verify_units
  aip_verify_certificate
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: skipping the HTTPS panel, health and unauthorized checks"
  else
    aip_verify_api_ready
    aip_verify_healthz
    aip_verify_panel
    aip_verify_api_unauthorized
    aip_verify_forbidden_paths
    aip_verify_stream_unauthorized
  fi
  aip_verify_relays
  aip_verify_reality
  aip_verify_browser
  if [ "${AIP_OIDC_ENABLED:-0}" = 1 ]; then
    aip_verify_oidc_methods
  fi
  aip_verify_ports
  aip_verify_database
  aip_verify_browser_inactive
  aip_verify_stopped_memory
  aip_log "all verification checks passed"
}
