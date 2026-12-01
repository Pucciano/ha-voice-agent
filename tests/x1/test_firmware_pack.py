"""x1_firmware_pack.py: repack a synthetic container and check its invariants.

No vendor firmware: a synthetic package (manifest + two sections) is built with
the real key derivation via openssl, then repacked. The tests assert that a
no-op repack is byte-identical, that untouched sections are copied verbatim,
that a replaced section round-trips through the decryptor, that the manifest
size and overrides are applied, and that bad inputs are refused. Skipped if
openssl is absent.
"""

import json
import shutil
import struct
import subprocess

import pytest

import x1_firmware_decrypt as dec
import x1_firmware_pack as packer

openssl_required = pytest.mark.skipif(
    shutil.which("openssl") is None, reason="openssl not installed"
)


def encrypt(plaintext, key, iv):
    padded = packer.pkcs7(plaintext)
    return subprocess.run(
        ["openssl", "enc", "-e", "-aes-128-cbc", "-nopad",
         "-K", key.hex(), "-iv", iv.hex()],
        input=padded, capture_output=True, check=True,
    ).stdout


def record(record_id, plaintext):
    ct_len = len(packer.pkcs7(plaintext))
    key, iv = dec.derive_key_iv(dec.section_type(record_id), ct_len)
    return packer.make_record(record_id, encrypt(plaintext, key, iv))


def sample_package(normal_fs=b"hsqs" + b"\x00" * 60, boot=b"UBI#boot"):
    manifest = {
        "product": "zj-test",
        "fw_product": "X_Test",
        "fw_ver": "9.9.9",
        "release_date": "2026-01-01-00:00:00",
        "sections": [
            {"name": "normal_boot", "size": len(boot)},
            {"name": "normal_fs", "size": len(normal_fs)},
        ],
    }
    blob = (
        record("0133", json.dumps(manifest).encode())
        + record("1133", boot)
        + record("2133", normal_fs)
    )
    return blob, manifest, boot, normal_fs


@openssl_required
def test_noop_repack_is_byte_identical():
    blob, _manifest, _boot, normal_fs = sample_package()
    # Replacing a section with its own plaintext must reproduce the container.
    assert packer.build_package(blob, {"normal_fs": normal_fs}) == blob


@openssl_required
def test_untouched_sections_are_copied_and_replacement_roundtrips():
    blob, _manifest, boot, _normal_fs = sample_package()
    new_fs = b"hsqs" + b"\xab" * 124  # different content and size
    out = packer.build_package(blob, {"normal_fs": new_fs})

    sections = {name: pt for _i, name, pt, _m in dec.decrypt_package(out)}
    assert sections["normal_fs"] == new_fs           # replacement round-trips
    assert sections["normal_boot"] == boot           # untouched section intact


@openssl_required
def test_manifest_size_is_updated_for_a_resized_section():
    blob, _manifest, _boot, _normal_fs = sample_package()
    new_fs = b"hsqs" + b"\x11" * 200
    out = packer.build_package(blob, {"normal_fs": new_fs})
    manifest = next(m for _i, _n, _pt, m in dec.decrypt_package(out) if m)
    size = next(s["size"] for s in manifest["sections"] if s["name"] == "normal_fs")
    assert size == len(new_fs)


@openssl_required
def test_manifest_override_sets_release_date():
    blob, _manifest, _boot, normal_fs = sample_package()
    out = packer.build_package(
        blob, {"normal_fs": normal_fs},
        manifest_overrides={"release_date": "2026-12-01-18:00:00"},
    )
    manifest = next(m for _i, _n, _pt, m in dec.decrypt_package(out) if m)
    assert manifest["release_date"] == "2026-12-01-18:00:00"
    assert manifest["product"] == "zj-test"  # other fields preserved


@openssl_required
def test_repacked_container_still_parses_as_records():
    blob, _manifest, _boot, _normal_fs = sample_package()
    out = packer.build_package(blob, {"normal_fs": b"hsqs" + b"\x00" * 300})
    records = list(packer.parse(out))
    assert len(records) == 3
    # every trailer is sha256(header || ciphertext)
    import hashlib
    for off, rid, length, payload, trailer in records:
        header = out[off:off + 8]
        assert hashlib.sha256(header + payload).hexdigest().encode() == trailer


def test_unknown_section_is_refused():
    blob, _manifest, _boot, _normal_fs = sample_package()
    with pytest.raises(ValueError, match="unknown section"):
        packer.build_package(blob, {"nope": b"x"})


def test_manifest_cannot_be_replaced_directly():
    blob, _manifest, _boot, _normal_fs = sample_package()
    with pytest.raises(ValueError, match="manifest is regenerated"):
        packer.build_package(blob, {"manifest": b"{}"})


def test_pkcs7_pads_to_the_block_size():
    assert len(packer.pkcs7(b"")) == 16
    assert len(packer.pkcs7(b"x" * 16)) == 32  # full block adds a full block
    assert packer.pkcs7(b"abc")[-1] == 13
