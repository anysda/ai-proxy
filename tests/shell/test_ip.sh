#!/usr/bin/env bash
# Tests: public IPv4 validation.
set -Eeuo pipefail
# shellcheck source=lib.sh
# shellcheck disable=SC1091
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"
test_setup

printf 'test_ip: public IPv4 validation\n'

# Public addresses.
assert_ok "82.148.233.138 is public" aip_is_public_ipv4 82.148.233.138
assert_ok "8.8.8.8 is public" aip_is_public_ipv4 8.8.8.8
assert_ok "1.1.1.1 is public" aip_is_public_ipv4 1.1.1.1
assert_ok "203.0.114.1 is public" aip_is_public_ipv4 203.0.114.1
assert_ok "172.15.0.1 is public" aip_is_public_ipv4 172.15.0.1

# Private, loopback, link-local, CGNAT and reserved ranges.
assert_fails "10.0.0.1 is private" aip_is_public_ipv4 10.0.0.1
assert_fails "192.168.1.1 is private" aip_is_public_ipv4 192.168.1.1
assert_fails "172.16.0.1 is private" aip_is_public_ipv4 172.16.0.1
assert_fails "172.31.255.255 is private" aip_is_public_ipv4 172.31.255.255
assert_fails "127.0.0.1 is loopback" aip_is_public_ipv4 127.0.0.1
assert_fails "169.254.1.1 is link-local" aip_is_public_ipv4 169.254.1.1
assert_fails "100.64.0.1 is CGNAT" aip_is_public_ipv4 100.64.0.1
assert_fails "100.127.255.255 is CGNAT" aip_is_public_ipv4 100.127.255.255
assert_fails "0.0.0.0 is not public" aip_is_public_ipv4 0.0.0.0
assert_fails "255.255.255.255 is broadcast" aip_is_public_ipv4 255.255.255.255
assert_fails "224.0.0.1 is multicast" aip_is_public_ipv4 224.0.0.1
assert_fails "240.0.0.1 is reserved" aip_is_public_ipv4 240.0.0.1
assert_fails "192.0.2.1 is documentation" aip_is_public_ipv4 192.0.2.1
assert_fails "198.51.100.1 is documentation" aip_is_public_ipv4 198.51.100.1
assert_fails "203.0.113.1 is documentation" aip_is_public_ipv4 203.0.113.1
assert_fails "198.18.0.1 is benchmark" aip_is_public_ipv4 198.18.0.1
assert_fails "192.88.99.1 is 6to4 relay" aip_is_public_ipv4 192.88.99.1

# Malformed input.
assert_fails "empty string is not an address" aip_is_public_ipv4 ""
assert_fails "three octets are not an address" aip_is_public_ipv4 1.2.3
assert_fails "five octets are not an address" aip_is_public_ipv4 1.2.3.4.5
assert_fails "octet above 255 is not an address" aip_is_public_ipv4 999.1.1.1
assert_fails "hostname is not an address" aip_is_public_ipv4 example.com
assert_fails "IPv6 is not IPv4" aip_is_public_ipv4 2001:db8::1

# AI_PROXY_IP wins for detection when it is public.
# shellcheck disable=SC2034 # read by aip_detect_public_ipv4
AI_PROXY_IP=82.148.233.138
assert_eq 82.148.233.138 "$(aip_detect_public_ipv4)" "AI_PROXY_IP is used when public"
# shellcheck disable=SC2034
AI_PROXY_IP=10.0.0.1
assert_fails "a private AI_PROXY_IP is rejected" aip_detect_public_ipv4
unset AI_PROXY_IP

test_summary
