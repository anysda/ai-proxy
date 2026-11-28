#!/usr/bin/env bash
# Tests: pinned YAML/JSON version parsing and SHA-256 helpers.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_versions: pinned versions and hashes\n'
AIP_VERSIONS_FILE="$AIP_TEST_ROOT/tests/shell/fixtures/versions.yml"

assert_eq "9.9.9" "$(aip_versions_get "$AIP_VERSIONS_FILE" caddy version)" "caddy version parsed"
assert_eq "cli-proxy-api" "$(aip_versions_get "$AIP_VERSIONS_FILE" cliproxyapi binary)" "relay binary parsed"
assert_eq "1.2.3.4-1" "$(aip_component_pin chrome version)" "chrome version parsed"
assert_eq "v9.9.9" "$(aip_component_pin xray version)" "xray version parsed"
assert_eq "xray" "$(aip_component_pin xray binary)" "xray archive binary parsed"
assert_eq "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd" \
  "$(aip_component_pin chrome sha256)" "component pin helper returns the hash"
assert_fails "missing component is an error" aip_versions_get "$AIP_VERSIONS_FILE" nosuch version
assert_fails "missing key is an error" aip_versions_get "$AIP_VERSIONS_FILE" caddy nosuch
assert_fails "missing file is an error" aip_versions_get "$AIP_TEST_TMP/absent.yml" caddy version
assert_ok "production pins use the required file name" test -f "$AIP_TEST_ROOT/infra/versions.yml"
assert_fails "the old pin file is removed" test -e "$AIP_TEST_ROOT/infra/versions.toml"
assert_fails "KasmVNC is not a downloaded component" aip_component_pin kasmvnc version

printf 'hello\n' > "$AIP_TEST_TMP/hello.txt"
expected="5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03"
assert_eq "$expected" "$(aip_sha256_file "$AIP_TEST_TMP/hello.txt")" "SHA-256 of a known file"

test_summary
