#!/usr/bin/env bash
# Tests: command line and development flag parsing.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_args: command and --development parsing\n'

aip_parse_args
assert_eq install "$AIP_COMMAND" "default command is install"
assert_eq 0 "$AIP_DEVELOPMENT" "development is off by default"

aip_parse_args status
assert_eq status "$AIP_COMMAND" "status command parsed"
assert_eq 0 "$AIP_DEVELOPMENT" "status keeps development off"

aip_parse_args doctor --development
assert_eq doctor "$AIP_COMMAND" "doctor command parsed"
assert_eq 1 "$AIP_DEVELOPMENT" "development flag after the command is parsed"

aip_parse_args --development reset-password
assert_eq reset-password "$AIP_COMMAND" "reset-password command parsed"
assert_eq 1 "$AIP_DEVELOPMENT" "development flag before the command is parsed"

aip_parse_args --development
assert_eq install "$AIP_COMMAND" "development alone means install"
assert_eq 1 "$AIP_DEVELOPMENT" "development flag parsed"

aip_parse_args --help
assert_eq help "$AIP_COMMAND" "--help parsed"

assert_rc 2 "--unknown-option is rejected" aip_parse_args --unknown-option
assert_rc 2 "unknown command is rejected" aip_parse_args frobnicate
assert_rc 2 "two commands are rejected" aip_parse_args status doctor

# A failed parse must not leave a stale command behind.
aip_parse_args status
assert_eq status "$AIP_COMMAND" "command survives a later successful parse"

# shellcheck disable=SC2034 # aip_installed reads these path overrides.
AIP_INSTALL_JSON="$AIP_TEST_TMP/missing-install.json"
AIP_DB="$AIP_TEST_TMP/partial.db"
assert_eq install "$(aip_detect_mode)" "missing installation markers mean a fresh install"
printf 'partial database\n' > "$AIP_DB"
assert_eq repair "$(aip_detect_mode)" "a partial database selects repair mode"

capture aip_usage
assert_contains "$AIP_TEST_OUTPUT" "443 VLESS Reality" "help prints the Reality port"
assert_contains "$AIP_TEST_OUTPUT" "8443 the panel" "help prints the panel port"

test_summary
