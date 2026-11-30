"""x1_build_dropbear.sh refuses unpinned builder images AND toolchains.

The script is run for real with fake `docker` and `curl` executables first on
PATH that only log their calls, plus a fake source tarball whose checksum does
not match. A run that passes the pin checks therefore stops at the tarball
verification ("sha256 mismatch") without any container or download.
"""

import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts"
SCRIPT = SCRIPT / "x1_build_dropbear.sh"
DIGEST = "alpine@sha256:" + "0" * 64
PINNED = "build-base=0.5-r3 zlib-dev=1.3.1-r2"
FAKE = """#!/bin/sh
echo "$(basename "$0") $*" >> "$X1_CALLS"
"""


@pytest.fixture(name="run")
def fixture_run(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("docker", "curl"):
        fake = bindir / name
        fake.write_text(FAKE)
        fake.chmod(0o755)
    tarball = tmp_path / "dropbear.tar.bz2"
    tarball.write_bytes(b"not the real tarball")
    calls = tmp_path / "calls.txt"

    def _run(**overrides):
        environ = {
            "HOME": str(tmp_path),
            "PATH": f"{bindir}{os.pathsep}/usr/bin:/bin",
            "X1_CALLS": str(calls),
            "X1_BUILD_DIR": str(tmp_path / "out"),
            "X1_DROPBEAR_TARBALL": str(tarball),
            **overrides,
        }
        done = subprocess.run(
            ["bash", str(SCRIPT)],
            env=environ,
            capture_output=True,
            text=True,
            check=False,
        )
        logged = calls.read_text() if calls.exists() else ""
        return done, logged

    return _run


def test_default_floating_tag_and_unpinned_toolchain_are_refused(run):
    done, logged = run()
    assert done.returncode == 1
    assert "not pinned by @sha256" in done.stderr
    assert "package 'build-base' is not pinned" in done.stderr
    assert logged == ""  # neither docker nor curl ran


def test_digest_alone_does_not_accept_unpinned_packages(run):
    # The reviewed gap: a pinned image with the default unversioned packages.
    done, logged = run(X1_ALPINE_REF=DIGEST)
    assert done.returncode == 1
    assert "package 'build-base' is not pinned" in done.stderr
    assert "package 'zlib-dev' is not pinned" in done.stderr
    assert "is not pinned by @sha256" not in done.stderr
    assert logged == ""


def test_partially_pinned_toolchain_is_refused(run):
    done, _ = run(
        X1_ALPINE_REF=DIGEST, X1_BUILD_DEPS="build-base=0.5-r3 zlib-dev"
    )
    assert done.returncode == 1
    assert "package 'zlib-dev' is not pinned" in done.stderr
    assert "package 'build-base'" not in done.stderr


@pytest.mark.parametrize(
    "ref",
    ["alpine@sha256:abc", "alpine:3.23", "alpine@sha256:" + "G" * 64],
)
def test_malformed_or_missing_digest_is_refused(run, ref):
    done, _ = run(X1_ALPINE_REF=ref, X1_BUILD_DEPS=PINNED)
    assert done.returncode == 1
    assert "is not pinned by @sha256" in done.stderr


def test_fully_pinned_build_passes_the_pin_gate(run):
    done, logged = run(X1_ALPINE_REF=DIGEST, X1_BUILD_DEPS=PINNED)
    assert done.returncode == 1
    assert "refusing an unreproducible build" not in done.stderr
    # It got as far as the source check, which the fake tarball fails.
    assert "sha256 mismatch" in done.stderr
    assert logged == ""


def test_explicit_opt_out_warns_and_continues(run):
    done, _ = run(X1_ALLOW_UNPINNED="1")
    assert "warning: unpinned build" in done.stderr
    assert "refusing an unreproducible build" not in done.stderr
    assert "sha256 mismatch" in done.stderr
