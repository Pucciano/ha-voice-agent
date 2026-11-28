"""The UART login handshake: success, fragmented prompts, failure, timeout."""

import pytest
from helpers import FakeStream

import x1_uart_login as login


def run_login(reads, password="s3cret", timeout=1.0):
    stream = FakeStream(reads)
    login.perform_login(
        stream.read, stream.write, password, timeout=timeout, echo=False
    )
    return stream


def test_successful_login_sends_root_then_password():
    stream = run_login([b"deboot login:", b"Password:", b"root@deboot:~# "])
    assert stream.writes == [b"root\r", b"s3cret\r"]


def test_fragmented_prompts_are_matched():
    stream = run_login([b"deboot ", b"log", b"in:", b"Pass", b"word:", b"~ # "])
    assert stream.writes == [b"root\r", b"s3cret\r"]


def test_rejected_password_raises():
    with pytest.raises(login.LoginError):
        run_login([b"login:", b"Password:", b"Login incorrect\r\nlogin:"])


def test_timeout_without_prompt_raises():
    with pytest.raises(login.LoginError):
        run_login([b"booting the kernel..."], timeout=0.2)


def test_password_from_environment_wins(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("X1_ROOT_PASSWORD=from-file\n", encoding="utf-8")
    monkeypatch.setenv("X1_ROOT_PASSWORD", "from-env")
    assert login.resolve_password(env_file) == "from-env"


def test_password_falls_back_to_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("X1_ROOT_PASSWORD", raising=False)
    env_file = tmp_path / ".env"
    # A real derived password contains base64 padding and + / characters.
    env_file.write_text('X1_ROOT_PASSWORD="ab+c/d=="\n', encoding="utf-8")
    env_file.chmod(0o600)
    assert login.resolve_password(env_file) == "ab+c/d=="


def test_env_file_rejected_when_group_or_world_readable(monkeypatch, tmp_path):
    monkeypatch.delenv("X1_ROOT_PASSWORD", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("X1_ROOT_PASSWORD=sekret\n", encoding="utf-8")
    env_file.chmod(0o644)
    with pytest.raises(login.LoginError):
        login.resolve_password(env_file)


def test_password_none_when_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("X1_ROOT_PASSWORD", raising=False)
    assert login.resolve_password(tmp_path / "absent.env") is None


def test_env_file_ignores_comments_and_other_keys(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nHA_TOKEN=abc\nexport X1_ROOT_PASSWORD=sekret\n",
        encoding="utf-8",
    )
    values = login.read_env_file(env_file)
    assert values["X1_ROOT_PASSWORD"] == "sekret"
    assert values["HA_TOKEN"] == "abc"
