"""Receive and verify one X1 OMNI firmware partition over TCP.

The robot streams a partition with `dd if=<dev> bs=1M | nc -l -p <port>`;
this receiver (the TCP client) connects to it, writes the bytes to
<role>.img.part, and only promotes that to <role>.img when the received
size and md5 match the values read on the device. A short or interrupted
transfer never becomes a valid .img. Standard library only, so it does
not depend on the BusyBox vs macOS netcat differences. See
docs/x1_omni_root.md.

    python scripts/x1_backup_recv.py --robot 192.0.2.20 --role rootfs \
        --expect-size 82837504 --expect-md5 <hash> --out-dir ~/X1-backup
"""

import argparse
import hashlib
import os
import pathlib
import socket
import sys

# Role labels we archive. "test" is the non-confidential BusyBox smoke
# transfer (size only, no md5 required).
ROLES = ("rootfs", "sysinfo", "bootloader", "uboot", "test")
CONNECT_TIMEOUT = 15.0
# No bytes for this long during the transfer aborts it.
INACTIVITY_TIMEOUT = 30.0
READ_SIZE = 1 << 20
MANIFEST = "SHA256SUMS.txt"


class BackupError(Exception):
    """The backup could not be received or verified."""


def check_peer(peer_ip, robot) -> None:
    """Confirm the connected peer is the expected robot address."""

    resolved = socket.gethostbyname(robot)
    if peer_ip != resolved:
        raise BackupError(f"peer {peer_ip} is not {resolved} ({robot})")


def connect(robot, port):
    """Open a TCP connection to the robot and confirm the peer address."""

    sock = socket.create_connection((robot, port), timeout=CONNECT_TIMEOUT)
    try:
        check_peer(sock.getpeername()[0], robot)
    except BackupError:
        sock.close()
        raise
    return sock


def receive(sock, part_path, inactivity_timeout=INACTIVITY_TIMEOUT):
    """Stream the socket into part_path; return (bytes, md5, sha256).

    Raises BackupError when no data arrives within inactivity_timeout.
    """

    sock.settimeout(inactivity_timeout)
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    total = 0
    with open(part_path, "wb") as handle:
        while True:
            try:
                chunk = sock.recv(READ_SIZE)
            except socket.timeout as error:
                raise BackupError(
                    f"no data for {inactivity_timeout:.0f}s; transfer aborted"
                ) from error
            if not chunk:
                break
            handle.write(chunk)
            md5.update(chunk)
            sha256.update(chunk)
            total += len(chunk)
        handle.flush()
        os.fsync(handle.fileno())
    return total, md5.hexdigest(), sha256.hexdigest()


def finalize(part_path, final_path) -> None:
    """Promote .part to .img race-free, then fsync the directory.

    os.link fails with FileExistsError if final_path already exists, so a
    valid image is never clobbered and there is no exists()/replace() race.
    """

    try:
        os.link(part_path, final_path)
    except FileExistsError as error:
        raise BackupError(
            f"{final_path.name} already exists; refusing to overwrite"
        ) from error
    os.unlink(part_path)
    os.chmod(final_path, 0o600)
    dir_fd = os.open(final_path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _resolve_out_dir(raw) -> pathlib.Path:
    """Resolve the output directory and refuse any path inside the repo."""

    out_dir = pathlib.Path(raw).expanduser().resolve()
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    if out_dir == repo_root or repo_root in out_dir.parents:
        raise BackupError(
            f"out-dir {out_dir} is inside the repository; firmware images "
            "must stay out of git"
        )
    return out_dir


def run(args) -> None:
    """Receive, verify and finalize one partition image."""

    out_dir = _resolve_out_dir(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)

    final_path = out_dir / f"{args.role}.img"
    part_path = out_dir / f"{args.role}.img.part"
    if final_path.exists():
        raise BackupError(f"{final_path} already exists; refusing to overwrite")

    sock = connect(args.robot, args.port)
    try:
        total, md5, sha256 = receive(sock, part_path)
    finally:
        sock.close()

    # On any mismatch the .part file is left in place as a clearly invalid
    # artifact (it never becomes a .img) and a non-zero exit is raised.
    if total != args.expect_size:
        raise BackupError(
            f"received {total} bytes, expected {args.expect_size}; the "
            f"partial image is left at {part_path.name}"
        )
    if args.expect_md5 and md5 != args.expect_md5.lower():
        raise BackupError(
            f"md5 {md5} does not match device {args.expect_md5.lower()}; the "
            f"partial image is left at {part_path.name}"
        )

    finalize(part_path, final_path)
    with open(out_dir / MANIFEST, "a", encoding="ascii") as manifest:
        manifest.write(f"{sha256}  {final_path.name}\n")
    print(f"{final_path}  {total} bytes  md5 {md5}  sha256 {sha256}")
    if args.role == "sysinfo":
        print(
            "SYSINFO holds the serial, device id and MQTT secrets; keep it "
            "private and never upload it.",
            file=sys.stderr,
        )


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command line arguments."""

    parser = argparse.ArgumentParser(
        description="Receive and verify one X1 OMNI firmware partition."
    )
    parser.add_argument("--robot", required=True, help="Robot IP on the LAN")
    parser.add_argument("--role", required=True, choices=ROLES)
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--out-dir", default="~/X1-backup")
    parser.add_argument(
        "--expect-size",
        type=int,
        required=True,
        help="Byte count read on the device (wc -c / sysfs)",
    )
    parser.add_argument(
        "--expect-md5",
        default="",
        help="md5sum read on the device (required for a real partition)",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Validate arguments and receive one partition image."""

    args = parse_args(argv)
    if args.role != "test" and not args.expect_md5:
        print("error: --expect-md5 required for a partition", file=sys.stderr)
        return 1
    try:
        run(args)
        return 0
    except BackupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
