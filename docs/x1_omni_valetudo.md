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
| M3.2 | X1 robot adapter scaffold (so Valetudo starts at all) | Next |
| M3.3 | Build `valetudo-aarch64` from the fork | Ready (after M3.2) |
| M3.4 | Image overlay: binary + boot start + config + cloud neutralise | Not started |
| M3.5 | Flash + Valetudo web UI reachable on the robot | Gated (device write) |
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

So the X1 adapter is a **new non-miio vendor module** (e.g. `ecovacs/`):
an `EcovacsValetudoRobot.js` base on `linuxCapabilities`, a
`DeebotX1OmniValetudoRobot.js` model, and a line in `index.js`. Its transport is
the medusa socket (`/tmp/mds_cmd.sock`) / `mdsctl <target> '<json>'` — start
with read-only status (`sys0` `pid_get`, `rosnode` status) before any movement.

**Valetudo will not start without a matching robot implementation**, so a
minimal X1 class is a prerequisite for even bringing the web UI up on the robot
(hence M3.2 precedes the build/flash).

## Build path (mapped)

`valetudo-aarch64` is produced by the fork's own build: `npm ci` then
`npm run build` (frontend then backend). The backend's `build_aarch64` runs
`pkg --targets node22-linuxstatic-arm64 --compress Brotli … --output
../build/aarch64/valetudo` — a **statically linked** aarch64 binary, which suits
the X1's old glibc / Linux 4.14. Output: `build/aarch64/valetudo`.

## Open questions

1. **Adapter integration depth** — `mdsctl` JSON commands (simplest, reuses the
   vendor stack) vs. the medusa socket / ROS directly (more control, more work).
2. **Cloud neutralisation** (M3.4) — disable the cloud bind vs. redirect the
   hosts — without disturbing local medusa/ROS control.
3. **HA integration** (M3.7) — Valetudo's MQTT interface into Home Assistant,
   consistent with the rest of this project's MQTT setup.

Installing Valetudo on the robot and any movement or other state-changing device
test stays gated on a stable boot and on an explicit approval, each step with the
UART recovery path ready.
