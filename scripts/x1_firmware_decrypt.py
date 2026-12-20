"""Decrypt a Deebot X1 OMNI OTA package and extract its sections.

The container format is documented in docs/x1_omni_firmware.md and parsed by
x1_firmware_inspect.py: a flat chain of `01 01` records, each an AES-128-CBC
section with a 64-byte trailer. The key and IV for a section are derived from
its type and size by the scheme below; no device identity is involved, so the
same derivation decrypts every section of every version.

The derivation reproduces the published Ecovacs OTA scheme (credit:
github.com/denysvitali/ecovacs-firmware-tools, MIT, and
github.com/itsjfx/ecovacs-hacking). It is verified end to end: the decrypted
`normal_fs` of 2.3.9 is byte-identical to our Milestone 1 RootFS dump.

Decryption uses the system `openssl`; no Python crypto dependency. Output goes
to a directory outside the repository. Offline; nothing touches the robot.

    python3 -I scripts/x1_firmware_decrypt.py --list FILE.bin
    python3 -I scripts/x1_firmware_decrypt.py -o OUTDIR FILE.bin
"""

import argparse
import base64
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from x1_firmware_inspect import parse  # noqa: E402  (needs the path above)

# A fixed obfuscation constant baked into the vendor OTA client. The embedded
# "px30" is NOT a platform selector: it is identical across devices, and this
# exact string decrypts the X1 OMNI (platform x3 / QJ2077). %d is the section
# type, %s the lowercase-hex section size.
KEY_TEMPLATE = (
    "ZWNvX2Z3X3RhcmdldCAECO-PT1jdSAtpx30byBtYW4%dy5iaW4%s825xxjeff-hk@126.com"
)


def derive_key_iv(section_type, section_size):
    """Return (key, iv) as 16-byte ASCII values for an AES-128-CBC section."""

    seed = KEY_TEMPLATE % (section_type, format(section_size, "x"))
    encoded = base64.standard_b64encode(seed.encode())[4:].decode("ascii")
    if len(encoded) > len(seed):
        encoded = encoded[: len(seed)]
    digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
    return digest[35:51].encode("ascii"), digest[0:16].encode("ascii")


def strip_pkcs7(data):
    if not data:
        return data
    pad = data[-1]
    if 1 <= pad <= 16 and data[-pad:] == bytes([pad]) * pad:
        return data[:-pad]
    return data


def section_type(record_id):
    """Section type nibble: the top 4 bits of the little-endian id word."""

    return int.from_bytes(bytes.fromhex(record_id), "little") >> 12


def decrypt_section(ciphertext, key, iv, openssl="openssl"):
    result = subprocess.run(
        [
            openssl,
            "enc",
            "-d",
            "-aes-128-cbc",
            "-nopad",
            "-K",
            key.hex(),
            "-iv",
            iv.hex(),
        ],
        input=ciphertext,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def decrypt_package(data, openssl="openssl"):
    """Yield (index, name, plaintext) for each section; names from the manifest."""

    records = list(parse(data))
    names = None
    for index, (_offset, record_id, _length, payload, _trailer) in enumerate(records):
        plaintext = strip_pkcs7(
            decrypt_section(payload, *derive_key_iv(section_type(record_id), len(payload)), openssl)
        )
        if index == 0:
            manifest = json.loads(plaintext)
            names = ["manifest"] + [s["name"] for s in manifest["sections"]]
            yield index, "manifest", plaintext, manifest
            continue
        name = names[index] if names and index < len(names) else f"section_{index}"
        yield index, name, plaintext, None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=pathlib.Path)
    parser.add_argument(
        "-o",
        "--output",
        type=pathlib.Path,
        help="directory for the decrypted sections (outside the repository)",
    )
    parser.add_argument(
        "-l",
        "--list",
        action="store_true",
        help="print the manifest and section names without writing files",
    )
    args = parser.parse_args(argv)
    if not args.list and not args.output:
        parser.error("either --list or --output is required")
    if not shutil.which("openssl"):
        parser.error("openssl is required")

    data = args.file.read_bytes()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)

    for index, name, plaintext, manifest in decrypt_package(data):
        if manifest is not None:
            print(
                f"{manifest.get('fw_product', '?')} {manifest.get('product', '?')} "
                f"fw {manifest.get('fw_ver', '?')} mcu {manifest.get('mcu_ver', '?')} "
                f"({manifest.get('release_date', '?')})"
            )
        magic = plaintext[:4]
        print(f"  {index:>2} {name:<20} {len(plaintext):>10,}  {magic!r}")
        if args.output:
            (args.output / name).write_bytes(plaintext)
    if args.output:
        print(f"\nDecrypted sections in {args.output}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
