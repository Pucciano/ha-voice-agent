#!/usr/bin/env bash
set -euo pipefail

# Manage a temporary, narrow isolation EXCEPTION that lets the robot reach a
# local capture/replica server on the Mac for the Ecovacs cloud protocol work
# (onboarding + MQTT/XMPP). Rules: scripts/x1/mac/pf.x1-capture-window.conf.
#
#   scripts/x1_capture_window.sh check    parse the rule (pfctl -n, no root)
#   scripts/x1_capture_window.sh status   show pf status and this anchor's rules
#   scripts/x1_capture_window.sh load     ACTIVATE the exception (sudo)
#   scripts/x1_capture_window.sh unload   REMOVE the exception (sudo) - after capture
#
# It touches ONLY its own anchor com.apple/051.x1-capture-window (never the main
# ruleset, Apple's anchors, the isolation anchor, the OTA anchor, or the state
# table). The anchor sorts before 100.x1-isolation, so its `pass quick` rules
# are evaluated before the isolation `block drop`. Scope: everything the robot
# and the optional phone (X1_PHONE_ADDR) start, to the Mac and through a scoped
# NAT to the internet; the robot's DNS goes to the local DNS container. Unload
# it as soon as the capture session is done.

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES="${SCRIPT_DIR}/x1/mac/pf.x1-capture-window.conf"
ANCHOR="com.apple/051.x1-capture-window"
ISOLATION_ANCHOR="com.apple/100.x1-isolation"
LAN_IF="${X1_LAN_IF:-bridge100}"
# The Mac's WAN interface, for the scoped phone NAT. Default: the default route's
# interface; override with X1_WAN_IF.
WAN_IF="${X1_WAN_IF:-$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')}"
WAN_IF="${WAN_IF:-en0}"
# shellcheck source=x1_ssh_env.sh
source "${SCRIPT_DIR}/x1_ssh_env.sh"

usage() {
  sed -n '8,11p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

# Parse-only check needs no root. Use the real robot address when known, else a
# documentation placeholder purely to validate the grammar.
check() {
  local addr="${HOST:-198.51.100.2}"
  [[ -n "${HOST}" ]] || echo "no X1_SSH_HOST set; checking grammar with ${addr}" >&2
  echo "parsing ${RULES} for anchor ${ANCHOR} (robot ${addr}; nothing is loaded)" >&2
  pfctl -D "robot_addr=${addr}" -D "phone_addr=${X1_PHONE_ADDR:-127.0.0.1}" -D "wan_if=${WAN_IF}" -a "${ANCHOR}" -vnf "${RULES}" 2>&1 \
    | grep -vE 'Use of -f option|present in the main ruleset|/etc/pf.conf for'
}

status() {
  sudo pfctl -s info 2>/dev/null | grep -m1 '^Status' || true
  echo "== exception anchor ${ANCHOR}"
  sudo pfctl -a "${ANCHOR}" -vv -s rules 2>&1 | grep -v ALTQ || true
  echo "== isolation anchor ${ISOLATION_ANCHOR} (for context)"
  sudo pfctl -a "${ISOLATION_ANCHOR}" -s rules 2>&1 | grep -E '^(pass|block)' || \
    echo "(not loaded)"
}

anchor_rule_count() {  # fails (non-zero, no output) if it cannot list them
  local rules
  rules="$(sudo pfctl -a "${ANCHOR}" -s rules 2>/dev/null)" || return 1
  printf '%s\n' "${rules}" | grep -cE '^(pass|block)' || true
}

confirm_count() {  # context expected
  local count
  if ! count="$(anchor_rule_count)"; then
    echo "$1 UNCONFIRMED: cannot list ${ANCHOR}; check '$0 status'" >&2
    exit 3
  fi
  if [[ "${count}" != "$2" ]]; then
    echo "$1: ${ANCHOR} has ${count} rule(s), expected $2; run '$0 unload'" >&2
    exit 3
  fi
}

preflight() {
  sudo pfctl -s info 2>/dev/null | grep -q '^Status: Enabled' || {
    echo "pf is not enabled; the exception would have no effect" >&2; exit 1; }
  sudo pfctl -s rules 2>/dev/null | grep -qE '^anchor .*com\.apple/\*' || {
    echo "main ruleset has no anchor \"com.apple/*\"; refusing" >&2; exit 1; }
  ifconfig "${LAN_IF}" >/dev/null 2>&1 || {
    echo "${LAN_IF} does not exist (Internet Sharing off?); refusing" >&2; exit 1; }
  [[ -n "${HOST}" ]] || {
    echo "set X1_SSH_HOST (env or ${X1_ENV}) to the robot's address" >&2; exit 1; }
  if ! sudo pfctl -a "${ISOLATION_ANCHOR}" -s rules 2>/dev/null \
      | grep -q '^block'; then
    echo "note: isolation anchor ${ISOLATION_ANCHOR} has no block rule loaded;" \
      "the exception is harmless but may be unnecessary." >&2
  fi
}

load() {
  preflight
  check >/dev/null
  echo "exception: robot ${HOST} -> any (DNS -> local container); phone ${X1_PHONE_ADDR:-<none>} -> any; NAT via ${WAN_IF} (in ${ANCHOR})" >&2
  if [[ "${X1_PF_ASSUME_YES:-0}" != "1" ]]; then
    read -r -p "Load the capture exception now? Type 'load' to continue: " answer
    [[ "${answer}" == "load" ]] || { echo "aborted" >&2; exit 1; }
  fi
  if ! sudo pfctl -D "robot_addr=${HOST}" -D "phone_addr=${X1_PHONE_ADDR:-127.0.0.1}" -D "wan_if=${WAN_IF}" -a "${ANCHOR}" -f "${RULES}"; then
    echo "pfctl failed to load ${ANCHOR}; run '$0 unload' to be safe" >&2
    exit 1
  fi
  local count
  if ! count="$(anchor_rule_count)" || [[ "${count}" == "0" ]]; then
    echo "LOAD UNCONFIRMED: ${ANCHOR} lists ${count:-no} rules; run '$0 unload'" >&2
    exit 3
  fi
  echo "loaded: ${ANCHOR} has ${count} capture pass rules." >&2
  echo "REMEMBER: run '$0 unload' as soon as the capture session has finished." >&2
  status
}

unload() {
  if ! sudo pfctl -a "${ANCHOR}" -F rules; then
    echo "warning: flushing ${ANCHOR} reported an error" >&2
  fi
  confirm_count "UNLOAD" 0
  echo "== ${ANCHOR} confirmed empty; the isolation exception is removed"
}

case "${1:-}" in
  check) check ;;
  status) status ;;
  load) load ;;
  unload) unload ;;
  *) usage ;;
esac
