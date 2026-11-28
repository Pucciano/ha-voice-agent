"""The STLINK port detection: single match, none, and multiple."""

import pytest
from helpers import FakePort

import x1_serial


def make_ports(*specs):
    return [FakePort(device, vid, pid) for device, vid, pid in specs]


def test_single_match_returns_device():
    ports = make_ports(("/dev/cu.usbmodem1", 0x0483, 0x374F))
    assert x1_serial.find_stlink_port(ports) == "/dev/cu.usbmodem1"


def test_no_match_raises():
    ports = make_ports(("/dev/cu.other", 0x1234, 0x5678))
    with pytest.raises(x1_serial.PortError):
        x1_serial.find_stlink_port(ports)


def test_multiple_matches_raise():
    ports = make_ports(
        ("/dev/cu.a", 0x0483, 0x374F),
        ("/dev/cu.b", 0x0483, 0x374F),
    )
    with pytest.raises(x1_serial.PortError):
        x1_serial.find_stlink_port(ports)


def test_prefers_cu_over_tty_for_same_adapter():
    ports = make_ports(
        ("/dev/tty.usbmodem1", 0x0483, 0x374F),
        ("/dev/cu.usbmodem1", 0x0483, 0x374F),
    )
    assert x1_serial.find_stlink_port(ports) == "/dev/cu.usbmodem1"
