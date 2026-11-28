# shellcheck shell=bash
# Minimal self-contained test harness for the ai-proxy installer. No external
# test framework is used: assertions only record failures, so `set -e` in the
# test files never aborts on an expected failure.

# shellcheck disable=SC2034 # used by the test files
AIP_TEST_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
AIP_TEST_TMP=""
AIP_TEST_FAILURES=0
AIP_TEST_ASSERTIONS=0

test_setup() {
  AIP_TEST_TMP="$(mktemp -d "${TMPDIR:-/tmp}/ai-proxy-shell-tests.XXXXXX")"
  trap 'rm -rf -- "$AIP_TEST_TMP"' EXIT
  AIP_REPO_ROOT="$AIP_TEST_ROOT"
  export AIP_REPO_ROOT
  # shellcheck source=../../lib/common.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/common.sh"
  # shellcheck source=../../lib/preflight.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/preflight.sh"
  # shellcheck source=../../lib/oidc.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/oidc.sh"
  # shellcheck source=../../lib/components.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/components.sh"
  # shellcheck source=../../lib/panel.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/panel.sh"
  # shellcheck source=../../lib/report.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/report.sh"
  # shellcheck source=../../lib/configs.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/configs.sh"
  # shellcheck source=../../lib/firewall.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/firewall.sh"
  # shellcheck source=../../lib/users.sh
  # shellcheck disable=SC1091
  source "$AIP_TEST_ROOT/lib/users.sh"
  # Every test run gets its own temp base so nothing is created in /tmp or
  # /var/tmp, while still exercising the eager single-directory initialisation.
  AIP_TMPDIR_BASE="$AIP_TEST_TMP/tmp-base"
  AIP_TMPDIR=""
  mkdir -p "$AIP_TMPDIR_BASE"
  aip_init_tmpdir
}

pass() {
  AIP_TEST_ASSERTIONS=$((AIP_TEST_ASSERTIONS + 1))
  printf '  ok: %s\n' "$1"
}

fail() {
  AIP_TEST_ASSERTIONS=$((AIP_TEST_ASSERTIONS + 1))
  AIP_TEST_FAILURES=$((AIP_TEST_FAILURES + 1))
  printf '  FAIL: %s\n' "$1" >&2
}

assert_eq() {
  local expected=$1
  local actual=$2
  local message=$3
  if [ "$expected" = "$actual" ]; then
    pass "$message"
  else
    fail "$message (expected '$expected', got '$actual')"
  fi
}

assert_ok() {
  local message=$1
  shift
  if "$@" >/dev/null 2>&1; then
    pass "$message"
  else
    fail "$message (command failed: $*)"
  fi
}

assert_fails() {
  local message=$1
  shift
  if "$@" >/dev/null 2>&1; then
    fail "$message (command unexpectedly succeeded: $*)"
  else
    pass "$message"
  fi
}

assert_contains() {
  local haystack=$1
  local needle=$2
  local message=$3
  case "$haystack" in
    *"$needle"*) pass "$message" ;;
    *) fail "$message (missing '$needle' in: $haystack)" ;;
  esac
}

assert_not_contains() {
  local haystack=$1
  local needle=$2
  local message=$3
  case "$haystack" in
    *"$needle"*) fail "$message (unexpected '$needle' in: $haystack)" ;;
    *) pass "$message" ;;
  esac
}

# Drop comment-only lines so "forbidden flag" assertions test the effective
# configuration rather than the explanatory comments around it.
strip_comments() {
  printf '%s\n' "$1" | grep -v '^[[:space:]]*#' || true
}

assert_rc() {
  local expected=$1
  local message=$2
  shift 2
  local rc=0
  "$@" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -eq "$expected" ]; then
    pass "$message"
  else
    fail "$message (expected exit $expected, got $rc)"
  fi
}

# Run a function, capture combined output in AIP_TEST_OUTPUT and return its rc.
capture() {
  local rc=0
  AIP_TEST_OUTPUT="$("$@" 2>&1)" || rc=$?
  return "$rc"
}

test_summary() {
  if [ "$AIP_TEST_FAILURES" -gt 0 ]; then
    printf '%d of %d assertions failed\n' "$AIP_TEST_FAILURES" "$AIP_TEST_ASSERTIONS" >&2
    return 1
  fi
  printf '  all %d assertions passed\n' "$AIP_TEST_ASSERTIONS"
  return 0
}

# Put a stub `ss` on PATH that reports listeners from a file. The file holds
# `LISTEN ... 0.0.0.0:<port> ... users:(("<name>",pid=...))` lines.
install_ss_stub() {
  local stub_dir="$AIP_TEST_TMP/bin"
  mkdir -p "$stub_dir"
  cat > "$stub_dir/ss" <<'STUB'
#!/usr/bin/env bash
port=""
for arg in "$@"; do
  case "$arg" in
    sport*) port="${arg##*:}" ;;
  esac
done
if [ -n "${AIP_TEST_SS_FILE:-}" ] && [ -f "${AIP_TEST_SS_FILE}" ]; then
  grep -E ":${port}([[:space:]]|$)" "${AIP_TEST_SS_FILE}" || true
fi
exit 0
STUB
  chmod 0755 "$stub_dir/ss"
  PATH="$stub_dir:$PATH"
  export PATH
}
