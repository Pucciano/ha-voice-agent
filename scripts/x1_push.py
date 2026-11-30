"""Push one local file to the X1 OMNI over the existing SSH connection.

The transfer streams the file to a `<dest>.part` on the SAME directory (hence
the same filesystem) as the target, reads back its sha256 on the device,
compares it to the local sha256, and only then promotes `.part` to the final
path with an atomic `mv`. A short, corrupted or interrupted transfer never
becomes the final file. It uses the already-working key-only SSH (see
docs/x1_omni_m2.md), not a separate unauthenticated service, and assumes only
`cat`/`sha256sum`/`mv` on the BusyBox robot (no SFTP).

The destination must be an absolute path under an allowed prefix (default
/data/), with a restricted character set, so the single-quoted remote command
cannot be broken out of. That host-side check is lexical only, so every remote
step first enters the physically resolved target directory (`cd -P`) and
refuses it unless it still lies under a resolved allowed prefix; a symlinked
parent cannot redirect the write outside /data. Key material is never
generated or transferred here.

    python scripts/x1_push.py --host 192.0.2.2 --port 2223 \
        --key ~/.ssh/id_ed25519_x1 --dest /data/local/bin/dropbearmulti \
        --mode 755 --local build/dropbear/dropbearmulti
"""

import argparse
import hashlib
import pathlib
import posixpath
import re
import subprocess
import sys

DEFAULT_ALLOW_PREFIXES = ("/data/",)
# Absolute path, no "..", only a conservative character set so the path is
# safe to wrap in single quotes in the remote shell command.
_SAFE_DEST = re.compile(r"\A/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+\Z")
READ_SIZE = 1 << 20


class PushError(Exception):
    """The file could not be pushed or verified."""


def local_sha256(path: pathlib.Path) -> tuple[int, str]:
    """Return (size, sha256) of a local file, read in chunks."""

    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(READ_SIZE), b""):
            digest.update(chunk)
            total += len(chunk)
    return total, digest.hexdigest()


def validate_prefixes(allow_prefixes) -> list[str]:
    """Return the allowed prefixes as safe absolute roots without a slash.

    The roots are quoted into the remote guard, so they get the same character
    restriction as destinations; "/" is refused because it would allow every
    path on the device.
    """

    roots = []
    for prefix in allow_prefixes:
        root = (prefix or "").rstrip("/")
        if not _SAFE_DEST.match(root) or ".." in root.split("/"):
            raise PushError(
                f"allowed prefix {prefix!r} must be an absolute path other "
                "than / using only [A-Za-z0-9._-] and /, with no '..'"
            )
        roots.append(root)
    if not roots:
        raise PushError("at least one allowed prefix is required")
    return roots


def validate_dest(dest: str, allow_prefixes=DEFAULT_ALLOW_PREFIXES) -> str:
    """Return dest if it is an absolute, safe path under an allowed prefix.

    This is a lexical check only. Symlinked parent directories can still point
    outside the prefix, so the device re-checks the resolved target directory
    (see guard_cmd) before every write, checksum, rename or cleanup.
    """

    if not _SAFE_DEST.match(dest or ""):
        raise PushError(
            f"destination {dest!r} must be an absolute path using only "
            "[A-Za-z0-9._-] and /, with no '..'"
        )
    if ".." in dest.split("/"):
        raise PushError(f"destination {dest!r} must not contain '..'")
    roots = validate_prefixes(allow_prefixes)
    if not any(dest.startswith(root + "/") for root in roots):
        raise PushError(
            f"destination {dest!r} is not under an allowed prefix "
            f"({', '.join(allow_prefixes)}); refuse to write outside /data"
        )
    return dest


def ssh_base(host, port, user, key) -> list[str]:
    """Build the ssh argv prefix (before the remote command)."""

    if not 1 <= port <= 65535:
        raise PushError("--port must be between 1 and 65535")
    argv = [
        "ssh",
        "-p",
        str(port),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if key:
        argv += ["-i", str(pathlib.Path(key).expanduser())]
    argv.append(f"{user}@{host}")
    return argv


def _default_runner(argv, stdin_path=None):
    """Run argv, optionally feeding a file as stdin; return (rc, out, err)."""

    if stdin_path:
        with open(stdin_path, "rb") as stdin:
            completed = subprocess.run(
                argv, stdin=stdin, capture_output=True, check=False
            )
    else:
        completed = subprocess.run(argv, capture_output=True, check=False)
    out = completed.stdout.decode("utf-8", "replace")
    err = completed.stderr.decode("utf-8", "replace")
    return completed.returncode, out, err


def _remote_sha256(output: str) -> str:
    """Parse the leading hex field of a `sha256sum` line."""

    field = output.strip().split(None, 1)[0] if output.strip() else ""
    if len(field) != 64 or any(
        c not in "0123456789abcdef" for c in field.lower()
    ):
        raise PushError(f"could not read a sha256 from the device: {output!r}")
    return field.lower()


def guard_cmd(dest: str, roots) -> str:
    """Remote prefix: enter the real target directory and check its prefix.

    `cd -P` resolves every symlink in the parent path and makes that directory
    the working directory, so all following steps use bare file names
    relative to the directory that was actually checked. `pwd -P` gives its
    physical path, which must lie under one of the allowed roots, each also
    resolved on the device (so a legitimately symlinked /data still works).
    A symlinked parent pointing outside the roots is refused before anything
    is written, checksummed, renamed or removed.
    """

    parent = posixpath.dirname(dest)
    quoted = " ".join(f"'{root}'" for root in roots)
    return (
        f"cd -P '{parent}' 2>/dev/null || "
        f"{{ echo 'target directory {parent} does not exist' >&2; exit 1; }}; "
        "d=$(pwd -P); ok=; "
        f"for p in {quoted}; do "
        'r=$(cd -P "$p" 2>/dev/null && pwd -P) || continue; '
        'case "$d/" in "$r"/*) ok=1 ;; esac; done; '
        '[ -n "$ok" ] || { echo "resolved target directory $d is outside '
        'the allowed prefixes" >&2; exit 1; }; '
    )


def recv_cmd(dest: str, roots) -> str:
    """Remote command to receive into <dest>.part without clobbering.

    After the directory guard, `set -C` (noclobber) makes the `>` redirection
    refuse an existing path, so a stale partial or a symlink planted at the
    partial is rejected rather than followed or truncated (the device-side
    equivalent of an exclusive create). umask 077 keeps the partial private.
    """

    name = posixpath.basename(dest)
    return (
        f"set -C; umask 077; {guard_cmd(dest, roots)}"
        f"{_not_dir(name)}cat > '{name}.part'"
    )


def _not_dir(name: str) -> str:
    """Shell check that <name> is not a directory (or a symlink to one)."""

    return (
        f"if [ -d '{name}' ]; then echo 'destination is a directory' >&2; "
        "exit 1; fi; "
    )


def verify_cmd(dest: str, roots) -> str:
    """Remote command to print the sha256 of the received partial."""

    name = posixpath.basename(dest)
    return f"{guard_cmd(dest, roots)}sha256sum '{name}.part'"


def promote_cmd(dest: str, roots, mode: str) -> str:
    """Remote command to set the mode and atomically rename the partial.

    Refuses when <dest> is a directory (or a symlink to one), because `mv`
    would otherwise move the partial *into* it, and refuses a partial that is
    no longer a regular file. A symlink at <dest> itself is replaced by the
    rename, never written through.
    """

    name = posixpath.basename(dest)
    return (
        f"{guard_cmd(dest, roots)}{_not_dir(name)}"
        f"if [ -L '{name}.part' ] || [ ! -f '{name}.part' ]; then "
        "echo 'partial is not a regular file' >&2; exit 1; fi; "
        f"chmod {mode} '{name}.part' && mv -f '{name}.part' '{name}'"
    )


def cleanup_cmd(dest: str, roots) -> str:
    """Remote command to remove a failed partial (inside the guard only)."""

    name = posixpath.basename(dest)
    return f"{guard_cmd(dest, roots)}rm -f '{name}.part'"


def push(args, runner=_default_runner) -> str:
    """Stream, verify by sha256, then atomically promote. Return the sha256."""

    local = pathlib.Path(args.local).expanduser()
    if not local.is_file():
        raise PushError(f"local file {local} not found")
    dest = validate_dest(args.dest, args.allow_prefix)
    roots = validate_prefixes(args.allow_prefix)
    part = f"{dest}.part"
    mode = args.mode
    if not re.fullmatch(r"[0-7]{3,4}", mode):
        raise PushError(f"--mode {mode!r} must be octal, e.g. 644 or 755")

    size, want = local_sha256(local)
    base = ssh_base(args.host, args.port, args.user, args.key)

    # 1. Stream into <dest>.part in the resolved, prefix-checked target
    #    directory (same filesystem as the target), refusing to clobber a
    #    stale partial or a planted symlink (set -C).
    rc, _, err = runner(base + [recv_cmd(dest, roots)], stdin_path=str(local))
    if rc != 0:
        raise PushError(
            f"transfer refused or failed (rc={rc}): {err.strip()} "
            f"(a stale {part} is never overwritten)"
        )

    # 2. Verify the device-side sha256 against the local one.
    rc, out, err = runner(base + [verify_cmd(dest, roots)])
    if rc != 0:
        runner(base + [cleanup_cmd(dest, roots)])
        raise PushError(f"could not checksum on the device: {err.strip()}")
    got = _remote_sha256(out)
    if got != want:
        runner(base + [cleanup_cmd(dest, roots)])
        raise PushError(
            f"sha256 mismatch: local {want}, device {got}; .part removed"
        )

    # 3. Promote atomically only after the checksum matches (refusing a
    #    directory destination so the partial is not moved inside it).
    rc, _, err = runner(base + [promote_cmd(dest, roots, mode)])
    if rc != 0:
        # Remove the verified partial so it cannot block the next push
        # (set -C would refuse it as stale); the target is left unchanged.
        runner(base + [cleanup_cmd(dest, roots)])
        raise PushError(
            f"promote failed (rc={rc}): {err.strip()}; .part removed"
        )

    print(f"{dest}  {size} bytes  mode {mode}  sha256 {want}")
    return want


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command line arguments."""

    parser = argparse.ArgumentParser(
        description="Push and verify one file to the X1 OMNI over SSH."
    )
    parser.add_argument(
        "--host", required=True, help="Robot management address"
    )
    parser.add_argument("--port", type=int, default=2223)
    parser.add_argument("--user", default="root")
    parser.add_argument("--key", default="", help="SSH private key path")
    parser.add_argument("--dest", required=True, help="Absolute target path")
    parser.add_argument("--local", required=True, help="Local file to push")
    parser.add_argument(
        "--mode", default="644", help="Octal mode for the target"
    )
    parser.add_argument(
        "--allow-prefix",
        action="append",
        default=None,
        help="Allowed destination prefix (repeatable; default /data/)",
    )
    args = parser.parse_args(argv)
    if args.allow_prefix is None:
        args.allow_prefix = list(DEFAULT_ALLOW_PREFIXES)
    return args


def main(argv=None) -> int:
    """Validate arguments and push one file."""

    args = parse_args(argv)
    try:
        push(args)
        return 0
    except (PushError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
