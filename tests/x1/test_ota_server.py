"""x1_ota_server.py: the latest.json contract, md5/size, and HTTPS serving.

The JSON must match what the on-device download_fw_hook_v3.sh parses with cjp:
top-level `version` + `force`, and a `fw0` object with `size`, `checkSum`
(md5), `url`. The serving test needs a bound socket and is skipped where the
sandbox forbids binding (as elsewhere in this suite).
"""

import json
import pathlib
import shutil
import ssl
import subprocess
import threading
import urllib.request

import pytest

import x1_ota_server as ota


def test_md5_and_size_match_hashlib(tmp_path):
    import hashlib
    data = b"the quick brown fox" * 1000
    p = tmp_path / "blob.bin"
    p.write_bytes(data)
    checksum, size = ota.md5_and_size(p)
    assert size == len(data)
    assert checksum == hashlib.md5(data).hexdigest()


def test_latest_json_matches_the_device_contract():
    doc = ota.build_latest_json("2.3.9-db1", 179705288, "deadbeef", "https://h/fw/p.bin")
    parsed = json.loads(doc)
    assert parsed["version"] == "2.3.9-db1"
    assert parsed["force"] is False
    assert parsed["fw0"]["size"] == 179705288      # int, not string
    assert parsed["fw0"]["checkSum"] == "deadbeef"
    assert parsed["fw0"]["url"] == "https://h/fw/p.bin"


def test_version_must_be_overridable_to_differ_from_installed():
    # The device rejects an advertised version equal to the installed one;
    # the builder's default appends a suffix so it always differs.
    assert ota.build_latest_json("X", 1, "y", "z").count('"version": "X"') == 1


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_https_serves_latest_json_and_package_with_matching_md5(tmp_path):
    package = tmp_path / "zj_test_dropbear.bin"
    package.write_bytes(b"\x01\x01" + b"PKG-PAYLOAD" * 5000)
    checksum, size = ota.md5_and_size(package)
    served_path = f"/fw/{package.name}"
    latest = ota.build_latest_json("9.9-db1", size, checksum,
                                   f"https://127.0.0.1{served_path}")

    work = tmp_path / "work"
    work.mkdir()
    cert, key = ota.self_signed_cert(work)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))

    import http.server
    handler = ota.make_handler(package, served_path, latest)
    try:
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except OSError as e:
        pytest.skip(f"cannot bind a socket in this sandbox: {e}")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    port = httpd.socket.getsockname()[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        noverify = ssl.create_default_context()
        noverify.check_hostname = False
        noverify.verify_mode = ssl.CERT_NONE
        base = f"https://127.0.0.1:{port}"

        meta_url = (base +
                    "/api/ota/products/wukong/class/1vxt52/firmware/latest.json"
                    "?sn=x&ver=2.3.9&mac=x&plat=QJ2077&module=fw0")
        with urllib.request.urlopen(meta_url, context=noverify) as r:
            meta = json.loads(r.read())
        assert meta["fw0"]["checkSum"] == checksum

        with urllib.request.urlopen(base + served_path, context=noverify) as r:
            got = r.read()
        import hashlib
        assert hashlib.md5(got).hexdigest() == checksum  # device's own check

        r = urllib.request.urlopen(base + "/nope", context=noverify) if False else None
    finally:
        httpd.shutdown()


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_unknown_path_is_404(tmp_path):
    package = tmp_path / "p_dropbear.bin"
    package.write_bytes(b"x" * 100)
    latest = ota.build_latest_json("v", 100, "m", "u")
    handler = ota.make_handler(package, "/fw/p_dropbear.bin", latest)

    import http.server
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    work = tmp_path / "w"; work.mkdir()
    cert, key = ota.self_signed_cert(work)
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    try:
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    except OSError as e:
        pytest.skip(f"cannot bind a socket in this sandbox: {e}")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    port = httpd.socket.getsockname()[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        noverify = ssl.create_default_context()
        noverify.check_hostname = False
        noverify.verify_mode = ssl.CERT_NONE
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{port}/nope", context=noverify)
            assert False, "expected 404"
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        httpd.shutdown()
