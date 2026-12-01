#!/bin/sh
# X1 OMNI - Dropbear SSH daemon, baked into the RootFS image.
#
# Registered in /etc/rc.conf DAEMONS and started by /etc/rc.sysinit's daemon
# loop. During development it ALWAYS starts. The planned optional-service
# switch (wired to Home Assistant later) is the '!' prefix on this entry in
# /etc/rc.conf; a /data/local/ssh.disabled file is a no-reflash kill switch for
# development. See docs/x1_omni_m2.md.
#
# Design:
#   - binary (/usr/sbin/dropbear) and the client public key
#     (/root/.ssh/authorized_keys) ship in the read-only image;
#   - the private host key lives on writable /data and is generated on first
#     boot if absent - it is NEVER shipped in the image;
#   - key-only auth; bound to the wlan0 address only (kept off the wlan1 AP);
#   - no RAM bind-mounts: the image already owns /root and /root/.ssh as 0:0 and
#     lists /bin/sh in /etc/shells, so Dropbear's strict path checks pass.
#
# All addresses/keys are device-specific and live on /data or in the image, never
# in this repository.

set -u

NAME=dropbear
BIN=/usr/sbin/dropbear
KEYGEN=/usr/sbin/dropbearkey
AUTH_KEYS=/root/.ssh/authorized_keys
DATA_SSH=/data/local/ssh
HOST_KEY="$DATA_SSH/dropbear_ed25519_host_key"
DISABLE_FLAG=/data/local/ssh.disabled

PORT="${X1_SSH_PORT:-2223}"
WAIT="${X1_BOOT_WAIT:-120}"
RUN_DIR=/run/x1-ssh
PID_FILE="$RUN_DIR/dropbear-${PORT}.pid"
LOG=/data/log/x1-ssh.log

log() { echo "$(date 2>/dev/null) [$NAME] $*" >>"$LOG" 2>/dev/null; }

start_dropbear() {
    mkdir -p "$DATA_SSH" /data/log "$RUN_DIR" 2>/dev/null
    chmod 700 "$RUN_DIR" 2>/dev/null

    if [ -f "$DISABLE_FLAG" ]; then
        log "disabled by $DISABLE_FLAG"
        return 0
    fi
    [ -x "$BIN" ] || { log "binary $BIN missing"; return 1; }
    [ -s "$AUTH_KEYS" ] || { log "$AUTH_KEYS missing in image"; return 1; }

    # Private host key is never shipped in the image. Generate once, on /data.
    if [ ! -s "$HOST_KEY" ]; then
        log "generating ed25519 host key on first boot"
        "$KEYGEN" -t ed25519 -f "$HOST_KEY" >>"$LOG" 2>&1 ||
            { log "dropbearkey failed"; return 1; }
    fi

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
    [ -n "$ip4" ] || { log "no wlan0 IPv4 after ${i}s; not starting"; return 1; }

    if [ -s "$PID_FILE" ]; then
        old="$(cat "$PID_FILE" 2>/dev/null)"
        case "$old" in
            ''|*[!0-9]*) rm -f "$PID_FILE" ;;
            *) kill -0 "$old" 2>/dev/null && { log "already running ($old)"; return 0; }
               rm -f "$PID_FILE" ;;
        esac
    fi

    log "starting on ${ip4}:${PORT}"
    # -E log to stderr; -s/-g no password auth; -j/-k no forwarding;
    # default authorized_keys dir ~/.ssh = /root/.ssh (owned 0:0 in the image).
    "$BIN" -E -s -g -j -k -r "$HOST_KEY" -p "${ip4}:${PORT}" -P "$PID_FILE" \
        >>"$LOG" 2>&1 || log "dropbear failed to start"
}

load() {
    # Backgrounded so the boot daemon loop is never delayed by the WLAN wait.
    (start_dropbear) &
}

unload() {
    if [ -s "$PID_FILE" ]; then
        kill "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null
        rm -f "$PID_FILE"
    fi
}

case "${1:-}" in
    start) load ;;
    stop) unload ;;
    restart) unload; load ;;
    *) echo "$0 <start/stop/restart>" ;;
esac
