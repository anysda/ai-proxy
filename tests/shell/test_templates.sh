#!/usr/bin/env bash
# Tests: shipped systemd units and browser scripts enforce the runtime contract.
# shellcheck disable=SC2016,SC1091 # literal assertions; sourced modules
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_templates: hardening and the app-mode browser stack\n'
systemd_dir="$AIP_TEST_ROOT/infra/templates/systemd"
browser_dir="$AIP_TEST_ROOT/infra/templates/browser"
assert_fails "no local browser start page is shipped" test -e "$browser_dir/start.html"

for unit in caddy ai-proxy-api ai-proxy-claude ai-proxy-openai ai-proxy-browser ai-proxy-loopback ai-proxy-noipv6 ai-proxy-reality; do
  assert_ok "unit $unit.service exists" test -f "$systemd_dir/$unit.service"
done
assert_fails "the AmneziaWG unit is gone" test -e "$systemd_dir/ai-proxy-vpn.service"
assert_fails "the AmneziaWG NAT unit is gone" test -e "$systemd_dir/ai-proxy-vpn-nat.service"

loopback_unit="$(cat "$systemd_dir/ai-proxy-loopback.service")"
assert_contains "$loopback_unit" "Type=oneshot" "the loopback filter is a oneshot unit"
assert_contains "$loopback_unit" "RemainAfterExit=yes" "the loopback filter stays active after nft exits"
assert_contains "$loopback_unit" "After=network-online.target ufw.service" "the loopback filter waits for the network and ufw"
assert_contains "$loopback_unit" \
  "Before=ai-proxy-api.service ai-proxy-claude.service ai-proxy-openai.service ai-proxy-browser.service caddy.service" \
  "the loopback filter starts before every service the filter protects"
assert_contains "$loopback_unit" "ExecStart=/usr/sbin/nft -f /etc/ai-proxy/loopback-filter.nft" "the filter is loaded from /etc"
assert_contains "$loopback_unit" "ExecStartPre=-/usr/sbin/nft delete table inet ai_proxy_filter" "a repair run drops the stale table first"
assert_contains "$loopback_unit" "ExecStop=/usr/sbin/nft delete table inet ai_proxy_filter" "stopping removes the table"
assert_contains "$loopback_unit" "WantedBy=multi-user.target" "the filter returns after a reboot"

ipv6_unit="$(cat "$systemd_dir/ai-proxy-noipv6.service")"
assert_contains "$ipv6_unit" "After=network-online.target" "the IPv6 guard runs after the network is up"
assert_contains "$ipv6_unit" "Before=ai-proxy-api.service" "the IPv6 guard runs before the API"
assert_contains "$ipv6_unit" "/proc/sys/net/ipv6/conf/*/disable_ipv6" "the guard disables IPv6 on every interface"
assert_contains "$ipv6_unit" "RemainAfterExit=yes" "the IPv6 guard stays active"
assert_contains "$ipv6_unit" "WantedBy=multi-user.target" "the IPv6 guard returns after a reboot"

install_content="$(cat "$AIP_TEST_ROOT/install.sh")"
firewall_line="$(grep -n 'aip_step firewall aip_step_firewall' "$AIP_TEST_ROOT/install.sh" | head -n 1 | cut -d: -f1)"
services_line="$(grep -n 'aip_step services aip_step_services' "$AIP_TEST_ROOT/install.sh" | head -n 1 | cut -d: -f1)"
assert_contains "$install_content" "aip_step firewall aip_step_firewall" "the firewall step is present"
assert_ok "the firewall resets ufw before the loopback filter starts" test "$firewall_line" -lt "$services_line"

filter_content="$(cat "$AIP_TEST_ROOT/infra/templates/nftables/loopback-filter.nft")"
assert_contains "$filter_content" "table inet ai_proxy_filter {" "the filter is one inet table"
assert_contains "$filter_content" "type filter hook output priority 0; policy accept;" "the output hook only drops specific flows"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 9222 meta skuid != 0 counter drop" \
  "DevTools is reachable only from root"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 5901 meta skuid != 0 meta skuid != @BROWSER_UID@ counter drop" \
  "VNC is reachable only from root and the browser user"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 8444 meta skuid != 0 meta skuid != @CADDY_UID@ counter drop" \
  "websockify is reachable only from root and caddy"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 8090 meta skuid != 0 meta skuid != @CADDY_UID@ counter drop" \
  "the panel API is reachable only from root and caddy"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 8317 meta skuid != 0 meta skuid != @CADDY_UID@ counter drop" \
  "the Anthropic relay is reachable only from root and caddy"
assert_contains "$filter_content" "ip daddr 127.0.0.1 tcp dport 8318 meta skuid != 0 meta skuid != @CADDY_UID@ counter drop" \
  "the OpenAI relay is reachable only from root and caddy"
assert_not_contains "$filter_content" "tcp dport 9222 accept" "DevTools is never accepted for every user"
assert_not_contains "$filter_content" "tcp dport 5901 accept" "VNC is never accepted for every user"
assert_not_contains "$filter_content" "tcp dport 8444 accept" "websockify is never accepted for every user"

api_unit="$(cat "$systemd_dir/ai-proxy-api.service")"
assert_contains "$api_unit" "IPAddressDeny=any" "API denies internet by default"
assert_contains "$api_unit" "IPAddressAllow=127.0.0.1/32" "API allows loopback only"
assert_contains "$api_unit" "MemoryMax=160M" "API memory cap"
assert_contains "$api_unit" "ProtectSystem=strict" "API has a strict filesystem"
assert_contains "$api_unit" "PrivateTmp=true" "API uses a private /tmp"
assert_contains "$api_unit" "ReadWritePaths=/var/lib/ai-proxy /etc/ai-proxy" "API write paths"
assert_not_contains "$api_unit" "/run/ai-proxy" "the API unit needs no tmpfs path that a reboot removes"
assert_contains "$api_unit" "EnvironmentFile=/etc/ai-proxy/api.env" "API reads api.env"
assert_contains "$api_unit" "@AI_PROXY_IP@" "API unit has the rendered IP placeholder"
assert_contains "$api_unit" "SystemCallArchitectures=native" "API syscall architecture is restricted"

# The API unit denies egress for the password flow. An OIDC installation has no
# password, so sign-in through the issuer is the only way in: the filter must be
# lifted there and restored when oidc.yaml disappears.
source "$AIP_TEST_ROOT/lib/units.sh"
# shellcheck disable=SC2034 # read by aip_render_unit
AIP_PUBLIC_IP="203.0.113.7"
AIP_SYSTEMD_UNIT_DIR="$AIP_TEST_TMP/rendered-units"
mkdir -p "$AIP_SYSTEMD_UNIT_DIR"
AIP_OIDC_SOURCE="$AIP_TEST_TMP/oidc.yaml"
AIP_OIDC_CONFIG="$AIP_TEST_TMP/oidc-installed.yaml"
aip_render_unit ai-proxy-api.service
rendered_unit="$(cat "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-api.service")"
assert_contains "$rendered_unit" "IPAddressDeny=any" "password mode keeps the API egress filter"
assert_contains "$rendered_unit" "IPAddressAllow=127.0.0.1/32" "password mode allows loopback only"
: > "$AIP_OIDC_SOURCE"
aip_render_unit ai-proxy-api.service
rendered_unit="$(cat "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-api.service")"
assert_not_contains "$rendered_unit" "IPAddressDeny=any" "OIDC mode lifts the egress filter so sign-in reaches the issuer"
assert_not_contains "$rendered_unit" "IPAddressAllow=127.0.0.1/32" "OIDC mode drops the loopback-only allow list"
assert_contains "$rendered_unit" "ExecStart=/opt/ai-proxy/venv/bin/python -m ai_proxy_api serve" "OIDC mode still starts the API"
rm -f "$AIP_OIDC_SOURCE"
: > "$AIP_OIDC_CONFIG"
aip_render_unit ai-proxy-api.service
assert_not_contains "$(cat "$AIP_SYSTEMD_UNIT_DIR/ai-proxy-api.service")" "IPAddressDeny=any" "an installed oidc.yaml also lifts the filter"

caddy_unit="$(cat "$systemd_dir/caddy.service")"
assert_not_contains "$caddy_unit" "EnvironmentFile=/etc/ai-proxy/browser.env" "caddy receives no browser secrets"
assert_contains "$caddy_unit" "GOMEMLIMIT=48MiB" "caddy GOMEMLIMIT"
assert_contains "$caddy_unit" "MemoryMax=96M" "caddy memory cap"
assert_contains "$caddy_unit" "AmbientCapabilities=CAP_NET_BIND_SERVICE" "caddy may bind privileged ports"
assert_contains "$caddy_unit" "CapabilityBoundingSet=CAP_NET_BIND_SERVICE" "caddy has no other capabilities"
assert_contains "$caddy_unit" "ReadWritePaths=/var/lib/ai-proxy/caddy" "caddy writes ACME storage only"
assert_not_contains "$(strip_comments "$caddy_unit")" "--environ" "caddy never dumps its environment"
assert_contains "$caddy_unit" "PrivateDevices=true" "caddy receives a minimal device set"
assert_not_contains "$caddy_unit" "ExecReload" "caddy is restarted because the admin API is off"
assert_not_contains "$caddy_unit" "AF_INET6" "caddy does not use IPv6"

browser_unit="$(cat "$systemd_dir/ai-proxy-browser.service")"
assert_contains "$browser_unit" "User=browser" "browser runs as the browser user"
assert_contains "$browser_unit" "Environment=HOME=/var/lib/ai-proxy/browser" "browser HOME"
assert_contains "$browser_unit" "Environment=DISPLAY=:1" "browser display"
assert_contains "$browser_unit" "EnvironmentFile=/etc/ai-proxy/browser.env" "browser reads its non-secret environment"
assert_contains "$browser_unit" "MemoryHigh=1024M" "browser MemoryHigh throttles before the budget"
assert_contains "$browser_unit" "MemoryMax=1200M" "browser cgroup stays within the 1.2 GiB budget"
assert_contains "$browser_unit" "OOMPolicy=stop" "browser stops under memory pressure"
assert_not_contains "$browser_unit" "Nice=10" "interactive Chrome is not deprioritized"
assert_not_contains "$browser_unit" "CPUWeight=50" "interactive Chrome keeps normal CPU weight"
assert_contains "$browser_unit" "ReadWritePaths=/var/lib/ai-proxy/browser" "browser writes its home only"
assert_contains "$browser_unit" "PrivateTmp=true" "browser gets a unit-local X11 socket"
assert_contains "$browser_unit" "ProtectSystem=strict" "browser protects the system tree"
assert_contains "$browser_unit" "TasksMax=256" "browser process count is capped"
assert_not_contains "$browser_unit" "WantedBy=multi-user.target" "browser does not start at boot"
assert_not_contains "$browser_unit" "Restart=always" "browser does not restart automatically"
assert_not_contains "$browser_unit" "AF_INET6" "browser transport does not use IPv6"

relay_unit="$(cat "$systemd_dir/ai-proxy-claude.service")"
assert_contains "$relay_unit" "User=relay" "relay runs as relay"
assert_contains "$relay_unit" "MemoryMax=160M" "relay memory cap"
assert_contains "$relay_unit" "ReadWritePaths=/etc/ai-proxy/relay /var/lib/ai-proxy/relay" "relay write paths"
assert_contains "$relay_unit" "PrivateDevices=true" "relay receives a minimal device set"
assert_not_contains "$relay_unit" "AF_INET6" "relay does not use IPv6"

start_content="$(cat "$browser_dir/start.sh")"
assert_contains "$start_content" 'Xtigervnc "$DISPLAY" -geometry 1280x800 -depth 24' "TigerVNC provides the 1280x800 display"
assert_contains "$start_content" '-nolisten tcp' "the X server does not listen on TCP"
assert_contains "$start_content" 'Chrome did not create a visible window within 20 seconds' "the websocket waits for a visible Chrome window"
assert_contains "$start_content" 'INTERFACE=127.0.0.1' "the VNC and websocket interfaces are IPv4 loopback"
assert_contains "$start_content" '-localhost -interface "$INTERFACE" -UseIPv6=0' "TigerVNC binds IPv4 loopback only"
assert_contains "$start_content" '-rfbport "$VNC_PORT"' "TigerVNC uses the configured VNC port"
assert_contains "$start_content" '-RawKeyboard=0' "TigerVNC uses layout-resolved keysyms"
assert_contains "$start_content" '-SetPrimary=0 -SendPrimary=0' "clipboard updates do not replace PRIMARY"
assert_contains "$start_content" 'xmodmap /opt/ai-proxy/browser/russian-keysyms' "the session loads the Russian keysym map"
assert_contains "$start_content" 'websockify_init()' "the bridge starts after window readiness"
assert_contains "$start_content" '--heartbeat=30' "the bridge keeps websocket heartbeats enabled"
assert_contains "$start_content" '"$INTERFACE:$WEBSOCKET_PORT" "$INTERFACE:$VNC_PORT"' "websockify uses loopback at both ends"
assert_contains "$start_content" 'browser-action' "the supervisor consumes browser actions"
assert_contains "$start_content" 'new-tab' "the supervisor understands the new-tab action"
assert_contains "$start_content" 'valid_action_url' "action URLs are validated before use"
assert_contains "$start_content" '--app="$url"' "a new panel tab is a Chrome app window"
assert_not_contains "$start_content" '--new-tab' "no native tab-strip window is opened"
assert_not_contains "$start_content" 'ctrl+t' "New tab never sends a native keyboard shortcut"
assert_not_contains "$start_content" 'https://mail.google.com/' "Mail has no fixed target"
assert_not_contains "$start_content" 'https://claude.ai/' "Claude has no fixed target"
assert_not_contains "$start_content" 'https://chatgpt.com/' "ChatGPT has no fixed target"
assert_not_contains "$start_content" "kasm" "no KasmVNC process or password remains"
assert_not_contains "$start_content" "PASSWORD" "the RFB stack has no secondary password"

xstartup_content="$(cat "$browser_dir/xstartup")"
assert_contains "$xstartup_content" "matchbox-window-manager -use_titlebar no" "the window manager adds no title bar"
assert_not_contains "$xstartup_content" "-use_titlebar yes" "window-manager title bars stay disabled"
assert_contains "$xstartup_content" 'exec "$CHROME"' "Chrome remains in the foreground"
assert_contains "$xstartup_content" '--user-data-dir="$PROFILE_DIR"' "Chrome uses its persistent profile"
assert_contains "$xstartup_content" '--app="$initial_url"' "Chrome starts as an app window without native UI"
assert_contains "$xstartup_content" 'DEFAULT_URL=https://duckduckgo.com/' "the default page is the search engine"
assert_contains "$xstartup_content" 'initial_url=$DEFAULT_URL' "the search engine is the fallback"
assert_contains "$xstartup_content" '--force-device-scale-factor=1' "the remote window keeps the native scale"
assert_contains "$xstartup_content" '--window-size=1280,800' "Chrome window fits the stream"
assert_contains "$xstartup_content" '--remote-debugging-port=9222' "Chrome exposes the DevTools endpoint"
assert_contains "$xstartup_content" '--remote-debugging-address=127.0.0.1' "the DevTools endpoint stays on loopback"
assert_contains "$xstartup_content" '--disable-features=Translate,OptimizationHints,MediaRouter,AutofillServerCommunication,NetworkPrediction' \
  "Chrome background hints, autofill and predictions stay off"
assert_contains "$xstartup_content" '--disable-background-networking' "Chrome does not chat in the background"
assert_contains "$xstartup_content" '--disable-breakpad' "Chrome crash reports stay local"
assert_contains "$xstartup_content" '--disable-domain-reliability' "Chrome sends no domain reliability reports"
assert_contains "$xstartup_content" '--disable-component-update' "Chrome components are pinned with the image"
assert_not_contains "$xstartup_content" '--renderer-process-limit=1' "Chrome is not limited to one renderer"
assert_not_contains "$xstartup_content" '--max-old-space-size=192' "Chrome V8 is not constrained below the cgroup budget"
assert_not_contains "$xstartup_content" "start.html" "Chrome never loads a local start page"
assert_not_contains "$xstartup_content" "about:blank" "the browser never starts on about:blank"
assert_not_contains "$xstartup_content" "Asia/Singapore" "the browser does not hardcode a foreign timezone"
assert_not_contains "$xstartup_content" '--app="https://mail.google.com/"' "no provider page is forced on the user"
xstartup_code="$(strip_comments "$xstartup_content")"
assert_not_contains "$xstartup_code" "--headless" "no headless Chrome"
assert_not_contains "$xstartup_code" "--no-sandbox" "Chrome keeps its sandbox"
assert_not_contains "$xstartup_code" "--enable-automation" "no automation flag"
assert_not_contains "$xstartup_code" "--incognito" "no incognito"
assert_not_contains "$xstartup_code" "--user-agent" "no User-Agent spoofing"
assert_not_contains "$xstartup_code" "--new-window" "no native browser window is requested"
assert_contains "$xstartup_code" "--hide-crash-restore-bubble" "the crash-restore bubble is hidden"
assert_contains "$xstartup_code" 'preferences["exit_type"] = "Normal"' "Chrome exits look normal to its profile"
assert_contains "$xstartup_code" 'preferences["exited_cleanly"] = True' "the profile does not show a restore bubble"
assert_contains "$xstartup_code" 'preferences.setdefault("session", {})["restore_on_startup"] = 5' "the profile starts a new tab instead of restoring pages"
assert_contains "$xstartup_code" 'preferences["credentials_enable_service"] = False' "the password manager stays off"
assert_contains "$xstartup_code" 'profile["password_manager_leak_detection"] = False' "leak detection stays off"
assert_contains "$xstartup_code" 'preferences["translate"] = {"enabled": False}' "translation stays off"
assert_contains "$xstartup_code" 'preferences["signin"] = {"allowed": False}' "sign-in and sync stay off"
assert_contains "$xstartup_code" 'preferences["sync"] = {"requested": False}' "sync is never requested"
assert_contains "$xstartup_code" 'preferences["metrics"] = {"reporting_enabled": False}' "Chrome metrics stay off"
assert_contains "$xstartup_code" 'preferences["safebrowsing"] = {"enabled": False}' "Safe Browsing lookups stay off"
assert_contains "$xstartup_code" 'preferences["net"] = {"network_prediction_options": 2}' "network prediction stays off"
assert_contains "$xstartup_code" 'profile["default_content_setting_values"]' "permission prompts live under the profile"
assert_contains "$xstartup_code" '"notifications": 2' "notifications are denied"
assert_contains "$xstartup_code" '"geolocation": 2' "geolocation is denied"
assert_contains "$xstartup_code" '"media_stream_camera": 2' "camera prompts are denied"
assert_contains "$xstartup_code" '"media_stream_mic": 2' "microphone prompts are denied"
assert_not_contains "$xstartup_code" "--disable-gpu" "Chrome keeps software-compatible GPU rendering"

assert_fails "no clipboard primer is shipped" test -e "$browser_dir/prime-clipboard.sh"

# shellcheck source=../../lib/units.sh
# shellcheck disable=SC1091
source "$AIP_TEST_ROOT/lib/units.sh"
# shellcheck source=../../lib/base.sh
# shellcheck disable=SC1091
source "$AIP_TEST_ROOT/lib/base.sh"
assert_contains "${AIP_SYSTEMD_UNITS[*]}" "ai-proxy-loopback.service" "the loopback unit is installed with the others"
assert_contains "${AIP_SYSTEMD_UNITS[*]}" "ai-proxy-reality.service" "the Reality unit is installed with the others"
assert_not_contains "${AIP_SYSTEMD_UNITS[*]}" "ai-proxy-vpn" "no AmneziaWG unit is installed"
AIP_OPT="$AIP_TEST_TMP/opt"
install() {
  local -a args=()
  while [ "$#" -gt 0 ]; do
    case "$1" in
      -o | -g) shift 2 ;;
      *) args+=("$1"); shift ;;
    esac
  done
  command install "${args[@]}"
}
id() {
  case "$*" in
    "-u browser") printf '1001\n' ;;
    "-u caddy") printf '1002\n' ;;
    *) command id "$@" ;;
  esac
}
mkdir -p "$AIP_OPT/browser"
printf 'legacy start page\n' > "$AIP_OPT/browser/start.html"
AIP_BROWSER_ASSETS_CHANGED=0
aip_install_browser_assets
assert_ok "the supervisor script is installed" test -x "$AIP_OPT/browser/start.sh"
assert_ok "the Chrome session script is installed" test -x "$AIP_OPT/browser/xstartup"
assert_ok "the installed keysym map matches the shipped data" cmp -s "$browser_dir/russian-keysyms" "$AIP_OPT/browser/russian-keysyms"
assert_eq "644" "$(stat -c '%a' "$AIP_OPT/browser/russian-keysyms")" "the keysym map is readable, not executable"
assert_fails "an installed legacy start page is removed" test -e "$AIP_OPT/browser/start.html"
assert_eq "1" "$AIP_BROWSER_ASSETS_CHANGED" "new assets restart a running browser"
AIP_BROWSER_ASSETS_CHANGED=0
: > "$AIP_OPT/browser/prime-clipboard.sh"
aip_install_browser_assets
assert_fails "the obsolete clipboard primer is removed on repair" test -e "$AIP_OPT/browser/prime-clipboard.sh"
assert_eq "1" "$AIP_BROWSER_ASSETS_CHANGED" "removing the obsolete primer restarts a running browser"
AIP_BROWSER_ASSETS_CHANGED=0
aip_install_browser_assets
assert_eq "0" "$AIP_BROWSER_ASSETS_CHANGED" "unchanged browser assets do not trigger a restart"

AIP_ETC="$AIP_TEST_TMP/etc"
AIP_LOOPBACK_CHANGED=0
aip_render_loopback_filter
installed_filter="$(cat "$AIP_ETC/loopback-filter.nft")"
assert_contains "$installed_filter" "meta skuid != 0 meta skuid != 1001" "the rendered filter names the browser UID"
assert_contains "$installed_filter" "meta skuid != 0 meta skuid != 1002" "the rendered filter names the caddy UID"
assert_not_contains "$installed_filter" "@BROWSER_UID@" "no template placeholder survives rendering"
assert_not_contains "$installed_filter" "@CADDY_UID@" "no template placeholder survives rendering"
assert_not_contains "$installed_filter" "@OAUTH_PROXY_PORT@" "the callback proxy port placeholder is rendered"
assert_contains "$installed_filter" "ip daddr 127.0.0.1 tcp dport 8318 meta skuid 1001 redirect to :8082" \
  "the browser callback to the OpenAI relay goes through the loopback proxy"
assert_contains "$installed_filter" "ip daddr 127.0.0.1 tcp dport 8317 meta skuid 1001 redirect to :8082" \
  "the browser callback to the Anthropic relay goes through the loopback proxy"
assert_eq "644" "$(stat -c '%a' "$AIP_ETC/loopback-filter.nft")" "the filter is world-readable but root-writable"
assert_eq "1" "$AIP_LOOPBACK_CHANGED" "a new filter restarts the loopback unit"
AIP_LOOPBACK_CHANGED=0
aip_render_loopback_filter
assert_eq "0" "$AIP_LOOPBACK_CHANGED" "an unchanged filter does not restart the loopback unit"
browser_missing_rc=0
(
  # shellcheck disable=SC2317 # called indirectly by aip_render_loopback_filter
  id() {
    if [ "$*" = "-u browser" ]; then
      return 1
    fi
    printf '1002\n'
  }
  aip_render_loopback_filter
) >/dev/null 2>&1 || browser_missing_rc=$?
assert_eq "1" "$browser_missing_rc" "a missing browser user stops the installer"
caddy_missing_rc=0
(
  # shellcheck disable=SC2317 # called indirectly by aip_render_loopback_filter
  id() {
    if [ "$*" = "-u caddy" ]; then
      return 1
    fi
    printf '1001\n'
  }
  aip_render_loopback_filter
) >/dev/null 2>&1 || caddy_missing_rc=$?
assert_eq "1" "$caddy_missing_rc" "a missing caddy user stops the installer"

ipv6_conf="$AIP_TEST_TMP/ipv6-conf"
mkdir -p "$ipv6_conf/net0" "$ipv6_conf/lo"
printf '0\n' > "$ipv6_conf/net0/disable_ipv6"
printf '0\n' > "$ipv6_conf/lo/disable_ipv6"
AIP_IPV6_CONF_DIR="$ipv6_conf" aip_disable_ipv6_interfaces
assert_eq "1" "$(cat "$ipv6_conf/net0/disable_ipv6")" "existing interfaces get disable_ipv6=1"
assert_eq "1" "$(cat "$ipv6_conf/lo/disable_ipv6")" "the loopback interface gets disable_ipv6=1"

verify_content="$(cat "$AIP_TEST_ROOT/lib/verify.sh")"
assert_contains "$verify_content" 'https://$AIP_PUBLIC_IP:$AIP_PORT_PANEL/websockify' "verification targets the raw websocket path"
assert_contains "$verify_content" 'Sec-WebSocket-Protocol: binary' "verification performs a binary RFB websocket handshake"
assert_contains "$verify_content" '[ "$code" = "101" ]' "authenticated verification requires WebSocket upgrade"
assert_contains "$verify_content" '"state"[[:space:]]*:[[:space:]]*"running"' "browser verification uses the state response"
assert_not_contains "$verify_content" '"running"[[:space:]]*:[[:space:]]*true' "the legacy running boolean is not required"
assert_contains "$verify_content" 'https://$ip:$AIP_PORT_PANEL/api/browser/tabs' "verification reads the browser tab list"
assert_contains "$verify_content" 'payload["active"]' "verification requires an active tab"
assert_contains "$verify_content" 'tab["title"] and tab["url"]' "verification requires a title and URL per tab"

base_content="$(cat "$AIP_TEST_ROOT/lib/base.sh")"
for package in tigervnc-standalone-server websockify xdotool matchbox-window-manager x11-xserver-utils nftables; do
  assert_contains " ${AIP_BASE_PACKAGES[*]} " " $package " "base packages include $package"
done
for package in xvfb x11vnc; do
  assert_not_contains " ${AIP_BASE_PACKAGES[*]} " " $package " "base packages exclude $package"
done
assert_contains "$base_content" "AIP_IPV6_CONF_DIR" "every existing interface is reachable for the IPv6 check"

test_summary
