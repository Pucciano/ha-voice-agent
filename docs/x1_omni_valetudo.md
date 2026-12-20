# Deebot X1 OMNI — Milestone 3: Valetudo on the robot

This is **Milestone 3** of taking the X1 OMNI off the Ecovacs cloud: run a local
control layer (Valetudo) on the robot and drive it from Home Assistant, with no
cloud dependency. It builds directly on the proven M2.5 pipeline
([x1_omni_m2.md](x1_omni_m2.md)): `scripts/x1_build_image.py` overlays files onto
the stock RootFS, repacks a vendor OTA (`scripts/x1_firmware_pack.py`), and the
robot installs it through its own recovery updater. M3 carries Valetudo instead
of (or alongside) the M2.5 Dropbear overlay.

Device-specific values (addresses, SSIDs, serials, keys) stay in
`~/.config/aivi/x1.env` and the local handoff, never in this repository.

## Status

| Step | Scope | Status |
|---|---|---|
| M3.0 | Architecture + deployment model + plan (this document) | Done |
| M3.1 | Fork created (`Pucciano/Valetudo`), cloned, build path mapped | Done |
| M3.2 | X1 robot adapter scaffold (so Valetudo starts at all), read-only | Done (fork branch `feat/ecovacs-x1-omni`) |
| M3.3 | Build `valetudo-aarch64` from the fork | Done (local build, see below) |
| M3.4 | Image overlay: binary + boot start + config + cloud neutralise | Not started |
| M3.5 | Flash + Valetudo web UI reachable on the robot | Gated (device write); web UI already verified from `/tmp` with the madvise-patched binary (2026-12-02) |
| M3.6 | Adapter drives the X1 (status → movement) via medusa | Not started |
| M3.7 | Home Assistant integration (MQTT) | Not started |

The fork is at `Pucciano/Valetudo` (parent `Hypfer/Valetudo`, branch `master`),
cloned to `~/Developer/personal/Valetudo`.

## Why the X1 is a custom Valetudo target

Upstream Valetudo supports the Xiaomi-ecosystem robots (Roborock, Dreame,
Viomi) that speak the `miio` protocol. The X1 OMNI is a different platform
entirely — Horizon Sunrise X3 (aarch64), a ROS-based stack, and the Ecovacs
cloud — so there is **no upstream robot implementation for it**. A working
Valetudo on the X1 needs a new robot adapter written against the X1's own local
control surface (below). That adapter work is tracked in a separate Valetudo
fork; **this document covers getting Valetudo onto the robot and wired in, not
writing the adapter.**

## The X1 local control surface (mapped from the stock RootFS)

The vendor app framework is **`medusa`** (daemon) with **`mdsctl`** as its CLI
client. `mdsctl <target> '<json>'` sends a JSON command to a medusa target over
the Unix socket `/tmp/mds_cmd.sock`; underneath, **ROS melodic** (`roscore`,
`/opt/ros/melodic`) drives navigation and the hardware. Targets seen in the
stock scripts:

| Target | Role |
|---|---|
| `rosnode` | movement, cleaning, map — the core robot control |
| `station0` | base station (dock, water, dust) |
| `sys0` | device info (`pid_get` → sn, type, fw, country) |
| `bpu` / `lvision` | AI vision (obstacle/room recognition) |
| `audio0` | voice prompts |
| `linkkit` | Alibaba IoT LinkKit cloud binding |
| `fw` | OTA |
| `DevStatus0`, `time0`, `bumbee`, `mediactl`, `kvsrtc` | status, time, misc, media/RTC |

Other IPC sockets: `/tmp/netmon.sock` (network), `/tmp/wifi_daemon.sock`,
`/tmp/audio_daemon.sock`, `/tmp/awss.sock` (pairing).

So a Valetudo X1 adapter drives the robot by issuing `mdsctl rosnode` /
`station0` JSON commands (or by speaking medusa's socket protocol directly) and
reads status/map from the same channel.

### Wire protocol of `/tmp/mds_cmd.sock`

Reconstructed from the stock `mdsctl` / `libcf.so` (`CFCmdCtlRequest`) by
static analysis; **not yet confirmed on the device**. Requests and replies use
the same frame:

| Bytes | Field |
|---|---|
| 10 | magic `"CFCmd/0.1\0"` |
| 4 | body length, uint32 big-endian |
| N | body |
| 2 | checksum, uint16 big-endian (never validated by the firmware; send 0) |

The request body is `<element>\0<command>\0` (the command is usually a JSON
string). The reply body is the element's reply, usually JSON, sometimes
NUL-terminated. `mdsctl` opens one connection per request and has no timeout;
routing inside medusa is `cmd0` → `b2j` → element (`etc/conf/medusa/deebot_x3.conf`).

### Read-only queries used by the M3.2 adapter

| Query | Reply | Confidence |
|---|---|---|
| `sys0` `{"pid_get":"get_all"}` | `sn`, `fw_arm`, `eco_iot.type`, `country`, `lds_ver`, … **plus cloud credentials** | used by stock scripts |
| `rosnode` `{"todo":"rtctl","cmd":"getBatteryInfo"}` | `battery` (0–100), `inCharging` (0/1) | used by stock `start_ota.sh` |
| `wifihandler` `{"todo":"IOTtest","td":"getCleanInfo_V2"\|"getChargeState"\|"getError"\|"getBattery","cmd":"{}"}` | `{"result":{"header":{…},"body":{"code":0,"msg":…,"data":{…}}}}` (no `ret`) | verified on the device 2026-12-02 |
| `/etc/fw.manifest` (file) | `product` `zj2102-x3-t10`, `fw_ver` | static file |

The `sys0` reply contains the cloud credentials (`eco_iot.password`,
`ali_feiyan_iot.device_secret`, …): the adapter keeps only a whitelist of
fields and never logs the raw reply.

Runtime facts for the binary: glibc **2.23** and libstdc++ 6.0.22 in the
RootFS, so only a fully static Node build runs; `iw` is present.

**Checked on the robot (2026-12-02, read-only over SSH, firmware 2.3.9):**

- `getBatteryInfo` returns `battery`/`inCharging`.
- The `sys0` whitelist fields are present: `fw_arm` 2.3.9, `eco_iot.type` `1vxt52`, a 20-character `sn`. `lds_ver` is absent.
- `/etc/fw.manifest` matches the auto-detection.
- All four IOTtest getters answer with code 0.
- Hostname is `deboot`.
- 986 MiB RAM, about 550 MiB available; `/tmp` is tmpfs with 489 MiB free.

### Node runtime: madvise blocker and the 4-byte patch

The vendor kernel is built **without `CONFIG_ADVISE_SYSCALLS`**, so
`madvise()` returns `ENOSYS`, and V8 aborts at startup with
`Check failed: 0 == ret`. This affects every Node version (20, 22, 24, 26).

It is solved (tested from `/tmp` on 2026-12-02) by a **4-byte patch** of musl's
`madvise()` wrapper in the static binary.

With the patch, the fork build ran on the X1:
- runtime: the fork's pkg base, which is really **Node 26.13.1-Valetudo** despite its `v22.17.1` file name;
- it auto-detected the robot and served the correct values;
- RSS was about 75 MiB.

Full test report, matrix and risk assessment:
[x1_omni_node_runtime.md](x1_omni_node_runtime.md).

## The cloud stack to displace

The robot's cloud control runs through the medusa `ecoSystem` / `linkkit` path
to Ecovacs infrastructure:

- `mq.ecouser.net` — MQTT control channel (the main cloud link)
- `portal.ecouser.net` / `portal-ww.ecouser.net` — portal + OTA API (HTTPS)
- `iotin.ecouser.net` / `iotin-ww.ecouser.net` — IoT ingest
- `lb.ecouser.net` — dispatch / load balancer

Going cloud-free means the robot no longer needs these, and Valetudo takes over
local control. On the isolated development LAN these hosts do not resolve
anyway (WAN isolation, Phase A0 in [x1_omni_isolation.md](x1_omni_isolation.md)).

## Deployment model (reuses the M2.5 pipeline)

The image overlay (same mechanism as the Dropbear M2.5 build) adds, on top of
the stock RootFS:

1. **Valetudo binary** for aarch64 (Valetudo ships as a single self-contained
   binary) under e.g. `/usr/sbin/valetudo`, with its config and state on
   writable `/data` (survives OTA, like the Dropbear host key).
2. **Boot start** — an `/etc/rc.d/valetudo.sh` daemon registered in
   `/etc/rc.conf` `DAEMONS`, same pattern as `dropbear.sh`: starts after the
   stack is up, logs to `/data/log`, and is switch-able (a `/data/local`
   flag / `!` prefix) for development.
3. **Cloud neutralisation** — keep the robot from dialing the Ecovacs cloud
   (do not start `ecoSystem`/`linkkit`'s cloud bind, or point the cloud hosts at
   `127.0.0.1`) so only local control remains. Exact approach is an M3.2
   decision; it must not break the medusa/ROS stack the adapter needs.
4. **Keep Dropbear** from M2.5 for local access during development.

The build then goes through the proven path: `make x1-image` (overlay + repack)
→ local HTTP OTA server (`make x1-ota-server`) → recovery flash
(`/usr/bin/fw_upgrade.sh`), with the 1.10.9 recovery slot as the fallback and
the pf OTA exception already loaded.

## How Valetudo's robot adapters are structured (from the fork)

Robot implementations live in `backend/lib/robots/<vendor>/`, each a vendor
base class plus per-model classes, registered in `backend/lib/robots/index.js`.
Base capability mixins are in `backend/lib/robots/common/`: `miioCapabilities`
(the Xiaomi-ecosystem robots) and **`linuxCapabilities`** (generic Linux
robots). The **`midea`** vendor is the model to follow for the X1: non-miio,
`linuxCapabilities`, a `MideaValetudoRobot.js` base with model subclasses.

**Valetudo will not start without a matching robot implementation**, so a
minimal X1 class is a prerequisite for even bringing the web UI up on the robot
(hence M3.2 precedes the build/flash).

### The M3.2 scaffold (fork branch `feat/ecovacs-x1-omni`)

There is no generic Linux robot base class upstream, so `EcovacsValetudoRobot`
extends `ValetudoRobot` directly (like `MideaValetudoRobot`). Files in
`backend/lib/robots/ecovacs/`:

| File | Role |
|---|---|
| `EcovacsMdsClient.js` | transport: native Unix-socket client with the CFCmd framing (default), or `execFile("mdsctl", …)` as a fallback (`transport: "mdsctl"`) in case the framing analysis is wrong; per-request timeout, requests serialised |
| `EcovacsStateMapper.js` | pure mappers: battery, status (falls back to battery-derived docked/idle when IOTtest is unavailable), identity whitelist |
| `EcovacsValetudoRobot.js` | vendor base: polls state on its own timer (no push from the robot), fetches identity at startup with retries (Valetudo's startup blocks the event loop for ~30 s on the X1), firmware from `/etc/fw.manifest`, `LinuxWifiScanCapability` when embedded |
| `DeebotX1OmniValetudoRobot.js` | model "Deebot X1 OMNI"; auto-detection reads `/etc/fw.manifest` and matches `product == "zj2102-x3-t10"`; expects `eco_iot.type` `1vxt52` (warns otherwise) |

It is **read-only**: no movement, no settings, no clock change. The model is
hidden from the generated docs (`HIDDEN_IMPLEMENTATIONS`).
`implementationSpecificConfig` accepts `socketPath`, `transport`,
`mdsctlPath`, `pollInterval` and `commandTimeout`.

Verified without hardware: unit tests (framing, fragmentation, timeout, mappers,
auto-detection, no secrets in the identity) and a local run against a fake medusa
socket. The web UI shows Ecovacs / Deebot X1 OMNI / firmware, and battery and
status follow the fake robot. Confirming the framing and IOTtest on the real
robot is part of M3.5/M3.6.

## Build path (mapped)

`valetudo-aarch64` is produced by the fork's own build: `npm ci` then
`npm run build` (frontend then backend). The backend's `build_aarch64` runs
`pkg --targets node22-linuxstatic-arm64 --compress Brotli … --output
../build/aarch64/valetudo` — a **statically linked** aarch64 binary, which suits
the X1's old glibc / Linux 4.14. Output: `build/aarch64/valetudo`.

Run CI's order: `npm ci` → `npm run build_openapi_schema` →
`npm run generate_code --workspace=backend` → frontend build → `build_aarch64`.
Without the OpenAPI schema the binary still builds but has no Swagger or
payload validation.

First local build (M3.3, 2026-12-02, branch `feat/ecovacs-x1-omni`): **34.7 MiB**
(36,408,881 B), `ELF 64-bit ARM aarch64, statically linked`.

**This does not fit the RootFS budget.** The rootfs UBI volume has only about
20 MiB headroom ([x1_omni_m2.md](x1_omni_m2.md)). M3.4 has three options:

- put the binary on `/data` (66.7 MiB free) and ship only the rc.d start script in the image;
- try the fork's `upx` step;
- free space in the RootFS.

## Open questions

1. **Adapter integration depth** — M3.2 speaks the medusa socket directly, with
   `mdsctl` as a fallback. Still open: whether status and map need ROS topics
   (`power/Battery`, `task/WorkState`, …; there is no `rospy` on the device, so
   that would need a TCPROS client) or whether the IOTtest getters suffice.
2. **Cloud neutralisation** (M3.4) — disable the cloud bind vs. redirect the
   hosts — without disturbing local medusa/ROS control.
3. **HA integration** (M3.7) — Valetudo's MQTT interface into Home Assistant,
   consistent with the rest of this project's MQTT setup.

Installing Valetudo on the robot and any movement or other state-changing device
test stays gated on a stable boot and on an explicit approval, each step with the
UART recovery path ready.
