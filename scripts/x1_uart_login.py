"""Interactive root login to the Deebot X1 OMNI over the UART console.

Opens the STLINK-V3SET Virtual COM Port at 115200 8N1, waits for the
login and password prompts, sends the root credentials, and then hands
over a fully interactive serial terminal (press Ctrl-] to quit).

The root password is resolved from the X1_ROOT_PASSWORD environment
variable, then from an env file (default ~/.config/aivi/x1.env), and only
as a last resort from an interactive getpass prompt. It never appears in
argv or a log, and the env file lives outside the repository with 0600
permissions, next to ha.env. That lets the login run unattended without
the password ever being typed into a shell or a chat. Root passwords with
+, / or = paste unreliably in a plain terminal, which is why this helper
drives the prompts programmatically. See docs/x1_omni_root.md.

    # X1_ROOT_PASSWORD taken from the environment or ~/.config/aivi/x1.env:
    uv run --no-project --python 3.12 --with pyserial==3.5 \
        python scripts/x1_uart_login.py            # auto-detect the port
    uv run --no-project --python 3.12 --with pyserial==3.5 \
        python scripts/x1_uart_login.py --port /dev/cu.usbmodemXXXX
"""

import argparse
import getpass
import os
import pathlib
import select
import stat
import sys
import time

from x1_serial import PortError, find_stlink_port, read_env_file

BAUD_RATE = 115200
# Env file and variable the password is read from (environment wins).
# The file lives outside the repository, 0600, next to ha.env.
DEFAULT_ENV_FILE = pathlib.Path("~/.config/aivi/x1.env").expanduser()
PASSWORD_ENV_VAR = "X1_ROOT_PASSWORD"
# Ctrl-] leaves the interactive session, as in telnet and miniterm.
ESCAPE = b"\x1d"
LOGIN_TOKEN = b"login:"
PASSWORD_TOKEN = b"Password:"
# After the password: a shell prompt means success, these mean failure.
SUCCESS_TOKENS = (b"# ", b"root@", b"~#")
FAILURE_TOKENS = (b"Login incorrect", b"login:")


class LoginError(Exception):
    """The root login did not complete."""


def resolve_password(env_file):
    """Root password from the environment, then an env file; else None.

    X1_ROOT_PASSWORD in the real environment wins over the file, so an
    export or `make ... X1_ROOT_PASSWORD=...` overrides .env. A missing
    env file is not an error (the password may come from elsewhere);
    returns None when no source provides it, leaving the caller to prompt.
    The password is never read from or written to the command line.
    """

    password = os.environ.get(PASSWORD_ENV_VAR)
    if password:
        return password
    if env_file and env_file.exists():
        _check_env_file_perms(env_file)
        return read_env_file(env_file).get(PASSWORD_ENV_VAR) or None
    return None


def _check_env_file_perms(env_file) -> None:
    """Refuse a credential file others can read or that we do not own.

    The file holds the root password, so the 0600 convention documented
    above is enforced, not just suggested: group/other bits or foreign
    ownership raise before the file is read.
    """

    info = env_file.stat()
    if info.st_uid != os.getuid():
        raise LoginError(
            f"credential file {env_file} is not owned by the current user"
        )
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise LoginError(
            f"credential file {env_file} has unsafe permissions; expected "
            "0600 or stricter (chmod 600)"
        )


def wait_for_any(read_fn, tokens, timeout, echo=True):
    """Read until one of tokens appears; return (index, buffer).

    read_fn() returns the bytes available (possibly empty). Fragmented
    prompts are handled because the buffer accumulates across reads.
    Raises LoginError when timeout seconds pass without a match.
    """

    deadline = time.monotonic() + timeout
    buffer = b""
    while time.monotonic() < deadline:
        chunk = read_fn()
        if not chunk:
            time.sleep(0.02)
            continue
        buffer += chunk
        if echo:
            os.write(sys.stdout.fileno(), chunk)
        for index, token in enumerate(tokens):
            if token in buffer:
                return index, buffer
    raise LoginError(
        "timed out waiting for " + " / ".join(t.decode() for t in tokens)
    )


def perform_login(read_fn, write_fn, password, timeout=60.0, echo=True):
    """Drive the login and password prompts and confirm a root shell.

    A pure handshake over read_fn/write_fn, so it is exercised in tests
    against an in-memory stream without a serial device. Raises
    LoginError on a rejected login or a timeout.
    """

    wait_for_any(read_fn, [LOGIN_TOKEN], timeout, echo)
    write_fn(b"root\r")
    wait_for_any(read_fn, [PASSWORD_TOKEN], timeout, echo)
    write_fn(password.encode("ascii", "strict") + b"\r")
    tokens = list(SUCCESS_TOKENS) + list(FAILURE_TOKENS)
    index, _ = wait_for_any(read_fn, tokens, timeout, echo)
    if index >= len(SUCCESS_TOKENS):
        raise LoginError("root login was rejected")


def _open_serial(port):
    """Open the serial port; pyserial is imported lazily."""

    # pylint: disable=import-error,import-outside-toplevel
    import serial

    return serial.Serial(
        port,
        baudrate=BAUD_RATE,
        bytesize=8,
        parity="N",
        stopbits=1,
        timeout=0.1,
        # The STLINK-V3SET VCP runs 3.3 V UART with no flow control; make
        # that explicit so neither side waits on XON/XOFF or RTS/CTS.
        xonxoff=False,
        rtscts=False,
        dsrdtr=False,
    )


def interactive(port_obj):
    """Bridge the terminal and the serial port until Ctrl-] is pressed."""

    # pylint: disable=import-outside-toplevel
    import termios
    import tty

    stdin_fd = sys.stdin.fileno()
    serial_fd = port_obj.fileno()
    saved = termios.tcgetattr(stdin_fd)
    try:
        tty.setraw(stdin_fd)
        while True:
            ready, _, _ = select.select([stdin_fd, serial_fd], [], [])
            if stdin_fd in ready:
                data = os.read(stdin_fd, 1024)
                if ESCAPE in data:
                    break
                port_obj.write(data)
            if serial_fd in ready:
                data = port_obj.read(max(1, port_obj.in_waiting))
                if data:
                    os.write(sys.stdout.fileno(), data)
    finally:
        termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved)


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command line arguments."""

    parser = argparse.ArgumentParser(
        description="Interactive root login to the X1 OMNI UART console."
    )
    parser.add_argument(
        "--port",
        help="Serial device (default: auto-detect the STLINK VCP)",
    )
    parser.add_argument(
        "--env-file",
        type=pathlib.Path,
        default=DEFAULT_ENV_FILE,
        help=(
            f"Env file read for {PASSWORD_ENV_VAR} when it is not in the "
            "environment (default: ~/.config/aivi/x1.env; ignored if absent)"
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Seconds to wait for each prompt (default: 60)",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """Resolve the port, log in as root, hand over an interactive shell."""

    args = parse_args(argv)
    try:
        port = args.port or find_stlink_port()
    except PortError as error:
        print(str(error), file=sys.stderr)
        return 2

    try:
        password = resolve_password(args.env_file)
    except (LoginError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    if password:
        print(f"Using {PASSWORD_ENV_VAR} from the environment or env file.")
    else:
        password = getpass.getpass("X1 root password: ")
    try:
        port_obj = _open_serial(port)
    except OSError as error:
        print(f"Could not open {port}: {error}", file=sys.stderr)
        return 2

    try:
        print(f"Connected to {port} at {BAUD_RATE} 8N1. Logging in...")
        perform_login(
            lambda: port_obj.read(max(1, port_obj.in_waiting)),
            port_obj.write,
            password,
            timeout=args.timeout,
        )
        print("\r\nRoot shell ready. Press Ctrl-] to quit.\r\n")
        interactive(port_obj)
    except LoginError as error:
        print("\r\n" + str(error), file=sys.stderr)
        return 1
    finally:
        port_obj.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
