#!/usr/bin/env bash
# Tests: preflight refusals use the required format: reason, one action and the
# literal line "nothing changed", with exit code 1.
# shellcheck disable=SC2016 # inner bash scripts expand their own positional parameters
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup
install_ss_stub

printf 'test_preflight: refusal format\n'

# Refusals exit 1 inside a subshell, so the test process survives.
run_refusal() {
  local output_file=$1
  shift
  local rc=0
  ( "$@" ) >"$output_file" 2>&1 || rc=$?
  printf '%s' "$rc"
}

meminfo="$AIP_TEST_TMP/meminfo"
printf 'MemTotal:        524288 kB\n' > "$meminfo"
refusal_out="$AIP_TEST_TMP/refusal.txt"
# shellcheck disable=SC2016 # the inner script expands $1 at runtime
rc="$(run_refusal "$refusal_out" env AIP_MEMINFO_FILE="$meminfo" bash -c '
  source "$1/lib/common.sh"
  source "$1/lib/preflight.sh"
  aip_preflight_ram
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "low RAM refusal exits 1"
assert_contains "$(cat "$refusal_out")" "not enough memory" "low RAM refusal states the reason"
assert_contains "$(cat "$refusal_out")" "action:" "low RAM refusal gives one action"
assert_contains "$(cat "$refusal_out")" "nothing changed" "low RAM refusal ends with nothing changed"

# A private AI_PROXY_IP is refused.
ip_out="$AIP_TEST_TMP/ip-refusal.txt"
# shellcheck disable=SC2016
rc="$(run_refusal "$ip_out" env AI_PROXY_IP=10.1.2.3 bash -c '
  source "$1/lib/common.sh"
  source "$1/lib/preflight.sh"
  aip_preflight_ip
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "private IP refusal exits 1"
assert_contains "$(cat "$ip_out")" "not a public IPv4 address" "private IP refusal states the reason"
assert_contains "$(cat "$ip_out")" "nothing changed" "private IP refusal ends with nothing changed"

# A foreign listener on a fresh install is refused.
listeners="$AIP_TEST_TMP/listeners.txt"
printf 'LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=7,fd=3))\n' > "$listeners"
port_out="$AIP_TEST_TMP/port-refusal.txt"
# shellcheck disable=SC2016
rc="$(run_refusal "$port_out" env AIP_TEST_SS_FILE="$listeners" AIP_MODE=install bash -c '
  source "$1/lib/common.sh"
  source "$1/lib/preflight.sh"
  aip_preflight_ports
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "occupied port refusal exits 1"
assert_contains "$(cat "$port_out")" "already in use" "occupied port refusal states the reason"
assert_contains "$(cat "$port_out")" "action:" "occupied port refusal gives one action"
assert_contains "$(cat "$port_out")" "nothing changed" "occupied port refusal ends with nothing changed"

# A refactor guard: aip_refuse itself must print exactly one action line.
explicit_out="$AIP_TEST_TMP/explicit.txt"
# shellcheck disable=SC2016
rc="$(run_refusal "$explicit_out" bash -c '
  source "$1/lib/common.sh"
  aip_refuse "test reason" "test action"
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "aip_refuse exits 1"
assert_eq "1" "$(grep -c '^action:' "$explicit_out")" "exactly one action line"
assert_eq "1" "$(grep -c '^nothing changed$' "$explicit_out")" "exactly one nothing-changed line"

printf 'MemTotal:        1843200 kB\n' > "$meminfo"
assert_rc 0 "1800 MiB passes the memory gate" env AIP_MEMINFO_FILE="$meminfo" bash -c '
  source "$1/lib/common.sh"; source "$1/lib/preflight.sh"; aip_preflight_ram
' _ "$AIP_TEST_ROOT"
printf 'MemTotal:        1842176 kB\n' > "$meminfo"
rc="$(run_refusal "$refusal_out" env AIP_MEMINFO_FILE="$meminfo" bash -c '
  source "$1/lib/common.sh"; source "$1/lib/preflight.sh"; aip_preflight_ram
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "1799 MiB is refused"
assert_contains "$(cat "$refusal_out")" "1800 MiB" "the refusal states the supported minimum"

release="$AIP_TEST_TMP/os-release"
printf 'ID=debian\nVERSION_ID="13"\n' > "$release"
assert_rc 0 "Debian 13 is accepted" env AIP_OS_RELEASE_FILE="$release" bash -c '
  source "$1/lib/common.sh"; source "$1/lib/preflight.sh"; aip_preflight_os
' _ "$AIP_TEST_ROOT"
printf 'ID=ubuntu\nVERSION_ID="26.04"\n' > "$release"
assert_rc 0 "Ubuntu 26.04 is accepted in production mode" env AIP_DEVELOPMENT=0 AIP_OS_RELEASE_FILE="$release" bash -c '
  source "$1/lib/common.sh"; source "$1/lib/preflight.sh"; aip_preflight_os
' _ "$AIP_TEST_ROOT"
printf 'ID=ubuntu\nVERSION_ID="25.10"\n' > "$release"
rc="$(run_refusal "$refusal_out" env AIP_OS_RELEASE_FILE="$release" bash -c '
  source "$1/lib/common.sh"; source "$1/lib/preflight.sh"; aip_preflight_os
' _ "$AIP_TEST_ROOT")"
assert_eq "1" "$rc" "an unsupported Ubuntu release is refused"
assert_contains "$(cat "$refusal_out")" "Debian 13 amd64 or Ubuntu 26.04 amd64 is required" \
  "the OS refusal names both supported platforms"

source "$AIP_TEST_ROOT/lib/preflight.sh"
# shellcheck disable=SC2317 # invoked indirectly by the sourced preflight
systemctl() { [ "$*" = "is-active --quiet $AIP_BROWSER_UNIT" ]; }
rc="$(run_refusal "$refusal_out" aip_preflight_browser_idle)"
# An ordinary fresh installation does not check a unit it has not installed.
assert_eq '0' "$rc" 'fresh installation does not require an existing browser unit'
AIP_MODE=repair
rc="$(run_refusal "$refusal_out" aip_preflight_browser_idle)"
assert_eq '1' "$rc" 'repair protects an active browser'
assert_contains "$(<"$refusal_out")" 'nothing changed' 'busy browser refusal precedes changes'
systemctl() { return 3; }
assert_ok 'repair can proceed when the browser is inactive' aip_preflight_browser_idle

test_summary
