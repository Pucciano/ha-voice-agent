"""Fetch and verify the Deebot X1 OMNI (ecovacs 1vxt52) OTA firmware packages.

The packages are the vendor's stock firmware, used offline as the reference
for building our own RootFS image with Valetudo (see docs/x1_omni_firmware.md).
They are proprietary and never enter the repository: the default output tree
is ~/x1-omni-backup/ota/x1-omni-firmware (override with --output or
X1_FIRMWARE_DIR), created with 0700/0600 permissions.

Nothing here talks to the robot. The CDN downloads and the optional OTA API
query (--discover) send no device identifiers: the API takes placeholder
serial and MAC values and answers from the firmware version alone.

Every package is accepted only when its size, MD5 (the vendor/robotinfo
reference) and, for catalogued versions, SHA-256 match; a mismatch is moved
to quarantine/. MD5 is a reference checksum, not a vendor signature.

Modes:
  (default)        download the catalogued versions (or --version ...)
  --discover       also query the OTA API for versions not in the catalog
  --metadata-only  write manifest/changelogs only, download nothing
  --verify         re-hash the local tree against the catalog, no network

Requires Python 3.9+ and curl; standard library only.
"""

import argparse
import base64
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

MODEL = "1vxt52"
PLATFORM = "QJ2077"
MODULE = "fw0"
OTA_HOSTS = ("portal-ww.ecouser.net", "portal-eu.ecouser.net")
CDN_HOST = "testenv-ww-ota.oss-accelerate.aliyuncs.com"
CDN_DIRS = ("OTA/T10", "OTA2/zj2102", "OTA2/zj2216")
ROBOTINFO = "https://robotinfo.dev/detail_ecovacs.1vxt52_0.html"

DEFAULT_OTA_DIR = pathlib.Path("~/x1-omni-backup/ota").expanduser()
DEFAULT_OUTPUT = DEFAULT_OTA_DIR / "x1-omni-firmware"
DEFAULT_IMPORT = DEFAULT_OTA_DIR / "ota-research"

# Every catalogued package was downloaded from this CDN path and matched its
# size and the robotinfo MD5 on 2026-11-30; the SHA-256 was computed then.
# Fields: CDN path, size in bytes, MD5, SHA-256.
CATALOG = {
    "1.8.7": (
        "OTA/T10/zj2102-x3-t10_fw-1.8.7.bin",
        131951000,
        "d25b0113eb8b264de071c44ffb87ea68",
        "3e8afc02b23d85647540e05aec516aee1477042cb0118b7f103124625b0ab11e",
    ),
    "1.9.3": (
        "OTA/T10/zj2102-x3-t10_fw-1.9.3.bin",
        137152952,
        "91b48757fc11f86493f4f0129d1ea35d",
        "cd365aa03f93adc0dc1990146d0dfe9a6a53764d76c826369b135fae35a01835",
    ),
    "1.9.4": (
        "OTA/T10/zj2102-x3-t10_fw-1.9.4.bin",
        137177560,
        "597e139f62013ac921b7415a5cc9947e",
        "6fc31421747eef378e9012b4b48fce3de3fbf419a738e72b8bd9e4a1080437c1",
    ),
    "1.9.9": (
        "OTA/T10/zj2102-x3-t10_fw-1.9.9.bin",
        136944136,
        "bfb20a5e3438b2b5886c720ceee3cc22",
        "afff10cc9edb8d461103e7cf613b47faac18a0d855bed6c6014204a24284a016",
    ),
    "1.10.9": (
        "OTA/T10/zj2102-x3-t10_fw-1.10.9.bin",
        147896840,
        "194b72dfb8d4af91367618396ad88205",
        "17c8690cbdab31edd470cb65d99b28906960ebcb16b8d45645c559159faf21fc",
    ),
    "1.13.5": (
        "OTA2/zj2102/zj2102-x3-t10_fw-1.13.5.bin",
        159714296,
        "cebe7bca1476b41ffa5866b56e825946",
        "a3d6db638494c1ad04b8b52d43c6d6d4cafdf6993d6154fa5e0554cb4349a93e",
    ),
    "1.14.7": (
        "OTA2/zj2102/zj2102-x3-t10_fw-1.14.7.bin",
        160096344,
        "2c4a03aa7f351081d1a9c4f578fdc5dc",
        "b9e26e634ff13b743830613aee61a369b8c742ad3ab602035c8d1a0f5c627aa3",
    ),
    "2.3.3": (
        "OTA2/zj2102/zj2102-x3-t10_zj2216_fw-2.3.3.bin",
        155362744,
        "4caffb4b6006338ab5c58a8a8d2a4841",
        "e8684ae0696ee9ba287aaf1f465874b58df1562358bae19d77d75e217ec89ce1",
    ),
    "2.3.9": (
        "OTA2/zj2216/zj2102-x3-t10_zj2216_fw-2.3.9.bin",
        179148216,
        "b799b937f426a3e64fc7d4107a6675c8",
        "fe744852031febc662206c502b9f634e532f6b486f7835645769be7319566338",
    ),
}

# Base versions probed in --discover besides every known version; the API
# answers 404 for these today but they cost two requests each.
DISCOVERY_SEEDS = ("1.0.0", "1.8.6")
DISCOVERY_LIMIT = 50


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def valid_version(version):
    parts = version.split(".") if isinstance(version, str) else []
    return len(parts) == 3 and all(part.isdigit() for part in parts)


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def firmware_filename(version):
    """Vendor file name; the 2.3 line carries the zj2216 board tag."""

    if version_key(version) >= (2, 3, 0):
        return f"zj2102-x3-t10_zj2216_fw-{version}.bin"
    return f"zj2102-x3-t10_fw-{version}.bin"


def https_url(url):
    """Return url upgraded to HTTPS; reject anything else.

    The API advertises http:// CDN links; the CDN serves the same objects
    over HTTPS, and only HTTPS is ever fetched.
    """

    if not isinstance(url, str):
        raise ValueError("URL is not a string")
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError(f"Unsupported URL: {url}")
    return url


def decode_changelog(value):
    """The API sends changelogs base64-encoded; fall back to the raw text."""

    if not value:
        return ""
    try:
        return base64.b64decode(value, validate=True).decode("utf-8")
    except (ValueError, UnicodeError):
        return value


def is_md5(value):
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(c in "0123456789abcdefABCDEF" for c in value)
    )


def new_entry(version, md5, size=None, sha256=None):
    return {
        "version": version,
        "filename": firmware_filename(version),
        "md5": md5.lower(),
        "sha256": sha256,
        "size": size,
        "urls": [],
        "sources": [],
        "force": None,
        "changelog": "",
        "status": "pending",
    }


def add_url(entry, url, source):
    try:
        url = https_url(url)
    except ValueError:
        return
    if not any(item["url"] == url for item in entry["urls"]):
        entry["urls"].append({"url": url, "source": source})


def initial_catalog():
    catalog = {}
    for version, (path, size, md5, sha256) in CATALOG.items():
        entry = new_entry(version, md5, size, sha256)
        entry["sources"].append(ROBOTINFO)
        add_url(entry, f"https://{CDN_HOST}/{path}", "verified_cdn_path")
        catalog[version] = entry
    return catalog


def process_metadata(data, catalog, source, log=print):
    """Merge one OTA API answer into catalog; return its version or None."""

    if not isinstance(data, dict) or not isinstance(data.get(MODULE), dict):
        return None
    fw = data[MODULE]
    version = fw.get("version") or data.get("version")
    md5 = fw.get("checkSum")
    if not valid_version(version):
        return None
    if not is_md5(md5):
        log(f"[WARN] {source}: invalid checksum")
        return None
    md5 = md5.lower()

    entry = catalog.get(version)
    if entry is None:
        entry = catalog[version] = new_entry(version, md5)
    elif entry["md5"] != md5:
        log(f"[WARN] {source}: checksum for {version} conflicts, ignored")
        return None

    size = fw.get("size")
    if isinstance(size, int) and size > 0:
        if entry["size"] not in (None, size):
            log(f"[WARN] {source}: size for {version} conflicts, ignored")
            return None
        entry["size"] = size

    force = fw.get("force", data.get("force"))
    if force is not None:
        entry["force"] = force
    changelog = decode_changelog(fw.get("changeLog", ""))
    if changelog:
        entry["changelog"] = changelog
    if source not in entry["sources"]:
        entry["sources"].append(source)
    for url in [fw.get("url"), *(fw.get("urls") or [])]:
        add_url(entry, url, "ota_api_response")

    log(f"[OTA] {source} -> {version}")
    return version


def import_metadata(directory, catalog, log=print):
    """Merge every saved *.body API answer from directory into catalog."""

    if not directory or not directory.is_dir():
        return
    for path in sorted(directory.glob("*.body")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # 404 bodies are plain text
        process_metadata(data, catalog, path.name, log=log)


def curl(args):
    command = [
        "curl",
        "--silent",
        "--show-error",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--connect-timeout",
        "15",
        *args,
    ]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def ota_url(host, version):
    # sn and mac are deliberately placeholders: no device identity is sent.
    query = urlencode(
        {
            "sn": "x",
            "ver": version,
            "mac": "x",
            "plat": PLATFORM,
            "module": MODULE,
        }
    )
    return (
        f"https://{host}/api/ota/products/wukong/class/{MODEL}"
        f"/firmware/latest.json?{query}"
    )


def query_ota(host, version, metadata_dir, catalog, run=curl, log=print):
    """Ask one OTA host for the update offered to version; record it."""

    prefix = metadata_dir / f"{host}_{version}"
    body = prefix.with_name(prefix.name + ".body")
    headers = prefix.with_name(prefix.name + ".headers")
    result = run(
        [
            "--max-time",
            "60",
            "--dump-header",
            str(headers),
            "--output",
            str(body),
            "--write-out",
            "%{http_code}",
            ota_url(host, version),
        ]
    )
    status = result.stdout.strip()
    log(f"[API] {host:24} {version:8} HTTP {status}")
    event = {
        "timestamp": timestamp(),
        "host": host,
        "base_version": version,
        "http_status": status,
        "curl_exit_code": result.returncode,
        "returned_version": None,
    }
    if result.returncode == 0 and status == "200":
        try:
            data = json.loads(body.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log("[WARN] invalid JSON answer")
        else:
            event["returned_version"] = process_metadata(
                data, catalog, f"{host}:{version}", log=log
            )
    return event


def discover(catalog, metadata_dir, query=query_ota, pause=1.0):
    """Walk the update graph from every known version; return the events."""

    events = []
    queried = set()
    pending = set(catalog) | set(DISCOVERY_SEEDS)
    while pending and len(queried) < DISCOVERY_LIMIT:
        version = min(pending, key=version_key)
        pending.discard(version)
        queried.add(version)
        for host in OTA_HOSTS:
            events.append(query(host, version, metadata_dir, catalog))
            time.sleep(pause)
        pending |= set(catalog) - queried
    write_json(metadata_dir / "queries.json", events)
    return events


def add_fallback_urls(catalog):
    """Try the known CDN directories for versions without a working URL."""

    for entry in catalog.values():
        for directory in CDN_DIRS:
            add_url(
                entry,
                f"https://{CDN_HOST}/{directory}/{entry['filename']}",
                "inferred_cdn_path",
            )


def hashes(path):
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            md5.update(chunk)
            sha256.update(chunk)
    return {
        "size": path.stat().st_size,
        "md5": md5.hexdigest(),
        "sha256": sha256.hexdigest(),
    }


def verify(path, entry):
    """Return (ok, measured) for path against the entry's reference values."""

    measured = hashes(path)
    ok = measured["md5"] == entry["md5"]
    if entry.get("size") is not None:
        ok = ok and measured["size"] == entry["size"]
    if entry.get("sha256"):
        ok = ok and measured["sha256"] == entry["sha256"]
    return ok, measured


def probe_url(url, run=curl):
    result = run(
        [
            "--head",
            "--location",
            "--max-time",
            "30",
            "--output",
            os.devnull,
            "--write-out",
            "%{http_code}",
            url,
        ]
    )
    return result.stdout.strip()


def download_url(url, partial, run=curl):
    base = [
        "--fail",
        "--location",
        "--retry",
        "2",
        "--retry-delay",
        "3",
        "--max-time",
        "3600",
        "--output",
        str(partial),
        "--write-out",
        "%{http_code}",
    ]
    resume = ["--continue-at", "-"] if partial.exists() else []
    result = run([*base, *resume, url])
    if resume and result.returncode in (33, 36):
        # The server refused the range request: start this file over.
        partial.unlink(missing_ok=True)
        result = run([*base, url])
    return result


def quarantine(path, quarantine_dir):
    target = quarantine_dir / f"{path.name}.invalid-{time.time_ns()}"
    path.replace(target)
    return target


def accept(entry, path, destination, measured, url, root):
    if path != destination:
        path.replace(destination)
    entry.update(measured)
    entry["status"] = "verified"
    if url:
        entry["download_url"] = url
    entry["local_file"] = str(destination.relative_to(root))


def acquire(entry, root, probe=probe_url, download=download_url, log=print):
    """Get one verified package into root/firmware; return True on success."""

    firmware_dir = root / "firmware"
    quarantine_dir = root / "quarantine"
    destination = firmware_dir / entry["filename"]
    log(f"\n=== Firmware {entry['version']} ===")

    if destination.exists():
        ok, measured = verify(destination, entry)
        if ok:
            log("[OK] existing file verified")
            accept(entry, destination, destination, measured, None, root)
            return True
        moved = quarantine(destination, quarantine_dir)
        log(f"[WARN] existing file invalid, moved to {moved.name}")

    entry["attempts"] = []
    for candidate in entry["urls"]:
        url = candidate["url"]
        status = probe(url)
        attempt = {
            "timestamp": timestamp(),
            "url": url,
            "source": candidate["source"],
            "head_status": status,
        }
        entry["attempts"].append(attempt)
        log(f"[CHECK] HTTP {status} {url}")
        if status in ("403", "404", "410"):
            continue

        url_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        partial = firmware_dir / f"{destination.name}.{url_id}.part"
        if partial.exists():
            ok, measured = verify(partial, entry)
            if ok:
                log("[OK] completed partial file verified")
                accept(entry, partial, destination, measured, url, root)
                return True
            if entry["size"] and measured["size"] >= entry["size"]:
                # Full length but wrong content: a resume would only 416.
                moved = quarantine(partial, quarantine_dir)
                log(f"[WARN] stale partial file moved to {moved.name}")

        log(f"[DOWNLOAD] {entry['version']}")
        result = download(url, partial)
        attempt["get_status"] = result.stdout.strip()
        attempt["curl_exit_code"] = result.returncode
        if result.returncode != 0 or not partial.exists():
            log(f"[FAIL] curl exit {result.returncode}")
            continue

        ok, measured = verify(partial, entry)
        attempt["integrity"] = measured
        if not ok:
            moved = quarantine(partial, quarantine_dir)
            log(f"[FAIL] size/checksum mismatch, moved to {moved.name}")
            continue
        accept(entry, partial, destination, measured, url, root)
        log(f"[OK] {destination.name} sha256 {measured['sha256']}")
        return True

    entry["status"] = "unavailable"
    log(f"[MISS] no verified download for {entry['version']}")
    return False


def write_json(path, data):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def save_outputs(root, catalog):
    """Write manifest.json, SHA256SUMS and the decoded changelogs."""

    entries = sorted(catalog.values(), key=lambda e: version_key(e["version"]))
    write_json(
        root / "manifest.json",
        {
            "generated_at": timestamp(),
            "model": f"ecovacs.{MODEL}",
            "platform": PLATFORM,
            "module": MODULE,
            "reference": ROBOTINFO,
            "firmware": entries,
        },
    )
    sums = [
        f"{e['sha256']}  firmware/{e['filename']}"
        for e in entries
        if e["status"] == "verified"
    ]
    (root / "SHA256SUMS").write_text(
        "".join(line + "\n" for line in sums), encoding="utf-8"
    )
    for entry in entries:
        if entry["changelog"]:
            (root / "changelogs" / f"{entry['version']}.txt").write_text(
                entry["changelog"] + "\n", encoding="utf-8"
            )


def verify_tree(root, versions, log=print):
    """Offline: re-hash root/firmware against CATALOG; return failures."""

    catalog = initial_catalog()
    failed = []
    for version in versions:
        entry = catalog[version]
        path = root / "firmware" / entry["filename"]
        if not path.exists():
            log(f"{version:8} MISSING   {path.name}")
            failed.append(version)
            continue
        ok, _ = verify(path, entry)
        log(f"{version:8} {'OK' if ok else 'MISMATCH':9} {path.name}")
        if not ok:
            failed.append(version)
    return failed


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="Fetch and verify the X1 OMNI OTA firmware packages."
    )
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=pathlib.Path(
            os.environ.get("X1_FIRMWARE_DIR") or DEFAULT_OUTPUT
        ).expanduser(),
        help="output tree, outside the repository (default: %(default)s)",
    )
    parser.add_argument(
        "--import-metadata",
        type=pathlib.Path,
        default=DEFAULT_IMPORT,
        help="saved OTA API answers (*.body) to merge (default: %(default)s)",
    )
    parser.add_argument(
        "--version",
        action="append",
        help="only this version (repeatable)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--verify",
        action="store_true",
        help="re-hash the local packages against the catalog, no network",
    )
    mode.add_argument(
        "--metadata-only",
        action="store_true",
        help="write manifest and changelogs, download nothing",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help="query the OTA API for versions missing from the catalog",
    )
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="do not try inferred CDN directories",
    )
    args = parser.parse_args(argv)
    if args.version and not all(valid_version(v) for v in args.version):
        parser.error("versions look like 2.3.9")
    if args.verify and args.discover:
        parser.error("--verify works offline; drop --discover")
    return parser, args


def main(argv=None):
    parser, args = parse_args(argv)
    root = args.output.resolve()

    if args.verify:
        versions = args.version or sorted(CATALOG, key=version_key)
        unknown = sorted(set(versions) - set(CATALOG))
        if unknown:
            parser.error("not in the catalog: " + ", ".join(unknown))
        return 1 if verify_tree(root, versions) else 0

    if not shutil.which("curl"):
        parser.error("curl is required")

    os.umask(0o077)
    for name in ("firmware", "metadata", "quarantine", "changelogs"):
        (root / name).mkdir(parents=True, exist_ok=True)

    catalog = initial_catalog()
    import_metadata(args.import_metadata, catalog)
    import_metadata(root / "metadata", catalog)
    if args.discover:
        discover(catalog, root / "metadata")
    if not args.no_fallback:
        add_fallback_urls(catalog)

    selected = args.version or sorted(catalog, key=version_key)
    unknown = sorted(set(selected) - set(catalog))
    if unknown:
        parser.error("unknown versions: " + ", ".join(unknown))

    save_outputs(root, catalog)
    if args.metadata_only:
        print(f"Manifest: {root / 'manifest.json'}")
        return 0

    failed = []
    for version in sorted(set(selected), key=version_key):
        if not acquire(catalog[version], root):
            failed.append(version)
        save_outputs(root, catalog)

    print("\n=== Summary ===")
    for version in sorted(catalog, key=version_key):
        entry = catalog[version]
        print(f"{version:8} {entry['status']:12} {entry['filename']}")
    print(f"\nManifest:  {root / 'manifest.json'}")
    print(f"Checksums: {root / 'SHA256SUMS'}")
    if failed:
        print("Unavailable: " + ", ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
