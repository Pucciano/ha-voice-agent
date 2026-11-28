"""Derive the X1 OMNI root-password candidate from the serial number.

The 20-character serial and the model id are the sensitive inputs; the
password is derived deterministically from them (CVE-2024-11147). Both are
read from the environment (X1_SERIAL, X1_MODEL) or an env file (default
~/.config/aivi/x1.env, outside the repository with 0600 permissions),
falling back to a getpass prompt for the serial so it is never typed into
a shell history or a chat. See docs/x1_omni_root.md.
"""

import base64
import hashlib
import os
import pathlib
from getpass import getpass

from x1_serial import read_env_file

MAGIC = "d4:3d:7e:fa:12:5d:C8:02:8F:0A:E2:F5"
DEFAULT_ENV_FILE = pathlib.Path("~/.config/aivi/x1.env").expanduser()


def env_value(name, env_file):
    """Value from the environment, then the env file; else None."""

    value = os.environ.get(name)
    if value:
        return value
    if env_file and env_file.exists():
        return read_env_file(env_file).get(name) or None
    return None


def derive(serial, model):
    """Return the base64 password candidate for a serial and model."""

    data = f"{model}{MAGIC}{serial[-8:]}\n"
    digest = hashlib.sha256(data.encode("ascii")).hexdigest()
    return base64.b64encode(f"{digest}  -\n".encode("ascii")).decode("ascii")


def main(env_file=DEFAULT_ENV_FILE):
    serial = env_value("X1_SERIAL", env_file)
    if not serial:
        serial = getpass("Seriennummer: ")
    serial = serial.strip().upper()
    model = (env_value("X1_MODEL", env_file) or "").strip() or (
        input("Modellkennung [x1]: ").strip() or "x1"
    )

    if len(serial) != 20 or not serial.isalnum():
        raise SystemExit("Ungültige Seriennummer")

    print("Berechneter Passwortkandidat:")
    print(derive(serial, model))


if __name__ == "__main__":
    main()
