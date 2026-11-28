#!/usr/bin/env bash
# Tests: component detection, verified downloads and Chrome apt-source cleanup.
# shellcheck disable=SC2034 # installer functions consume these overrides
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_components: pins, hashes and apt-source cleanup\n'
AIP_VERSIONS_FILE="$AIP_TEST_ROOT/tests/shell/fixtures/versions.yml"
AIP_OPT="$AIP_TEST_TMP/opt"
mkdir -p "$AIP_OPT/bin"

cat > "$AIP_OPT/bin/caddy" <<'STUB'
#!/usr/bin/env bash
printf 'v9.9.9 h1:fake\n'
STUB
chmod 0755 "$AIP_OPT/bin/caddy"
cat > "$AIP_OPT/bin/cli-proxy-api" <<'STUB'
#!/usr/bin/env bash
printf 'CLIProxyAPI Version: 7.7.7, Commit: deadbeef, BuiltAt: 2026-01-01T00:00:00Z\n'
STUB
chmod 0755 "$AIP_OPT/bin/cli-proxy-api"
cat > "$AIP_OPT/bin/xray" <<'STUB'
#!/usr/bin/env bash
[ "${1:-}" = version ] || exit 1
printf 'Xray 9.9.9 (Xray, Penetrates Everything.)\n'
STUB
chmod 0755 "$AIP_OPT/bin/xray"

assert_ok "caddy at the pinned version is detected" aip_caddy_current 9.9.9
assert_fails "a different caddy version is not accepted" aip_caddy_current 9.9.8
assert_ok "a staged caddy binary can be checked before activation" aip_caddy_current 9.9.9 "$AIP_OPT/bin/caddy"
assert_ok "the relay at the pinned version is detected" aip_cliproxyapi_current 7.7.7
assert_fails "a different relay version is not accepted" aip_cliproxyapi_current 7.7.8
assert_ok "xray at the pinned version is detected" aip_xray_current 9.9.9 "$AIP_OPT/bin/xray"
assert_fails "a different xray version is not accepted" aip_xray_current 9.9.8 "$AIP_OPT/bin/xray"
assert_fails "a missing xray binary is not accepted" aip_xray_current 9.9.9 "$AIP_OPT/bin/absent"

printf 'component payload\n' > "$AIP_TEST_TMP/payload"
digest="$(aip_sha256_file "$AIP_TEST_TMP/payload")"
AIP_DEVELOPMENT=0
assert_rc 0 "a matching SHA-256 passes verification" aip_verify_download "$AIP_TEST_TMP/payload" "$digest" "fixture"
mismatch_rc=0
( aip_verify_download "$AIP_TEST_TMP/payload" "0000000000000000000000000000000000000000000000000000000000000000" "fixture" ) \
  >/dev/null 2>&1 || mismatch_rc=$?
assert_eq "1" "$mismatch_rc" "a SHA-256 mismatch fails verification"
AIP_DEVELOPMENT=1
dev_rc=0
dev_output="$( ( aip_verify_download "$AIP_TEST_TMP/payload" "0000000000000000000000000000000000000000000000000000000000000000" "fixture" ) 2>&1 )" || dev_rc=$?
assert_eq "0" "$dev_rc" "development mode explicitly skips hash verification"
assert_contains "$dev_output" "development mode" "the development skip is announced"

sources_dir="$AIP_TEST_TMP/sources.list.d"
mkdir -p "$sources_dir/backup"
printf 'deb https://dl.google.com/linux/chrome/deb/ stable main\n' > "$sources_dir/google-chrome.list"
printf 'Types: deb\nURIs: https://dl.google.com/linux/chrome/deb/\n' > "$sources_dir/google-chrome.sources"
printf 'leftover\n' > "$sources_dir/google-chrome.sources.save"
printf 'Types: deb\nURIs: https://deb.debian.org/debian\n' > "$sources_dir/debian.sources"
printf 'nested\n' > "$sources_dir/backup/google-chrome.list"
ln -s /etc/hostname "$sources_dir/google-chrome.link"
AIP_APT_SOURCES_DIR="$sources_dir"
assert_rc 0 "Chrome apt source cleanup succeeds" aip_remove_chrome_apt_source
assert_fails "the one-line Chrome source is removed" test -e "$sources_dir/google-chrome.list"
assert_fails "the DEB822 Chrome source is removed" test -e "$sources_dir/google-chrome.sources"
assert_fails "dpkg source leftovers are removed" test -e "$sources_dir/google-chrome.sources.save"
assert_ok "an unrelated Debian source is kept" test -e "$sources_dir/debian.sources"
assert_ok "a nested directory is not touched" test -e "$sources_dir/backup/google-chrome.list"
assert_ok "a symlink is not deleted" test -L "$sources_dir/google-chrome.link"
AIP_APT_SOURCES_DIR="$AIP_TEST_TMP/absent"
assert_rc 0 "a missing sources directory is harmless" aip_remove_chrome_apt_source

test_summary
