#!/bin/sh
# X1 OMNI – Local Dropbear SSH bootstrap
# M2.2: Manual start only; no firmware modification.
#
# Persistent:
#   /data/local/bin/dropbear
#   /data/local/ssh/authorized_keys
#   /data/local/ssh/dropbear_ed25519_host_key
#
# Volatile:
#   /run/x1-ssh/
#   bind mounts on /etc/shells and /root
#
# Designed for the factory SquashFS rootfs and Dropbear 2026.94.

set -eu
umask 077

BIN=/data/local/bin/dropbear
SSH_DIR=/data/local/ssh
RUN_DIR=/run/x1-ssh

SSH_IP="${X1_SSH_IP:-192.0.2.2}"
SSH_PORT="${X1_SSH_PORT:-2222}"
WAIT_SECONDS="${X1_SSH_WAIT:-0}"

HOST_KEY="$SSH_DIR/dropbear_ed25519_host_key"
AUTHORIZED_KEYS="$SSH_DIR/authorized_keys"
PID_FILE="$RUN_DIR/dropbear-${SSH_PORT}.pid"
LOG_FILE="$RUN_DIR/dropbear-${SSH_PORT}.log"

log() {
    echo "[x1-ssh] $*"
}

fail() {
    echo "[x1-ssh] ERROR: $*" >&2
    exit 1
}

# Ensure that all commands operate with root privileges.
[ "$(id -u)" = "0" ] || fail "Root privileges required"

# Never generate or replace cryptographic material automatically.
[ -x "$BIN" ] || fail "Dropbear binary missing"
[ -s "$HOST_KEY" ] || fail "SSH host key missing"
[ -s "$AUTHORIZED_KEYS" ] || fail "authorized_keys missing"

# Temporary runtime directory. /run is tmpfs.
mkdir -p "$RUN_DIR/home/.ssh"
chown 0:0 "$RUN_DIR" "$RUN_DIR/home" "$RUN_DIR/home/.ssh"

chmod 700 "$RUN_DIR"
chmod 700 "$RUN_DIR/home"
chmod 700 "$RUN_DIR/home/.ssh"

# Copy the authorized keys to the temporary root-owned SSH home.
# Atomic rename prevents exposing a partially copied key file.
cp "$AUTHORIZED_KEYS" "$RUN_DIR/home/.ssh/authorized_keys.tmp"
chown 0:0 "$RUN_DIR/home/.ssh/authorized_keys.tmp"
chmod 600 "$RUN_DIR/home/.ssh/authorized_keys.tmp"

mv -f "$RUN_DIR/home/.ssh/authorized_keys.tmp" \
      "$RUN_DIR/home/.ssh/authorized_keys"

# Factory /etc/passwd specifies /bin/sh for root.
# Factory /etc/shells only contains /bin/bash.
# Correct this in RAM, never in the SquashFS itself.
if ! mount | grep -q ' on /etc/shells '; then
    cp /etc/shells "$RUN_DIR/shells"
    grep -qx '/bin/sh' "$RUN_DIR/shells" ||
        printf '/bin/sh\n' >> "$RUN_DIR/shells"

    chmod 644 "$RUN_DIR/shells"
    mount --bind "$RUN_DIR/shells" /etc/shells ||
        fail "Could not bind-mount /etc/shells"
fi

grep -qx '/bin/sh' /etc/shells ||
    fail "/bin/sh is not an allowed login shell"

# Bind a root-owned temporary home over the factory /root.
# This satisfies Dropbear's strict authorized_keys path checks.
if ! mount | grep -q ' on /root '; then
    mount --bind "$RUN_DIR/home" /root ||
        fail "Could not bind-mount /root"
fi

[ -s /root/.ssh/authorized_keys ] ||
    fail "Authorized key is unavailable"

# Check for an existing daemon created by this script.
if [ -s "$PID_FILE" ]; then
    OLD_PID="$(cat "$PID_FILE")"

    case "$OLD_PID" in
        ''|*[!0-9]*)
            fail "Invalid PID file"
            ;;
    esac

    if kill -0 "$OLD_PID" 2>/dev/null; then
        log "Existing process with PID $OLD_PID; not starting another"
        exit 0
    fi

    rm -f "$PID_FILE"
fi

# Wait for the specified local WLAN address.
# Default: no waiting. A later boot hook can set X1_SSH_WAIT.
REMAINING="$WAIT_SECONDS"

until ip -4 addr show wlan0 2>/dev/null |
    grep -q "inet ${SSH_IP}/"; do

    if [ "$REMAINING" -le 0 ]; then
        fail "WLAN address $SSH_IP is not available"
    fi

    sleep 1
    REMAINING=$((REMAINING - 1))
done

# Do not interfere with an already running manually started server.
if netstat -lnt 2>/dev/null |
    awk 'NR > 2 { print $4 }' |
    grep -Fxq "${SSH_IP}:${SSH_PORT}"; then
    fail "TCP ${SSH_IP}:${SSH_PORT} already has a listener"
fi

log "Starting Dropbear on ${SSH_IP}:${SSH_PORT}"

# No -F: Dropbear daemonizes.
# -P stores the daemon PID under /run.
# -D uses the verified, root-owned SSH home.
# -s/-g disable password authentication.
# -j/-k disable local and remote forwarding.
"$BIN" \
    -E \
    -s -g \
    -j -k \
    -D /root/.ssh \
    -r "$HOST_KEY" \
    -p "${SSH_IP}:${SSH_PORT}" \
    -P "$PID_FILE" \
    >> "$LOG_FILE" 2>&1 ||
    fail "Dropbear failed to start"

ATTEMPT=0

while [ "$ATTEMPT" -lt 10 ]; do
    if [ -s "$PID_FILE" ]; then
        NEW_PID="$(cat "$PID_FILE")"

        case "$NEW_PID" in
            ''|*[!0-9]*)
                fail "Invalid PID file"
                ;;
        esac

        if kill -0 "$NEW_PID" 2>/dev/null; then
            log "Dropbear started with PID $NEW_PID"
            exit 0
        fi
    fi

    ATTEMPT=$((ATTEMPT + 1))
    sleep 1
done

fail "Dropbear startup not confirmed; check $LOG_FILE"

