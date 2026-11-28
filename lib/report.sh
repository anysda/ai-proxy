# shellcheck shell=bash
# Step: report. Write the install marker and print the final result block once.

# shellcheck disable=SC2034 # the caller reads this after the report
AIP_PASSWORD_PRINTED=0

aip_write_install_json() {
  local ip=$1
  local version=$2
  local commit=$3
  local port=${4:-$AIP_PORT_PANEL}
  python3 - "$AIP_INSTALL_JSON" "$ip" "$version" "$commit" "$port" <<'PY'
import datetime
import json
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
data = {
    "ip": sys.argv[2],
    "version": sys.argv[3],
    "commit": sys.argv[4],
    "panel_url": f"https://{sys.argv[2]}:{sys.argv[5]}",
    "installed_at": datetime.datetime.now(datetime.UTC).replace(microsecond=0).isoformat(),
}
path.parent.mkdir(parents=True, exist_ok=True)
temporary = path.with_name(path.name + ".tmp")
temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
temporary.chmod(0o600)
temporary.replace(path)
PY
  if [ "$(id -u)" -eq 0 ]; then
    chown root:root "$AIP_INSTALL_JSON"
  fi
  chmod 0600 "$AIP_INSTALL_JSON"
}

aip_step_report() {
  local ip=$AIP_PUBLIC_IP
  local version commit
  if [ -z "$ip" ]; then
    ip="$(aip_resolve_ip)"
  fi
  version="$(aip_git_version)"
  commit="$(aip_git_commit)"
  if [ -z "$commit" ]; then
    commit="unknown"
  fi
  aip_write_install_json "$ip" "$version" "$commit" "$AIP_PORT_PANEL"
  aip_log "install marker written to $AIP_INSTALL_JSON"

  local password=""
  if [ -n "$AIP_NEW_PASSWORD" ]; then
    password="$AIP_NEW_PASSWORD"
  elif [ "$AIP_MODE" = install ] && [ "$AIP_OIDC_ENABLED" != 1 ]; then
    aip_warn "no new panel password was generated on this first installation; use ./install.sh reset-password"
  fi
  aip_format_report "$ip" "$password" "$AIP_CERT_NOT_AFTER" "$AIP_DEVELOPMENT" "$AIP_OIDC_ENABLED"
  if [ -n "$password" ]; then
    AIP_PASSWORD_PRINTED=1
    AIP_NEW_PASSWORD=""
  fi
}
