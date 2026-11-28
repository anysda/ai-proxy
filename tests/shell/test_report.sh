#!/usr/bin/env bash
# Tests: report formatting for a first install, a repeated run and development.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_report: result block formatting\n'

ip="82.148.233.138"
password="Abcdefghijklmnopqrstuvwxyz123"
first="$(aip_format_report "$ip" "$password" "2026-12-05" 0)"
assert_contains "$first" "Done" "first run prints Done"
assert_contains "$first" "Panel:    https://82.148.233.138:8443" "first run prints the panel URL on 8443"
assert_contains "$first" "Password: $password   (shown once)" "first run prints the password once"
assert_contains "$first" "Certificate: Let's Encrypt for 82.148.233.138, valid until 2026-12-05" "first run prints the certificate"
assert_contains "$first" "Ports: 80 ACME, 443 Reality, 8443 panel" "first run prints the ports"
assert_contains "$first" "Update: git pull && ./install.sh" "first run prints the update command"
assert_eq "1" "$(printf '%s\n' "$first" | grep -c '^  Password:')" "password line appears exactly once"

repeat="$(aip_format_report "$ip" "" "2026-12-05" 0)"
assert_contains "$repeat" "Password: unchanged" "repeated run says the password is unchanged"
assert_not_contains "$repeat" "$password" "repeated run does not print a password"
assert_not_contains "$repeat" "shown once" "repeated run does not claim a password was shown"
assert_contains "$repeat" "Certificate: Let's Encrypt" "repeated run still prints the certificate"

development="$(aip_format_report "$ip" "" "" 1)"
assert_contains "$development" "Certificate: not verified (development mode)" "development run marks the certificate"
assert_contains "$development" "Password: unchanged" "development run without a new password"

test_summary
