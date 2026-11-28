# shellcheck shell=bash
# Step: components. Download the pinned binaries, verify every SHA-256 against
# infra/versions.yml, and install them. Installed versions are detected first,
# so a repair run does not download unchanged components.

# shellcheck disable=SC2034 # consumed by the verify step
AIP_CHROME_BIN=/opt/google/chrome/google-chrome
# shellcheck disable=SC2034 # consumed by the services step
AIP_CADDY_BINARY_CHANGED=0
# shellcheck disable=SC2034
AIP_RELAY_BINARY_CHANGED=0
# shellcheck disable=SC2034
AIP_CHROME_CHANGED=0
# shellcheck disable=SC2034
AIP_XRAY_BINARY_CHANGED=0
# Where Chrome's deb registers its apt repository. Overridable so the shell
# tests can exercise the cleanup without touching the host.
# shellcheck disable=SC2034 # consumed by aip_remove_chrome_apt_source
AIP_APT_SOURCES_DIR="${AIP_APT_SOURCES_DIR:-/etc/apt/sources.list.d}"
aip_component_pin() {
  local component=$1
  local field=$2
  aip_versions_get "$AIP_VERSIONS_FILE" "$component" "$field"
}

aip_download() {
  local url=$1
  local dest=$2
  local name=$3
  aip_log "downloading $name"
  if ! aip_curl --fail --output "$dest" "$url"; then
    rm -f -- "$dest"
    aip_fail "could not download $name from $url" \
      "check connectivity and the pinned URL in infra/versions.yml, then run ./install.sh again"
  fi
}

aip_verify_download() {
  local file=$1
  local expected=$2
  local name=$3
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    aip_warn "development mode: skipping SHA-256 verification for $name"
    return 0
  fi
  local actual
  actual="$(aip_sha256_file "$file")"
  if [ "$actual" != "$expected" ]; then
    aip_fail "SHA-256 mismatch for $name: expected $expected, got $actual" \
      "the download is corrupt or was tampered with; nothing from it was used, re-check infra/versions.yml"
  fi
  aip_log "verified SHA-256 for $name"
}

aip_caddy_current() {
  local version=$1
  local bin=${2:-$AIP_OPT/bin/caddy}
  local out
  if [ ! -x "$bin" ]; then
    return 1
  fi
  out="$("$bin" version 2>/dev/null || true)"
  case "$out" in
    *"$version"*) return 0 ;;
  esac
  return 1
}

aip_cliproxyapi_current() {
  local version=$1
  local bin=${2:-$AIP_OPT/bin/cli-proxy-api}
  local out
  if [ ! -x "$bin" ]; then
    return 1
  fi
  out="$("$bin" --help 2>&1 || true)"
  case "$out" in
    *"CLIProxyAPI Version: $version"*) return 0 ;;
  esac
  return 1
}

aip_xray_current() {
  local version=$1
  local bin=${2:-$AIP_XRAY_BIN}
  local out
  if [ ! -x "$bin" ]; then
    return 1
  fi
  # The pin keeps the release tag prefix; `xray version` prints it without "v".
  out="$("$bin" version 2>/dev/null || true)"
  case "$out" in
    *"${version#v}"*) return 0 ;;
  esac
  return 1
}

aip_dpkg_version_matches() {
  local package=$1
  local version=$2
  local out
  if ! aip_have_cmd dpkg-query; then
    return 1
  fi
  out="$(dpkg-query -W -f='${Status} ${Version}' "$package" 2>/dev/null || true)"
  case "$out" in
    *"install ok installed $version"*) return 0 ;;
  esac
  return 1
}

aip_install_deb() {
  local deb=$1
  local name=$2
  aip_log "installing $name from the verified deb"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
    -o Dpkg::Options::=--force-confdef \
    -o Dpkg::Options::=--force-confold \
    "$deb"
}

aip_install_caddy() {
  local version url sha tmp deb extracted
  version="$(aip_component_pin caddy version)"
  if aip_caddy_current "$version"; then
    aip_log "caddy: $version already installed"
    return 0
  fi
  url="$(aip_component_pin caddy url)"
  sha="$(aip_component_pin caddy sha256)"
  tmp="$(aip_mktempdir)/caddy"
  deb="$tmp/caddy.deb"
  extracted="$tmp/extract"
  install -d -m 0755 "$tmp" "$extracted"
  aip_download "$url" "$deb" "caddy $version"
  aip_verify_download "$deb" "$sha" "caddy $version"
  dpkg-deb --fsys-tarfile "$deb" | tar -x -C "$extracted" ./usr/bin/caddy
  install -d -m 0755 "$AIP_OPT/bin"
  install -m 0755 -o root -g root "$extracted/usr/bin/caddy" "$AIP_OPT/bin/.caddy.new"
  if ! aip_caddy_current "$version" "$AIP_OPT/bin/.caddy.new"; then
    aip_fail "the unpacked caddy binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  mv -f -- "$AIP_OPT/bin/.caddy.new" "$AIP_OPT/bin/caddy"
  if ! aip_caddy_current "$version"; then
    aip_fail "the unpacked caddy binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  AIP_CADDY_BINARY_CHANGED=1
  aip_log "caddy: installed $version in $AIP_OPT/bin/caddy"
}

aip_install_cliproxyapi() {
  local version url sha binary tmp archive extracted
  version="$(aip_component_pin cliproxyapi version)"
  if aip_cliproxyapi_current "$version"; then
    aip_log "cliproxyapi: $version already installed"
    return 0
  fi
  url="$(aip_component_pin cliproxyapi url)"
  sha="$(aip_component_pin cliproxyapi sha256)"
  binary="$(aip_component_pin cliproxyapi binary)"
  tmp="$(aip_mktempdir)/cliproxyapi"
  archive="$tmp/cliproxyapi.tar.gz"
  extracted="$tmp/extract"
  install -d -m 0755 "$tmp" "$extracted"
  aip_download "$url" "$archive" "cli-proxy-api $version"
  aip_verify_download "$archive" "$sha" "cli-proxy-api $version"
  tar -xzf "$archive" -C "$extracted" "$binary"
  install -d -m 0755 "$AIP_OPT/bin"
  install -m 0755 -o root -g root "$extracted/$binary" "$AIP_OPT/bin/.cli-proxy-api.new"
  if ! aip_cliproxyapi_current "$version" "$AIP_OPT/bin/.cli-proxy-api.new"; then
    aip_fail "the extracted cli-proxy-api binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  mv -f -- "$AIP_OPT/bin/.cli-proxy-api.new" "$AIP_OPT/bin/cli-proxy-api"
  if ! aip_cliproxyapi_current "$version"; then
    aip_fail "the extracted cli-proxy-api binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  AIP_RELAY_BINARY_CHANGED=1
  aip_log "cliproxyapi: installed $version in $AIP_OPT/bin/cli-proxy-api"
}

# The Xray release archive carries the binary plus geo files this server does
# not use, so only the pinned binary is unpacked.
aip_install_xray() {
  local version url sha binary tmp archive extracted
  version="$(aip_component_pin xray version)"
  if aip_xray_current "$version"; then
    aip_log "xray: $version already installed"
    return 0
  fi
  if ! aip_have_cmd unzip; then
    aip_fail "unzip is missing, the pinned Xray archive cannot be unpacked" \
      "install unzip (apt-get install -y unzip) and run ./install.sh again"
  fi
  url="$(aip_component_pin xray url)"
  sha="$(aip_component_pin xray sha256)"
  binary="$(aip_component_pin xray binary)"
  tmp="$(aip_mktempdir)/xray"
  archive="$tmp/xray.zip"
  extracted="$tmp/extract"
  install -d -m 0755 "$tmp" "$extracted"
  aip_download "$url" "$archive" "xray $version"
  aip_verify_download "$archive" "$sha" "xray $version"
  unzip -q "$archive" "$binary" -d "$extracted"
  install -d -m 0755 "$AIP_OPT/bin"
  install -m 0755 -o root -g root "$extracted/$binary" "$AIP_OPT/bin/.xray.new"
  if ! aip_xray_current "$version" "$AIP_OPT/bin/.xray.new"; then
    aip_fail "the extracted xray binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  mv -f -- "$AIP_OPT/bin/.xray.new" "$AIP_OPT/bin/xray"
  if ! aip_xray_current "$version"; then
    aip_fail "the installed xray binary does not report version $version" \
      "verify infra/versions.yml and the upstream release, then run ./install.sh again"
  fi
  AIP_XRAY_BINARY_CHANGED=1
  aip_log "xray: installed $version in $AIP_OPT/bin/xray"
}

aip_install_chrome() {
  local version url sha tmp deb
  version="$(aip_component_pin chrome version)"
  if aip_dpkg_version_matches google-chrome-stable "$version"; then
    aip_log "chrome: $version already installed"
    return 0
  fi
  url="$(aip_component_pin chrome url)"
  sha="$(aip_component_pin chrome sha256)"
  tmp="$(aip_mktempdir)/chrome"
  deb="$tmp/chrome.deb"
  install -d -m 0755 "$tmp"
  aip_download "$url" "$deb" "google chrome $version"
  aip_verify_download "$deb" "$sha" "google chrome $version"
  aip_install_deb "$deb" "google chrome $version"
  if ! aip_dpkg_version_matches google-chrome-stable "$version"; then
    aip_fail "google-chrome-stable $version is not installed after the deb install" \
      "inspect the apt output above and run ./install.sh again"
  fi
  AIP_CHROME_CHANGED=1
  aip_log "chrome: installed $version"
}

# Google's deb registers an apt source in a postinst hook: DEB822
# google-chrome.sources on current Debian and Ubuntu, one-line google-chrome.list on older
# releases, plus dpkg *.save / *_new leftovers. The installer pins Chrome, so
# unattended-upgrades must never see that repository. Remove every regular file
# named google-chrome.* at the top level and nothing else.
aip_remove_chrome_apt_source() {
  local sources_dir="$AIP_APT_SOURCES_DIR"
  local file
  if [ ! -d "$sources_dir" ]; then
    return 0
  fi
  while IFS= read -r -d '' file; do
    if [ ! -f "$file" ]; then
      continue
    fi
    rm -f -- "$file"
    aip_log "removed the Google Chrome apt source $file so upgrading stays pinned"
  done < <(find "$sources_dir" -maxdepth 1 -type f -name 'google-chrome.*' -print0 2>/dev/null)
  return 0
}

aip_step_components() {
  if [ ! -f "$AIP_VERSIONS_FILE" ]; then
    aip_fail "infra/versions.yml is missing; nothing is pinned and nothing may be downloaded" \
      "restore infra/versions.yml from the repository (git checkout -- infra/versions.yml) and run ./install.sh again"
  fi
  install -d -m 0755 "$AIP_OPT/bin"
  aip_install_caddy
  aip_install_cliproxyapi
  aip_install_xray
  aip_install_chrome
  aip_remove_chrome_apt_source
}
