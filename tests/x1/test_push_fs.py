"""The SSH pusher's remote commands, executed in real shells on a real tree.

The unit tests in test_push.py only inspect command strings. These tests run
the exact remote commands push() generates through a local POSIX shell (sh,
plus dash and BusyBox when installed, the latter being the robot's shell) on a
temporary directory tree with real symlinks, so path-escape and clobber
defences are proven by filesystem effects, not by string matching.
"""

import hashlib
import os
import shutil
import stat
import subprocess
import types

import pytest
import x1_push as push  # scripts/ is on sys.path via conftest.py

SHELLS = [("sh",)]
if shutil.which("dash"):
    SHELLS.append(("dash",))
if shutil.which("busybox"):
    SHELLS.append(("busybox", "sh"))
# Opt-in: BusyBox ash in a local Alpine image (the robot's shell family), e.g.
# X1_TEST_BUSYBOX_IMAGE=alpine:3.23. The temp tree is bind-mounted at the same
# path so absolute symlinks resolve identically; the image is never pulled.
_BUSYBOX_IMAGE = os.environ.get("X1_TEST_BUSYBOX_IMAGE", "")
_TMP = os.path.realpath(os.environ.get("TMPDIR", "/tmp"))
if _BUSYBOX_IMAGE and shutil.which("docker"):
    SHELLS.append(
        (
            "docker",
            "run",
            "--rm",
            "-i",
            "--pull=never",
            "-v",
            f"{_TMP}:{_TMP}",
            _BUSYBOX_IMAGE,
            "sh",
        )
    )


def _shell_id(shell):
    return "busybox-docker" if shell[0] == "docker" else "-".join(shell)


if not shutil.which("sha256sum"):
    pytest.skip("sha256sum is required for the device-side checksum", True)

PAYLOAD = b"x1-push-payload\n" * 64


class ShellRunner:
    """Run the remote command (argv[-1]) locally instead of over SSH."""

    def __init__(self, shell):
        self.shell = list(shell)

    def __call__(self, argv, stdin_path=None):
        with open(stdin_path or os.devnull, "rb") as stdin:
            done = subprocess.run(
                [*self.shell, "-c", argv[-1]],
                stdin=stdin,
                capture_output=True,
                check=False,
            )
        return (
            done.returncode,
            done.stdout.decode("utf-8", "replace"),
            done.stderr.decode("utf-8", "replace"),
        )


@pytest.fixture(name="tree")
def fixture_tree(tmp_path):
    """allowed/ (the prefix), outside/ (must never be touched), the payload."""

    root = tmp_path.resolve()
    allowed = root / "allowed"
    outside = root / "outside"
    (allowed / "sub").mkdir(parents=True)
    outside.mkdir()
    local = root / "payload.bin"
    local.write_bytes(PAYLOAD)
    return types.SimpleNamespace(
        root=root, allowed=allowed, outside=outside, local=local
    )


def run_push(tree, shell, dest, mode="755"):
    args = types.SimpleNamespace(
        host="192.0.2.2",
        port=2223,
        user="root",
        key="",
        dest=str(dest),
        local=str(tree.local),
        mode=mode,
        allow_prefix=[f"{tree.allowed}/"],
    )
    return push.push(args, runner=ShellRunner(shell))


def outside_untouched(tree):
    return sorted(os.listdir(tree.outside)) == []


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_writes_verified_file_with_mode(tree, shell):
    dest = tree.allowed / "sub" / "tool"
    digest = run_push(tree, shell, dest)
    assert digest == hashlib.sha256(PAYLOAD).hexdigest()
    assert dest.read_bytes() == PAYLOAD
    assert stat.S_IMODE(dest.stat().st_mode) == 0o755
    assert not (tree.allowed / "sub" / "tool.part").exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_symlinked_parent_cannot_escape_the_prefix(tree, shell):
    # allowed/link -> outside: lexically under the prefix, physically not.
    (tree.allowed / "link").symlink_to(tree.outside, target_is_directory=True)
    with pytest.raises(push.PushError, match="outside the allowed prefixes"):
        run_push(tree, shell, tree.allowed / "link" / "tool")
    assert outside_untouched(tree)


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_nested_symlinked_parent_cannot_escape(tree, shell):
    # An intermediate component, not just the direct parent, is a symlink.
    (tree.outside / "deep").mkdir()
    (tree.allowed / "hop").symlink_to(tree.outside, target_is_directory=True)
    with pytest.raises(push.PushError, match="outside the allowed prefixes"):
        run_push(tree, shell, tree.allowed / "hop" / "deep" / "tool")
    assert os.listdir(tree.outside / "deep") == []


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_symlink_to_directory_destination_is_refused(tree, shell):
    (tree.allowed / "dirlink").symlink_to(
        tree.outside, target_is_directory=True
    )
    with pytest.raises(push.PushError, match="directory"):
        run_push(tree, shell, tree.allowed / "dirlink")
    assert outside_untouched(tree)
    assert not (tree.allowed / "dirlink.part").exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_directory_destination_is_refused(tree, shell):
    with pytest.raises(push.PushError, match="directory"):
        run_push(tree, shell, tree.allowed / "sub")
    assert os.listdir(tree.allowed / "sub") == []
    assert not (tree.allowed / "sub.part").exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_symlink_at_destination_is_replaced_not_followed(tree, shell):
    victim = tree.outside / "victim"
    victim.write_bytes(b"original")
    dest = tree.allowed / "sub" / "tool"
    dest.symlink_to(victim)
    run_push(tree, shell, dest)
    assert victim.read_bytes() == b"original"
    assert not dest.is_symlink()
    assert dest.read_bytes() == PAYLOAD


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_stale_partial_is_not_clobbered(tree, shell):
    part = tree.allowed / "sub" / "tool.part"
    part.write_bytes(b"stale")
    with pytest.raises(push.PushError, match="refused"):
        run_push(tree, shell, tree.allowed / "sub" / "tool")
    assert part.read_bytes() == b"stale"
    assert not (tree.allowed / "sub" / "tool").exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_planted_partial_symlink_is_not_followed(tree, shell):
    victim = tree.outside / "victim"
    victim.write_bytes(b"original")
    (tree.allowed / "sub" / "tool.part").symlink_to(victim)
    with pytest.raises(push.PushError, match="refused"):
        run_push(tree, shell, tree.allowed / "sub" / "tool")
    assert victim.read_bytes() == b"original"


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_dangling_partial_symlink_is_not_followed(tree, shell):
    target = tree.outside / "created"
    (tree.allowed / "sub" / "tool.part").symlink_to(target)
    with pytest.raises(push.PushError, match="refused"):
        run_push(tree, shell, tree.allowed / "sub" / "tool")
    assert not target.exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_missing_parent_is_refused(tree, shell):
    with pytest.raises(push.PushError, match="does not exist"):
        run_push(tree, shell, tree.allowed / "nope" / "tool")
    assert not (tree.allowed / "nope").exists()


@pytest.mark.parametrize("shell", SHELLS, ids=_shell_id)
def test_symlinked_prefix_root_is_resolved_too(tree, shell):
    # A prefix that is itself a symlink (like a symlinked /data) still works,
    # because the device resolves the allowed root as well.
    alias = tree.root / "alias"
    alias.symlink_to(tree.allowed, target_is_directory=True)
    args = types.SimpleNamespace(
        host="192.0.2.2",
        port=2223,
        user="root",
        key="",
        dest=str(alias / "sub" / "tool"),
        local=str(tree.local),
        mode="644",
        allow_prefix=[f"{alias}/"],
    )
    push.push(args, runner=ShellRunner(shell))
    assert (tree.allowed / "sub" / "tool").read_bytes() == PAYLOAD
