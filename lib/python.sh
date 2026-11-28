# shellcheck shell=bash
# Step: python. Create the production virtualenv, install the hash-locked
# dependencies, and deploy the API source tree the unit runs.

AIP_REQUIREMENTS_LOCK="$AIP_REPO_ROOT/api/requirements.lock"
# shellcheck disable=SC2034 # consumed by the services step
AIP_API_SOURCE_CHANGED=0
# shellcheck disable=SC2034 # consumed by rollback in common.sh
AIP_API_SOURCE_DEPLOYED=0

aip_python_venv_ok() {
  [ -x "$AIP_API_PYTHON" ] &&
    "$AIP_API_PYTHON" -c 'import pip, venv' >/dev/null 2>&1
}

aip_python_create_venv() {
  if aip_python_venv_ok; then
    return 0
  fi
  if [ -e "$AIP_VENV" ]; then
    aip_log "recreating the virtualenv at $AIP_VENV"
    rm -rf -- "$AIP_VENV"
  else
    aip_log "creating the virtualenv at $AIP_VENV"
  fi
  python3 -m venv "$AIP_VENV" || aip_fail "could not create the Python virtualenv at $AIP_VENV" \
    "make sure python3-venv is installed (apt-get install -y python3-venv) and run ./install.sh again"
  if ! aip_python_venv_ok; then
    aip_fail "the Python virtualenv at $AIP_VENV is not usable (pip is missing)" \
      "remove $AIP_VENV, install python3-venv and run ./install.sh again"
  fi
}

aip_python_install_requirements() {
  if [ ! -f "$AIP_REQUIREMENTS_LOCK" ]; then
    aip_fail "the dependency lock file api/requirements.lock is missing" \
      "restore api/requirements.lock from the repository (git checkout -- api/requirements.lock) and run ./install.sh again"
  fi
  aip_log "installing Python dependencies from api/requirements.lock (hash verified)"
  "$AIP_API_PYTHON" -m pip install \
    --quiet --disable-pip-version-check --no-input --no-cache-dir \
    --require-hashes -r "$AIP_REQUIREMENTS_LOCK"
}

aip_python_deploy_source() {
  local repo_src="$AIP_REPO_ROOT/api/src"
  if [ ! -f "$repo_src/ai_proxy_api/__init__.py" ]; then
    aip_fail "the API package is missing: api/src/ai_proxy_api/__init__.py does not exist" \
      "restore the API sources from the repository (git pull) and run ./install.sh again"
  fi
  local before after staging previous
  if [ "$(id -u)" -eq 0 ]; then
    install -d -m 0755 -o root -g root "$AIP_OPT/api"
  else
    install -d -m 0755 "$AIP_OPT/api"
  fi
  before="$(aip_dir_hash "$AIP_API_SRC")"
  staging="$AIP_OPT/api/src.new"
  previous="$AIP_OPT/api/src.prev"
  rm -rf -- "$staging" "$previous"
  cp -a -- "$repo_src" "$staging"
  if [ -d "$AIP_API_SRC" ]; then
    mv -- "$AIP_API_SRC" "$previous"
  fi
  # shellcheck disable=SC2034 # read by aip_rollback in common.sh
  AIP_API_SOURCE_DEPLOYED=1
  mv -- "$staging" "$AIP_API_SRC"
  if [ "$(id -u)" -eq 0 ]; then
    chown -R root:root "$AIP_OPT/api"
  fi
  chmod -R go-w "$AIP_OPT/api"
  after="$(aip_dir_hash "$AIP_API_SRC")"
  if [ "$before" != "$after" ]; then
    # shellcheck disable=SC2034 # read by the services step
    AIP_API_SOURCE_CHANGED=1
    aip_log "API sources updated in $AIP_API_SRC"
  fi
  if ! PYTHONPATH="$AIP_API_SRC" "$AIP_API_PYTHON" -c 'import ai_proxy_api' >/dev/null 2>&1; then
    aip_fail "the installed API package cannot be imported with $AIP_API_PYTHON" \
      "check the API sources and the dependency lock, then run ./install.sh again"
  fi
}

aip_step_python() {
  aip_python_create_venv
  aip_python_install_requirements
  aip_python_deploy_source
}
