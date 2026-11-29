"""x1_ssh.sh and x1_push.sh resolve the connection settings identically.

Both wrappers are run for real with a temporary HOME, a temporary env file,
and fake `ssh` / `uv` executables first on PATH that only record their argv,
so no connection is ever attempted.
"""

import os
import pathlib
import subprocess

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
FAKE = """#!/bin/sh
for arg in "$@"; do printf '%s\\n' "$arg"; done > "$X1_CAPTURE"
"""


@pytest.fixture(name="env")
def fixture_env(tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("ssh", "uv"):
        fake = bindir / name
        fake.write_text(FAKE)
        fake.chmod(0o755)
    env_file = tmp_path / "x1.env"
    capture = tmp_path / "argv.txt"
    environ = {
        "HOME": str(home),
        "PATH": f"{bindir}{os.pathsep}/usr/bin:/bin",
        "X1_ENV": str(env_file),
        "X1_CAPTURE": str(capture),
    }
    return tmp_path, home, env_file, capture, environ


def write_key(path):
    path.write_text("not a real key\n")
    path.chmod(0o600)
    return path


def run(script, environ, *args):
    return subprocess.run(
        ["bash", str(SCRIPTS / script), *args],
        env=environ,
        capture_output=True,
        text=True,
        check=False,
    )


def argv(capture):
    return capture.read_text().splitlines()


def value_after(items, flag):
    return items[items.index(flag) + 1]


PUSH_ARGS = ("--dest", "/data/local/x", "--local", "/dev/null")


def test_ssh_wrapper_takes_key_and_target_from_env_file(env):
    tmp, _, env_file, capture, environ = env
    key = write_key(tmp / "file_key")
    env_file.write_text(
        "X1_SSH_HOST=192.0.2.2\nX1_SSH_PORT=2299\n"
        f"X1_SSH_USER=tester\nX1_SSH_KEY='{key}'\n"
    )
    done = run("x1_ssh.sh", environ, "id")
    assert done.returncode == 0, done.stderr
    items = argv(capture)
    assert value_after(items, "-i") == str(key)
    assert value_after(items, "-p") == "2299"
    assert items[-2:] == ["tester@192.0.2.2", "id"]


def test_push_wrapper_takes_key_from_env_file(env):
    tmp, _, env_file, capture, environ = env
    key = write_key(tmp / "file_key")
    env_file.write_text(f"X1_SSH_HOST=192.0.2.2\nX1_SSH_KEY={key}\n")
    done = run("x1_push.sh", environ, *PUSH_ARGS)
    assert done.returncode == 0, done.stderr
    items = argv(capture)
    assert value_after(items, "--key") == str(key)
    assert value_after(items, "--port") == "2223"


@pytest.mark.parametrize(
    "script,args,flag",
    [("x1_ssh.sh", (), "-i"), ("x1_push.sh", PUSH_ARGS, "--key")],
)
def test_environment_overrides_env_file(env, script, args, flag):
    tmp, _, env_file, capture, environ = env
    file_key = write_key(tmp / "file_key")
    env_key = write_key(tmp / "env_key")
    env_file.write_text(f"X1_SSH_HOST=192.0.2.2\nX1_SSH_KEY={file_key}\n")
    environ = {**environ, "X1_SSH_KEY": str(env_key), "X1_SSH_PORT": "2301"}
    done = run(script, environ, *args)
    assert done.returncode == 0, done.stderr
    items = argv(capture)
    assert value_after(items, flag) == str(env_key)
    assert "2301" in items


@pytest.mark.parametrize(
    "script,args", [("x1_ssh.sh", ()), ("x1_push.sh", PUSH_ARGS)]
)
def test_missing_configured_key_fails_before_connecting(env, script, args):
    tmp, _, env_file, capture, environ = env
    env_file.write_text(f"X1_SSH_HOST=192.0.2.2\nX1_SSH_KEY={tmp}/absent\n")
    done = run(script, environ, *args)
    assert done.returncode != 0
    assert "not found" in done.stderr
    assert not capture.exists()


def test_default_key_is_used_when_present(env):
    _, home, env_file, capture, environ = env
    key = write_key(home / ".ssh" / "id_ed25519_x1")
    env_file.write_text("X1_SSH_HOST=192.0.2.2\n")
    done = run("x1_ssh.sh", environ)
    assert done.returncode == 0, done.stderr
    assert value_after(argv(capture), "-i") == str(key)


def test_absent_default_key_is_not_an_error(env):
    _, _, env_file, capture, environ = env
    env_file.write_text("X1_SSH_HOST=192.0.2.2\n")
    done = run("x1_ssh.sh", environ)
    assert done.returncode == 0, done.stderr
    assert "-i" not in argv(capture)


@pytest.mark.parametrize(
    "script,args", [("x1_ssh.sh", ()), ("x1_push.sh", PUSH_ARGS)]
)
def test_missing_host_is_refused(env, script, args):
    _, _, _, capture, environ = env
    done = run(script, environ, *args)
    assert done.returncode == 2
    assert "no SSH host" in done.stderr
    assert not capture.exists()
