# shellcheck shell=bash
# Step: configs. The API renders its configs and database; the installer adds
# the detected browser timezone and validates everything before services start.

# shellcheck disable=SC2034 # consumed by the services step
AIP_CADDYFILE_CHANGED=0
# shellcheck disable=SC2034
AIP_API_ENV_CHANGED=0
# shellcheck disable=SC2034
AIP_RELAY_CONFIG_CHANGED=0
# shellcheck disable=SC2034
AIP_BROWSER_ENV_CHANGED=0
# shellcheck disable=SC2034
AIP_BROWSER_TIMEZONE_CHANGED=0
# shellcheck disable=SC2034
AIP_DB_CHANGED=0
# shellcheck disable=SC2034
AIP_REALITY_CONFIG_CHANGED=0

AIP_RENDERED_CONFIGS=(
  Caddyfile
  api.env
  browser.env
  relay/claude.yaml
  relay/openai.yaml
  reality/config.json
)

AIP_RELAY_SECRETS=(
  "$AIP_SECRETS/relay-claude.key"
  "$AIP_SECRETS/relay-openai.key"
)

aip_file_hash_or_empty() {
  if [ -f "$1" ]; then
    aip_sha256_file "$1"
  else
    printf 'absent'
  fi
}

# CLIProxyAPI rewrites its rendered config on first start (it hashes the secret
# and stores a server-id), so the relay group must be able to write the file and
# its directory. The directory stays group-only: no world access.
aip_fix_relay_permissions() {
  local relay_dir="$AIP_ETC/relay"
  local file
  if ! id -g relay >/dev/null 2>&1; then
    return 0
  fi
  install -d -m 0770 -o root -g relay "$relay_dir"
  for file in "$relay_dir/claude.yaml" "$relay_dir/openai.yaml"; do
    if [ -f "$file" ]; then
      chown root:relay "$file"
      chmod 0660 "$file"
    fi
  done
}

aip_valid_timezone() {
  local zone=$1
  case "$zone" in
    "" | *..* | /* | *\\*) return 1 ;;
  esac
  [ -f "/usr/share/zoneinfo/$zone" ]
}

aip_detect_egress_timezone() {
  local candidate=""
  candidate="$(curl -4 -fsS --max-time 10 "https://ipapi.co/$AIP_PUBLIC_IP/timezone" 2>/dev/null || true)"
  candidate="${candidate%%$'\n'*}"
  candidate="$(printf '%s' "$candidate" | tr -d '[:space:]')"
  if aip_valid_timezone "$candidate"; then
    printf '%s\n' "$candidate"
    return 0
  fi
  # The supported US East stand uses this fallback when the GeoIP endpoint fails.
  printf 'America/New_York\n'
}

aip_install_browser_timezone() {
  local timezone temporary
  timezone="$(aip_detect_egress_timezone)"
  temporary="$(aip_mktempdir)/browser-timezone"
  printf '%s\n' "$timezone" > "$temporary"
  install -m 0644 -o root -g root "$temporary" "$AIP_ETC/browser-timezone"
  aip_log "browser timezone: $timezone"
}

aip_validate_configs() {
  local file
  # The API renders the working config from this file, so a missing server key
  # would silently produce an inbound no client can reach.
  if [ ! -s "$AIP_REALITY_SERVER_JSON" ]; then
    aip_fail "$AIP_REALITY_SERVER_JSON is missing, the API cannot render the Reality config" \
      "run ./install.sh again so the reality step generates the server key"
  fi
  for file in "${AIP_RENDERED_CONFIGS[@]}"; do
    if [ ! -s "$AIP_ETC/$file" ]; then
      aip_fail "the API did not render $AIP_ETC/$file" \
        "check the output of ai_proxy_api init and run ./install.sh again"
    fi
  done
  for file in "${AIP_RELAY_SECRETS[@]}"; do
    if [ ! -s "$file" ]; then
      aip_fail "the API did not create the relay secret $file" \
        "check the output of ai_proxy_api init and run ./install.sh again"
    fi
  done
  if ! aip_valid_timezone "$(head -n 1 "$AIP_ETC/browser-timezone" 2>/dev/null)"; then
    aip_fail "the browser timezone file is missing or invalid" \
      "check $AIP_ETC/browser-timezone and run ./install.sh again"
  fi

  local caddy="$AIP_OPT/bin/caddy"
  if [ -x "$caddy" ]; then
    if ! "$caddy" validate --config "$AIP_ETC/Caddyfile" --adapter caddyfile >/dev/null; then
      aip_fail "the rendered Caddyfile is not valid (caddy validate failed)" \
        "check the Caddyfile renderer in the API and run ./install.sh again"
    fi
    aip_log "Caddyfile validated with caddy $("$caddy" version 2>/dev/null | head -n 1)"
  elif [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: caddy is not installed, skipping Caddyfile validation"
  else
    aip_fail "the caddy binary is missing, the Caddyfile cannot be validated" \
      "run ./install.sh again so the components step installs caddy"
  fi

  local yaml_files=(
    "$AIP_ETC/relay/claude.yaml"
    "$AIP_ETC/relay/openai.yaml"
  )
  if ! PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" - "${yaml_files[@]}" <<'PY'
import sys

import yaml

for path in sys.argv[1:]:
    with open(path, "r", encoding="utf-8") as handle:
        yaml.safe_load(handle)
PY
  then
    aip_fail "a rendered relay config does not parse with PyYAML" \
      "check the relay renderers in the API and run ./install.sh again"
  fi
  aip_log "rendered relay YAML configs parse correctly"

  aip_reality_validate_config "$AIP_REALITY_CONFIG"
}

aip_step_configs() {
  local before_caddyfile before_env before_browser_env before_timezone before_relay before_db
  local before_reality
  before_caddyfile="$(aip_file_hash_or_empty "$AIP_ETC/Caddyfile")"
  before_env="$(aip_file_hash_or_empty "$AIP_ETC/api.env")"
  before_browser_env="$(aip_file_hash_or_empty "$AIP_ETC/browser.env")"
  before_timezone="$(aip_file_hash_or_empty "$AIP_ETC/browser-timezone")"
  before_reality="$(aip_file_hash_or_empty "$AIP_REALITY_CONFIG")"
  before_relay="$(
    aip_file_hash_or_empty "$AIP_ETC/relay/claude.yaml"
    aip_file_hash_or_empty "$AIP_ETC/relay/openai.yaml"
  )"
  before_db="$(aip_file_hash_or_empty "$AIP_DB")"

  # The OIDC config has to be in place before `init`: the API generates no panel
  # password when the file exists.
  aip_oidc_configure

  local init_output=""
  aip_log "rendering configs, secrets, password and database via ai_proxy_api init"
  if ! init_output="$(aip_api_cli init)"; then
    aip_fail "the API failed to initialise the configs and database" \
      "read the error above, fix the cause, then run ./install.sh again"
  fi
  if [ -n "$init_output" ]; then
    aip_read_password_line "$init_output"
  fi
  aip_oidc_apply_api_env
  if [ -n "$AIP_NEW_PASSWORD" ]; then
    aip_log "a new panel password was generated (it is printed once in the final report)"
  else
    aip_log "existing panel password kept"
  fi

  aip_install_browser_timezone
  aip_fix_relay_permissions
  aip_validate_configs

  aip_log "checking the database schema history"
  if ! aip_api_cli migrate --check >/dev/null; then
    aip_fail "the database schema does not match the migration files" \
      "restore the previous snapshot (ai_proxy_api restore <path>) or reinstall, then run ./install.sh again"
  fi

  if [ "$before_caddyfile" != "$(aip_file_hash_or_empty "$AIP_ETC/Caddyfile")" ]; then
    AIP_CADDYFILE_CHANGED=1
  fi
  if [ "$before_env" != "$(aip_file_hash_or_empty "$AIP_ETC/api.env")" ]; then
    AIP_API_ENV_CHANGED=1
  fi
  if [ "$before_browser_env" != "$(aip_file_hash_or_empty "$AIP_ETC/browser.env")" ]; then
    AIP_BROWSER_ENV_CHANGED=1
  fi
  if [ "$before_timezone" != "$(aip_file_hash_or_empty "$AIP_ETC/browser-timezone")" ]; then
    AIP_BROWSER_TIMEZONE_CHANGED=1
  fi
  local after_relay
  after_relay="$(
    aip_file_hash_or_empty "$AIP_ETC/relay/claude.yaml"
    aip_file_hash_or_empty "$AIP_ETC/relay/openai.yaml"
  )"
  if [ "$before_relay" != "$after_relay" ]; then
    AIP_RELAY_CONFIG_CHANGED=1
  fi
  if [ "$before_db" != "$(aip_file_hash_or_empty "$AIP_DB")" ]; then
    AIP_DB_CHANGED=1
  fi
  if [ "$before_reality" != "$(aip_file_hash_or_empty "$AIP_REALITY_CONFIG")" ]; then
    AIP_REALITY_CONFIG_CHANGED=1
  fi
  if [ -n "$AIP_NEW_PASSWORD" ]; then
    AIP_DB_CHANGED=1
  fi
  aip_log "configs and database ready"
}
