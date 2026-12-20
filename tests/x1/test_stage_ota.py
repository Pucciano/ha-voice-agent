"""x1_stage_ota.sh: package resolution, dest guard, and transfer-only safety.

Runs the script in --dry-run (no SSH host, no robot) and checks that it picks
the newest built image, targets /data, emits the verified-push command, and
never flashes or reboots.
"""

import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "x1_stage_ota.sh"


def run(args, out_dir, extra_env=None):
    env = dict(os.environ, X1_IMAGE_OUT=str(out_dir))
    env.update(extra_env or {})
    return subprocess.run(
        ["bash", str(SCRIPT), *args, "--dry-run"],
        capture_output=True, text=True, env=env,
    )


def make_images(tmp_path, *names):
    out = tmp_path / "images"
    out.mkdir()
    import time
    for name in names:
        (out / name).write_bytes(b"\x01\x01fake")
        time.sleep(0.01)  # distinct mtimes so "newest" is well defined
    return out


def test_resolves_newest_built_image(tmp_path):
    out = make_images(
        tmp_path,
        "zj2102-x3-t10_zj2216_fw-2.3.9_dropbear.bin",
        "zj2102-x3-t10_zj2216_fw-2.4.0_dropbear.bin",  # newest
    )
    result = run([], out)
    assert result.returncode == 0, result.stderr
    assert "fw-2.4.0_dropbear.bin" in result.stdout
    assert "--dest /data/fw.bin" in result.stdout


def test_emits_verified_push_not_a_flash(tmp_path):
    out = make_images(tmp_path, "pkg_dropbear.bin")
    result = run([], out)
    assert "x1_push.sh --dest /data/fw.bin" in result.stdout
    # transfer only: no NAND write / reboot / boot-flag commands are executed
    for forbidden in ("ubiformat", "ubiupdatevol", "boot_mode2", "reboot", "fw_upgrade.sh start"):
        assert forbidden not in result.stdout


def test_rejects_dest_outside_data(tmp_path):
    out = make_images(tmp_path, "pkg_dropbear.bin")
    result = run(["--dest", "/tmp/evil"], out)
    assert result.returncode == 2
    assert "refusing dest outside /data" in result.stderr


def test_errors_when_no_image_present(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = run([], empty)
    assert result.returncode == 2
    assert "no *_dropbear.bin" in result.stderr


def test_explicit_missing_package_is_refused(tmp_path):
    out = make_images(tmp_path, "pkg_dropbear.bin")
    result = run([str(tmp_path / "nope.bin")], out)
    assert result.returncode == 2
    assert "package not found" in result.stderr
