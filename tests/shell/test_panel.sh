#!/usr/bin/env bash
# Tests: exact panel manifest verification and atomic deployment.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_panel: manifest verification and deployment\n'
commit="0123456789abcdef0123456789abcdef01234567"
bundle="$AIP_TEST_TMP/bundle"
mkdir -p "$bundle/assets"
printf '<html><body>panel</body></html>\n' > "$bundle/index.html"
printf '<html><body>fallback</body></html>\n' > "$bundle/200.html"
printf 'console.log("panel");\n' > "$bundle/assets/app.js"
digest_index="$(aip_sha256_file "$bundle/index.html")"
digest_fallback="$(aip_sha256_file "$bundle/200.html")"
digest_app="$(aip_sha256_file "$bundle/assets/app.js")"
printf '{"commit":"%s","built_at":"2026-01-01T00:00:00.000Z","files":{"index.html":"%s","200.html":"%s","assets/app.js":"%s"}}\n' \
  "$commit" "$digest_index" "$digest_fallback" "$digest_app" > "$bundle/manifest.json"

assert_eq "3" "$(aip_panel_verify_dir "$bundle")" "a valid exact bundle verifies"
cp "$bundle/index.html" "$AIP_TEST_TMP/index.html.original"
printf 'tampered\n' >> "$bundle/index.html"
assert_fails "a tampered file is rejected" aip_panel_verify_dir "$bundle"
cp "$AIP_TEST_TMP/index.html.original" "$bundle/index.html"

printf 'extra\n' > "$bundle/extra.js"
assert_fails "an unlisted extra file is rejected" aip_panel_verify_dir "$bundle"
rm "$bundle/extra.js"
mv "$bundle/assets/app.js" "$AIP_TEST_TMP/app.js"
assert_fails "a missing file is rejected" aip_panel_verify_dir "$bundle"
mv "$AIP_TEST_TMP/app.js" "$bundle/assets/app.js"
python3 - "$bundle/manifest.json" "$digest_index" <<'PY'
import json
import sys
path = sys.argv[1]
data = json.load(open(path))
data["files"] = {"../evil": sys.argv[2], "index.html": sys.argv[2], "200.html": sys.argv[2]}
with open(path, "w") as handle:
    json.dump(data, handle)
PY
assert_fails "path traversal in a manifest is rejected" aip_panel_verify_dir "$bundle"

target="$AIP_TEST_TMP/web"
mkdir -p "$target/old"
printf 'old bundle\n' > "$target/old/index.html"
valid="$AIP_TEST_TMP/valid"
mkdir -p "$valid/assets"
printf 'new\n' > "$valid/index.html"
printf 'fallback\n' > "$valid/200.html"
printf 'asset\n' > "$valid/assets/app.js"
chmod -R go-rwx "$valid"
assert_rc 0 "deployment succeeds" aip_panel_deploy "$valid" "$target"
assert_eq "755" "$(stat -c %a "$target/assets")" "Caddy can traverse privately extracted assets"
assert_eq "644" "$(stat -c %a "$target/assets/app.js")" "Caddy can read privately extracted assets"
assert_ok "the new index is deployed" test -f "$target/index.html"
assert_ok "the previous bundle is kept" test -f "$target.prev/old/index.html"
assert_fails "the staging directory is gone" test -d "$target.new"
assert_rc 0 "a second deployment succeeds" aip_panel_deploy "$valid" "$target"
assert_eq "new" "$(cat "$target.prev/index.html")" "the immediate previous deployment is retained"

# A commit may be visible in git before its OCI artifact has been published.
AIP_OPT="$AIP_TEST_TMP/live"
mkdir -p "$AIP_OPT/web"
printf 'working' > "$AIP_OPT/web/index.html"
export AIP_TMPDIR="$AIP_TEST_TMP"
aip_git() { printf '%s\n' "$commit"; }
printf 'raise SystemExit(1)\n' > "$AIP_TEST_TMP/absent.py"
if AIP_PANEL_OCI_HELPER="$AIP_TEST_TMP/absent.py" capture aip_prepare_panel; then
  fail "an absent artifact was accepted"
else
  assert_contains "$AIP_TEST_OUTPUT" "nothing changed" "unpublished artifact refuses before deployment"
fi
assert_eq "working" "$(<"$AIP_OPT/web/index.html")" "the running panel is untouched"

cat > "$AIP_TEST_TMP/published.py" <<'PY'
import pathlib
import sys

assert sys.argv[1] == 'fetch'
panel = pathlib.Path(sys.argv[3])
panel.mkdir()
(panel / 'index.html').write_text('verified')
print('sha256:' + 'a' * 64, 1)
PY
AIP_PANEL_OCI_HELPER="$AIP_TEST_TMP/published.py" aip_prepare_panel
assert_eq "$commit" "$AIP_PANEL_COMMIT" "preparation pins the exact checkout commit"
assert_eq "working" "$(<"$AIP_OPT/web/index.html")" "preparation alone does not deploy"
aip_step_panel
assert_eq "verified" "$(<"$AIP_OPT/web/index.html")" "deployment uses the prepared artifact"

test_summary
