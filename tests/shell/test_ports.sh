#!/usr/bin/env bash
# Tests: port preflight logic with a stubbed ss.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

ORIGINAL_PATH="$PATH"
install_ss_stub

printf 'test_ports: port and free-port preflight logic\n'

listeners="$AIP_TEST_TMP/listeners.txt"
: > "$listeners"
AIP_TEST_SS_FILE="$listeners"
export AIP_TEST_SS_FILE

# Nothing is listening.
assert_rc 1 "port 80 is not listening" aip_port_listening 80
assert_rc 0 "free port 80 is available on a fresh install" aip_check_port_available 80 install
assert_rc 0 "free port 443 is available on a fresh install" aip_check_port_available 443 install
assert_rc 0 "free port 8443 is available on a fresh install" aip_check_port_available 8443 install

# Our own installation holds the ports (marker present, listener is the
# expected process: xray on 443, caddy on 80 and 8443).
cat > "$listeners" <<'EOF'
LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("caddy",pid=101,fd=3))
LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("xray",pid=104,fd=4))
LISTEN 0 4096 0.0.0.0:8443 0.0.0.0:* users:(("caddy",pid=101,fd=5))
EOF

assert_rc 0 "port 443 is listening" aip_port_listening 443
assert_eq "xray" "$(aip_port_owner_name 443)" "listener process name is parsed"
assert_rc 0 "a repair may reuse the xray listener on 443" aip_check_port_available 443 repair
assert_rc 0 "a repair may reuse the caddy listener on 8443" aip_check_port_available 8443 repair
assert_rc 0 "a repair may reuse the caddy callback proxy on 8082" aip_check_port_available 8082 repair
assert_rc 1 "a fresh install refuses an occupied port" aip_check_port_available 443 install

# TCP 443 belongs to xray now; the old installation still runs caddy there
# until the repair moves the panel site to 8443.
cat > "$listeners" <<'EOF'
LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("caddy",pid=101,fd=4))
EOF
assert_rc 0 "a repair may migrate the old caddy listener off 443" aip_check_port_available 443 repair

cat > "$listeners" <<'EOF'
LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=202,fd=4))
EOF
assert_rc 1 "a repair refuses a foreign listener on 443" aip_check_port_available 443 repair

# A foreign listener is never taken over, even on a repair.
cat > "$listeners" <<'EOF'
LISTEN 0 4096 0.0.0.0:8443 0.0.0.0:* users:(("nginx",pid=202,fd=6))
EOF
assert_eq "nginx" "$(aip_port_owner_name 8443)" "foreign listener process name is parsed"
assert_rc 1 "a repair refuses a foreign listener" aip_check_port_available 8443 repair
assert_rc 1 "a fresh install refuses a foreign listener" aip_check_port_available 8443 install

cat > "$listeners" <<'EOF'
LISTEN 0 4096 127.0.0.1:8444 0.0.0.0:* users:(("python3",pid=203,fd=7))
LISTEN 0 4096 127.0.0.1:5901 0.0.0.0:* users:(("x11vnc",pid=204,fd=8))
EOF
assert_rc 0 "a repair reuses its websockify listener" aip_check_port_available 8444 repair
assert_rc 0 "a repair migrates the old x11vnc listener" aip_check_port_available 5901 repair
sed -i 's/x11vnc/Xtigervnc/' "$listeners"
assert_rc 0 "a repair reuses its TigerVNC listener" aip_check_port_available 5901 repair
assert_rc 1 "a fresh install refuses an occupied VNC port" aip_check_port_available 5901 install
sed -i 's/Xtigervnc/foreign/' "$listeners"
assert_rc 1 "a repair refuses an unrelated VNC port owner" aip_check_port_available 5901 repair

# Without ss the answer is "cannot tell" (exit 2), not "free".
empty_path="$AIP_TEST_TMP/no-tools"
mkdir -p "$empty_path"
PATH="$empty_path"
assert_rc 2 "missing ss yields cannot-tell" aip_port_listening 80
assert_rc 2 "missing ss makes preflight suspend judgement" aip_check_port_available 80 install
PATH="$ORIGINAL_PATH"
export PATH

test_summary
