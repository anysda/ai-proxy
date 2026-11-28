#!/usr/bin/env bash
# Tests: the loopback filter starts first, the on-demand browser and the
# selective restarts.
# shellcheck disable=SC1091,SC2034 # sourced installer functions consume these variables
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup
# shellcheck source=../../lib/python.sh
source "$AIP_TEST_ROOT/lib/python.sh"
# shellcheck source=../../lib/units.sh
source "$AIP_TEST_ROOT/lib/units.sh"
# shellcheck source=../../lib/services.sh
source "$AIP_TEST_ROOT/lib/services.sh"

printf 'test_services: loopback first, on-demand browser and selective restarts\n'
stub_dir="$AIP_TEST_TMP/bin"
mkdir -p "$stub_dir"
log="$AIP_TEST_TMP/systemctl.log"
cat > "$stub_dir/systemctl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$AIP_TEST_SYSTEMCTL_LOG"
if [ "${1:-}" = reload ] && [ "${AIP_TEST_SYSTEMCTL_FAIL_RELOAD:-0}" = 1 ]; then
  exit 1
fi
STUB
chmod 0755 "$stub_dir/systemctl"
PATH="$stub_dir:$PATH"
export PATH
AIP_TEST_SYSTEMCTL_LOG="$log"
export AIP_TEST_SYSTEMCTL_LOG
: > "$log"
aip_enable_units
enable_output="$(cat "$log")"
assert_contains "$enable_output" "enable ai-proxy-loopback" "the loopback filter is enabled"
assert_contains "$enable_output" "enable ai-proxy-noipv6" "the IPv6 guard is enabled at boot"
assert_contains "$enable_output" "enable ai-proxy-api" "the API is enabled"
assert_contains "$enable_output" "enable caddy" "caddy is enabled"
assert_contains "$enable_output" "enable ai-proxy-reality" "the Reality unit is enabled"
assert_not_contains "$enable_output" "ai-proxy-vpn" "no AmneziaWG unit is enabled"
assert_contains "$enable_output" "disable ai-proxy-browser" "the browser is explicitly disabled at boot"
assert_not_contains "$enable_output" "enable ai-proxy-browser" "the browser is never enabled"

aip_systemd_available() { return 0; }
AIP_MODE=install
AIP_LOOPBACK_CHANGED=0
# shellcheck disable=SC2317 # called indirectly by the sourced step functions
aip_service_active() { return 1; }
: > "$log"
aip_step_services
install_output="$(cat "$log")"
assert_contains "$install_output" "start ai-proxy-loopback" "a fresh install starts the loopback filter"
assert_contains "$install_output" "start ai-proxy-noipv6" "a fresh install starts the IPv6 guard"
assert_contains "$install_output" "start ai-proxy-claude" "a fresh install starts the relays"
assert_contains "$install_output" "start ai-proxy-reality" "a fresh install starts Reality"
assert_not_contains "$install_output" "ai-proxy-vpn" "a fresh install starts no AmneziaWG unit"
loopback_line="$(grep -n 'start ai-proxy-loopback' "$log" | head -n 1 | cut -d: -f1)"
relay_line="$(grep -n 'start ai-proxy-claude' "$log" | head -n 1 | cut -d: -f1)"
ipv6_line="$(grep -n 'start ai-proxy-noipv6' "$log" | head -n 1 | cut -d: -f1)"
assert_ok "the loopback filter starts before the relay" test "$loopback_line" -lt "$relay_line"
assert_ok "the IPv6 guard starts before the relay" test "$ipv6_line" -lt "$relay_line"

aip_service_active() { return 0; }
AIP_MODE=repair
AIP_RELAY_UNITS_CHANGED=0
AIP_RELAY_BINARY_CHANGED=0
AIP_RELAY_CONFIG_CHANGED=0
AIP_API_UNIT_CHANGED=0
AIP_API_ENV_CHANGED=0
AIP_API_SOURCE_CHANGED=0
AIP_DB_CHANGED=0
AIP_CADDY_UNIT_CHANGED=0
AIP_CADDY_BINARY_CHANGED=0
AIP_CADDYFILE_CHANGED=0
AIP_BROWSER_UNIT_CHANGED=1
AIP_BROWSER_ASSETS_CHANGED=0
AIP_BROWSER_ENV_CHANGED=0
AIP_BROWSER_TIMEZONE_CHANGED=0
AIP_CHROME_CHANGED=0
: > "$log"
aip_step_services
service_output="$(cat "$log")"
assert_contains "$service_output" "stop ai-proxy-browser" "a changed running browser is stopped"
assert_not_contains "$service_output" "restart" "a browser-only change restarts no always-on service"

AIP_BROWSER_UNIT_CHANGED=0
AIP_LOOPBACK_CHANGED=1
AIP_RELAY_CONFIG_CHANGED=1
: > "$log"
aip_step_services
service_output="$(cat "$log")"
assert_contains "$service_output" "restart ai-proxy-loopback" "a changed filter restarts the loopback unit"
loopback_line="$(grep -n 'restart ai-proxy-loopback' "$log" | head -n 1 | cut -d: -f1)"
relay_line="$(grep -n 'restart ai-proxy-claude' "$log" | head -n 1 | cut -d: -f1)"
assert_ok "the repaired loopback filter restarts before the relay" test "$loopback_line" -lt "$relay_line"

AIP_LOOPBACK_CHANGED=0
AIP_RELAY_CONFIG_CHANGED=0
AIP_CADDYFILE_CHANGED=1
AIP_TEST_SYSTEMCTL_FAIL_RELOAD=1
export AIP_TEST_SYSTEMCTL_FAIL_RELOAD
: > "$log"
aip_step_services
service_output="$(cat "$log")"
assert_contains "$service_output" "reload caddy" "a Caddyfile-only change tries a reload"
assert_contains "$service_output" "restart caddy" "a failed reload falls back to a restart"
assert_not_contains "$service_output" "restart ai-proxy" "a Caddyfile change does not restart the API or relays"

AIP_CADDYFILE_CHANGED=0
AIP_REALITY_CONFIG_CHANGED=1
: > "$log"
aip_step_services
service_output="$(cat "$log")"
assert_contains "$service_output" "restart ai-proxy-reality" "a changed Reality config restarts Reality"
assert_not_contains "$service_output" "ai-proxy-vpn" "no AmneziaWG unit is touched"

# On the migration run caddy still owns 443 until it is reloaded; Reality may
# start only after that.
AIP_CADDYFILE_CHANGED=1
AIP_REALITY_CONFIG_CHANGED=1
AIP_TEST_SYSTEMCTL_FAIL_RELOAD=0
export AIP_TEST_SYSTEMCTL_FAIL_RELOAD
: > "$log"
aip_step_services
caddy_line="$(grep -n 'reload caddy' "$log" | head -n 1 | cut -d: -f1)"
reality_line="$(grep -n 'restart ai-proxy-reality' "$log" | head -n 1 | cut -d: -f1)"
assert_ok "caddy releases TCP 443 before Reality starts" test "$caddy_line" -lt "$reality_line"

test_summary
