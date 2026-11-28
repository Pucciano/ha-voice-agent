"""The firmware backup receiver: verification, finalize and failure modes."""

import hashlib
import socket
import types

import pytest
from helpers import REPO, serve_once, serve_silent

import x1_backup_recv as backup


def args(**overrides):
    base = {
        "robot": "127.0.0.1",
        "role": "rootfs",
        "port": 0,
        "out_dir": None,
        "expect_size": 0,
        "expect_md5": "",
        "expect_sha256": "",
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


class _NoSock:
    """A socket stand-in for receive() paths that never read bytes."""

    def settimeout(self, _timeout):
        """Accept the timeout call receive() makes before opening the file."""


def test_happy_path_writes_image_and_manifest(tmp_path):
    payload = b"firmware-bytes-" * 1000
    port, _ = serve_once(payload)
    backup.run(
        args(
            port=port,
            out_dir=str(tmp_path),
            expect_size=len(payload),
            expect_md5=hashlib.md5(payload).hexdigest(),
        )
    )
    image = tmp_path / "rootfs.img"
    assert image.read_bytes() == payload
    assert not (tmp_path / "rootfs.img.part").exists()
    manifest = (tmp_path / "SHA256SUMS.txt").read_text(encoding="ascii")
    assert hashlib.sha256(payload).hexdigest() in manifest
    assert (image.stat().st_mode & 0o777) == 0o600


def test_size_mismatch_leaves_invalid_part(tmp_path):
    payload = b"x" * 512
    port, _ = serve_once(payload)
    with pytest.raises(backup.BackupError):
        backup.run(
            args(
                port=port,
                out_dir=str(tmp_path),
                expect_size=999999,
                expect_md5=hashlib.md5(payload).hexdigest(),
            )
        )
    assert not (tmp_path / "rootfs.img").exists()
    assert (tmp_path / "rootfs.img.part").exists()


def test_md5_mismatch_leaves_invalid_part(tmp_path):
    payload = b"y" * 512
    port, _ = serve_once(payload)
    with pytest.raises(backup.BackupError):
        backup.run(
            args(
                port=port,
                out_dir=str(tmp_path),
                expect_size=len(payload),
                expect_md5="0" * 32,
            )
        )
    assert not (tmp_path / "rootfs.img").exists()
    assert (tmp_path / "rootfs.img.part").exists()


def test_existing_image_not_overwritten(tmp_path):
    (tmp_path / "rootfs.img").write_bytes(b"keep me")
    with pytest.raises(backup.BackupError):
        backup.run(
            args(
                port=1,
                out_dir=str(tmp_path),
                expect_size=1,
                expect_md5="0" * 32,
            )
        )
    assert (tmp_path / "rootfs.img").read_bytes() == b"keep me"


def test_finalize_refuses_to_clobber(tmp_path):
    final = tmp_path / "rootfs.img"
    part = tmp_path / "rootfs.img.part"
    final.write_bytes(b"old")
    part.write_bytes(b"new")
    with pytest.raises(backup.BackupError):
        backup.finalize(part, final)
    assert final.read_bytes() == b"old"


def test_inactivity_timeout(tmp_path):
    port, _ = serve_silent(hold=0.5)
    sock = socket.create_connection(("127.0.0.1", port))
    try:
        with pytest.raises(backup.BackupError):
            backup.receive(
                sock, tmp_path / "x.part", 1 << 20, inactivity_timeout=0.2
            )
    finally:
        sock.close()


def test_existing_part_is_refused(tmp_path):
    part = tmp_path / "rootfs.img.part"
    part.write_bytes(b"stale")
    with pytest.raises(backup.BackupError):
        backup.receive(_NoSock(), part, expected_size=10)
    assert part.read_bytes() == b"stale"


def test_oversize_transfer_aborts(tmp_path):
    payload = b"z" * 4096
    port, _ = serve_once(payload)
    with pytest.raises(backup.BackupError):
        backup.run(
            args(
                port=port,
                out_dir=str(tmp_path),
                expect_size=1024,
                expect_md5=hashlib.md5(payload).hexdigest(),
            )
        )
    assert not (tmp_path / "rootfs.img").exists()
    assert (tmp_path / "rootfs.img.part").exists()


def test_sha256_mismatch_leaves_invalid_part(tmp_path):
    payload = b"w" * 512
    port, _ = serve_once(payload)
    with pytest.raises(backup.BackupError):
        backup.run(
            args(
                port=port,
                out_dir=str(tmp_path),
                expect_size=len(payload),
                expect_sha256="0" * 64,
            )
        )
    assert not (tmp_path / "rootfs.img").exists()
    assert (tmp_path / "rootfs.img.part").exists()


def test_check_peer_rejects_wrong_ip():
    with pytest.raises(backup.BackupError):
        backup.check_peer("192.0.2.5", "192.0.2.20")
    backup.check_peer("127.0.0.1", "127.0.0.1")


def test_out_dir_inside_repo_is_refused():
    with pytest.raises(backup.BackupError):
        backup.run(args(out_dir=str(REPO / "dev" / "x1-oops")))


def test_symlinked_out_dir_cannot_escape(tmp_path):
    link = tmp_path / "sneaky"
    link.symlink_to(REPO)
    with pytest.raises(backup.BackupError):
        backup.run(args(out_dir=str(link)))
