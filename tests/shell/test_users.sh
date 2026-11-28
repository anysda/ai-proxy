#!/usr/bin/env bash
# Tests: root-to-browser files use safe types and exact permissions.
# shellcheck disable=SC2016 # literal installer source is asserted below
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_users: browser URL and browser-action FIFO\n'
AIP_DATA="$AIP_TEST_TMP/data"
mkdir -p "$AIP_DATA"

assert_rc 0 "the URL file helper succeeds" aip_ensure_browser_url_file
assert_ok "the URL file is created in the data directory" test -f "$AIP_DATA/browser-url"
assert_eq "640" "$(stat -c '%a' "$AIP_DATA/browser-url")" "only the browser group can read the URL"
assert_eq "" "$(cat "$AIP_DATA/browser-url")" "the URL file starts empty"
printf 'https://mail.google.com/\n' > "$AIP_DATA/browser-url"
aip_ensure_browser_url_file
assert_eq "https://mail.google.com/" "$(cat "$AIP_DATA/browser-url")" "an existing URL is preserved"

assert_rc 0 "the browser-action FIFO is created" aip_ensure_browser_action_fifo
assert_ok "the action path is a FIFO" test -p "$AIP_DATA/browser-action"
assert_eq "660" "$(stat -c '%a' "$AIP_DATA/browser-action")" "root writes and the browser group reads the FIFO"
chmod 0600 "$AIP_DATA/browser-action"
aip_ensure_browser_action_fifo
assert_eq "660" "$(stat -c '%a' "$AIP_DATA/browser-action")" "a repair restores FIFO permissions"

rm "$AIP_DATA/browser-action"
printf 'not a fifo\n' > "$AIP_DATA/browser-action"
invalid_rc=0
( aip_ensure_browser_action_fifo ) >/dev/null 2>&1 || invalid_rc=$?
assert_eq "1" "$invalid_rc" "a regular file at the FIFO path is refused"
rm "$AIP_DATA/browser-action"
ln -s /tmp "$AIP_DATA/browser-action"
invalid_rc=0
( aip_ensure_browser_action_fifo ) >/dev/null 2>&1 || invalid_rc=$?
assert_eq "1" "$invalid_rc" "a symlink at the FIFO path is refused"

# --- aip-reality account -----------------------------------------------------
stub_dir="$AIP_TEST_TMP/bin"
mkdir -p "$stub_dir"
cat > "$stub_dir/useradd" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$AIP_TEST_USERADD_LOG"
STUB
chmod 0755 "$stub_dir/useradd"
PATH="$stub_dir:$PATH"
export PATH
AIP_TEST_USERADD_LOG="$AIP_TEST_TMP/useradd.log"
export AIP_TEST_USERADD_LOG
: > "$AIP_TEST_USERADD_LOG"
# shellcheck disable=SC2317 # shadowing the system id is the point of the test
id() {
  if [ "${1:-}" = "-u" ] && [ "${2:-}" = "aip-reality" ]; then
    return 1
  fi
  command id "$@"
}
assert_rc 0 "the aip-reality account is created" aip_ensure_user aip-reality /var/lib/ai-proxy/reality
useradd_log="$(cat "$AIP_TEST_USERADD_LOG")"
assert_contains "$useradd_log" "--system" "aip-reality is a system account"
assert_contains "$useradd_log" "--no-create-home" "aip-reality has no created home"
assert_contains "$useradd_log" "--home-dir /var/lib/ai-proxy/reality" "aip-reality names its data directory"
assert_contains "$useradd_log" "--user-group aip-reality" "aip-reality gets its own group"
case "$useradd_log" in
  *nologin* | *"/bin/false"*) pass "aip-reality cannot log in" ;;
  *) fail "aip-reality has no login shell: $useradd_log" ;;
esac

users_content="$(cat "$AIP_TEST_ROOT/lib/users.sh")"
assert_contains "$users_content" "aip_ensure_user aip-reality" "the users step creates aip-reality"
assert_contains "$users_content" '"$AIP_REALITY_DIR" root "$AIP_REALITY_USER" 0750' \
  "the Reality directory belongs to root:aip-reality with mode 0750"

test_summary
