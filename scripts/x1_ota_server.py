"""Serve a built X1 OMNI OTA package to the robot like the Ecovacs OTA server.

This is the "adopt the vendor workflow" delivery for the full image, which does
not fit on /data (see docs/x1_omni_m2.md): the robot's recovery downloads the
package into /tmp (tmpfs) itself, exactly as it would from the cloud. We stand
in for `portal-ww.ecouser.net` on the isolated hotspot and answer the two
requests the vendor updater makes (reverse-engineered from the on-device
`download_fw_hook_v3.sh`):

  GET /api/ota/products/wukong/class/<model>/firmware/latest.json?ver=..&module=fw0
      -> { "version": <!= installed>, "force": false,
           "fw0": { "size": <bytes>, "checkSum": <md5 hex>, "url": <package url> } }
  GET <fw0.url>
      -> the package bytes

The robot checks `md5sum(package) == fw0.checkSum` and that `version` differs
from the installed one, then runs the normal recovery flash. `wget` is called
with `--no-check-certificate`, so a self-signed cert is fine (auto-generated
here if none is given).

This server only SERVES files; it performs no device write. Pointing the robot
at it (DNS/hosts) and triggering the OTA is the approval-gated M2.5b step
documented in docs/x1_omni_m2.md. Offline; serves on the hotspot only.

    sudo python3 scripts/x1_ota_server.py --host 192.0.2.1 --port 443 \
        --package ~/x1-omni-tools/m2.5/<pkg>_dropbear.bin --version 2.3.9-db1
"""

import argparse
import hashlib
import http.server
import os
import pathlib
import ssl
import subprocess
import sys
import tempfile
import threading

MODULE = "fw0"


def md5_and_size(path):
    h = hashlib.md5()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def self_signed_cert(work):
    cert = work / "ota_cert.pem"
    key = work / "ota_key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(key), "-out", str(cert), "-days", "30",
         "-subj", "/CN=portal-ww.ecouser.net",
         "-addext", "subjectAltName=DNS:portal-ww.ecouser.net,"
                    "DNS:portal.ecouser.net,DNS:portal-eu.ecouser.net"],
        check=True, capture_output=True,
    )
    return cert, key


def build_latest_json(version, size, checksum, url):
    """The exact latest.json the on-device download_fw_hook_v3.sh parses."""

    return (
        "{\n"
        f'  "version": "{version}",\n'
        '  "force": false,\n'
        f'  "{MODULE}": {{\n'
        f'    "size": {size},\n'
        f'    "checkSum": "{checksum}",\n'
        f'    "url": "{url}"\n'
        "  }\n"
        "}\n"
    )


def make_handler(package, served_path, latest_json):
    package = pathlib.Path(package)
    body = latest_json.encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            sys.stderr.write("[ota] %s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, code, ctype, length):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.end_headers()

        def do_HEAD(self):
            self._route(head=True)

        def do_GET(self):
            self._route(head=False)

        def _route(self, head):
            path = self.path.split("?", 1)[0]
            if path.endswith("/firmware/latest.json"):
                self._send(200, "application/json", len(body))
                if not head:
                    self.wfile.write(body)
                return
            if path == served_path:
                size = package.stat().st_size
                self._send(200, "application/octet-stream", size)
                if head:
                    return
                with open(package, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        self.wfile.write(chunk)
                return
            self._send(404, "text/plain", 0)

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--package", type=pathlib.Path,
                        help="OTA package to serve (default: newest in X1_IMAGE_OUT)")
    parser.add_argument("--host", default="192.0.2.1",
                        help="address to bind (the hotspot IP; default is the doc example)")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--url-host", default=None,
                        help="host:port to put in fw0.url (default: --host:--port)")
    parser.add_argument("--version", default=None,
                        help="advertised version; MUST differ from the installed one "
                             "(default: <package fw_ver>-db1)")
    parser.add_argument("--cert", type=pathlib.Path)
    parser.add_argument("--key", type=pathlib.Path)
    parser.add_argument("--print-only", action="store_true",
                        help="print latest.json and exit (no server)")
    args = parser.parse_args(argv)

    if args.package is None:
        out = pathlib.Path(os.environ.get(
            "X1_IMAGE_OUT", str(pathlib.Path.home() / "x1-omni-tools" / "m2.5")))
        cands = sorted(out.glob("*_dropbear.bin"), key=lambda p: p.stat().st_mtime)
        if not cands:
            parser.error(f"no *_dropbear.bin in {out}; build one with 'make x1-image'")
        args.package = cands[-1]
    if not args.package.is_file():
        parser.error(f"package not found: {args.package}")

    checksum, size = md5_and_size(args.package)
    version = args.version or _default_version(args.package)
    url_host = args.url_host or f"{args.host}:{args.port}"
    served_path = f"/fw/{args.package.name}"
    url = f"https://{url_host}{served_path}"

    latest_json = build_latest_json(version, size, checksum, url)

    print(f"package : {args.package} ({size:,} bytes)")
    print(f"md5     : {checksum}")
    print(f"version : {version}  (must differ from the installed fw_ver)")
    print(f"url     : {url}")
    print("latest.json:")
    print(latest_json)
    if args.print_only:
        return 0

    work = pathlib.Path(tempfile.mkdtemp(prefix="x1-ota-"))
    if args.cert and args.key:
        cert, key = args.cert, args.key
    else:
        if not _which("openssl"):
            parser.error("openssl is required to auto-generate a cert")
        cert, key = self_signed_cert(work)
        print(f"self-signed cert: {cert}")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))

    handler = make_handler(args.package, served_path, latest_json)
    httpd = http.server.ThreadingHTTPServer((args.host, args.port), handler)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)

    print(f"\nserving https://{args.host}:{args.port} "
          f"(latest.json at /api/ota/.../firmware/latest.json, package at {served_path})")
    print("point portal-ww.ecouser.net at this host on the hotspot; Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")
    return 0


def _default_version(package):
    # Advertise a version distinct from the package's own fw_ver so the robot's
    # "same version" check passes; the package content is unchanged.
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    try:
        from x1_firmware_decrypt import decrypt_package
        for _i, _n, _pt, manifest in decrypt_package(package.read_bytes()):
            if manifest:
                return f"{manifest.get('fw_ver', '0')}-db1"
            break
    except Exception:
        pass
    return "2.3.9-db1"


def _which(name):
    from shutil import which
    return which(name)


if __name__ == "__main__":
    raise SystemExit(main())
