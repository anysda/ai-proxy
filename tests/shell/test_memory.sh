#!/usr/bin/env bash
# Tests: the 2 GiB host keeps 1200 MiB available while the browser is stopped.
# shellcheck disable=SC2034 # sourced installer functions consume these overrides
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup
# shellcheck source=../../lib/commands.sh
# shellcheck disable=SC1091
source "$AIP_TEST_ROOT/lib/commands.sh"
# shellcheck source=../../lib/verify.sh
# shellcheck disable=SC1091
source "$AIP_TEST_ROOT/lib/verify.sh"

printf 'test_memory: available memory with the browser stopped\n'
stub_dir="$AIP_TEST_TMP/bin"
mkdir -p "$stub_dir"
cat > "$stub_dir/systemctl" <<'STUB'
#!/usr/bin/env bash
exit "${AIP_TEST_BROWSER_ACTIVE:-1}"
STUB
chmod 0755 "$stub_dir/systemctl"
PATH="$stub_dir:$PATH"
export PATH
AIP_TEST_BROWSER_ACTIVE=1
export AIP_TEST_BROWSER_ACTIVE
meminfo="$AIP_TEST_TMP/meminfo"
AIP_MEMINFO_FILE="$meminfo"

printf 'MemAvailable: 1331200 kB\n' > "$meminfo"
AIP_DOCTOR_FAILURES=0
assert_rc 0 "1300 MiB available passes doctor with browser stopped" aip_doctor_memory_check
assert_eq "0" "$AIP_DOCTOR_FAILURES" "the stopped memory check records no failure"
printf 'MemAvailable: 1227776 kB\n' > "$meminfo"
AIP_DOCTOR_FAILURES=0
aip_doctor_memory_check >/dev/null
assert_eq "1" "$AIP_DOCTOR_FAILURES" "1199 MiB available fails doctor with browser stopped"

printf 'MemAvailable: 1228800 kB\n' > "$meminfo"
assert_rc 0 "exactly 1200 MiB passes final verification" aip_verify_stopped_memory
# 1228800 kB is exactly 1200 MiB; lower it below the boundary.
printf 'MemAvailable: 1227776 kB\n' > "$meminfo"
low_rc=0
( aip_verify_stopped_memory ) >/dev/null 2>&1 || low_rc=$?
assert_eq "1" "$low_rc" "below 1200 MiB fails final verification"

AIP_TEST_BROWSER_ACTIVE=0
printf 'MemAvailable: 409600 kB\n' > "$meminfo"
AIP_DOCTOR_FAILURES=0
aip_doctor_memory_check >/dev/null
assert_eq "0" "$AIP_DOCTOR_FAILURES" "a running browser uses the separate responsive-services threshold"

test_summary
