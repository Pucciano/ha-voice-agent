"""Find the STLINK-V3SET Virtual COM Port for the Deebot X1 OMNI UART.

The STLINK-V3SET (with the MB1440 adapter board) exposes a 3.3 V Virtual
COM Port that enumerates on macOS as /dev/cu.usbmodemXXXX. Its USB
identity is STMicroelectronics VID:PID 0483:374F. The port name changes
when the adapter is re-plugged, so this helper resolves it by VID:PID
rather than a hard-coded path. See docs/x1_omni_root.md.

    python scripts/x1_serial.py          # print the detected port
    python scripts/x1_serial.py --list   # list every matching port
"""

import argparse
import sys

# STMicroelectronics STLINK-V3 Virtual COM Port.
STLINK_VID = 0x0483
STLINK_PID = 0x374F


class PortError(Exception):
    """The STLINK Virtual COM Port could not be resolved."""


def read_env_file(path):
    """Read KEY=VALUE lines from a shell/compose env file into a dict.

    Blank lines, comments and lines without "=" are skipped, an optional
    "export " prefix is stripped, and values may be single- or double-
    quoted. split("=", 1) keeps the =, + and / of a base64 value intact.

    This is a deliberately simple KEY=VALUE reader, not a full shell or
    dotenv parser: variable expansion, escape sequences and trailing
    inline comments are not interpreted.
    """

    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        values[key.strip()] = value.strip().strip("'\"")
    return values


def _list_ports():
    """Return the pyserial port entries; pyserial is imported lazily."""

    # pylint: disable=import-error,import-outside-toplevel
    from serial.tools import list_ports

    return list(list_ports.comports())


def matching_ports(ports=None):
    """Return STLINK VCP device paths, preferring macOS callout devices.

    macOS exposes both /dev/tty.* and /dev/cu.* for the same USB serial
    interface. Prefer /dev/cu.* (the callout device for an outgoing
    terminal) so the pair is not mistaken for two separate adapters. If
    more than one callout device remains, find_stlink_port() still reports
    the ambiguity rather than picking one.
    """

    if ports is None:
        ports = _list_ports()
    matches = sorted(
        {
            port.device
            for port in ports
            if port.vid == STLINK_VID and port.pid == STLINK_PID
        }
    )
    callout = [device for device in matches if device.startswith("/dev/cu.")]
    return callout if callout else matches


def find_stlink_port(ports=None) -> str:
    """Return the single STLINK VCP device path.

    Raises PortError when no port or more than one port matches, so the
    caller must choose explicitly with --port / DEVICE instead of guessing.
    """

    matches = matching_ports(ports)
    if not matches:
        raise PortError(
            "No STLINK Virtual COM Port found (looking for USB "
            f"{STLINK_VID:04x}:{STLINK_PID:04x}). Check the cable and pass "
            "--port / DEVICE explicitly."
        )
    if len(matches) > 1:
        raise PortError(
            "More than one STLINK Virtual COM Port found "
            f"({', '.join(matches)}). Pass --port / DEVICE to choose one."
        )
    return matches[0]


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command line arguments."""

    parser = argparse.ArgumentParser(
        description="Resolve the STLINK-V3SET Virtual COM Port."
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List every matching port instead of requiring exactly one",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Print the detected STLINK port, or list every match with --list."""

    args = parse_args(argv)
    if args.list:
        for device in matching_ports():
            print(device)
        return 0
    try:
        print(find_stlink_port())
    except PortError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
