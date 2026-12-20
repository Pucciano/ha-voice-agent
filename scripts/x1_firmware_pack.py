"""Repack a Deebot X1 OMNI OTA package with one or more replaced sections.

This is the inverse of x1_firmware_inspect.py / x1_firmware_decrypt.py. It takes
a stock package and a set of replacement section payloads (plaintext) and emits
a valid container that the vendor updater accepts: there is no RSA/signature or
dm-verity gate anywhere in the format or the on-device update scripts (see
docs/x1_omni_firmware.md), only the per-record SHA-256 trailer, which this tool
computes.

Sections that are not replaced are copied **verbatim** from the source package
(their original ciphertext bytes), so they stay byte-identical; only replaced
sections are re-encrypted, with the same AES-128-CBC `(type, size)` scheme as
the decryptor. Re-encrypting an unchanged section reproduces the original
ciphertext exactly (verified end to end over all 11 sections of 2.3.9), so the
pack path is reproducible.

When a replaced section has a `size` entry in the manifest, the manifest is
updated to the new size and re-emitted; `fw_target` reads the real length from
the record header, so the manifest size is informational, but it is kept
consistent.

Encryption uses the system `openssl`; no Python crypto dependency. Offline;
nothing touches the robot. Flashing stays behind the separate M2.5 gate.

    python3 -I scripts/x1_firmware_pack.py STOCK.bin -o OUT.bin \
        --replace normal_fs=/path/to/new_normal_fs
"""

import argparse
import copy
import hashlib
import json
import pathlib
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from x1_firmware_inspect import MAGIC, parse  # noqa: E402
from x1_firmware_decrypt import (  # noqa: E402
    decrypt_package,
    derive_key_iv,
    section_type,
)

BLOCK = 16


def pkcs7(data):
    pad = BLOCK - (len(data) % BLOCK)
    return data + bytes([pad]) * pad


def encrypt_section(plaintext, key, iv, openssl="openssl"):
    result = subprocess.run(
        [openssl, "enc", "-aes-128-cbc", "-nopad", "-K", key.hex(), "-iv", iv.hex()],
        input=pkcs7(plaintext),
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout


def make_record(record_id_hex, ciphertext):
    header = MAGIC + bytes.fromhex(record_id_hex) + struct.pack("<I", len(ciphertext))
    trailer = hashlib.sha256(header + ciphertext).hexdigest().encode("ascii")
    return header + ciphertext + trailer


def build_package(data, replacements, manifest_overrides=None, openssl="openssl"):
    """Return a repacked container.

    `replacements` maps a section name to its new plaintext bytes. The manifest
    cannot be replaced directly; it is regenerated from the stock manifest with
    updated sizes for any replaced section that carries a `size` field, and with
    any top-level fields in `manifest_overrides` merged in.

    Bumping `release_date` (or `fw_ver`) matters for the USB-stick install path:
    `udisk.sh`'s `custom_udisk_ota` skips a package whose product, fw_ver AND
    release_date all equal the installed ones, so a same-version own image must
    differ in at least one to be installed (see docs/x1_omni_m2.md).
    """

    records = list(parse(data))
    names, manifest = _names_and_manifest(data)

    if "manifest" in replacements:
        raise ValueError("the manifest is regenerated, not replaced directly")
    unknown = set(replacements) - set(names[1:])
    if unknown:
        raise ValueError(f"unknown section(s): {', '.join(sorted(unknown))}")

    manifest = copy.deepcopy(manifest)
    manifest_changed = False
    for section in manifest.get("sections", []):
        name = section.get("name")
        if name in replacements and "size" in section:
            new_size = len(replacements[name])
            if section["size"] != new_size:
                section["size"] = new_size
                manifest_changed = True
    for key, value in (manifest_overrides or {}).items():
        if manifest.get(key) != value:
            manifest[key] = value
            manifest_changed = True

    out = bytearray()
    for index, (_offset, record_id, _length, payload, _trailer) in enumerate(records):
        name = names[index] if index < len(names) else None
        if index == 0 and manifest_changed:
            plaintext = json.dumps(manifest, indent=4).encode("utf-8")
            key, iv = derive_key_iv(section_type(record_id), len(pkcs7(plaintext)))
            out += make_record(record_id, encrypt_section(plaintext, key, iv, openssl))
        elif name in replacements:
            plaintext = replacements[name]
            key, iv = derive_key_iv(section_type(record_id), len(pkcs7(plaintext)))
            out += make_record(record_id, encrypt_section(plaintext, key, iv, openssl))
        else:
            # Copy the original record verbatim: magic + id + length + ct + trailer.
            end = _offset + 8 + _length + 64
            out += data[_offset:end]
    return bytes(out)


def _names_and_manifest(data):
    for index, name, plaintext, manifest in decrypt_package(data):
        if index == 0:
            names = ["manifest"] + [s["name"] for s in manifest["sections"]]
            return names, manifest
    raise ValueError("empty package")


def _parse_replace(items):
    replacements = {}
    for item in items or []:
        if "=" not in item:
            raise argparse.ArgumentTypeError(f"expected NAME=PATH, got {item!r}")
        name, path = item.split("=", 1)
        replacements[name] = pathlib.Path(path).read_bytes()
    return replacements


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=pathlib.Path, help="stock OTA package")
    parser.add_argument("-o", "--output", type=pathlib.Path, required=True)
    parser.add_argument(
        "--replace",
        action="append",
        metavar="NAME=PATH",
        help="replace section NAME with the plaintext at PATH (repeatable)",
    )
    parser.add_argument(
        "--set",
        action="append",
        metavar="KEY=VALUE",
        help="override a top-level manifest field, e.g. release_date (repeatable)",
    )
    args = parser.parse_args(argv)
    if not shutil.which("openssl"):
        parser.error("openssl is required")
    if not args.replace and not args.set:
        parser.error("at least one --replace or --set is required")

    replacements = _parse_replace(args.replace)
    overrides = {}
    for item in args.set or []:
        if "=" not in item:
            parser.error(f"expected KEY=VALUE, got {item!r}")
        key, value = item.split("=", 1)
        overrides[key] = value
    package = build_package(args.file.read_bytes(), replacements, overrides)

    # Re-parse the result so a malformed package can never be written out.
    list(parse(package))
    args.output.write_bytes(package)
    digest = hashlib.sha256(package).hexdigest()
    print(f"wrote {args.output} ({len(package):,} bytes)")
    print(f"sha256 {digest}")
    print(f"replaced: {', '.join(sorted(replacements))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
