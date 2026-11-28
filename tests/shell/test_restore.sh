#!/usr/bin/env bash
# Tests: restoring a snapshot repairs the owners and modes the services read.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_restore: snapshot restore repairs config permissions\n'
install_root="$AIP_TEST_TMP/install"
snapshot_dir="$AIP_TEST_TMP/snapshot"
mkdir -p "$install_root/etc/relay" "$install_root/data/secrets" "$snapshot_dir/etc/relay"
python3 - "$snapshot_dir/panel.db" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1])
connection.execute("CREATE TABLE marker (value TEXT)")
connection.commit()
connection.close()
PY
printf 'caddy\n' > "$snapshot_dir/etc/Caddyfile"
printf 'api\n' > "$snapshot_dir/etc/api.env"
printf 'browser\n' > "$snapshot_dir/etc/browser.env"
printf 'UTC\n' > "$snapshot_dir/etc/browser-timezone"
printf 'claude\n' > "$snapshot_dir/etc/relay/claude.yaml"
printf 'openai\n' > "$snapshot_dir/etc/relay/openai.yaml"
printf 'claude\n' > "$install_root/etc/relay/claude.yaml"
printf 'openai\n' > "$install_root/etc/relay/openai.yaml"
printf 'secret\n' > "$install_root/data/secrets/relay-claude.key"
printf 'secret\n' > "$install_root/data/secrets/relay-openai.key"
printf 'https://example.com/\n' > "$install_root/data/browser-url"
chmod 0600 "$install_root/etc/relay/claude.yaml" "$install_root/etc/relay/openai.yaml"
chmod 0700 "$install_root/etc/relay"
chmod 0666 "$install_root/data/secrets/relay-claude.key" "$install_root/data/secrets/relay-openai.key"
chmod 0666 "$install_root/data/browser-url"

restored="$(
  PYTHONPATH="$AIP_TEST_ROOT/api/src" python3 - "$install_root" "$snapshot_dir" <<'PY'
import sys
from pathlib import Path

from ai_proxy_api import snapshot
from ai_proxy_api.settings import InstallPaths

root = Path(sys.argv[1])
paths = InstallPaths(
    ip="203.0.113.7",
    etc=root / "etc",
    data=root / "data",
    opt=root / "opt",
    db=root / "data" / "panel.db",
)
chowned: list[str] = []
snapshot._chown = lambda path, user, group: chowned.append(f"{path.name}:{user}:{group}")
snapshot.restore_snapshot(paths, Path(sys.argv[2]))
print("\n".join(chowned))
PY
)"

assert_eq "644" "$(stat -c '%a' "$install_root/etc/Caddyfile")" "the Caddyfile is 0644 again"
assert_eq "600" "$(stat -c '%a' "$install_root/etc/api.env")" "api.env is 0600 again"
assert_eq "600" "$(stat -c '%a' "$install_root/etc/browser.env")" "browser.env is 0600 again"
assert_eq "644" "$(stat -c '%a' "$install_root/etc/browser-timezone")" "browser-timezone is 0644 again"
assert_eq "660" "$(stat -c '%a' "$install_root/etc/relay/claude.yaml")" "relay configs are 0660 again"
assert_eq "770" "$(stat -c '%a' "$install_root/etc/relay")" "the relay directory is 0770 again"
assert_eq "600" "$(stat -c '%a' "$install_root/data/secrets/relay-claude.key")" "relay secrets are 0600 again"
assert_eq "640" "$(stat -c '%a' "$install_root/data/browser-url")" "browser-url is 0640 again"
assert_contains "$restored" "Caddyfile:root:caddy" "the Caddyfile returns to root:caddy"
assert_contains "$restored" "relay:root:relay" "the relay directory returns to root:relay"
assert_contains "$restored" "claude.yaml:root:relay" "relay configs return to root:relay"
assert_contains "$restored" "relay-claude.key:root:root" "relay secrets return to root:root"
assert_contains "$restored" "browser-url:root:browser" "browser-url returns to root:browser"

# A service that failed to start during the update is inactive at rollback time.
# Restart from the pre-update set, not the failed system's current state.
systemctl() {
  printf '%s\n' "$*" >> "$AIP_TEST_TMP/systemctl.calls"
  [ "$1" != is-active ]
}
aip_api_cli() { return 0; }
# shellcheck disable=SC2034 # read by the rollback function sourced in test_setup
AIP_PREUPDATE_UNITS=(ai-proxy-api caddy)
AIP_SNAPSHOT_PATH="$snapshot_dir" AIP_ROLLBACK_ARMED=1 aip_rollback
assert_contains "$(<"$AIP_TEST_TMP/systemctl.calls")" 'start ai-proxy-api' "failed API restarts after restore"
assert_contains "$(<"$AIP_TEST_TMP/systemctl.calls")" 'start caddy' "previously active ingress restarts"

test_summary
