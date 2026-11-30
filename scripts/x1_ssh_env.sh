# shellcheck shell=bash
# Shared X1 SSH connection settings for scripts/x1_ssh.sh and x1_push.sh.
# Source it; do not execute it. Every parameter resolves the same way:
# environment first, then the 0600 env file outside the repository (default
# ~/.config/aivi/x1.env, overridable with X1_ENV), then a fixed default. An
# empty value counts as unset. Secrets stay out of argv and child environments;
# only the resolved key PATH is passed on, never key material.
#
# After sourcing: X1_ENV, HOST, PORT, USER_NAME, KEY, KEY_EXPLICIT (1 when the
# key came from the environment or the env file, so a missing file is an error
# rather than a silent fallback to ssh's own defaults).

X1_ENV="${X1_ENV:-${HOME}/.config/aivi/x1.env}"

# Read KEY=VALUE from the env file; blank when absent. The last assignment
# wins and surrounding quotes are dropped, like a shell would.
x1_env_value() {
  local name="$1"
  if [[ -f "${X1_ENV}" ]]; then
    sed -n "s/^${name}=//p" "${X1_ENV}" | tail -n1 | tr -d "'\""
  fi
}

HOST="${X1_SSH_HOST:-$(x1_env_value X1_SSH_HOST)}"
PORT="${X1_SSH_PORT:-$(x1_env_value X1_SSH_PORT)}"
USER_NAME="${X1_SSH_USER:-$(x1_env_value X1_SSH_USER)}"
KEY="${X1_SSH_KEY:-$(x1_env_value X1_SSH_KEY)}"
KEY_EXPLICIT=0
[[ -n "${KEY}" ]] && KEY_EXPLICIT=1
PORT="${PORT:-2223}"
USER_NAME="${USER_NAME:-root}"
KEY="${KEY:-${HOME}/.ssh/id_ed25519_x1}"
KEY="${KEY/#\~/${HOME}}"

# Fail when an explicitly configured key file is missing; return the key to
# use (blank when only the default was assumed and it does not exist).
x1_resolve_key() {
  if [[ -f "${KEY}" ]]; then
    printf '%s\n' "${KEY}"
  elif [[ "${KEY_EXPLICIT}" == "1" ]]; then
    echo "configured SSH key ${KEY} not found (X1_SSH_KEY)" >&2
    return 1
  fi
}
