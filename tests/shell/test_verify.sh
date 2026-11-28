#!/usr/bin/env bash
# Tests: the installer never puts a password, session token or cookie header
# into an external command's arguments, where /proc exposes them.
# shellcheck disable=SC2016 # single-quoted assertions intentionally match literal shell variables
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup
# shellcheck source=../../lib/verify.sh
# shellcheck disable=SC1091
source "$AIP_TEST_ROOT/lib/verify.sh"

printf 'test_verify: secrets stay out of process arguments\n'
verify_content="$(cat "$AIP_TEST_ROOT/lib/verify.sh")"
assert_not_contains "$verify_content" 'json.dumps({"password": sys.argv' \
  "the login password is not passed to Python in argv"
assert_contains "$verify_content" 'json.dumps({"password": sys.stdin.read()})' \
  "the login password reaches Python through stdin"
assert_not_contains "$verify_content" '--data "$json"' "the login body is not passed to curl in argv"
assert_not_contains "$verify_content" 'Cookie: ai_proxy_session=$AIP_VERIFY_SESSION_TOKEN' \
  "the session token is not passed to curl in argv"
assert_not_contains "$verify_content" '--cookie "$AIP_VERIFY_COOKIE_JAR"' "the cookie jar is not passed with --cookie"
assert_contains "$verify_content" '--data @"$body"' "the login body reaches curl from a file"
assert_contains "$verify_content" '--config "$curl_config"' "cookies and headers reach curl from a config file"

AIP_PUBLIC_IP="203.0.113.7"
AIP_VERIFY_SESSION_TOKEN="session-token-value"
AIP_VERIFY_COOKIE_JAR=""
curl_config="$AIP_TEST_TMP/auth.curl"
aip_verify_curl_config "$curl_config" "$AIP_PUBLIC_IP"
assert_eq "600" "$(stat -c '%a' "$curl_config")" "the curl config is 0600"
assert_contains "$(cat "$curl_config")" 'header = "Cookie: ai_proxy_session=session-token-value"' \
  "the curl config carries the session cookie"
assert_contains "$(cat "$curl_config")" 'header = "Origin: https://203.0.113.7:8443"' "the curl config carries the panel origin"

# shellcheck disable=SC2034 # deliberately cleared so the jar branch renders the config
AIP_VERIFY_SESSION_TOKEN=""
AIP_VERIFY_COOKIE_JAR="$AIP_TEST_TMP/cookies.txt"
printf '# Netscape HTTP Cookie File\n' > "$AIP_VERIFY_COOKIE_JAR"
aip_verify_curl_config "$curl_config" "$AIP_PUBLIC_IP"
assert_contains "$(cat "$curl_config")" "cookie = \"$AIP_VERIFY_COOKIE_JAR\"" "the curl config points at the cookie jar"
assert_not_contains "$(cat "$curl_config")" "session-token-value" "a revoked token does not survive in the config"

aip_port_listening() { return 0; }
curl() { printf '%s' "$relay_code"; return "$curl_rc"; }
relay_code=000 curl_rc=7
assert_fails "a refused relay connection is not ready" aip_verify_relays_once
relay_code=503 curl_rc=0
assert_fails "a listening but unavailable relay is not ready" aip_verify_relays_once
relay_code=200
assert_fails "a relay serving models anonymously is not ready" aip_verify_relays_once
relay_code=401
assert_ok "a relay that requires a token is ready" aip_verify_relays_once

test_summary
