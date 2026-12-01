"""x1_firmware_decrypt.py: key derivation and an AES round trip via openssl.

No vendor firmware: the test encrypts known plaintext with the same derived
key/IV (through openssl) to build a synthetic container, then checks that the
decryptor recovers it and reads the manifest. Skipped if openssl is absent.
"""

import json
import shutil
import struct
import subprocess

import pytest

import x1_firmware_decrypt as dec

openssl_required = pytest.mark.skipif(
    shutil.which("openssl") is None, reason="openssl not installed"
)


def test_key_and_iv_are_16_byte_ascii_and_depend_on_type_and_size():
    key, iv = dec.derive_key_iv(3, 1920)
    assert len(key) == 16 and len(iv) == 16
    assert key.isalnum() and iv.isalnum()  # hex chars, so printable ASCII
    assert dec.derive_key_iv(3, 1920) != dec.derive_key_iv(3, 1921)
    assert dec.derive_key_iv(2, 1920) != dec.derive_key_iv(3, 1920)


def test_key_derivation_matches_the_known_2_3_9_manifest_vector():
    # type 3, size 1920 (0x780) is the 2.3.9 manifest section.
    key, iv = dec.derive_key_iv(3, 1920)
    assert key == b"0352d3031db3c5a3"
    assert iv == b"50b3ac5150d6f680"


def test_strip_pkcs7_removes_only_valid_padding():
    assert dec.strip_pkcs7(b"abc" + b"\x05" * 5) == b"abc"
    assert dec.strip_pkcs7(b"abc\x02\x03") == b"abc\x02\x03"  # not valid padding
    assert dec.strip_pkcs7(b"") == b""


def test_section_type_is_the_top_nibble_of_the_little_endian_id():
    assert dec.section_type("1433") == 3  # 0x3314 >> 12
    assert dec.section_type("a53d") == 3  # 0x3da5 >> 12


def encrypt(plaintext, key, iv):
    padded = plaintext + bytes([16 - len(plaintext) % 16]) * (16 - len(plaintext) % 16)
    return subprocess.run(
        ["openssl", "enc", "-e", "-aes-128-cbc", "-nopad", "-K", key.hex(), "-iv", iv.hex()],
        input=padded,
        capture_output=True,
        check=True,
    ).stdout


def record(record_id, plaintext):
    # The key/IV derivation uses the ciphertext length, so derive against it.
    ct_len = len(plaintext) + (16 - len(plaintext) % 16)
    key, iv = dec.derive_key_iv(dec.section_type(record_id), ct_len)
    ct = encrypt(plaintext, key, iv)
    trailer = b"0" * 64  # the decryptor does not check the trailer
    # 01 01 magic | 2-byte id | 4-byte LE length | ciphertext | trailer
    return b"\x01\x01" + bytes.fromhex(record_id) + struct.pack("<I", len(ct)) + ct + trailer


@openssl_required
def test_decrypt_round_trip_with_manifest_and_named_sections():
    manifest = {
        "product": "zj-test",
        "fw_product": "X_Test",
        "fw_ver": "9.9.9",
        "release_date": "2026-01-01",
        "sections": [{"name": "normal_boot"}, {"name": "normal_fs"}],
    }
    blob = (
        record("0133", json.dumps(manifest).encode())
        + record("1133", b"BOOTIMAGE")
        + record("2133", b"hsqs" + b"\x00" * 40)
    )
    got = list(dec.decrypt_package(blob))
    assert [(i, n) for i, n, _, _ in got] == [
        (0, "manifest"),
        (1, "normal_boot"),
        (2, "normal_fs"),
    ]
    assert json.loads(got[0][2])["fw_ver"] == "9.9.9"
    assert got[1][2] == b"BOOTIMAGE"
    assert got[2][2].startswith(b"hsqs")


@openssl_required
def test_main_list_prints_manifest_and_names(tmp_path, capsys):
    manifest = {
        "product": "zj-test",
        "fw_product": "X_Test",
        "fw_ver": "9.9.9",
        "mcu_ver": "1.2.3",
        "release_date": "2026-01-01",
        "sections": [{"name": "normal_fs"}],
    }
    blob = record("0133", json.dumps(manifest).encode()) + record("1133", b"hsqs")
    path = tmp_path / "fw.bin"
    path.write_bytes(blob)
    assert dec.main([str(path), "--list"]) == 0
    out = capsys.readouterr().out
    assert "X_Test zj-test fw 9.9.9 mcu 1.2.3" in out
    assert "normal_fs" in out


@openssl_required
def test_main_list_tolerates_pre_2_3_manifest_without_fw_product(tmp_path, capsys):
    # Packages up to 1.14.7 ship a manifest with no "fw_product" key.
    manifest = {
        "product": "zj-test",
        "fw_ver": "1.10.9",
        "release_date": "2022-03-24",
        "sections": [{"name": "recovery_fs"}],
    }
    blob = record("0133", json.dumps(manifest).encode()) + record("1133", b"hsqs")
    path = tmp_path / "fw.bin"
    path.write_bytes(blob)
    assert dec.main([str(path), "--list"]) == 0
    out = capsys.readouterr().out
    assert "? zj-test fw 1.10.9 mcu ?" in out
    assert "recovery_fs" in out


def test_main_requires_list_or_output(tmp_path):
    path = tmp_path / "fw.bin"
    path.write_bytes(b"x")
    with pytest.raises(SystemExit):
        dec.main([str(path)])
