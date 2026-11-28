#!/usr/bin/env bash
# Tests: exactly one temporary directory per run, on the root filesystem, with
# stale leftovers from killed runs removed safely.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_tmpdir: one per-run temp directory on the root filesystem\n'

# --- one directory per run, reused by every command substitution ------------
run_dir="$AIP_TMPDIR"
assert_ok "the run temp directory exists" test -d "$run_dir"
assert_contains "$run_dir" "ai-proxy-install." "the run directory uses the installer name"
assert_contains "$run_dir" "$AIP_TMPDIR_BASE/" "the run directory lives under the configured base"

first="$(aip_mktempdir)"
second="$(aip_mktempdir)"
third="$(aip_mktempdir)"
assert_eq "$run_dir" "$first" "aip_mktempdir returns the initialised directory"
assert_eq "$first" "$second" "repeated calls return the same directory"
assert_eq "$second" "$third" "every command substitution reuses the same directory"
count="$(find "$AIP_TMPDIR_BASE" -maxdepth 1 -type d -name 'ai-proxy-install.*' | wc -l)"
assert_eq "1" "$count" "only one run directory is created"

# --- cleanup removes it and is idempotent -----------------------------------
aip_cleanup
assert_fails "cleanup removed the run directory" test -e "$run_dir"
assert_eq "" "$AIP_TMPDIR" "cleanup clears AIP_TMPDIR"
assert_rc 0 "a second cleanup succeeds" aip_cleanup

# --- an uninitialised directory is a hard error, not a silent new mkdtemp ---
before_fail="$(find "$AIP_TMPDIR_BASE" -maxdepth 1 -type d -name 'ai-proxy-install.*' | wc -l)"
uninit_rc=0
( AIP_TMPDIR=""; aip_mktempdir ) >/dev/null 2>&1 || uninit_rc=$?
assert_eq "1" "$uninit_rc" "aip_mktempdir fails when the directory was not initialised"
after_fail="$(find "$AIP_TMPDIR_BASE" -maxdepth 1 -type d -name 'ai-proxy-install.*' | wc -l)"
assert_eq "$before_fail" "$after_fail" "the failing call creates no directory"

# --- an explicit AIP_TMPDIR override is respected ---------------------------
custom_dir="$AIP_TEST_TMP/custom-tmp"
mkdir -p "$custom_dir"
AIP_TMPDIR="$custom_dir"
export AIP_TMPDIR
assert_rc 0 "aip_init_tmpdir accepts an existing override" aip_init_tmpdir
assert_eq "$custom_dir" "$(aip_mktempdir)" "the override is returned unchanged"
override_count="$(find "$AIP_TMPDIR_BASE" -maxdepth 1 -type d -name 'ai-proxy-install.*' | wc -l)"
assert_eq "0" "$override_count" "an override does not create a directory in the base"
aip_cleanup
assert_fails "cleanup removes the override directory too" test -e "$custom_dir"

# --- stale leftovers from previous runs are removed -------------------------
stale_base="$AIP_TEST_TMP/stale-base"
mkdir -p "$stale_base/ai-proxy-install.OLD1" "$stale_base/ai-proxy-install.OLD2" "$stale_base/other-tool"
printf 'not a directory\n' > "$stale_base/ai-proxy-install.notadb"
ln -s /tmp "$stale_base/ai-proxy-install.symlink"
stale_tmp="/tmp/ai-proxy-install.stale-$$"
mkdir -p "$stale_tmp"
AIP_TMPDIR_BASE="$stale_base"
aip_cleanup_stale_tmpdirs
assert_fails "stale directory 1 under the base is removed" test -e "$stale_base/ai-proxy-install.OLD1"
assert_fails "stale directory 2 under the base is removed" test -e "$stale_base/ai-proxy-install.OLD2"
assert_fails "a stale directory under /tmp is removed" test -e "$stale_tmp"
assert_ok "an unrelated directory is kept" test -d "$stale_base/other-tool"
assert_ok "a regular file matching the name is kept" test -f "$stale_base/ai-proxy-install.notadb"
assert_ok "a symlink matching the name is kept" test -L "$stale_base/ai-proxy-install.symlink"

# --- the default base is the root filesystem, not the tmpfs /tmp ------------
probe="$(
  # shellcheck disable=SC2016 # the inner script expands its own variables
  env -u AIP_TMPDIR -u AIP_TMPDIR_BASE bash -c '
set -Eeuo pipefail
source "$1/lib/common.sh"
tmp_before=$(find /tmp -maxdepth 1 -type d -name "ai-proxy-install.*" 2>/dev/null | wc -l)
var_before=$(find /var/tmp -maxdepth 1 -type d -name "ai-proxy-install.*" 2>/dev/null | wc -l)
aip_init_tmpdir
dir=$AIP_TMPDIR
tmp_after=$(find /tmp -maxdepth 1 -type d -name "ai-proxy-install.*" 2>/dev/null | wc -l)
var_after=$(find /var/tmp -maxdepth 1 -type d -name "ai-proxy-install.*" 2>/dev/null | wc -l)
case "$dir" in
  /var/tmp/ai-proxy-install.*) location=rootfs ;;
  *) location=wrong ;;
esac
printf "location=%s tmp_before=%s tmp_after=%s var_before=%s var_after=%s
" "$location" "$tmp_before" "$tmp_after" "$var_before" "$var_after"
rm -rf -- "$dir"
' _ "$AIP_TEST_ROOT"
)"
assert_contains "$probe" "location=rootfs" "the default temporary base is /var/tmp on the root filesystem"
probe_tmp_before="$(printf '%s\n' "$probe" | sed -n 's/.*tmp_before=\([0-9]*\).*/\1/p')"
probe_tmp_after="$(printf '%s\n' "$probe" | sed -n 's/.*tmp_after=\([0-9]*\).*/\1/p')"
assert_eq "$probe_tmp_before" "$probe_tmp_after" "no temporary directory is created in /tmp by default"
probe_var_before="$(printf '%s\n' "$probe" | sed -n 's/.*var_before=\([0-9]*\).*/\1/p')"
probe_var_after="$(printf '%s\n' "$probe" | sed -n 's/.*var_after=\([0-9]*\).*/\1/p')"
assert_contains "$probe" "var_after=" "the probe inspected /var/tmp"
assert_eq "$((probe_var_before + 1))" "$probe_var_after" "exactly one directory was created under /var/tmp"

test_summary
