"""Build a flashable X1 OMNI OTA image that adds Dropbear SSH to the RootFS.

This takes a **stock** OTA package (from x1_firmware_fetch.py) and produces a
repacked package whose `normal_fs` section is the factory RootFS with Dropbear
baked in and started at boot - every other section is copied byte-for-byte from
the stock package. The result rides the vendor updater unchanged (no signature
gate; see docs/x1_omni_firmware.md and docs/x1_omni_m2.md).

Changes applied to the RootFS (and only these):

  + /usr/sbin/dropbearmulti            static aarch64 binary (0:0, 755)
  + /usr/sbin/dropbear   -> dropbearmulti
  + /usr/sbin/dropbearkey -> dropbearmulti
  + /root/.ssh/authorized_keys         client PUBLIC key (0:0, 600)
  + /etc/rc.d/dropbear.sh              daemon start script (0:0, 755)
  ~ /root, /root/.ssh                  re-owned 0:0 so Dropbear's path check passes
  ~ /etc/shells                        append /bin/sh (root's login shell)
  ~ /etc/rc.conf                       register dropbear.sh in DAEMONS

The private host key is NOT shipped: dropbear.sh generates it on /data on first
boot. The client key baked in is public. Nothing secret enters the image.

The SquashFS is rebuilt inside alpine (squashfs-tools) as root so the factory
ownership (uid 121 / gid 129) is preserved on every untouched file; only the
paths above are changed or added. The build runs entirely offline and writes
outside the repository; it performs NO device write (that is the M2.5 gate).

    python3 -I scripts/x1_build_image.py STOCK.bin \
        --dropbear ~/x1-omni-tools/dropbear/dropbearmulti \
        --authorized-keys ~/x1-omni-tools/dropbear/authorized_keys \
        --out ~/x1-omni-tools/m2.5
"""

import argparse
import hashlib
import json
import os
import pathlib
import datetime
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from x1_firmware_decrypt import decrypt_package  # noqa: E402
from x1_firmware_inspect import parse  # noqa: E402
import x1_firmware_pack as packer  # noqa: E402

ALPINE = os.environ.get("X1_ALPINE_REF", "alpine:3.23")
UBI_STATIC_CAPACITY = 104_882_176  # bytes; must fit the rootfs UBI volume
DEVICE_SCRIPT = pathlib.Path(__file__).resolve().parent / "x1" / "device" / "dropbear.sh"

# The one-line rc.conf registration: insert dropbear.sh before the first
# @-backgrounded late daemon so WLAN daemons have already been started.
RC_CONF_ANCHOR = "@speech_recognition.sh"
RC_CONF_INSERT = "dropbear.sh " + RC_CONF_ANCHOR


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def decrypt_sections(package):
    """Return {name: plaintext} for every section of a stock package."""

    sections = {}
    for _index, name, plaintext, _manifest in decrypt_package(package):
        sections[name] = plaintext
    return sections


def docker_build_rootfs(stock_normal_fs, dropbear_bin, authorized_keys, work):
    """Rebuild the RootFS SquashFS with the Dropbear overlay, in a container.

    Returns the path to the modified image on the host.
    """

    stage = work / "stage"
    stage.mkdir()
    (stage / "normal_fs").write_bytes(stock_normal_fs)
    shutil.copy2(dropbear_bin, stage / "dropbearmulti")
    shutil.copy2(authorized_keys, stage / "authorized_keys")
    shutil.copy2(DEVICE_SCRIPT, stage / "dropbear.sh")

    script = r"""
set -eu
apk add --no-cache squashfs-tools >/dev/null
cd /work
mkdir -p root
# Preserve factory ownership (uid 121 / gid 129) on every untouched path.
unsquashfs -no-progress -d root stage/normal_fs >stage/unsquashfs.log 2>&1

# + Dropbear binary and its argv0 symlinks (new paths, root-owned).
install -D -m 0755 -o 0 -g 0 stage/dropbearmulti root/usr/sbin/dropbearmulti
ln -sf dropbearmulti root/usr/sbin/dropbear
ln -sf dropbearmulti root/usr/sbin/dropbearkey

# + client PUBLIC key in root's homedir; re-own /root and /root/.ssh 0:0 so
#   Dropbear's strict authorized_keys path check passes with no bind-mount.
chown 0:0 root/root
chmod 0755 root/root
install -d -m 0700 -o 0 -g 0 root/root/.ssh
install -m 0600 -o 0 -g 0 stage/authorized_keys root/root/.ssh/authorized_keys

# + daemon start script.
install -m 0755 -o 0 -g 0 stage/dropbear.sh root/etc/rc.d/dropbear.sh

# ~ /bin/sh must be an allowed login shell (factory lists only /bin/bash).
grep -qx '/bin/sh' root/etc/shells || printf '/bin/sh\n' >>root/etc/shells

# ~ register the daemon in rc.conf (idempotent).
if ! grep -q 'dropbear.sh' root/etc/rc.conf; then
  sed -i 's|__ANCHOR__|__INSERT__|' root/etc/rc.conf
fi

mksquashfs root stage/modified_normal_fs \
  -noappend -no-progress -comp gzip -b 131072 >stage/mksquashfs.log 2>&1
"""
    script = script.replace("__ANCHOR__", RC_CONF_ANCHOR).replace(
        "__INSERT__", RC_CONF_INSERT
    )
    subprocess.run(
        [
            "docker", "run", "--rm", "-v", f"{work}:/work", "-w", "/work",
            ALPINE, "sh", "-euc", script,
        ],
        check=True,
    )
    return stage / "modified_normal_fs"


def docker_manifest(image, work, tag):
    """Return {path: (type,mode,uid,gid,size,sha256|symlink target)} for an image."""

    # Emit three files with the path ALWAYS last (no empty middle column to
    # mis-split), then merge in Python. Inputs go through the environment so the
    # shell body - full of find's % tokens - stays literal.
    script = r"""
set -eu
apk add --no-cache squashfs-tools findutils >/dev/null 2>&1
cd /work
rm -rf "tree_$TAG"
unsquashfs -no-progress -d "tree_$TAG" "$IMAGE" >/dev/null 2>&1
cd "tree_$TAG"
find . -printf '%y\t%m\t%U\t%G\t%p\n'           > "/work/meta_$TAG.tsv"
find . -type f -exec sha256sum {} +             > "/work/hash_$TAG.tsv" 2>/dev/null || true
find . -type l -printf '%p\t%l\n'               > "/work/link_$TAG.tsv"
"""
    subprocess.run(
        ["docker", "run", "--rm",
         "-e", f"TAG={tag}", "-e", f"IMAGE={image}",
         "-v", f"{work}:/work", "-w", "/work",
         ALPINE, "sh", "-euc", script],
        check=True,
    )

    hashes = {}
    for line in (work / f"hash_{tag}.tsv").read_text().splitlines():
        if not line.strip():
            continue
        h, _, path = line.partition(" ")  # sha256sum: "<hash> [* ]<path>"
        hashes[path.lstrip(" *")] = h
    links = {}
    for line in (work / f"link_{tag}.tsv").read_text().splitlines():
        path, target = line.split("\t", 1)
        links[path] = target

    manifest = {}
    for line in (work / f"meta_{tag}.tsv").read_text().splitlines():
        if "\t" not in line:
            continue
        ty, mode, uid, gid, path = line.split("\t", 4)
        extra = hashes.get(path) if ty == "f" else links.get(path, "")
        manifest[path] = (ty, mode, uid, gid, extra)
    if len(manifest) < 1000:
        raise RuntimeError(
            f"manifest for {image} has only {len(manifest)} entries - "
            "find -printf likely failed (need GNU findutils)"
        )
    return manifest


def diff_manifests(orig, mod):
    changed, added, removed = [], [], []
    for path in sorted(set(orig) | set(mod)):
        if path not in orig:
            added.append(path)
        elif path not in mod:
            removed.append(path)
        elif orig[path] != mod[path]:
            changed.append(path)
    return changed, added, removed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stock", type=pathlib.Path, help="stock OTA package")
    parser.add_argument("--dropbear", type=pathlib.Path, required=True)
    parser.add_argument("--authorized-keys", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True,
                        help="output directory (outside the repository)")
    parser.add_argument("--port", default="2223")
    parser.add_argument(
        "--release-date",
        default=datetime.datetime.now().strftime("%Y-%m-%d-%H:%M:%S"),
        help="manifest release_date to stamp (must differ from the installed "
             "version, or udisk.sh skips the install); default: now",
    )
    parser.add_argument(
        "--keep-release-date", action="store_true",
        help="do not change release_date (the device will skip a same-version "
             "USB install)",
    )
    args = parser.parse_args(argv)

    for tool in ("docker", "openssl"):
        if not shutil.which(tool):
            parser.error(f"{tool} is required")
    for path in (args.stock, args.dropbear, args.authorized_keys, DEVICE_SCRIPT):
        if not path.exists():
            parser.error(f"missing: {path}")

    args.out.mkdir(parents=True, exist_ok=True)
    package = args.stock.read_bytes()

    print(f"stock package {args.stock.name} ({len(package):,} bytes)")
    sections = decrypt_sections(package)
    stock_rootfs = sections["normal_fs"]
    print(f"  stock normal_fs {len(stock_rootfs):,} bytes sha256 {sha256(stock_rootfs)[:16]}")

    with tempfile.TemporaryDirectory(prefix="x1-img-") as tmp:
        work = pathlib.Path(tmp)
        print("building modified RootFS (docker/alpine squashfs-tools)...")
        modified = docker_build_rootfs(
            stock_rootfs, args.dropbear, args.authorized_keys, work
        )
        new_rootfs = modified.read_bytes()
        print(f"  modified normal_fs {len(new_rootfs):,} bytes sha256 {sha256(new_rootfs)[:16]}")
        if len(new_rootfs) > UBI_STATIC_CAPACITY:
            parser.error(
                f"modified RootFS {len(new_rootfs):,} exceeds UBI capacity "
                f"{UBI_STATIC_CAPACITY:,}"
            )

        print("verifying: only the intended paths changed...")
        (work / "stock_normal_fs").write_bytes(stock_rootfs)
        orig = docker_manifest("stage/normal_fs", work, "orig")
        mod = docker_manifest("stage/modified_normal_fs", work, "mod")
        changed, added, removed = diff_manifests(orig, mod)

        print(f"  changed: {changed}")
        print(f"  added:   {added}")
        print(f"  removed: {removed}")

        expected_changed = {"./etc/rc.conf", "./etc/shells", "./root"}
        expected_added = {
            "./usr/sbin/dropbearmulti", "./usr/sbin/dropbear",
            "./usr/sbin/dropbearkey", "./root/.ssh",
            "./root/.ssh/authorized_keys", "./etc/rc.d/dropbear.sh",
        }
        problems = []
        if set(changed) - expected_changed:
            problems.append(f"unexpected changed: {set(changed) - expected_changed}")
        if set(added) - expected_added:
            problems.append(f"unexpected added: {set(added) - expected_added}")
        if removed:
            problems.append(f"unexpected removed: {removed}")
        if problems:
            for p in problems:
                print(f"  FAIL: {p}", file=sys.stderr)
            return 1
        print("  ok: change set matches exactly")

        print("packing OTA (replace normal_fs, copy all other sections verbatim)...")
        overrides = {} if args.keep_release_date else {"release_date": args.release_date}
        if overrides:
            print(f"  stamping manifest release_date = {args.release_date}")
        new_package = packer.build_package(package, {"normal_fs": new_rootfs}, overrides)
        list(parse(new_package))  # structural self-check

        out_pkg = args.out / (args.stock.stem + "_dropbear.bin")
        out_pkg.write_bytes(new_package)

        # Re-decrypt the packed normal_fs and confirm it round-trips.
        packed_sections = decrypt_sections(new_package)
        roundtrip_ok = packed_sections["normal_fs"] == new_rootfs
        untouched_ok = all(
            packed_sections[name] == sections[name]
            for name in sections if name not in ("normal_fs", "manifest")
        )

        report = {
            "artifact": "X1 OMNI OTA with Dropbear in the RootFS (M2.5 test build, offline, no NAND write)",
            "stock_package": {
                "path": str(args.stock), "bytes": len(package),
                "sha256": sha256(package),
            },
            "output_package": {
                "path": str(out_pkg), "bytes": len(new_package),
                "sha256": sha256(new_package),
            },
            "modified_normal_fs": {
                "stock_bytes": len(stock_rootfs), "stock_sha256": sha256(stock_rootfs),
                "modified_bytes": len(new_rootfs), "modified_sha256": sha256(new_rootfs),
            },
            "ubi_static_volume": {
                "capacity_bytes": UBI_STATIC_CAPACITY,
                "fits": len(new_rootfs) <= UBI_STATIC_CAPACITY,
                "headroom_bytes": UBI_STATIC_CAPACITY - len(new_rootfs),
            },
            "changed_paths": changed,
            "added_paths": added,
            "removed_paths": removed,
            "manifest_release_date": (
                "unchanged" if args.keep_release_date else args.release_date
            ),
            "dropbear_binary_sha256": sha256(args.dropbear.read_bytes()),
            "authorized_keys_sha256": sha256(args.authorized_keys.read_bytes()),
            "verification": {
                "change_set_matches": not problems,
                "normal_fs_roundtrip": roundtrip_ok,
                "other_sections_byte_identical": untouched_ok,
                "nand_write": False,
            },
        }
        (args.out / "build_report.json").write_text(json.dumps(report, indent=2))

    print()
    print(f"OTA package: {out_pkg} ({len(new_package):,} bytes)")
    print(f"sha256 {sha256(new_package)}")
    print(f"report:  {args.out / 'build_report.json'}")
    print(f"roundtrip={roundtrip_ok} other-sections-identical={untouched_ok}")
    return 0 if (roundtrip_ok and untouched_ok and not problems) else 1


if __name__ == "__main__":
    raise SystemExit(main())
