#!/usr/bin/env bash
# Tests: UFW produces only the four required input rules and filters IPv6.
# shellcheck disable=SC2034 # installer functions consume these overrides
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_firewall: deterministic IPv4 and IPv6 rules\n'
stub_dir="$AIP_TEST_TMP/bin"
mkdir -p "$stub_dir"
log="$AIP_TEST_TMP/ufw.log"
cat > "$stub_dir/ufw" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$AIP_TEST_UFW_LOG"
if [ "${1:-}" = status ]; then
  printf 'Status: active\n'
fi
STUB
chmod 0755 "$stub_dir/ufw"
PATH="$stub_dir:$PATH"
export PATH
AIP_TEST_UFW_LOG="$log"
export AIP_TEST_UFW_LOG
AIP_UFW_DEFAULTS_FILE="$AIP_TEST_TMP/ufw-defaults"
printf 'IPV6=no\nDEFAULT_FORWARD_POLICY="ACCEPT"\n' > "$AIP_UFW_DEFAULTS_FILE"
AIP_DEVELOPMENT=0

assert_rc 0 "firewall configuration succeeds" aip_step_firewall
assert_contains "$(cat "$AIP_UFW_DEFAULTS_FILE")" "IPV6=yes" "UFW filters IPv6 too"
rules="$(cat "$log")"
assert_contains "$rules" "--force reset" "stale foreign allow rules are removed"
assert_contains "$rules" "--force default deny incoming" "incoming traffic is denied by default"
assert_contains "$rules" "--force default allow outgoing" "outgoing traffic is allowed"
for port in 22 80 443 8443; do
  assert_contains "$rules" "allow $port/tcp" "port $port is allowed"
done
assert_not_contains "$rules" "51820" "the AmneziaWG UDP port is gone"
assert_not_contains "$rules" "/udp" "no UDP port is opened"
assert_contains "$(cat "$AIP_UFW_DEFAULTS_FILE")" 'DEFAULT_FORWARD_POLICY="DROP"' \
  "the old VPN forward policy returns to the secure DROP default"
assert_not_contains "$rules" "allow 8444" "the loopback websocket is not exposed"
assert_not_contains "$rules" "allow 5901" "the loopback VNC port is not exposed"

AIP_DEVELOPMENT=1
: > "$log"
aip_step_firewall
assert_eq "" "$(cat "$log")" "development mode leaves the firewall untouched"

# A stand left by a broken update may have no forward policy at all; ufw then
# refuses every command, so the installer repairs the key before the reset.
printf 'IPV6=no\n' > "$AIP_UFW_DEFAULTS_FILE"
: > "$log"
AIP_DEVELOPMENT=0
assert_rc 0 "the firewall step repairs a missing forward policy" aip_step_firewall
assert_contains "$(cat "$AIP_UFW_DEFAULTS_FILE")" 'DEFAULT_FORWARD_POLICY="DROP"' \
  "a missing forward policy is restored as DROP"
assert_contains "$(cat "$log")" "--force reset" "the ruleset is still rebuilt"

test_summary
