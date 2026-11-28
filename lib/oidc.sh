# shellcheck shell=bash
# Optional Authentik OIDC. The owner fills oidc.yaml in the repository root; the
# installer validates it before the first change, installs it as a 0600 secret
# and turns the panel password off. Without the file nothing here applies.

# Owner-filled secret in the clone; gitignored and never committed.
AIP_OIDC_SOURCE="${AIP_OIDC_SOURCE:-$AIP_REPO_ROOT/oidc.yaml}"
# Installed copy read by the API (`AI_PROXY_OIDC_CONFIG` in api.env).
AIP_OIDC_CONFIG="${AIP_OIDC_CONFIG:-$AIP_ETC/oidc.yaml}"
# shellcheck disable=SC2034 # consumed by the configs, services and report steps
AIP_OIDC_ENABLED="${AIP_OIDC_ENABLED:-0}"
# shellcheck disable=SC2034 # consumed by the services step
AIP_OIDC_CONFIG_CHANGED="${AIP_OIDC_CONFIG_CHANGED:-0}"

aip_oidc_source_present() {
  [ -f "$AIP_OIDC_SOURCE" ]
}

# Either the owner dropped oidc.yaml into the clone or a previous run installed
# it. Both mean the API signs in through the provider and needs outbound HTTPS.
aip_oidc_configured() {
  [ -f "$AIP_OIDC_SOURCE" ] || [ -f "$AIP_OIDC_CONFIG" ]
}

# Structural check of the flat oidc.yaml format. PyYAML is not available before
# the API virtualenv exists, so preflight validates the documented keys itself
# and the configs step repeats the check with the API parser. Values are never
# printed, so a bad secret does not leak into the terminal.
aip_oidc_validate_file() {
  local path=${1:-$AIP_OIDC_SOURCE}
  if [ -L "$path" ]; then
    printf 'oidc.yaml must be a regular file, not a symlink\n'
    return 1
  fi
  if [ ! -f "$path" ]; then
    printf 'oidc.yaml is missing: %s\n' "$path"
    return 1
  fi
  if [ ! -r "$path" ]; then
    printf 'oidc.yaml is not readable: %s\n' "$path"
    return 1
  fi
  awk '
    function trim(text) { gsub(/^[ \t]+|[ \t]+$/, "", text); return text }
    function unquote(text) {
      if (text ~ /^".*"$/ || text ~ /^\047.*\047$/) {
        text = substr(text, 2, length(text) - 2)
      }
      return trim(text)
    }
    BEGIN {
      split("issuer client_id client_secret redirect_url", required, " ")
      for (i in required) {
        wanted[required[i]] = 1
      }
    }
    {
      sub(/\r$/, "")
      line = trim($0)
      if (line == "" || line ~ /^#/) {
        next
      }
      if (line ~ /^[A-Za-z_][A-Za-z0-9_]*:/) {
        key = line
        sub(/:.*/, "", key)
        value = line
        sub(/^[^:]*:/, "", value)
        sub(/[ \t]+#.*$/, "", value)
        value = unquote(value)
        if (key == "allowed_subs") {
          saw_subs = 1
          in_subs = 1
          if (value != "") {
            problem = "allowed_subs must be a list of sub values"
            bad = 1
          }
          next
        }
        if (!(key in wanted)) {
          problem = "unknown key " key
          bad = 1
          next
        }
        if (value == "") {
          problem = key " is empty"
          bad = 1
          next
        }
        seen[key] = 1
        values[key] = value
        in_subs = 0
        next
      }
      if (line ~ /^-/) {
        if (!in_subs) {
          problem = "list item outside allowed_subs"
          bad = 1
          next
        }
        item = unquote(trim(substr(line, 2)))
        if (item == "") {
          problem = "allowed_subs has an empty item"
          bad = 1
          next
        }
        subs++
        next
      }
      problem = "unsupported line: " line
      bad = 1
    }
    END {
      if (bad) {
        print problem
        exit 1
      }
      for (i in wanted) {
        if (!(i in seen)) {
          print "missing key " i
          exit 1
        }
      }
      if (!saw_subs) {
        print "missing key allowed_subs"
        exit 1
      }
      if (subs < 1) {
        print "allowed_subs must list at least one sub"
        exit 1
      }
      if (values["issuer"] !~ /^https:\/\//) {
        print "issuer must be an https URL"
        exit 1
      }
      if (values["redirect_url"] !~ /^https:\/\//) {
        print "redirect_url must be an https URL"
        exit 1
      }
      if (values["issuer"] ~ / / || values["client_id"] ~ / / ||
          values["client_secret"] ~ / / || values["redirect_url"] ~ / /) {
        print "values must not contain spaces; quote or escape is not supported"
        exit 1
      }
    }
  ' "$path"
}

# Refuse before the first change. Called from the preflight step.
aip_preflight_oidc() {
  if ! aip_oidc_source_present; then
    return 0
  fi
  local problem
  if ! problem="$(aip_oidc_validate_file "$AIP_OIDC_SOURCE")"; then
    aip_refuse "the OIDC config $AIP_OIDC_SOURCE is invalid: $problem" \
      "fix $AIP_OIDC_SOURCE (issuer, client_id, client_secret, redirect_url and a non-empty allowed_subs list) and run ./install.sh again"
  fi
  aip_log "OIDC config validated: Authentik sign-in replaces the panel password"
}

# The API parser is authoritative; it needs the installed virtualenv.
aip_oidc_validate_with_api() {
  local path=$1
  if ! PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" - "$path" <<'PY'
import sys
from pathlib import Path

from ai_proxy_api.oidc import OidcConfigError, load_config

try:
    load_config(Path(sys.argv[1]))
except OidcConfigError as exc:
    print(exc, file=sys.stderr)
    raise SystemExit(1)
PY
  then
    aip_fail "the OIDC config $path did not pass the API validation" \
      "fix the file and run ./install.sh again"
  fi
}

# Install the repository file as the 0600 /etc/ai-proxy/oidc.yaml secret.
aip_oidc_copy_config() {
  local temporary="$AIP_ETC/.oidc.yaml.tmp"
  install -m 0600 "$AIP_OIDC_SOURCE" "$temporary"
  if [ -f "$AIP_OIDC_CONFIG" ] && cmp -s "$temporary" "$AIP_OIDC_CONFIG"; then
    rm -f -- "$temporary"
    chmod 0600 "$AIP_OIDC_CONFIG"
    return 0
  fi
  mv -f -- "$temporary" "$AIP_OIDC_CONFIG"
  # shellcheck disable=SC2034 # consumed by the services step
  AIP_OIDC_CONFIG_CHANGED=1
  aip_log "installed $AIP_OIDC_CONFIG (0600)"
}

# Decide the sign-in mode of this run and place the config before `init`, so
# the API generates no panel password at all.
aip_oidc_configure() {
  if aip_oidc_source_present; then
    local problem
    if ! problem="$(aip_oidc_validate_file "$AIP_OIDC_SOURCE")"; then
      aip_fail "the OIDC config $AIP_OIDC_SOURCE is invalid: $problem" \
        "fix the file and run ./install.sh again"
    fi
    aip_oidc_validate_with_api "$AIP_OIDC_SOURCE"
    aip_oidc_copy_config
  elif [ -f "$AIP_OIDC_CONFIG" ]; then
    aip_log "oidc.yaml is not in the repository; keeping the installed $AIP_OIDC_CONFIG"
    # An installed file that the current build cannot parse must not survive the
    # run: the API would refuse to start with it.
    aip_oidc_validate_with_api "$AIP_OIDC_CONFIG"
  else
    AIP_OIDC_ENABLED=0
    return 0
  fi
  AIP_OIDC_ENABLED=1
  aip_log "Authentik sign-in enabled: the panel has no password"
}

# The unit reads api.env; keep the config path there so the running API and the
# CLI agree even if the default ever changes.
aip_oidc_apply_api_env() {
  local line="AI_PROXY_OIDC_CONFIG=$AIP_OIDC_CONFIG"
  if [ "$AIP_OIDC_ENABLED" != 1 ]; then
    return 0
  fi
  if [ ! -f "$AIP_ETC/api.env" ]; then
    aip_fail "$AIP_ETC/api.env is missing, OIDC cannot be enabled" \
      "check the output of ai_proxy_api init and run ./install.sh again"
  fi
  if ! grep -qxF -- "$line" "$AIP_ETC/api.env"; then
    printf '%s\n' "$line" >> "$AIP_ETC/api.env"
  fi
}

# reset-password has no meaning when the password flow is off; it must refuse
# before the API and the browser are touched.
aip_oidc_password_enabled() {
  if [ ! -f "$AIP_OIDC_CONFIG" ]; then
    return 0
  fi
  aip_error "the panel password is disabled: sign-in goes through Authentik"
  aip_hint "remove $AIP_OIDC_CONFIG and run ./install.sh to return to the panel password"
  return 1
}
