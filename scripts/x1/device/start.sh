#!/bin/sh
# X1 OMNI - boot bootstrap (M2.4+)
#
# Invoked from the single line added to /etc/rc.local
# (see scripts/x1/device/rc.local), which runs it backgrounded AFTER the vendor
# daemon loop, so it never delays boot.
#
# WLAN is brought up by the VENDOR stack from /data/config/netmon/serv.conf
# (wifi_service reconnects wlan0 on boot). This wrapper does NOT touch
# wpa_supplicant, the wlan1 station AP, or any vendor service. It only waits for
# the wlan0 lease and then starts the hardened Dropbear (start-ssh.sh) bound to
# whatever address wlan0 received, so a changing management IPv4 still works.
#
# Deployed to /data/local/start.sh. Reversible: remove the line in
# /etc/rc.local (needs the modified RootFS) or delete this file to disable.

set -eu

SSH=/data/local/start-ssh.sh
PORT="${X1_SSH_PORT:-2223}"
WAIT="${X1_BOOT_WAIT:-120}"
LOG_DIR=/data/log

mkdir -p "$LOG_DIR"

log() {
    echo "[x1-boot] $*"
}

[ -x "$SSH" ] || { log "start-ssh.sh missing or not executable"; exit 1; }

# Wait (bounded) for the vendor WLAN stack to give wlan0 an IPv4 address.
ip4=""
i=0
while [ "$i" -lt "$WAIT" ]; do
    ip4="$(ip -4 addr show wlan0 2>/dev/null |
        sed -n 's|.*inet \([0-9][0-9.]*\)/.*|\1|p' | head -n 1)"
    [ -n "$ip4" ] && break
    i=$((i + 1))
    sleep 1
done

if [ -z "$ip4" ]; then
    log "no wlan0 IPv4 after ${i}s; not starting SSH"
    exit 1
fi

log "wlan0 has ${ip4}; starting Dropbear on ${ip4}:${PORT}"

X1_SSH_IP="$ip4" X1_SSH_PORT="$PORT" X1_SSH_WAIT=0 "$SSH"
