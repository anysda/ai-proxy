#!/usr/bin/env bash
# Tests: anonymous OCI index resolution, release matching and verified extraction.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_panel_oci: authenticated anonymous registry and digest verification\n'
port_file="$AIP_TEST_TMP/registry-port"
python3 "$AIP_TEST_ROOT/tests/shell/fixtures/oci_registry.py" "$port_file" &
server_pid=$!
trap 'kill "$server_pid" >/dev/null 2>&1 || true; wait "$server_pid" >/dev/null 2>&1 || true; rm -rf -- "$AIP_TEST_TMP"' EXIT
for _ in {1..50}; do
  [ -s "$port_file" ] && break
  sleep 0.1
done
assert_ok "the local registry started" test -s "$port_file"
registry="http://127.0.0.1:$(cat "$port_file")"
commit="0123456789abcdef0123456789abcdef01234567"
destination="$AIP_TEST_TMP/panel"

fetch_rc=0
capture python3 "$AIP_TEST_ROOT/infra/panel_oci.py" \
  --registry "$registry" --token-url "$registry/token" fetch "$commit" "$destination" || fetch_rc=$?
assert_eq "0" "$fetch_rc" "the commit index and release artifact verify anonymously"
assert_contains "$AIP_TEST_OUTPUT" "sha256:" "the resolved top-level image digest is returned"
assert_contains "$AIP_TEST_OUTPUT" " 3" "all three panel files are verified"
assert_contains "$(cat "$destination/index.html")" "oci panel" "the panel layer is extracted"
assert_ok "the embedded manifest is retained" test -f "$destination/manifest.json"
assert_ok "the Nuxt asset is extracted" test -f "$destination/_nuxt/app.js"

bad_commit="fedcba9876543210fedcba9876543210fedcba98"
bad_rc=0
capture python3 "$AIP_TEST_ROOT/infra/panel_oci.py" \
  --registry "$registry" --token-url "$registry/token" fetch "$bad_commit" "$AIP_TEST_TMP/bad-panel" || bad_rc=$?
assert_eq "1" "$bad_rc" "a release pointing at another image digest is rejected"
assert_contains "$AIP_TEST_OUTPUT" "does not match the commit tag digest" "the digest mismatch is explained"
assert_fails "a failed release does not deploy panel files" test -f "$AIP_TEST_TMP/bad-panel/index.html"

kill "$server_pid" >/dev/null 2>&1 || true
wait "$server_pid" >/dev/null 2>&1 || true
trap 'rm -rf -- "$AIP_TEST_TMP"' EXIT

test_summary
