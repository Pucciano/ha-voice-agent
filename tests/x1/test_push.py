"""The SSH file pusher: path validation, verify-then-promote, failure modes."""

import hashlib
import types

import pytest
import x1_push as push  # scripts/ is on sys.path via conftest.py


def args(**overrides):
    base = {
        "host": "192.0.2.2",
        "port": 2223,
        "user": "root",
        "key": "",
        "dest": "/data/local/bin/dropbearmulti",
        "local": None,
        "mode": "755",
        "allow_prefix": list(push.DEFAULT_ALLOW_PREFIXES),
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


class FakeRunner:
    """Record argv calls and reply from a scripted queue of (rc, out, err)."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def __call__(self, argv, stdin_path=None):
        self.calls.append((argv, stdin_path))
        return self._replies.pop(0)

    def remote_cmds(self):
        """The last element of each argv is the remote shell command."""

        return [argv[-1] for argv, _ in self.calls]


def _write(tmp_path, data=b"payload-" * 100):
    path = tmp_path / "artifact.bin"
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    "dest",
    ["/data/local/x", "/data/a.b-c/d_e", "/data/local/bin/dropbearmulti"],
)
def test_validate_dest_accepts_safe_data_paths(dest):
    assert push.validate_dest(dest) == dest


@pytest.mark.parametrize(
    "dest",
    [
        "/etc/shells",  # outside /data
        "relative/path",  # not absolute
        "/data/../etc/passwd",  # traversal
        "/data/a b",  # space (shell-unsafe)
        "/data/x'y",  # quote (shell-unsafe)
        "/data/x;rm -rf",  # metacharacters
        "",  # empty
    ],
)
def test_validate_dest_rejects_unsafe(dest):
    with pytest.raises(push.PushError):
        push.validate_dest(dest)


def test_ssh_base_shape_and_key():
    base = push.ssh_base("192.0.2.2", 2223, "root", "/k/id")
    assert base[0] == "ssh"
    assert "BatchMode=yes" in base
    assert base[-1] == "root@192.0.2.2"
    assert "-i" in base and "/k/id" in base


def test_ssh_base_rejects_bad_port():
    with pytest.raises(push.PushError):
        push.ssh_base("h", 70000, "root", "")


def test_remote_sha256_parses_leading_field():
    assert push._remote_sha256("a" * 64 + "  /data/x.part\n") == "a" * 64
    with pytest.raises(push.PushError):
        push._remote_sha256("not-a-hash\n")


ROOTS = ["/data"]
DEST = "/data/local/bin/dropbearmulti"


@pytest.mark.parametrize("prefix", ["/", "", "relative/", "/data/../etc/"])
def test_validate_prefixes_rejects_unsafe_roots(prefix):
    with pytest.raises(push.PushError):
        push.validate_prefixes([prefix])


def test_validate_prefixes_strips_trailing_slash():
    assert push.validate_prefixes(["/data/", "/data/local"]) == [
        "/data",
        "/data/local",
    ]


def test_guard_resolves_parent_and_checks_prefix():
    guard = push.guard_cmd(DEST, ROOTS)
    # Enter the physically resolved parent, then compare its real path.
    assert guard.startswith("cd -P '/data/local/bin' ")
    assert "d=$(pwd -P)" in guard
    assert "for p in '/data'; do" in guard


def test_every_remote_step_runs_inside_the_guard():
    guard = push.guard_cmd(DEST, ROOTS)
    for cmd in (
        push.recv_cmd(DEST, ROOTS),
        push.verify_cmd(DEST, ROOTS),
        push.promote_cmd(DEST, ROOTS, "644"),
        push.cleanup_cmd(DEST, ROOTS),
    ):
        assert guard in cmd
        # File operations use bare names relative to the checked directory.
        assert "'/data/local/bin/dropbearmulti" not in cmd.replace(guard, "")


def test_recv_cmd_refuses_to_clobber():
    # set -C (noclobber) rejects a stale partial or a planted symlink.
    cmd = push.recv_cmd(DEST, ROOTS)
    assert cmd.startswith("set -C; umask 077; ")
    assert cmd.endswith("cat > 'dropbearmulti.part'")


def test_promote_cmd_rejects_directory_destination():
    cmd = push.promote_cmd(DEST, ROOTS, "644")
    # A directory destination must fail before the mv, so the partial is never
    # moved *into* the directory.
    assert "if [ -d 'dropbearmulti' ]" in cmd
    assert cmd.index("if [ -d") < cmd.index("mv -f")
    assert cmd.index("[ -L 'dropbearmulti.part' ]") < cmd.index("mv -f")


def test_push_happy_path_streams_verifies_promotes(tmp_path):
    local, digest = _write(tmp_path)
    runner = FakeRunner(
        [
            (0, "", ""),  # cat > part
            (0, f"{digest}  dropbearmulti.part\n", ""),  # sha
            (0, "", ""),  # chmod && mv
        ]
    )
    result = push.push(args(local=str(local)), runner=runner)
    assert result == digest
    assert runner.remote_cmds() == [
        push.recv_cmd(DEST, ROOTS),
        push.verify_cmd(DEST, ROOTS),
        push.promote_cmd(DEST, ROOTS, "755"),
    ]
    assert runner.calls[0][1] == str(local)  # stdin is the local file


def test_push_sha_mismatch_cleans_up_and_fails(tmp_path):
    local, _ = _write(tmp_path)
    runner = FakeRunner(
        [
            (0, "", ""),  # cat > part
            (0, "f" * 64 + "  x.part\n", ""),  # wrong device sha
            (0, "", ""),  # rm -f part
        ]
    )
    with pytest.raises(push.PushError, match="mismatch"):
        push.push(args(local=str(local)), runner=runner)
    cmds = runner.remote_cmds()
    assert cmds[-1] == push.cleanup_cmd(DEST, ROOTS)
    # No promote command was issued.
    assert not any("mv -f" in c for c in cmds)


def test_recv_cmd_refuses_directory_before_writing():
    cmd = push.recv_cmd(DEST, ROOTS)
    assert cmd.index("if [ -d 'dropbearmulti' ]") < cmd.index("cat >")


def test_push_promote_failure_removes_partial(tmp_path):
    local, digest = _write(tmp_path)
    runner = FakeRunner(
        [
            (0, "", ""),  # cat > part
            (0, f"{digest}  dropbearmulti.part\n", ""),  # sha matches
            (1, "", "destination is a directory"),  # promote refused
            (0, "", ""),  # rm -f part
        ]
    )
    with pytest.raises(push.PushError, match="promote failed"):
        push.push(args(local=str(local)), runner=runner)
    # A refused promote must not leave a partial that blocks the next push.
    assert runner.remote_cmds()[-1] == push.cleanup_cmd(DEST, ROOTS)


def test_push_transfer_failure_raises(tmp_path):
    local, _ = _write(tmp_path)
    # A non-zero receive (e.g. set -C refusing a stale .part) aborts the push.
    runner = FakeRunner([(1, "", "sh: cannot create ...: File exists")])
    with pytest.raises(push.PushError, match="refused"):
        push.push(args(local=str(local)), runner=runner)


def test_push_rejects_missing_local(tmp_path):
    with pytest.raises(push.PushError, match="not found"):
        push.push(args(local=str(tmp_path / "nope.bin")))


def test_push_rejects_bad_mode(tmp_path):
    local, _ = _write(tmp_path)
    with pytest.raises(push.PushError, match="octal"):
        push.push(args(local=str(local), mode="rwx"))
