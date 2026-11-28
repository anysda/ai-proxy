# shellcheck shell=bash
# Commands: status, doctor, reset-password. The API CLI is the primary source;
# a small local fallback keeps the commands useful on a half-installed host
# (it never reads or prints secrets).

aip_require_install() {
  if ! aip_installed && ! aip_api_cli_available; then
    aip_error "ai-proxy is not installed on this machine"
    aip_hint "run ./install.sh first"
    exit 1
  fi
}

aip_certificate_summary() {
  local ip=$1
  local out end
  if [ -z "$ip" ] || ! aip_have_cmd openssl; then
    printf 'unavailable'
    return 0
  fi
  if ! out="$(openssl s_client -4 -connect "${ip}:${AIP_PORT_PANEL}" -servername "$ip" \
    -verify_return_error -verify_ip "$ip" </dev/null 2>/dev/null)"; then
    printf 'unavailable'
    return 0
  fi
  if ! end="$(printf '%s' "$out" | openssl x509 -noout -enddate 2>/dev/null)"; then
    printf 'unavailable'
    return 0
  fi
  printf 'trusted until %s' "$(date -u -d "${end#notAfter=}" +%F 2>/dev/null || printf 'unknown')"
}

aip_certificate_days_left() {
  local ip=$1
  local out end
  if ! out="$(openssl s_client -4 -connect "${ip}:${AIP_PORT_PANEL}" -servername "$ip" \
    -verify_return_error -verify_ip "$ip" </dev/null 2>/dev/null)"; then
    return 1
  fi
  if ! end="$(printf '%s' "$out" | openssl x509 -noout -enddate 2>/dev/null)"; then
    return 1
  fi
  local end_epoch now_epoch
  end_epoch="$(date -u -d "${end#notAfter=}" +%s 2>/dev/null)" || return 1
  now_epoch="$(date -u +%s)"
  printf '%s\n' "$(( (end_epoch - now_epoch) / 86400 ))"
}

aip_token_counters() {
  if [ ! -f "$AIP_DB" ] || [ ! -x "$AIP_API_PYTHON" ]; then
    return 1
  fi
  "$AIP_API_PYTHON" - "$AIP_DB" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    rows = connection.execute(
        "SELECT provider, COUNT(*) FROM token GROUP BY provider ORDER BY provider"
    ).fetchall()
finally:
    connection.close()
if not rows:
    print("  none")
for provider, count in rows:
    print(f"  {provider}: {count}")
PY
}

aip_fallback_status() {
  local ip version commit unit state
  ip="$(aip_resolve_ip)"
  if [ -z "$ip" ]; then
    ip="unknown"
  fi
  version="$(aip_git_version)"
  commit="$(aip_git_commit)"
  if [ -z "$commit" ]; then
    commit="unknown"
  fi
  printf 'Address:     https://%s:%s\n' "$ip" "$AIP_PORT_PANEL"
  printf 'Version:     %s (%s)\n' "$version" "$commit"
  printf 'Certificate: %s\n' "$(aip_certificate_summary "$ip")"
  printf 'Services:\n'
  for unit in caddy "$AIP_API_UNIT" "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT" "$AIP_REALITY_UNIT" "$AIP_BROWSER_UNIT"; do
    state="$(systemctl is-active "$unit" 2>/dev/null || true)"
    if [ -z "$state" ]; then
      state="unknown"
    fi
    printf '  %-24s %s\n' "$unit" "$state"
  done
  printf 'Tokens:\n'
  if ! aip_token_counters; then
    printf '  unavailable\n'
  fi
}

aip_command_status() {
  aip_require_install
  if aip_installed && aip_api_cli_available; then
    aip_api_cli status
    return $?
  fi
  aip_fallback_status
}

# --- doctor fallback ---------------------------------------------------------

AIP_DOCTOR_FAILURES=0

aip_doctor_result() {
  local status=$1
  local name=$2
  local detail=$3
  if [ "$status" = ok ]; then
    printf 'OK   %-22s %s\n' "$name" "$detail"
  else
    printf 'FAIL %-22s %s\n' "$name" "$detail"
    AIP_DOCTOR_FAILURES=$((AIP_DOCTOR_FAILURES + 1))
  fi
}

aip_doctor_service_check() {
  local unit=$1
  if systemctl is-active --quiet "$unit" 2>/dev/null; then
    aip_doctor_result ok "$unit" "active"
  else
    aip_doctor_result fail "$unit" "not active"
  fi
}

aip_doctor_port_check() {
  local port=$1
  local rc=0
  aip_port_listening "$port" || rc=$?
  if [ "$rc" -eq 0 ]; then
    aip_doctor_result ok "port $port" "listening"
  else
    aip_doctor_result fail "port $port" "not listening"
  fi
}

aip_doctor_certificate_check() {
  local ip
  local days
  if ! ip="$(aip_resolve_ip)" || [ -z "$ip" ]; then
    aip_doctor_result fail "certificate" "no public IPv4 known"
    return 0
  fi
  if ! days="$(aip_certificate_days_left "$ip")"; then
    aip_doctor_result fail "certificate" "no trusted certificate for $ip"
    return 0
  fi
  if [ "$days" -lt 0 ]; then
    aip_doctor_result fail "certificate" "expired"
  elif [ "$days" -lt 2 ]; then
    aip_doctor_result fail "certificate" "expires in $days days; renewal is not working"
  else
    aip_doctor_result ok "certificate" "expires in $days days"
  fi
}

aip_doctor_database_check() {
  local db=$AIP_DB
  local mode
  if [ ! -f "$db" ]; then
    aip_doctor_result fail "database" "missing $db"
    return 0
  fi
  mode="$(stat -c '%a' "$db" 2>/dev/null || true)"
  if [ "$mode" != "600" ]; then
    aip_doctor_result fail "database" "permissions are ${mode:-unknown}, expected 600"
    return 0
  fi
  if aip_api_cli_available && PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" - "$db" <<'PY'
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
    aip_doctor_result ok "database" "0600 root, integrity ok"
  else
    aip_doctor_result fail "database" "integrity check failed"
  fi
}

aip_doctor_disk_check() {
  local free
  free="$(aip_disk_free_mib /)"
  if [ -z "$free" ]; then
    aip_doctor_result fail "disk" "cannot read free space"
  elif [ "$free" -lt 2048 ]; then
    aip_doctor_result fail "disk" "${free} MiB free, below 2048 MiB"
  else
    aip_doctor_result ok "disk" "${free} MiB free on /"
  fi
}

aip_doctor_memory_check() {
  local available minimum=1200 state=stopped
  local meminfo="${AIP_MEMINFO_FILE:-/proc/meminfo}"
  available="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' "$meminfo" 2>/dev/null || true)"
  if systemctl is-active --quiet "$AIP_BROWSER_UNIT" 2>/dev/null; then
    minimum=350
    state=running
  fi
  if [ -z "$available" ]; then
    aip_doctor_result fail "memory" "cannot read MemAvailable"
  elif [ "$available" -lt "$minimum" ]; then
    aip_doctor_result fail "memory" "${available} MiB available with browser $state, below $minimum MiB"
  else
    aip_doctor_result ok "memory" "${available} MiB available with browser $state"
  fi
}

aip_doctor_network_check() {
  if ! curl --silent --fail --max-time 10 --output /dev/null https://github.com; then
    aip_doctor_result fail "network" "no outbound HTTPS connectivity"
  else
    aip_doctor_result ok "network" "outbound HTTPS works"
  fi
  local port
  for port in "$AIP_PORT_CLAUDE_RELAY" "$AIP_PORT_OPENAI_RELAY"; do
    if aip_port_listening "$port" >/dev/null 2>&1; then
      aip_doctor_result ok "relay $port" "listening"
    else
      aip_doctor_result fail "relay $port" "not listening"
    fi
  done
}

aip_doctor_reality_check() {
  aip_doctor_service_check "$AIP_REALITY_UNIT"
  if [ -x "$AIP_XRAY_BIN" ]; then
    aip_doctor_result ok "xray" "$AIP_XRAY_BIN executable"
  else
    aip_doctor_result fail "xray" "$AIP_XRAY_BIN is missing"
    return 0
  fi
  if [ -s "$AIP_REALITY_SERVER_JSON" ]; then
    aip_doctor_result ok "server.json" "present"
  else
    aip_doctor_result fail "server.json" "missing $AIP_REALITY_SERVER_JSON"
  fi
  if [ -s "$AIP_REALITY_CONFIG" ]; then
    aip_doctor_result ok "config.json" "present"
  else
    aip_doctor_result fail "config.json" "missing $AIP_REALITY_CONFIG"
  fi
  aip_doctor_port_check "$AIP_PORT_REALITY"
}

aip_doctor_browser_check() {
  local state
  if systemctl is-active --quiet "$AIP_BROWSER_UNIT" 2>/dev/null; then
    state="active"
  else
    state="stopped (starts on demand)"
  fi
  if [ -d "$AIP_DATA/browser/profile" ]; then
    aip_doctor_result ok "browser" "$state, profile present"
  else
    aip_doctor_result fail "browser" "$state, profile missing"
  fi
}

aip_fallback_doctor() {
  AIP_DOCTOR_FAILURES=0
  local unit
  for unit in caddy "$AIP_API_UNIT" "$AIP_CLAUDE_UNIT" "$AIP_OPENAI_UNIT"; do
    aip_doctor_service_check "$unit"
  done
  aip_doctor_port_check "$AIP_PORT_HTTP"
  aip_doctor_port_check "$AIP_PORT_PANEL"
  aip_doctor_certificate_check
  aip_doctor_database_check
  aip_doctor_disk_check
  aip_doctor_memory_check
  aip_doctor_network_check
  aip_doctor_reality_check
  aip_doctor_browser_check
  if [ "$AIP_DOCTOR_FAILURES" -gt 0 ]; then
    printf '\n%d check(s) failed\n' "$AIP_DOCTOR_FAILURES"
    return 1
  fi
  printf '\nall checks passed\n'
  return 0
}

aip_command_doctor() {
  aip_require_install
  if aip_installed && aip_api_cli_available; then
    local rc=0
    aip_api_cli doctor || rc=$?
    # The API diagnostics cover services, ports, database, disk and memory.
    # These add the live certificate expiry, outbound network and browser state.
    printf '\ninstaller checks:\n'
    AIP_DOCTOR_FAILURES=0
    aip_doctor_certificate_check
    aip_doctor_network_check
    aip_doctor_reality_check
    aip_doctor_browser_check
    if [ "$AIP_DOCTOR_FAILURES" -gt 0 ]; then
      rc=1
    fi
    return "$rc"
  fi
  aip_fallback_doctor
}

# --- reset-password ----------------------------------------------------------

aip_command_reset_password() {
  if [ "$(id -u)" -ne 0 ]; then
    aip_error "reset-password must run as root"
    aip_hint "run it with sudo: sudo ./install.sh reset-password"
    exit 1
  fi
  aip_require_install
  # With OIDC sign-in there is no panel password to replace; the refusal names
  # the file that has to go first.
  aip_oidc_password_enabled || exit 1
  if ! aip_api_cli_available; then
    aip_error "the panel API is not installed, the password cannot be reset"
    aip_hint "run ./install.sh to install it first"
    exit 1
  fi
  aip_acquire_lock
  local output=""
  if ! output="$(aip_api_cli reset-password)"; then
    aip_error "the API could not reset the panel password"
    aip_hint "check journalctl -u $AIP_API_UNIT and run the command again"
    exit 1
  fi
  aip_read_password_line "$output"
  local password="$AIP_NEW_PASSWORD"
  AIP_NEW_PASSWORD=""
  if [ -z "$password" ]; then
    aip_error "the API did not return a new password"
    aip_hint "check journalctl -u $AIP_API_UNIT and run the command again"
    exit 1
  fi
  # The CLI ends every session; the browser is stopped here.
  systemctl stop "$AIP_BROWSER_UNIT" >/dev/null 2>&1 || true
  printf '\nPassword: %s   (shown once)\n\n' "$password"
  printf 'Every session has ended and the browser is stopped.\n'
  printf 'Sign in at https://%s:%s with this password.\n\n' "$(aip_resolve_ip)" "$AIP_PORT_PANEL"
}

aip_command_help() {
  aip_usage
}
