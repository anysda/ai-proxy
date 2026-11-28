#!/usr/bin/env bash
# Tests: browser timezone validation and the non-secret install marker.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_configs: timezone and install marker\n'
AIP_INSTALL_JSON="$AIP_TEST_TMP/install.json"

assert_ok "an IANA region timezone is accepted" aip_valid_timezone America/New_York
assert_ok "UTC is accepted" aip_valid_timezone UTC
assert_fails "an absolute timezone path is rejected" aip_valid_timezone /etc/passwd
assert_fails "timezone traversal is rejected" aip_valid_timezone ../../etc/passwd
assert_fails "an empty timezone is rejected" aip_valid_timezone ""
mkdir -p "$AIP_TEST_TMP/bin"
printf '#!/usr/bin/env bash\nexit 1\n' > "$AIP_TEST_TMP/bin/curl"
chmod 0755 "$AIP_TEST_TMP/bin/curl"
# shellcheck disable=SC2034 # aip_detect_egress_timezone reads the public address.
AIP_PUBLIC_IP=82.148.233.138
assert_eq America/New_York "$(PATH="$AIP_TEST_TMP/bin:$PATH" aip_detect_egress_timezone)" "GeoIP failure uses the US East fallback"

aip_write_install_json "82.148.233.138" "1.2.3" "0123456789abcdef0123456789abcdef01234567"
assert_ok "install.json exists" test -f "$AIP_INSTALL_JSON"
assert_eq "600" "$(stat -c '%a' "$AIP_INSTALL_JSON")" "install.json is 0600"
python3 - "$AIP_INSTALL_JSON" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1]))
assert data["ip"] == "82.148.233.138", data
assert data["version"] == "1.2.3", data
assert data["commit"] == "0123456789abcdef0123456789abcdef01234567", data
assert data["panel_url"] == "https://82.148.233.138:8443", data
assert data["installed_at"].endswith("+00:00"), data
assert "password" not in json.dumps(data).lower(), data
PY
assert_contains "$(cat "$AIP_INSTALL_JSON")" "82.148.233.138" "install.json contains the address"

test_summary
