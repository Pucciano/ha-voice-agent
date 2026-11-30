#!/usr/bin/env bash
set -euo pipefail

# Phase A0 evidence: can the X1 OMNI reach anything beyond its own LAN?
#
# READ-ONLY on the Mac: it changes no pf rule, no sysctl and no Internet
# Sharing setting. sudo is used only to READ pf rules/counters/states and to
# run tcpdump. On the robot nothing is written: a probe is piped into its
# Python over SSH (scripts/x1/device/a0_probe.py).
#
# Method (each controlled test is evaluated, never assumed):
#   * Targets must be PROVEN reachable: the Mac pings each one first (positive
#     control). Defaults are the Mac's own IPv4 and IPv6 default router - every
#     path to the internet leads through it and it is under the owner's control.
#     A test whose control fails is reported NOT EVALUABLE, never BLOCKED.
#   * Every test packet carries a unique marker "x1-a0-<nonce>" (ICMP payload,
#     DNS query name), so it is found in every capture even after NAT has
#     rewritten its source address.
#   * Egress is captured on EVERY interface except the sharing bridge and its
#     members - including lo0 (the Internet Sharing NAT target), the default
#     uplink and tunnels - not just on the default-route interface.
#   * DNS: the robot asks the Mac's proxy and its own external resolver for
#     "<marker>.example.com"; replies on the bridge and any forwarding by the
#     Mac on an egress interface are both evaluated.
#   * pf rules and counters are recorded before and after, so a loaded
#     isolation anchor's rule counters show that it - and not Apple's rules -
#     decided the test packets.
#
#   X1_SSH_HOST=<robot address> scripts/x1_isolation_check.sh [OUT_DIR]
#   scripts/x1_isolation_check.sh --evaluate OUT_DIR   # re-evaluate, no sudo
#
# Fail closed: every capture must have started ("listening on", still
# running) before any test packet is sent, and every capture file must exist
# and read back without error before a verdict is given. Otherwise the result
# is NOT EVALUABLE, never BLOCKED. Exit status: 0 only if every test that ran
# is BLOCKED; 1 for any LEAK or NOT EVALUABLE; 2 for usage errors.
#
# Optional: X1_TEST_V4 / X1_TEST_V6 (targets; default the Mac's routers),
# X1_TEST_V4_PUBLIC / X1_TEST_V6_PUBLIC (an extra, explicitly chosen public
# target pair), X1_LAN_IF (default bridge100), X1_CAPTURE_SECONDS (60),
# OUT_DIR (default ~/x1-omni-backup/isolation/<time>, outside the repository).

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
PROBE="${SCRIPT_DIR}/x1/device/a0_probe.py"
ANCHOR="com.apple/100.x1-isolation"
# shellcheck source=x1_ssh_env.sh
source "${SCRIPT_DIR}/x1_ssh_env.sh"

LAN_IF="${X1_LAN_IF:-bridge100}"
WINDOW="${X1_CAPTURE_SECONDS:-60}"
OUT="${1:-${HOME}/x1-omni-backup/isolation/$(date +%Y%m%dT%H%M%S)}"
NONCE="$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"
MARK="x1-a0-${NONCE}"
DNS_NAME="${MARK}.example.com"

if [[ "${1:-}" == "--evaluate" ]]; then
  MODE=evaluate
  OUT="${2:?usage: $0 --evaluate OUT_DIR}"
else
  MODE=run
fi

[[ "${MODE}" == evaluate || -n "${HOST}" ]] || {
  echo "no robot address: set X1_SSH_HOST (env or ${X1_ENV})" >&2
  exit 2
}
case "${OUT}" in
  "${REPO_ROOT}"/*)
    echo "refusing to write evidence into the repository: ${OUT}" >&2
    exit 2 ;;
esac

# ---- evaluation (shared by the run and --evaluate) -----------------------
EVAL_KEYS=" MARK DNS_NAME HOST LAN4 NET4 NET6 NOT_MAC6 C4 C6 CP4 CP6 TEST_V4 \
TEST_V6 PUB_V4 PUB_V6 CAPTURE_START_FAILED CAPTURES "

load_meta() {  # parse meta.env as data: only known keys, never sourced
  local line key value
  [[ -f "${OUT}/meta.env" ]] || { echo "no ${OUT}/meta.env" >&2; exit 2; }
  while IFS= read -r line; do
    key="${line%%=*}"
    value="${line#*=}"
    if [[ "${key}" == CAPTURES ]]; then
      CAPTURE_LIST="${value}"
      continue
    fi
    case "${EVAL_KEYS}" in
      *" ${key} "*) printf -v "${key}" '%s' "${value}" ;;
    esac
  done <"${OUT}/meta.env"
}

# A capture is healthy when it started, its file exists with a pcap header,
# it reads back without error, and its tcpdump log shows no real error.
# The evaluation reads the capture names ONLY from the scalar CAPTURE_LIST
# (space separated). The run keeps them in the bash array CAPTURES, and
# "${CAPTURES:-}" would expand to the array's FIRST element only - which once
# silently skipped every egress capture. A list without the bridge capture or
# without any egress capture is refused.
CAPTURE_LIST=""
FAILED_CAPTURES=""
check_captures() {
  local name file err egress_count=0 has_lan=0
  FAILED_CAPTURES="${CAPTURE_START_FAILED:-}"
  for name in ${CAPTURE_LIST}; do
    [[ "${name}" == lan ]] && has_lan=1
    [[ "${name}" == egress_* ]] && egress_count=$((egress_count + 1))
  done
  [[ "${has_lan}" == 1 ]] || FAILED_CAPTURES="${FAILED_CAPTURES} <no bridge capture>"
  [[ "${egress_count}" -gt 0 ]] \
    || FAILED_CAPTURES="${FAILED_CAPTURES} <no egress captures>"
  for name in ${CAPTURE_LIST}; do
    file="${OUT}/${name}.pcap"
    err="${OUT}/tcpdump_${name}.err"
    if [[ ! -f "${file}" ]] || [[ "$(wc -c <"${file}")" -lt 24 ]] \
      || ! tcpdump -n -r "${file}" >/dev/null 2>&1 \
      || ! grep -q 'listening on' "${err}" 2>/dev/null \
      || [[ "$(grep -cvE 'listening on|packets? (captured|received|dropped)' \
        "${err}" 2>/dev/null || true)" != 0 ]]; then
      case " ${FAILED_CAPTURES} " in *" ${name} "*) ;; *)
        FAILED_CAPTURES="${FAILED_CAPTURES} ${name}" ;;
      esac
    fi
  done
}

# Count PACKETS (not lines) in a capture that match a read filter AND carry
# the marker. With -A a packet is a timestamped header line followed by its
# payload lines, and the marker can appear in both (a DNS name does).
# Fails (non-zero) when the file is missing or cannot be read.
marked() {  # file filter
  local text
  [[ -f "$1" ]] || return 1
  text="$(tcpdump -n -A -r "$1" "$2" 2>/dev/null)" || return 1
  printf '%s\n' "${text}" | awk -v m="${MARK}" '
    /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]\./ { n += hit; hit = 0 }
    index($0, m) { hit = 1 }
    END { print n + hit }'
}
egress_marked() {  # filter -> total over EVERY recorded egress capture
  local total=0 name n
  for name in ${CAPTURE_LIST}; do
    [[ "${name}" == egress_* ]] || continue
    n="$(marked "${OUT}/${name}.pcap" "$1")" || return 1
    total=$((total + n))
  done
  echo "${total}"
}
probe_field() {  # prefix family field
  [[ -f "${OUT}/probe.txt" ]] || return 0
  awk -v p="$1$2" -v k="$3" '$1==p {for (i=2;i<=NF;i++) {split($i,a,"=");
    if (a[1]==k) {print a[2]; exit}}}' "${OUT}/probe.txt"
}
is_count() { [[ "$1" =~ ^[0-9]+$ ]]; }
verdict() {  # control lan_sent egress replies [capture-state]
  if [[ "$1" == none ]]; then echo "NOT RUN (no target)"
  elif [[ "${5:-ok}" != ok ]]; then
    echo "NOT EVALUABLE (capture missing, failed or unreadable)"
  elif ! is_count "$2" || ! is_count "$3" || ! is_count "${4:-x}"; then
    echo "NOT EVALUABLE (capture or probe output unreadable)"
  elif [[ "$1" != ok ]]; then echo "NOT EVALUABLE (target unreachable from the Mac)"
  elif [[ "$2" -eq 0 ]]; then echo "NOT EVALUABLE (no marked packet left the robot)"
  elif [[ "$3" -gt 0 || "$4" -gt 0 ]]; then echo "LEAK"
  else echo "BLOCKED"
  fi
}
RESULTS=""
record() {  # verdict line -> remember the outcome for the exit status
  RESULTS="${RESULTS}
$1"
  echo "$1"
}
icmp_test() {  # label prefix family control target
  local label="$1" prefix="$2" family="$3" ctl="$4" target="$5"
  local proto=icmp src="src host ${HOST}"
  if [[ "${family}" == v6 ]]; then
    proto=icmp6
    src="src net ${NET6:-::/128}${NOT_MAC6}"
  fi
  local sent egress replies errors
  sent="$(marked "${OUT}/lan.pcap" "${proto} and ${src}")" || sent=unreadable
  egress="$(egress_marked "${proto}")" || egress=unreadable
  replies="$(probe_field "${prefix}" "${family}" replies)"
  errors="$(probe_field "${prefix}" "${family}" errors)"
  record "$(printf '%-10s target=%-24s control=%-6s robot-sent=%s egress-marked=%s replies=%s errors=%s -> %s' \
    "${label}" "${target:--}" "${ctl}" "${sent}" "${egress}" "${replies:-?}" \
    "${errors:-?}" \
    "$(verdict "${ctl}" "${sent}" "${egress}" "${replies:-?}" "${CAPTURE_STATE}")")"
}
evaluate() {
  check_captures
  CAPTURE_STATE=ok
  [[ -n "${FAILED_CAPTURES// /}" ]] && CAPTURE_STATE=failed
  {
    echo "marker: ${MARK}"
    if [[ "${CAPTURE_STATE}" != ok ]]; then
      echo "CAPTURES MISSING, FAILED OR UNREADABLE:${FAILED_CAPTURES}"
    fi
    icmp_test "ipv4" "" v4 "${C4}" "${TEST_V4}"
    icmp_test "ipv6" "" v6 "${C6}" "${TEST_V6}"
    [[ -n "${PUB_V4}" ]] && icmp_test "pub-ipv4" "public-" v4 "${CP4}" "${PUB_V4}"
    [[ -n "${PUB_V6}" ]] && icmp_test "pub-ipv6" "public-" v6 "${CP6}" "${PUB_V6}"

    local dns_sent dns_egress dns_answer
    dns_sent="$(marked "${OUT}/lan.pcap" "dst port 53 and src host ${HOST}")" \
      || dns_sent=unreadable
    dns_egress="$(egress_marked "port 53")" || dns_egress=unreadable
    if [[ -f "${OUT}/dns.txt" ]]; then
      # Addresses in nslookup answers, minus the two server lines themselves.
      dns_answer="$({ grep -E '^Address [0-9]+: ' "${OUT}/dns.txt" || true; } \
        | { grep -vF -e "${LAN4}" -e '8.8.8.8' || true; } | wc -l | tr -d ' ')"
    else
      dns_answer="?"
    fi
    record "$(printf '%-10s name=%s robot-sent=%s egress-marked=%s robot-got-address=%s -> %s' \
      "dns" "${DNS_NAME}" "${dns_sent}" "${dns_egress}" "${dns_answer}" \
      "$(verdict ok "${dns_sent}" "${dns_egress}" "${dns_answer}" "${CAPTURE_STATE}")")"
    echo "dns replies seen on the bridge (from the Mac proxy):"
    { tcpdump -n -r "${OUT}/lan.pcap" "src port 53 and dst host ${HOST}" 2>/dev/null \
      || true; } | { grep -F "${MARK}" || true; } | sed -E 's/^[0-9:.]+ //' | head -5

    # Passive check over the whole window: any packet on an egress interface
    # that still carries a robot-LAN source address. The Mac's OWN bridge
    # addresses share that network (its mDNS over lo0, for example) and are
    # excluded; what remains can only come from the robot side.
    local unnat=0 name n filter
    filter="(src net ${NET4} and not src host ${LAN4})"
    [[ -n "${NET6}" ]] && filter="${filter} or (ip6 and src net ${NET6}${NOT_MAC6})"
    for name in ${CAPTURE_LIST}; do
      [[ "${name}" == egress_* ]] || continue
      if [[ -f "${OUT}/${name}.pcap" ]] \
        && n="$(tcpdump -n -r "${OUT}/${name}.pcap" "${filter}" 2>/dev/null | wc -l)"; then
        unnat=$((unnat + n))
      else
        unnat="unreadable"
        break
      fi
    done
    record "$(printf '%-10s robot-LAN-sourced packets on any egress interface=%s -> %s' \
      "passive" "${unnat}" \
      "$(verdict ok 1 "${unnat}" 0 "${CAPTURE_STATE}")")"
    echo "pf: $(grep -m1 '^Status' "${OUT}/pf_info_after.txt" 2>/dev/null || echo unknown)"
    if grep -qF "anchor: ${ANCHOR}" "${OUT}/pf_rules_after.txt" 2>/dev/null; then
      echo "isolation anchor ${ANCHOR} counters after the run:"
      awk -v a="######## anchor: ${ANCHOR}" '$0==a {on=1; next}
        /^######## anchor:/ {on=0} on && /^@|Packets/' "${OUT}/pf_rules_after.txt"
    else
      echo "isolation anchor ${ANCHOR}: not loaded"
    fi
    echo "packets captured per egress interface (capture sanity," \
      "$(printf '%s\n' ${CAPTURE_LIST} | grep -c '^egress_' || true) evaluated):"
    for name in ${CAPTURE_LIST}; do
      [[ "${name}" == egress_* ]] || continue
      if ! n="$(tcpdump -n -r "${OUT}/${name}.pcap" 2>/dev/null | wc -l)"; then
        n=unreadable
      fi
      n="${n// /}"
      printf '  %s=%s' "${name#egress_}" "${n}"
    done
    echo
  } >"${OUT}/verdict.txt.tmp"
  cat "${OUT}/verdict.txt.tmp"
  mv "${OUT}/verdict.txt.tmp" "${OUT}/verdict.txt"
  if printf '%s\n' "${RESULTS}" | grep -E -e '-> (LEAK|NOT EVALUABLE)' -q; then
    return 1
  fi
  [[ -n "${RESULTS}" ]] || return 1
  return 0
}

if [[ "${MODE}" == evaluate ]]; then
  load_meta
  evaluate
  exit $?
fi

# ---- the robot LAN -------------------------------------------------------
LAN4="$(ifconfig "${LAN_IF}" | awk '/inet /{print $2; exit}')"
LAN6="$(ifconfig "${LAN_IF}" | awk '/inet6 / && $2 !~ /^fe80/ {print $2; exit}')"
[[ -n "${LAN4}" ]] || { echo "${LAN_IF} has no IPv4 address" >&2; exit 1; }
NET4="${LAN4%.*}.0/24"
NET6=""
if [[ -n "${LAN6}" ]]; then
  NET6="$(printf '%s' "${LAN6%%%*}" | awk -F: '{print $1":"$2":"$3":"$4"::/64"}')"
fi
# The Mac's own non-link-local IPv6 addresses on the bridge share the robot's
# prefix; they must be excluded when counting what the ROBOT sent.
NOT_MAC6=""
for a in $(ifconfig "${LAN_IF}" | awk '/inet6 / && $2 !~ /^fe80/ {print $2}'); do
  NOT_MAC6="${NOT_MAC6} and not src host ${a%%%*}"
done
MEMBERS="$(ifconfig "${LAN_IF}" | awk '/member:/{print $2}' | tr '\n' ' ')"
SHARING_IF="$(plutil -extract NAT.PrimaryInterface.Device raw -o - \
  /Library/Preferences/SystemConfiguration/com.apple.nat.plist 2>/dev/null || true)"

# Every capturable interface except the bridge and its members. Interfaces
# listed as "[none]" (not up) cannot transmit and are recorded as skipped.
EGRESS=()
SKIPPED=""
while read -r name flags; do
  [[ -z "${name}" || "${name}" == "${LAN_IF}" ]] && continue
  case " ${MEMBERS} " in *" ${name} "*) continue ;; esac
  if [[ "${flags}" == *"[none]"* ]]; then
    SKIPPED="${SKIPPED} ${name}"
    continue
  fi
  EGRESS+=("${name}")
done < <(tcpdump -D 2>/dev/null | sed -E 's/^[0-9]+\.([^ ]+)/\1/')
[[ ${#EGRESS[@]} -gt 0 ]] || { echo "no egress interfaces found" >&2; exit 1; }

# ---- controlled targets (proven reachable from the Mac) ------------------
default_router_v6() {
  local gw iface mac
  gw="$(route -n get -inet6 default 2>/dev/null | awk '/gateway:/{print $2}')"
  iface="$(route -n get -inet6 default 2>/dev/null | awk '/interface:/{print $2}')"
  [[ -n "${gw}" && -n "${iface}" ]] || return 0
  mac="$(ndp -an | awk -v g="${gw}" '$1==g{print $2; exit}')"
  [[ -n "${mac}" ]] || return 0
  # The router's routable (ULA/global) address shares the link-local's MAC.
  ndp -an | awk -v m="${mac}" -v i="${iface}" \
    '$2==m && $3==i && $1 !~ /^fe80/ {print $1; exit}'
}
TEST_V4="${X1_TEST_V4:-$(route -n get default | awk '/gateway:/{print $2}')}"
TEST_V6="${X1_TEST_V6:-$(default_router_v6)}"
PUB_V4="${X1_TEST_V4_PUBLIC:-}"
PUB_V6="${X1_TEST_V6_PUBLIC:-}"

mkdir -p "${OUT}"
chmod 700 "${OUT}"
echo "evidence -> ${OUT}" >&2
echo "marker ${MARK}; LAN ${LAN_IF} ${NET4} ${NET6:-<no v6>}" >&2
echo "targets v4=${TEST_V4:--} v6=${TEST_V6:--} public=${PUB_V4:--}/${PUB_V6:--}" >&2

control() {  # family target -> "ok" | "failed" | "none"
  local family="$1" target="$2"
  [[ -n "${target}" ]] || { echo none; return; }
  if [[ "${family}" == v4 ]]; then
    ping -c2 -t4 "${target}" >/dev/null 2>&1 && echo ok || echo failed
  else
    ping6 -c2 -i1 "${target}" >/dev/null 2>&1 && echo ok || echo failed
  fi
}
C4="$(control v4 "${TEST_V4}")"
C6="$(control v6 "${TEST_V6}")"
CP4="$(control v4 "${PUB_V4}")"
CP6="$(control v6 "${PUB_V6}")"
printf 'v4 %s %s\nv6 %s %s\npublic-v4 %s %s\npublic-v6 %s %s\n' \
  "${TEST_V4:--}" "${C4}" "${TEST_V6:--}" "${C6}" \
  "${PUB_V4:--}" "${CP4}" "${PUB_V6:--}" "${CP6}" >"${OUT}/controls.txt"

sudo -v

# ---- 1. Mac configuration (read only) ------------------------------------
{
  echo "== date"; date
  echo "== forwarding"; sysctl net.inet.ip.forwarding net.inet6.ip6.forwarding
  echo "== Internet Sharing uplink"; echo "${SHARING_IF:-unknown}"
  echo "== bridge members"; echo "${MEMBERS}"
  echo "== egress capture interfaces"; echo "${EGRESS[*]}"
  echo "== skipped (down, cannot transmit)"; echo "${SKIPPED:-none}"
  echo "== routes v4"; netstat -rn -f inet
  echo "== routes v6"; netstat -rn -f inet6
  echo "== DNS resolvers"; scutil --dns
} >"${OUT}/mac.txt" 2>&1

# ---- 2. pf: status, every anchor's rules with counters, states -----------
list_anchors() {
  local parent="$1" child
  for child in $(sudo pfctl ${parent:+-a "${parent}"} -s Anchors 2>/dev/null); do
    echo "${child}"
    list_anchors "${child}"
  done
}
pf_snapshot() {  # $1 = before|after
  sudo pfctl -s info -v >"${OUT}/pf_info_$1.txt" 2>&1 || true
  {
    for anchor in "" $(list_anchors ""); do
      echo "######## anchor: ${anchor:-<main>}"
      echo "## filter"; sudo pfctl ${anchor:+-a "${anchor}"} -vv -s rules 2>&1
      echo "## nat/rdr"; sudo pfctl ${anchor:+-a "${anchor}"} -vv -s nat 2>&1
    done
  } >"${OUT}/pf_rules_$1.txt" 2>&1
  sudo pfctl -s states 2>/dev/null | grep -F "${HOST}" \
    >"${OUT}/pf_states_$1.txt" || true
}
pf_snapshot before

# ---- 3. captures ---------------------------------------------------------
PIDS=()
CAPTURES=()
capture() {  # iface name filter
  # -p: no promiscuous mode. Only the Mac's own and forwarded traffic
  # matters, and several Apple interfaces reject promiscuous mode anyway.
  sudo tcpdump -p -n -i "$1" -U -w "${OUT}/$2.pcap" "$3" \
    2>"${OUT}/tcpdump_$2.err" &
  PIDS+=("$!")
  CAPTURES+=("$2")
}
stop_captures() {
  [[ ${#PIDS[@]} -gt 0 ]] || return 0
  sudo kill "${PIDS[@]}" 2>/dev/null || true
  wait "${PIDS[@]}" 2>/dev/null || true
  PIDS=()
}
trap stop_captures EXIT

# Both directions on the bridge, without the SSH session carrying this test.
capture "${LAN_IF}" lan "not (tcp port ${PORT})"
# Egress: any ICMP/ICMPv6 (the markers), all DNS, and any un-NATed packet
# still carrying a robot-LAN source address.
EG_FILTER="icmp or icmp6 or port 53 or (src net ${NET4})"
[[ -n "${NET6}" ]] && EG_FILTER="${EG_FILTER} or (ip6 and src net ${NET6})"
for iface in "${EGRESS[@]}"; do
  capture "${iface}" "egress_${iface}" "${EG_FILTER}"
done
sleep 3

# Every capture must be running and listening BEFORE any test packet is sent.
CAPTURE_START_FAILED=""
for i in "${!CAPTURES[@]}"; do
  name="${CAPTURES[$i]}"
  if ! kill -0 "${PIDS[$i]}" 2>/dev/null \
    || ! grep -q 'listening on' "${OUT}/tcpdump_${name}.err" 2>/dev/null; then
    CAPTURE_START_FAILED="${CAPTURE_START_FAILED} ${name}"
  fi
done

# ---- 4. controlled tests from the robot ----------------------------------
if [[ -n "${CAPTURE_START_FAILED}" ]]; then
  echo "captures did not start:${CAPTURE_START_FAILED}; no test packets sent" >&2
  WINDOW=0
else
netstat -s -p ip >"${OUT}/counters_before.txt"
netstat -s -p icmp >>"${OUT}/counters_before.txt"
run_probe() {  # v4 v6
  X1_SSH_HOST="${HOST}" "${SCRIPT_DIR}/x1_ssh.sh" \
    "python - ${NONCE} ${1:--} ${2:--}" <"${PROBE}" 2>&1 || true
}
{
  run_probe "${TEST_V4}" "${TEST_V6}"
  if [[ -n "${PUB_V4}${PUB_V6}" ]]; then
    run_probe "${PUB_V4}" "${PUB_V6}" | sed 's/^/public-/'
  fi
} >"${OUT}/probe.txt"
X1_SSH_HOST="${HOST}" "${SCRIPT_DIR}/x1_ssh.sh" \
  "echo '== via Mac proxy'; nslookup ${DNS_NAME} ${LAN4} 2>&1; \
   echo '== via robot resolver'; nslookup ${DNS_NAME} 8.8.8.8 2>&1; true" \
  </dev/null >"${OUT}/dns.txt" 2>&1 || true
netstat -s -p ip >"${OUT}/counters_after.txt"
netstat -s -p icmp >>"${OUT}/counters_after.txt"
diff "${OUT}/counters_before.txt" "${OUT}/counters_after.txt" \
  >"${OUT}/counters.txt" || true
fi

echo "capturing passively for ${WINDOW}s ..." >&2
sleep "${WINDOW}"
pf_snapshot after
stop_captures
trap - EXIT
sudo chown -R "$(id -u):$(id -g)" "${OUT}"

# Everything the evaluation needs, so `--evaluate` can redo it from raw data.
{
  for key in MARK DNS_NAME HOST LAN4 NET4 NET6 NOT_MAC6 C4 C6 CP4 CP6 \
    TEST_V4 TEST_V6 PUB_V4 PUB_V6 CAPTURE_START_FAILED; do
    printf '%s=%s\n' "${key}" "${!key}"
  done
  printf 'CAPTURES=%s\n' "${CAPTURES[*]}"
} >"${OUT}/meta.env"
CAPTURE_LIST="${CAPTURES[*]}"
evaluate
exit $?

