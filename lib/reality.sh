# shellcheck shell=bash
# Step: reality. The server-side facts of the VLESS Reality inbound: the pinned
# Xray binary, the server key pair and short id in server.json, and a check of
# the working config the panel API renders from them.

# shellcheck disable=SC2034 # consumed by the services step
AIP_REALITY_SERVER_CHANGED=0

# The inbound imitates this public site. The client link pins the name, so it
# is fixed rather than configurable.
AIP_REALITY_SERVER_NAME=www.nvidia.com

aip_reality_require_xray() {
  if [ ! -x "$AIP_XRAY_BIN" ]; then
    aip_fail "the xray binary $AIP_XRAY_BIN is missing, the Reality server cannot start" \
      "run ./install.sh again so the components step installs xray"
  fi
}

aip_reality_validate_server_json() {
  local file=$1
  python3 - "$file" "$AIP_PORT_REALITY" <<'PY'
import json
import re
import sys

path, port = sys.argv[1], int(sys.argv[2])
try:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError):
    raise SystemExit(1)
if not isinstance(data, dict):
    raise SystemExit(1)
strings = ("private_key", "public_key", "short_id", "server_name", "dest")
if any(not isinstance(data.get(key), str) or not data[key] for key in strings):
    raise SystemExit(1)
if not isinstance(data.get("port"), int) or data["port"] != port:
    raise SystemExit(1)
if not re.fullmatch(r"[A-Za-z0-9_-]+", data["private_key"]):
    raise SystemExit(1)
if not re.fullmatch(r"[A-Za-z0-9_-]+", data["public_key"]):
    raise SystemExit(1)
if not re.fullmatch(r"[0-9a-f]{16}", data["short_id"]):
    raise SystemExit(1)
if data["dest"] != f"{data['server_name']}:{port}":
    raise SystemExit(1)
PY
}

# Print the JSON document on stdout; the caller installs it with 0600.
aip_reality_render_server_json() {
  local keys private_key public_key short_id
  if ! keys="$("$AIP_XRAY_BIN" x25519 2>/dev/null)"; then
    aip_fail "xray x25519 failed, the Reality server key was not created" \
      "check the xray binary and run ./install.sh again"
  fi
  private_key="$(printf '%s\n' "$keys" | sed -n 's/^PrivateKey:[[:space:]]*//p' | head -n 1)"
  public_key="$(printf '%s\n' "$keys" | sed -n 's/^Password (PublicKey):[[:space:]]*//p' | head -n 1)"
  if [ -z "$private_key" ] || [ -z "$public_key" ]; then
    aip_fail "xray x25519 printed no key pair" \
      "check the xray release in infra/versions.yml and run ./install.sh again"
  fi
  # Both keys are RawURLEncoding by contract; anything else must not reach the
  # JSON document the API reads.
  if ! [[ "$private_key" =~ ^[A-Za-z0-9_-]+$ ]] || ! [[ "$public_key" =~ ^[A-Za-z0-9_-]+$ ]]; then
    aip_fail "xray x25519 printed a key outside the base64url alphabet" \
      "check the xray release in infra/versions.yml and run ./install.sh again"
  fi
  short_id="$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
  if ! [[ "$short_id" =~ ^[0-9a-f]{16}$ ]]; then
    aip_fail "could not generate the 16-hex Reality short id" \
      "check that /dev/urandom is readable and run ./install.sh again"
  fi
  # The private key is only written to the file, never to an argv visible in
  # /proc. The values are already restricted to the base64url alphabet.
  printf '{\n  "private_key": "%s",\n  "public_key": "%s",\n  "short_id": "%s",\n  "server_name": "%s",\n  "dest": "%s:%s",\n  "port": %s\n}\n' \
    "$private_key" "$public_key" "$short_id" \
    "$AIP_REALITY_SERVER_NAME" "$AIP_REALITY_SERVER_NAME" "$AIP_PORT_REALITY" "$AIP_PORT_REALITY"
}

# Keep an existing server.json byte for byte: its private key is the only way
# the already issued client links keep working.
aip_reality_ensure_server_json() {
  local file="$AIP_REALITY_SERVER_JSON"
  local temporary="$file.tmp"
  if [ ! -d "$AIP_REALITY_DIR" ]; then
    aip_fail "the Reality configuration directory $AIP_REALITY_DIR is missing" \
      "run ./install.sh again so the users step creates it"
  fi
  if [ -L "$file" ]; then
    aip_fail "$file must be a regular file, not a symlink" \
      "remove the symlink and run ./install.sh again"
  fi
  if [ -e "$file" ]; then
    if ! aip_reality_validate_server_json "$file"; then
      aip_fail "$file is malformed, so the existing client links cannot be kept" \
        "restore the file from a snapshot or remove it to generate a new server key"
    fi
    chmod 0600 "$file"
    if [ "$(id -u)" -eq 0 ]; then
      chown root:root "$file"
    fi
    aip_log "reality: keeping the existing $file"
    return 0
  fi
  (umask 077 && aip_reality_render_server_json > "$temporary") || {
    rm -f -- "$temporary"
    aip_fail "could not write $file" \
      "check the permissions of $AIP_REALITY_DIR and run ./install.sh again"
  }
  chmod 0600 "$temporary"
  if [ "$(id -u)" -eq 0 ]; then
    chown root:root "$temporary"
  fi
  mv -f -- "$temporary" "$file"
  AIP_REALITY_SERVER_CHANGED=1
  aip_log "reality: generated $file"
}

# The panel API renders config.json from server.json and the client UUIDs; the
# installer only proves that xray accepts it before the unit is restarted.
aip_reality_validate_config() {
  local config=${1:-$AIP_REALITY_CONFIG}
  if [ ! -s "$config" ]; then
    aip_fail "the API did not render the Reality config $config" \
      "check the output of ai_proxy_api init and run ./install.sh again"
  fi
  if ! "$AIP_XRAY_BIN" run -test -config "$config" >/dev/null; then
    aip_fail "xray rejected the rendered Reality config $config" \
      "check the config renderer in the API and run ./install.sh again"
  fi
  # Consume the full output so the version probe cannot SIGPIPE and trigger rollback.
  aip_log "Reality config validated with $("$AIP_XRAY_BIN" version 2>/dev/null | sed -n '1p')"
}

aip_step_reality() {
  aip_reality_require_xray
  aip_reality_ensure_server_json
  if [ -e "$AIP_REALITY_CONFIG" ]; then
    aip_reality_validate_config "$AIP_REALITY_CONFIG"
  fi
}
