#!/usr/bin/env bash
set -euo pipefail

# Open a key-only SSH session to the X1 OMNI, or run a read-only command on it.
# Resolves X1_SSH_HOST/PORT/USER/KEY from the environment or a 0600 env file
# outside the repo (default ~/.config/aivi/x1.env, overridable with X1_ENV).
# This is a convenience around the already-working Dropbear login; it performs
# no flash and no write by itself. See docs/x1_omni_m2.md.
#
#   scripts/x1_ssh.sh                 # interactive root shell
#   scripts/x1_ssh.sh id             # run a single read-only command
#   make x1-ssh CMD='cat /proc/mtd'

umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Same env -> env file -> default resolution as scripts/x1_push.sh.
# shellcheck source=x1_ssh_env.sh
source "${SCRIPT_DIR}/x1_ssh_env.sh"
KEY_PATH="$(x1_resolve_key)"

if [[ -z "${HOST}" ]]; then
  echo "no SSH host: set X1_SSH_HOST (env or ${X1_ENV})" >&2
  exit 2
fi

# Bounded connection setup and dead-peer detection, so callers (e.g. the pf
# load check) cannot hang on an unreachable robot.
ARGS=(-p "${PORT}" -o BatchMode=yes -o StrictHostKeyChecking=accept-new
  -o ConnectTimeout="${X1_SSH_CONNECT_TIMEOUT:-10}"
  -o ServerAliveInterval=5 -o ServerAliveCountMax=2)
[[ -n "${KEY_PATH}" ]] && ARGS+=(-i "${KEY_PATH}")

exec ssh "${ARGS[@]}" "${USER_NAME}@${HOST}" "$@"
