#!/usr/bin/env bash
# Tests: the oidc.yaml contract, the 0600 installed copy and the no-password mode.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_oidc: oidc.yaml validation and the no-password mode\n'

aip_oidc_write() {
  local path=$1
  local issuer=${2:-https://authentik.example/application/o/ai-proxy/}
  local redirect=${3:-https://203.0.113.7/api/auth/oidc/callback}
  local subs=${4:-$'  - owner-sub-1\n  - owner-sub-2'}
  cat > "$path" <<EOF
# Authentik application that signs the owner in
issuer: $issuer
client_id: ai-proxy
client_secret: "client-secret-value"
redirect_url: $redirect
allowed_subs:
$subs
EOF
}

good="$AIP_TEST_TMP/oidc-good.yaml"
aip_oidc_write "$good"
assert_ok "a complete oidc.yaml is accepted" aip_oidc_validate_file "$good"

bad="$AIP_TEST_TMP/oidc-bad.yaml"
assert_fails "a missing oidc.yaml is rejected" aip_oidc_validate_file "$AIP_TEST_TMP/absent.yaml"
ln -s "$good" "$AIP_TEST_TMP/oidc-link.yaml"
assert_fails "a symlinked oidc.yaml is rejected" aip_oidc_validate_file "$AIP_TEST_TMP/oidc-link.yaml"

grep -v '^issuer:' "$good" > "$bad"
assert_rc 1 "a missing issuer is rejected" aip_oidc_validate_file "$bad"
capture aip_oidc_validate_file "$bad" || true
assert_contains "$AIP_TEST_OUTPUT" "missing key issuer" "the refusal names the missing issuer"

sed 's/^client_id: .*/client_id:/' "$good" > "$bad"
assert_rc 1 "an empty client_id is rejected" aip_oidc_validate_file "$bad"

sed 's|^issuer: https://|issuer: http://|' "$good" > "$bad"
assert_rc 1 "an http issuer is rejected" aip_oidc_validate_file "$bad"

sed 's/^client_secret: .*/client_secret: two words/' "$good" > "$bad"
assert_rc 1 "an unquoted value with spaces is rejected" aip_oidc_validate_file "$bad"

printf 'issuer: https://idp.example/\nclient_id: panel\nclient_secret: s\nredirect_url: https://p.example/api/auth/oidc/callback\nallowed_subs: []\n' > "$bad"
assert_rc 1 "an inline allowed_subs is rejected" aip_oidc_validate_file "$bad"

printf 'issuer: https://idp.example/\nclient_id: panel\nclient_secret: s\nredirect_url: https://p.example/api/auth/oidc/callback\nallowed_subs:\n' > "$bad"
assert_rc 1 "an empty allowed_subs list is rejected" aip_oidc_validate_file "$bad"
capture aip_oidc_validate_file "$bad" || true
assert_contains "$AIP_TEST_OUTPUT" "at least one sub" "the refusal explains that a sub is required"

printf 'issuer: https://idp.example/\nclient_id: panel\nclient_secret: s\nredirect_url: https://p.example/api/auth/oidc/callback\nallowed_subs:\n  -\n' > "$bad"
assert_rc 1 "an empty allowed_subs item is rejected" aip_oidc_validate_file "$bad"

printf 'issuer: https://idp.example/\nclient_id: panel\nclient_secret: s\nredirect_url: https://p.example/api/auth/oidc/callback\nallowed_subs:\n  - owner\nunknown_key: true\n' > "$bad"
assert_rc 1 "an unknown key is rejected" aip_oidc_validate_file "$bad"

grep -v '^allowed_subs:' "$good" | grep -v '^  - ' > "$bad"
assert_rc 1 "a missing allowed_subs is rejected" aip_oidc_validate_file "$bad"
capture aip_oidc_validate_file "$bad" || true
assert_contains "$AIP_TEST_OUTPUT" "missing key allowed_subs" "the refusal names allowed_subs"
assert_not_contains "$AIP_TEST_OUTPUT" "client-secret-value" "the refusal never echoes the secret"

# Preflight refuses before the first change and says so.
export AIP_OIDC_SOURCE="$bad"
rc=0
preflight_output="$( (aip_preflight_oidc) 2>&1 )" || rc=$?
assert_eq 1 "$rc" "preflight refuses an invalid oidc.yaml"
assert_contains "$preflight_output" "is invalid" "the refusal names the config"
assert_contains "$preflight_output" "nothing changed" "the refusal promises that nothing changed"
export AIP_OIDC_SOURCE="$good"
assert_ok "preflight accepts a valid oidc.yaml" aip_preflight_oidc

# The installed copy is a 0600 secret and an unchanged rerun keeps it.
export AIP_ETC="$AIP_TEST_TMP/etc"
mkdir -p "$AIP_ETC"
export AIP_OIDC_CONFIG="$AIP_ETC/oidc.yaml"
export AIP_OIDC_CONFIG_CHANGED=0
aip_oidc_copy_config
assert_eq "600" "$(stat -c '%a' "$AIP_OIDC_CONFIG")" "the installed oidc.yaml is 0600"
assert_ok "the installed copy matches the repository file" cmp -s "$good" "$AIP_OIDC_CONFIG"
assert_eq 1 "$AIP_OIDC_CONFIG_CHANGED" "a new config reports the change for the API restart"
export AIP_OIDC_CONFIG_CHANGED=0
aip_oidc_copy_config
assert_eq 0 "$AIP_OIDC_CONFIG_CHANGED" "an unchanged rerun reports no change"
chmod 0644 "$AIP_OIDC_CONFIG"
aip_oidc_copy_config
assert_eq "600" "$(stat -c '%a' "$AIP_OIDC_CONFIG")" "an unchanged rerun repairs the 0600 mode"
assert_eq 0 "$(find "$AIP_ETC" -maxdepth 1 -name '.oidc.yaml.tmp' | wc -l)" "no temporary file is left behind"

# The unit reads the config path from api.env.
api_env="$AIP_ETC/api.env"
printf 'AI_PROXY_IP=203.0.113.7\n' > "$api_env"
# shellcheck disable=SC2034 # read by aip_oidc_apply_api_env
AIP_OIDC_ENABLED=1
aip_oidc_apply_api_env
aip_oidc_apply_api_env
assert_eq 1 "$(grep -c '^AI_PROXY_OIDC_CONFIG=' "$api_env")" "the OIDC config path is added to api.env once"
assert_contains "$(cat "$api_env")" "AI_PROXY_OIDC_CONFIG=$AIP_OIDC_CONFIG" "api.env points at the installed config"

# reset-password refuses while OIDC replaces the password.
export AIP_OIDC_CONFIG="$AIP_TEST_TMP/etc/absent.yaml"
assert_ok "reset-password stays available without OIDC" aip_oidc_password_enabled
export AIP_OIDC_CONFIG="$AIP_ETC/oidc.yaml"
rc=0
capture aip_oidc_password_enabled || rc=$?
assert_eq 1 "$rc" "reset-password refuses in the OIDC mode"
assert_contains "$AIP_TEST_OUTPUT" "the panel password is disabled" "the refusal names the reason"
assert_contains "$AIP_TEST_OUTPUT" "remove $AIP_OIDC_CONFIG" "the refusal names the file to remove"

# The final report prints the sign-in method instead of a password.
report="$(aip_format_report '203.0.113.7' '' 'Nov 29' 0 1)"
assert_contains "$report" "OIDC only, no panel password" "the report names OIDC sign-in"
assert_not_contains "$report" "Password: " "no password line is printed in the OIDC mode"
plain="$(aip_format_report '203.0.113.7' '' 'Nov 29' 0 0)"
assert_contains "$plain" "Password: unchanged" "without OIDC the report keeps the password line"

# shellcheck disable=SC2016 # the literal source line is what install.sh contains
assert_contains "$(cat "$AIP_TEST_ROOT/install.sh")" 'source "$AIP_REPO_ROOT/lib/oidc.sh"' \
  "install.sh sources the OIDC module"

test_summary
