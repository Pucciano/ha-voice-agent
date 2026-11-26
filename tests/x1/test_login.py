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
