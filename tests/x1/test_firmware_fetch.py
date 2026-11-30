"""x1_firmware_fetch.py: catalog, OTA answer parsing, verification, acquisition.

No network: curl is replaced by fakes that record their arguments and write
small local payloads, so the tests exercise the verify/quarantine/manifest
logic without downloading vendor firmware.
"""

import base64
import hashlib
import json
import subprocess

import pytest

import x1_firmware_fetch as fw

PAYLOAD = b"not really firmware\n" * 64


def entry_for(payload, version="9.9.9", sha256=True):
    entry = fw.new_entry(
        version,
        hashlib.md5(payload).hexdigest(),
        size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest() if sha256 else None,
    )
    fw.add_url(entry, "https://cdn.example/a.bin", "test")
    return entry


def make_root(tmp_path):
    root = tmp_path / "out"
    for name in ("firmware", "metadata", "quarantine", "changelogs"):
        (root / name).mkdir(parents=True)
    return root


def completed(stdout="200", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


def ota_answer(version, md5, size=1234, changelog="Fixes", url=None):
    return {
        "version": version,
        "name": "wukong",
        "force": False,
        "fw0": {
            "force": True,
            "version": version,
            "size": size,
            "checkSum": md5,
            "changeLog": base64.b64encode(changelog.encode()).decode(),
            "url": url or f"http://{fw.CDN_HOST}/OTA/T10/x-{version}.bin",
            "urls": [url or f"http://{fw.CDN_HOST}/OTA/T10/x-{version}.bin"],
        },
    }


def quiet(*_args, **_kwargs):
    pass


# --- catalog -------------------------------------------------------------


def test_catalog_is_consistent():
    for version, (path, size, md5, sha256) in fw.CATALOG.items():
        assert fw.valid_version(version)
        assert path.endswith("/" + fw.firmware_filename(version))
        assert path.rsplit("/", 1)[0] in fw.CDN_DIRS
        assert size > 100 * 1024 * 1024
        assert fw.is_md5(md5) and md5 == md5.lower()
        assert len(sha256) == 64 and int(sha256, 16) >= 0


def test_catalog_entries_use_https_verified_paths():
    catalog = fw.initial_catalog()
    assert set(catalog) == set(fw.CATALOG)
    for entry in catalog.values():
        assert entry["urls"][0]["url"].startswith(f"https://{fw.CDN_HOST}/")
        assert entry["urls"][0]["source"] == "verified_cdn_path"
        assert entry["sha256"]


def test_filename_switches_to_zj2216_for_the_2_3_line():
    assert fw.firmware_filename("1.14.7") == "zj2102-x3-t10_fw-1.14.7.bin"
    assert (
        fw.firmware_filename("2.3.9") == "zj2102-x3-t10_zj2216_fw-2.3.9.bin"
    )


@pytest.mark.parametrize("version", ["2.3", "2.3.x", "", None, "1.2.3.4"])
def test_invalid_versions(version):
    assert not fw.valid_version(version)


# --- URLs and the API ----------------------------------------------------


def test_http_is_upgraded_and_other_schemes_rejected():
    assert fw.https_url("http://h.example/a") == "https://h.example/a"
    for bad in ("ftp://h/a", "file:///etc/passwd", "https://u:p@h/a", None):
        with pytest.raises(ValueError):
            fw.https_url(bad)


def test_ota_query_sends_no_device_identity():
    url = fw.ota_url("portal-ww.ecouser.net", "2.3.9")
    assert url.startswith("https://portal-ww.ecouser.net/api/ota/")
    assert "sn=x&" in url and "mac=x&" in url and "ver=2.3.9" in url


def test_changelog_decoding_falls_back_to_raw_text():
    encoded = base64.b64encode("Neu: Ecken".encode()).decode()
    assert fw.decode_changelog(encoded) == "Neu: Ecken"
    assert fw.decode_changelog("plain text!") == "plain text!"
    assert fw.decode_changelog("") == ""


def test_api_answer_adds_a_new_version():
    catalog = {}
    md5 = "a" * 32
    version = fw.process_metadata(
        ota_answer("3.0.1", md5), catalog, "test", log=quiet
    )
    assert version == "3.0.1"
    entry = catalog["3.0.1"]
    assert entry["md5"] == md5 and entry["size"] == 1234
    assert entry["force"] is True and entry["changelog"] == "Fixes"
    assert entry["urls"] == [
        {
            "url": f"https://{fw.CDN_HOST}/OTA/T10/x-3.0.1.bin",
            "source": "ota_api_response",
        }
    ]


def test_api_answer_with_conflicting_checksum_is_ignored():
    catalog = fw.initial_catalog()
    before = json.dumps(catalog["2.3.9"], sort_keys=True)
    result = fw.process_metadata(
        ota_answer("2.3.9", "b" * 32, size=179148216), catalog, "t", log=quiet
    )
    assert result is None
    assert json.dumps(catalog["2.3.9"], sort_keys=True) == before


def test_api_answer_enriches_a_catalogued_version():
    catalog = fw.initial_catalog()
    path, size, md5, _ = fw.CATALOG["2.3.9"]
    fw.process_metadata(
        ota_answer("2.3.9", md5.upper(), size=size, changelog="New"),
        catalog,
        "portal-ww.ecouser.net_1.14.7.body",
        log=quiet,
    )
    entry = catalog["2.3.9"]
    assert entry["changelog"] == "New" and entry["force"] is True
    assert "portal-ww.ecouser.net_1.14.7.body" in entry["sources"]


def test_empty_changelog_does_not_erase_a_known_one():
    catalog = {}
    fw.process_metadata(ota_answer("3.0.1", "a" * 32), catalog, "1", log=quiet)
    fw.process_metadata(
        ota_answer("3.0.1", "a" * 32, changelog=""), catalog, "2", log=quiet
    )
    assert catalog["3.0.1"]["changelog"] == "Fixes"


@pytest.mark.parametrize(
    "data",
    [
        None,
        "Not Found",
        {"fw0": "x"},
        {"fw0": {"version": "1.2", "checkSum": "a" * 32}},
        {"fw0": {"version": "1.2.3", "checkSum": "nothex"}},
    ],
)
def test_malformed_answers_are_skipped(data):
    catalog = {}
    assert fw.process_metadata(data, catalog, "t", log=quiet) is None
    assert catalog == {}


def test_import_metadata_reads_saved_bodies(tmp_path):
    (tmp_path / "h_1.0.0.body").write_text("Not Found")
    (tmp_path / "h_2.0.0.body").write_text(
        json.dumps(ota_answer("3.0.1", "c" * 32))
    )
    catalog = {}
    fw.import_metadata(tmp_path, catalog, log=quiet)
    assert list(catalog) == ["3.0.1"]
    assert catalog["3.0.1"]["sources"] == ["h_2.0.0.body"]


def test_discover_follows_the_update_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(fw.time, "sleep", quiet)
    graph = {"1.0.0": "1.1.0", "1.1.0": "1.2.0"}
    asked = []

    def query(host, version, _metadata_dir, catalog):
        asked.append((host, version))
        nxt = graph.get(version)
        if nxt:
            catalog.setdefault(nxt, fw.new_entry(nxt, "d" * 32))
        return {"host": host, "base_version": version, "returned": nxt}

    catalog = {}
    events = fw.discover(catalog, tmp_path, query=query, pause=0)
    versions = [v for host, v in asked if host == fw.OTA_HOSTS[0]]
    assert versions == ["1.0.0", "1.1.0", "1.2.0", "1.8.6"]
    assert len(events) == 2 * len(versions)
    saved = json.loads((tmp_path / "queries.json").read_text())
    assert saved == events


def test_fallback_urls_cover_every_cdn_directory():
    catalog = fw.initial_catalog()
    fw.add_fallback_urls(catalog)
    urls = [u["url"] for u in catalog["2.3.3"]["urls"]]
    assert len(urls) == len(set(urls)) == len(fw.CDN_DIRS)


# --- verification and acquisition ----------------------------------------


def test_verify_checks_md5_size_and_sha256(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(PAYLOAD)
    entry = entry_for(PAYLOAD)
    assert fw.verify(path, entry)[0]
    assert not fw.verify(path, {**entry, "size": len(PAYLOAD) + 1})[0]
    assert not fw.verify(path, {**entry, "sha256": "0" * 64})[0]
    assert not fw.verify(path, {**entry, "md5": "0" * 32})[0]


def fake_download(payload, calls=None):
    def download(url, partial):
        if calls is not None:
            calls.append((url, partial.exists()))
        partial.write_bytes(payload)
        return completed()

    return download


def test_acquire_downloads_verifies_and_records(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    ok = fw.acquire(
        entry,
        root,
        probe=lambda url: "200",
        download=fake_download(PAYLOAD),
        log=quiet,
    )
    assert ok and entry["status"] == "verified"
    assert (root / "firmware" / entry["filename"]).read_bytes() == PAYLOAD
    assert entry["local_file"] == f"firmware/{entry['filename']}"
    assert entry["download_url"] == "https://cdn.example/a.bin"
    assert not list((root / "firmware").glob("*.part"))


def test_acquire_quarantines_a_mismatch_and_tries_the_next_url(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    fw.add_url(entry, "https://cdn.example/b.bin", "test")
    payloads = iter([b"tampered", PAYLOAD])

    def download(_url, partial):
        partial.write_bytes(next(payloads))
        return completed()

    ok = fw.acquire(
        entry, root, probe=lambda url: "200", download=download, log=quiet
    )
    assert ok and entry["download_url"] == "https://cdn.example/b.bin"
    assert len(list((root / "quarantine").iterdir())) == 1
    assert entry["attempts"][0]["integrity"]["size"] == len(b"tampered")


def test_acquire_skips_missing_objects(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    calls = []
    ok = fw.acquire(
        entry,
        root,
        probe=lambda url: "404",
        download=fake_download(PAYLOAD, calls),
        log=quiet,
    )
    assert not ok and entry["status"] == "unavailable" and calls == []


def test_acquire_keeps_a_verified_file_without_network(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    (root / "firmware" / entry["filename"]).write_bytes(PAYLOAD)

    def forbidden(*_args):
        raise AssertionError("network used")

    assert fw.acquire(entry, root, probe=forbidden, download=forbidden, log=quiet)
    assert entry["status"] == "verified" and "download_url" not in entry


def test_acquire_replaces_a_corrupt_existing_file(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    (root / "firmware" / entry["filename"]).write_bytes(b"corrupt")
    assert fw.acquire(
        entry,
        root,
        probe=lambda url: "200",
        download=fake_download(PAYLOAD),
        log=quiet,
    )
    assert (root / "firmware" / entry["filename"]).read_bytes() == PAYLOAD
    quarantined = list((root / "quarantine").iterdir())
    assert [p.read_bytes() for p in quarantined] == [b"corrupt"]


def test_acquire_drops_a_full_length_bad_partial_before_resuming(tmp_path):
    root = make_root(tmp_path)
    entry = entry_for(PAYLOAD)
    url_id = hashlib.sha256(b"https://cdn.example/a.bin").hexdigest()[:12]
    partial = root / "firmware" / f"{entry['filename']}.{url_id}.part"
    partial.write_bytes(b"x" * len(PAYLOAD))
    calls = []
    assert fw.acquire(
        entry,
        root,
        probe=lambda url: "200",
        download=fake_download(PAYLOAD, calls),
        log=quiet,
    )
    # The stale partial was gone before the download, so no resume happened.
    assert calls == [("https://cdn.example/a.bin", False)]


def test_download_restarts_when_resume_is_refused(tmp_path):
    partial = tmp_path / "f.part"
    partial.write_bytes(b"half")
    seen = []

    def run(args):
        seen.append(args)
        return completed(returncode=33 if len(seen) == 1 else 0)

    result = fw.download_url("https://cdn.example/a.bin", partial, run=run)
    assert result.returncode == 0
    assert "--continue-at" in seen[0] and "--continue-at" not in seen[1]
    assert not partial.exists()


def test_curl_is_pinned_to_https(monkeypatch):
    captured = {}

    def run(command, **_kwargs):
        captured["command"] = command
        return completed()

    monkeypatch.setattr(fw.subprocess, "run", run)
    fw.curl(["https://cdn.example/a.bin"])
    command = captured["command"]
    assert command[command.index("--proto") + 1] == "=https"
    assert command[command.index("--proto-redir") + 1] == "=https"


# --- outputs and CLI -----------------------------------------------------


def test_save_outputs_lists_only_verified_packages(tmp_path):
    root = make_root(tmp_path)
    good = entry_for(PAYLOAD, "1.0.0")
    good.update(status="verified", changelog="Neu")
    bad = entry_for(b"other", "2.0.0")
    bad["status"] = "unavailable"
    fw.save_outputs(root, {"2.0.0": bad, "1.0.0": good})
    sums = (root / "SHA256SUMS").read_text().splitlines()
    assert sums == [f"{good['sha256']}  firmware/{good['filename']}"]
    manifest = json.loads((root / "manifest.json").read_text())
    assert [e["version"] for e in manifest["firmware"]] == ["1.0.0", "2.0.0"]
    assert (root / "changelogs" / "1.0.0.txt").read_text() == "Neu\n"


def test_verify_mode_is_offline_and_reports_missing(tmp_path, capsys):
    rc = fw.main(["--output", str(tmp_path), "--verify", "--version", "2.3.9"])
    assert rc == 1
    assert "MISSING" in capsys.readouterr().out


def test_verify_mode_detects_a_mismatch(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(
        fw.CATALOG,
        "2.3.9",
        (
            fw.CATALOG["2.3.9"][0],
            len(PAYLOAD),
            hashlib.md5(PAYLOAD).hexdigest(),
            hashlib.sha256(PAYLOAD).hexdigest(),
        ),
    )
    target = tmp_path / "firmware" / fw.firmware_filename("2.3.9")
    target.parent.mkdir()
    target.write_bytes(PAYLOAD)
    assert fw.main(["--output", str(tmp_path), "--verify"]) == 1
    out = capsys.readouterr().out
    assert "2.3.9    OK" in out and "1.8.7    MISSING" in out


def test_cli_rejects_bad_combinations(tmp_path):
    with pytest.raises(SystemExit):
        fw.main(["--output", str(tmp_path), "--verify", "--discover"])
    with pytest.raises(SystemExit):
        fw.main(["--output", str(tmp_path), "--version", "latest"])
    with pytest.raises(SystemExit):
        fw.main(["--output", str(tmp_path), "--verify", "--version", "0.0.1"])


def test_output_defaults_outside_the_repository(monkeypatch):
    monkeypatch.delenv("X1_FIRMWARE_DIR", raising=False)
    _, args = fw.parse_args([])
    repo = fw.pathlib.Path(__file__).resolve().parents[2]
    assert repo not in args.output.resolve().parents
    monkeypatch.setenv("X1_FIRMWARE_DIR", "/tmp/x1fw")
    _, args = fw.parse_args([])
    assert str(args.output) == "/tmp/x1fw"
