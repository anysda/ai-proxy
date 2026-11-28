# shellcheck shell=bash
# Step: panel. Resolve the commit and release OCI artifacts anonymously, verify
# both manifests and every file, then atomically keep one previous deployment.

# shellcheck disable=SC2034 # reported by the report step
AIP_PANEL_COMMIT="${AIP_PANEL_COMMIT:-}"
# shellcheck disable=SC2034
AIP_PANEL_DIGEST="${AIP_PANEL_DIGEST:-}"
# shellcheck disable=SC2034 # consumed by rollback in common.sh
AIP_PANEL_DEPLOYED=0

AIP_PANEL_OCI_HELPER="$AIP_REPO_ROOT/infra/panel_oci.py"

aip_panel_verify_dir() {
  local directory=$1
  python3 "$AIP_PANEL_OCI_HELPER" verify "$directory"
}

aip_panel_deploy() {
  local source=$1
  local target=$2
  local staging="${target}.new"
  local previous="${target}.prev"
  if [ ! -d "$source" ]; then
    aip_error "panel bundle source $source does not exist"
    return 1
  fi
  rm -rf -- "$staging"
  if [ "$(id -u)" -eq 0 ]; then
    install -d -m 0755 -o root -g root "$staging"
  else
    install -d -m 0755 "$staging"
  fi
  if ! cp -a -- "$source/." "$staging/"; then
    aip_error "could not copy the panel bundle into $staging"
    return 1
  fi
  if [ "$(id -u)" -eq 0 ]; then
    chown -R root:root "$staging"
  fi
  # Caddy serves this public bundle as a different user, even after a private extraction.
  chmod -R u=rwX,go=rX "$staging"

  if [ ! -d "$target" ] && [ -d "$previous" ]; then
    mv -- "$previous" "$target" || return 1
  fi
  rm -rf -- "$previous"
  if [ -d "$target" ]; then
    mv -- "$target" "$previous" || return 1
  fi
  if ! mv -- "$staging" "$target"; then
    if [ -d "$previous" ]; then
      mv -- "$previous" "$target" || true
    fi
    aip_error "could not move the new panel bundle into $target"
    return 1
  fi
  AIP_PANEL_DEPLOYED=1
  return 0
}

aip_prepare_panel() {
  local local_build="$AIP_REPO_ROOT/app/.output/public"
  if [ "$AIP_DEVELOPMENT" = 1 ]; then
    if [ ! -d "$local_build" ]; then
      aip_refuse "development mode is on but app/.output/public does not exist" \
        "build the panel (cd app && pnpm generate) or run the installer without --development"
    fi
    aip_log "development mode: deploying the unverified local panel build"
    AIP_PANEL_SOURCE="$local_build"
    AIP_PANEL_COMMIT="$(aip_git_commit)"
    return 0
  fi

  AIP_PANEL_TARGET_COMMIT="$(aip_git rev-parse HEAD 2>/dev/null || true)"
  if [[ ! "$AIP_PANEL_TARGET_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
    aip_refuse "$AIP_REPO_ROOT is not a usable git checkout, the panel cannot be matched to a commit" \
      "clone the repository with git and run ./install.sh again"
  fi
  AIP_PANEL_SOURCE="$(aip_mktempdir)/panel-oci"
  aip_log "resolving the anonymous OCI panel artifacts for $AIP_PANEL_TARGET_COMMIT"
  local output
  if ! output="$(python3 "$AIP_PANEL_OCI_HELPER" fetch "$AIP_PANEL_TARGET_COMMIT" "$AIP_PANEL_SOURCE")"; then
    aip_refuse "the OCI panel artifacts failed digest, manifest or file verification" \
      "wait for the images workflow for commit $AIP_PANEL_TARGET_COMMIT, then run ./install.sh again"
  fi
  local verified_files extra
  read -r AIP_PANEL_DIGEST verified_files extra <<< "$output"
  if [[ ! "$AIP_PANEL_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]] || [[ ! "$verified_files" =~ ^[0-9]+$ ]] || [ -n "$extra" ]; then
    aip_refuse "the OCI helper returned an invalid verification result" \
      "check infra/panel_oci.py and run ./install.sh again"
  fi
  AIP_PANEL_COMMIT="$AIP_PANEL_TARGET_COMMIT"
  aip_log "verified $verified_files panel files and image $AIP_PANEL_DIGEST"
}

aip_step_panel() {
  if ! aip_panel_deploy "$AIP_PANEL_SOURCE" "$AIP_OPT/web"; then
    aip_fail "could not deploy the panel bundle to $AIP_OPT/web" \
      "check permissions on $AIP_OPT and run ./install.sh again"
  fi
  aip_log "panel deployed to $AIP_OPT/web (previous bundle kept in $AIP_OPT/web.prev)"
}
