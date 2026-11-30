#!/usr/bin/env bash
set -euo pipefail

# Manage the X1 OMNI isolation pf anchor (scripts/x1/mac/pf.x1-isolation.conf).
# Run as your user; sudo is used for the individual pfctl calls only.
#
#   scripts/x1_isolation_pf.sh check    parse the rules (pfctl -n, no root)
#   scripts/x1_isolation_pf.sh status   show pf status, anchor rules + counters
#   scripts/x1_isolation_pf.sh load     ACTIVATE - needs its own approval
#   scripts/x1_isolation_pf.sh unload   ROLLBACK - flush this anchor's rules only
#
# load/unload never touch the main ruleset, Apple's anchors or the global state
# table: no `pfctl -f` on the main ruleset, no `-F all`, no `-F states` (those
# would also drop the SSH session and Internet Sharing's own states). The
# anchor is not persistent: it disappears on reboot or when pf is reloaded
# (making it persistent is a separate, later step).

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULES="${SCRIPT_DIR}/x1/mac/pf.x1-isolation.conf"
ANCHOR="com.apple/100.x1-isolation"
LAN_IF="${X1_LAN_IF:-bridge100}"
# shellcheck source=x1_ssh_env.sh
source "${SCRIPT_DIR}/x1_ssh_env.sh"

usage() {
  sed -n '7,10p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

check() {
  # pfctl -n only parses and needs no root. Its warning about -f concerns
  # loading the MAIN ruleset and does not apply to an anchor parse.
  echo "parsing ${RULES} for anchor ${ANCHOR} (nothing is loaded)" >&2
  pfctl -a "${ANCHOR}" -vnf "${RULES}" 2>&1 \
    | grep -vE 'Use of -f option|present in the main ruleset|/etc/pf.conf for'
  pfctl -a "${ANCHOR}" -nf "${RULES}" 2>/dev/null
}

status() {
  sudo pfctl -s info 2>/dev/null | grep -m1 '^Status' || true
  echo "== anchor ${ANCHOR} (rules with counters)"
  sudo pfctl -a "${ANCHOR}" -vv -s rules 2>&1 | grep -v ALTQ || true
  if [[ -n "${HOST}" ]]; then
    echo "== states involving ${HOST}"
    sudo pfctl -s states 2>/dev/null | grep -F "${HOST}" || echo "(none)"
  fi
}

# The robot's own addresses on the bridge: its IPv4 and any non-link-local
# IPv6 neighbour that is not one of the Mac's (permanent) addresses.
robot_addresses() {
  [[ -n "${HOST}" ]] && echo "${HOST}"
  ndp -an 2>/dev/null | awk -v i="${LAN_IF}" \
    '$3==i && $1 !~ /^fe80/ && $0 !~ /permanent/ {print $1}'
}

preflight() {
  local main
  sudo pfctl -s info 2>/dev/null | grep -q '^Status: Enabled' || {
    echo "pf is not enabled; loading the anchor would have no effect" >&2
    exit 1
  }
  main="$(sudo pfctl -s rules 2>/dev/null | grep -E '^anchor ' || true)"
  # com.apple/* must be evaluated before Internet Sharing's anchor.
  local first
  first="$(printf '%s\n' "${main}" | grep -nE 'com\.apple/\*' | head -1 | cut -d: -f1)"
  local sharing
  sharing="$(printf '%s\n' "${main}" | grep -nF 'com.apple.internet-sharing' \
    | head -1 | cut -d: -f1)"
  if [[ -z "${first}" ]]; then
    echo "main ruleset has no anchor \"com.apple/*\"; refusing" >&2
    exit 1
  fi
  if [[ -n "${sharing}" && "${sharing}" -lt "${first}" ]]; then
    echo "Internet Sharing's anchor is evaluated before com.apple/*; refusing" >&2
    exit 1
  fi
  ifconfig "${LAN_IF}" >/dev/null 2>&1 || {
    echo "${LAN_IF} does not exist (Internet Sharing off?); refusing" >&2
    exit 1
  }
  [[ -n "${HOST}" ]] || {
    echo "set X1_SSH_HOST so SSH can be verified after loading" >&2
    exit 1
  }
}

# Run a command with a hard time limit (macOS has no timeout(1)). Returns the
# command's status, or 124 when it had to be killed.
run_bounded() {  # seconds command...
  local limit=$(( $1 * 10 )) ticks=0 pid
  shift
  "$@" &
  pid=$!
  while kill -0 "${pid}" 2>/dev/null; do
    if (( ticks >= limit )); then
      kill "${pid}" 2>/dev/null || true
      sleep 0.5
      kill -9 "${pid}" 2>/dev/null || true
      wait "${pid}" 2>/dev/null || true
      return 124
    fi
    sleep 0.1
    ticks=$((ticks + 1))
  done
  wait "${pid}"
}

SSH_TIMEOUT="${X1_PF_SSH_TIMEOUT:-20}"
robot_ssh() {  # remote command; bounded, never interactive
  run_bounded "${SSH_TIMEOUT}" env X1_SSH_HOST="${HOST}" \
    X1_SSH_CONNECT_TIMEOUT="${X1_SSH_CONNECT_TIMEOUT:-8}" \
    "${SCRIPT_DIR}/x1_ssh.sh" "$1" </dev/null
}
ssh_ok() {
  robot_ssh true >/dev/null 2>&1
}
# Clients associated with the robot's own station AP (wlan1); read only.
station_count() {
  local out
  out="$(robot_ssh 'iw dev wlan1 station dump | grep -c "^Station"' 2>/dev/null)" \
    || true
  [[ "${out}" =~ ^[0-9]+$ ]] && echo "${out}"
}

# Print the number of rules in this anchor. FAILS (non-zero, no output) when
# pfctl cannot list them: an unreadable anchor is never reported as empty.
# Read-only description of the station AP, for messages: link state of wlan1
# and whether hostapd runs.
station_ap_state() {
  robot_ssh 'printf "wlan1 %s, hostapd %s" "$(cat /sys/class/net/wlan1/operstate \
    2>/dev/null || echo unknown)" "$(pidof hostapd >/dev/null && echo running \
    || echo "not running")"' 2>/dev/null || echo "state unreadable"
}

anchor_rule_count() {
  local rules
  rules="$(sudo pfctl -a "${ANCHOR}" -s rules 2>/dev/null)" || return 1
  printf '%s\n' "${rules}" | grep -cE '^(pass|block)' || true
}

# Exit 3 unless the anchor is CONFIRMED empty.
confirm_empty() {  # context
  local count
  if ! count="$(anchor_rule_count)"; then
    echo "$1 UNCONFIRMED: cannot list the rules of ${ANCHOR};" \
      "check with '$0 status' and run '$0 unload'" >&2
    exit 3
  fi
  if [[ "${count}" != 0 ]]; then
    echo "$1 INCOMPLETE: ${ANCHOR} still has ${count} rule(s);" \
      "run '$0 unload'" >&2
    exit 3
  fi
}

ROLLED_BACK=0
rollback() {  # reason
  [[ "${ROLLED_BACK}" == 1 ]] && return 0
  ROLLED_BACK=1
  echo "ROLLING BACK ${ANCHOR}: $1" >&2
  if ! sudo pfctl -a "${ANCHOR}" -F rules >&2 2>&1; then
    echo "warning: flushing ${ANCHOR} reported an error" >&2
  fi
  # The flush status alone is not trusted; only a successful, empty listing
  # confirms the rollback.
  confirm_empty "ROLLBACK"
  echo "rollback done: ${ANCHOR} confirmed to have no rules" >&2
}

load() {
  preflight
  check >/dev/null
  # Abort before touching pf when the session this change must preserve is
  # already broken: there would be no way to tell whether the anchor broke it.
  if ! ssh_ok; then
    echo "SSH to ${HOST} fails BEFORE loading (or timed out after" \
      "${SSH_TIMEOUT}s); refusing to load" >&2
    exit 1
  fi
  local stations_before
  stations_before="$(station_count)" || {
    echo "cannot read the robot's station clients (wlan1); refusing to load" >&2
    exit 1
  }
  # With no station client associated, "the count must not drop" proves
  # nothing about the station link, so the activation is refused unless the
  # caller explicitly accepts an unverified station link.
  STATION_VERIFIED=1
  if [[ "${stations_before}" == 0 ]]; then
    if [[ "${X1_PF_ALLOW_NO_STATION:-0}" != "1" ]]; then
      echo "no station client is associated on wlan1 ($(station_ap_state));" \
        "the station link cannot be verified, refusing to load." >&2
      echo "Retry when the station client is back, or set" \
        "X1_PF_ALLOW_NO_STATION=1 to load with the station link UNVERIFIED." >&2
      exit 1
    fi
    STATION_VERIFIED=0
    echo "WARNING: no station client on wlan1 ($(station_ap_state));" \
      "X1_PF_ALLOW_NO_STATION=1: the station link stays UNVERIFIED" >&2
  fi
  echo "before: SSH ok, station clients on wlan1: ${stations_before}" >&2
  if [[ "${X1_PF_ASSUME_YES:-0}" != "1" ]]; then
    read -r -p "Load ${ANCHOR} now? Type 'load' to continue: " answer
    [[ "${answer}" == "load" ]] || { echo "aborted" >&2; exit 1; }
  fi

  # From here until both checks pass, any failure or interruption rolls back.
  trap 'rollback "interrupted"; exit 130' INT TERM
  if ! sudo pfctl -a "${ANCHOR}" -f "${RULES}"; then
    rollback "pfctl failed to load the anchor"
    exit 1
  fi
  echo "loaded; removing stale states the robot itself had opened:" >&2
  local addr
  for addr in $(robot_addresses); do
    sudo pfctl -k "${addr}" 2>&1 | sed 's/^/  /' >&2 || true
  done
  if ! ssh_ok; then
    rollback "a NEW SSH session to ${HOST} fails after loading"
    exit 1
  fi
  local stations_after
  stations_after="$(station_count)" || stations_after="unreadable"
  if [[ ! "${stations_after}" =~ ^[0-9]+$ ]] \
    || (( stations_after < stations_before )); then
    rollback "station clients on wlan1: ${stations_before} -> ${stations_after}"
    exit 1
  fi
  trap - INT TERM
  echo "after: new SSH session ok, station clients on wlan1:" \
    "${stations_after}" >&2
  if [[ "${STATION_VERIFIED}" == 0 ]]; then
    echo "NOTE: station link NOT verified (no client before loading)" >&2
  fi
  status
}

unload() {
  if ! sudo pfctl -a "${ANCHOR}" -F rules; then
    echo "warning: flushing ${ANCHOR} reported an error" >&2
  fi
  confirm_empty "UNLOAD"
  echo "== anchor ${ANCHOR} confirmed empty after rollback"
}

case "${1:-}" in
  check) check ;;
  status) status ;;
  load) load ;;
  unload) unload ;;
  *) usage ;;
esac
