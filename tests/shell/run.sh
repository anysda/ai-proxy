#!/usr/bin/env bash
# Run every shell test file. Exits non-zero when any assertion fails.
set -Eeuo pipefail

AIP_TEST_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
failures=0
found=0

for test_file in "$AIP_TEST_ROOT"/tests/shell/test_*.sh; do
  if [ ! -f "$test_file" ]; then
    continue
  fi
  found=$((found + 1))
  printf '\n== %s ==\n' "$(basename "$test_file")"
  if ! bash "$test_file"; then
    failures=$((failures + 1))
  fi
done

# Sourcing every module under the production shell options catches source-time
# bugs (unbound variables, missing helpers) that `bash -n` cannot see.
printf '\n== source smoke test ==\n'
if ! bash -c 'set -Eeuo pipefail; AIP_REPO_ROOT="$1"; for module in "$1"/lib/*.sh; do source "$module"; done; printf "all %d lib modules sourced\n" "$(ls "$1"/lib/*.sh | wc -l)"' _ "$AIP_TEST_ROOT"; then
  printf 'sourcing the lib modules failed\n' >&2
  failures=$((failures + 1))
fi

for helper in "$AIP_TEST_ROOT"/lib/*.sh "$AIP_TEST_ROOT/install.sh"; do
  if [ ! -f "$helper" ]; then
    continue
  fi
  found=$((found + 1))
  if ! bash -n "$helper"; then
    printf 'syntax error in %s\n' "$helper" >&2
    failures=$((failures + 1))
  fi
done

if [ "$found" -eq 0 ]; then
  printf 'no shell tests found\n' >&2
  exit 1
fi
if [ "$failures" -gt 0 ]; then
  printf '\n%d shell test group(s) failed\n' "$failures" >&2
  exit 1
fi
printf '\nall shell tests passed (%d groups)\n' "$found"
