# Deebot X1 OMNI — Node.js runtime for Valetudo (M3 test report)

Test date: 2026-12-02. Robot: X1 OMNI, firmware 2.3.9, kernel 4.14.74.
Valetudo fork: `Pucciano/Valetudo`, branch `feat/ecovacs-x1-omni` (uncommitted).
Related: [x1_omni_valetudo.md](x1_omni_valetudo.md) (M3 plan).

All on-device tests were **reversible**:
- every file lived in `/tmp`, which is RAM-backed tmpfs;
- each test deleted its files afterwards;
- nothing was written to the RootFS or `/data`;
- no flash, and no movement or settings commands.

Raw logs, the test script, the probes, the patcher and a UI screenshot are
archived locally (outside every repository) in
`~/x1-omni-backup/valetudo-runtime-tests/2026-12-02/`.

## Summary

| Question | Answer |
|---|---|
| Why did Valetudo crash on the X1? | The vendor kernel is built **without `CONFIG_ADVISE_SYSCALLS`**, so every `madvise()` call returns `ENOSYS`. V8 checks `madvise(MADV_DONTNEED)` in `OS::DiscardSystemPages` (`CHECK_EQ(0, ret)`) and aborts: `Fatal error in , line 0 / Check failed: 0 == ret`. |
| Does any stock Node version avoid it? | No. 20, 22, 24 and 26 all abort, both as static pkg base binaries and as official musl builds. |
| Does `--jitless` help? | Only partly. The official musl Node 22.23.2 passes every probe with `--jitless`. Node 24/26 still abort on GC. The static pkg builds abort even with `--jitless`. **Not a viable path for a current Node.** |
| What works? | A **4-byte binary patch** of musl's `madvise()` wrapper in the static binary. It still makes the syscall but returns 0. Patched Node **24.22.3** and **26.13.1** pass every probe without `--jitless`. |
| Does Valetudo run? | **Yes.** The patched fork build (Node **26.13.1-Valetudo**) ran on the X1. It auto-detected `DeebotX1OmniValetudoRobot`, and the web UI and API served correct values. |
| Current Node version? | Yes. The fork's pkg base binary, named `built-v22.17.1-linuxstatic-arm64`, really contains **Node v26.13.1-Valetudo** (upstream commit "Bump to NodeJS v26.13.1"). The patch is version-independent as long as musl's wrapper keeps its shape. |

## Evidence for the root cause

- Kernel config (`/proc/config.gz`): `# CONFIG_ADVISE_SYSCALLS is not set`.
  - Also: `CONFIG_ARM64_VA_BITS=39`, `CONFIG_ARM64_4K_PAGES=y`, `CONFIG_COMPAT=y`.
- Direct probe on the robot (Python 2.7 ctypes, anonymous mmap):
  - `madvise` with `MADV_DONTNEED`, `MADV_FREE` or `MADV_DONTFORK` returns `-1`, errno 38 (`ENOSYS`);
  - `mprotect(PROT_NONE)` returns `0`.
- The V8 source has the same unconditional Linux check in 11.3 (Node 20), 12.4 (Node 22), 13.6 (Node 24) and main. `ENOSYS` is tolerated only in the AIX/Solaris branch.
- Control run: the unpatched Node 24.22.3 static binary aborts on every probe. The same binary with the 4-byte patch passes every probe.

[GrahamKowalski/ecovacs-x1-research](https://github.com/GrahamKowalski/ecovacs-x1-research)
reached the same workaround (`deploy/patch_madvise.py`, MIT) for its Node 18
build. It attributes the crash to missing `MAP_FIXED_NOREPLACE`; the probes
above show the cause is `madvise` returning `ENOSYS`.

## Test matrix (on the robot)

The probes ran as script files, because pkg base binaries treat their first
argument as the entry script:

| Probe | What it checks |
|---|---|
| `version` | starts at all |
| `gc` | heap growth to ~250 MiB, then explicit GC |
| `heap64` | repeated GC in a small heap |
| `net` | TCP server and client |
| `worker` | `worker_threads` |
| `zlib` | deflate and Brotli round trip |
| `jit` | CPU loop through the optimising JIT |
| `idle` | 36 s of idle gaps so V8's memory reducer runs |
| `hostname` | `os.hostname()` |

| Runtime | Flags | Result |
|---|---|---|
| official musl Node 20.20.2 (V8 11.3) | – | abort at start |
| official musl Node 20.20.2 | `--jitless` | prints, then aborts on exit |
| official musl Node 22.23.2 (V8 12.4) | – | abort at start |
| official musl Node 22.23.2 | `--jitless` | **all probes pass** (gc RSS 279 MiB, idle 48 MiB) |
| official musl Node 24.23.0 (V8 13.6) | `--jitless` | starts; net, worker and hostname pass; **gc, heap and idle abort** |
| official musl Node 26.14.0 (V8 14.6) | `--jitless` | as Node 24 |
| pkg static 22.23.5 / 24.22.3 | – and `--jitless` | abort at start |
| fork base `built-v22.17.1` (= 26.13.1-Valetudo) | `--jitless` | abort at start |
| **pkg static 24.22.3, patched** | – | **all probes pass** (gc 41 MiB, idle 40 MiB, jit 2.2 s) |
| **pkg static 26.13.1, patched** | – | **all probes pass** (gc 44 MiB, idle 43 MiB, jit 2.1 s) |
| **fork base 26.13.1-Valetudo, patched** | – | **all probes pass** (gc 141 MiB, idle 86 MiB, jit 2.1 s) |
| pkg static 24.22.3, unpatched (control) | – | abort at start |

`NODE_OPTIONS=--max-old-space-size` has no effect on pkg base binaries. Valetudo bakes `--max-heap-size=64` in through pkg's `--options` instead.

## The patch

musl's `madvise()` in the static binary is an 8-instruction wrapper:

```
stp  x29, x30, [sp, #-16]!
mov  x8, #233          ; __NR_madvise
sxtw x2, w2
mov  x29, sp
svc  #0
bl   __syscall_ret     ; patched to: mov x0, #0   (0xD2800000)
ldp  x29, x30, [sp], #16
ret
```

The patcher (`patch_madvise_enosys.py` in the archive) changes exactly one
instruction. It is strict and idempotent:
- it requires all 8 instruction words to match;
- it refuses unless there is exactly one unpatched site;
- it reports an already patched binary instead of patching it again.

Results:
- pkg-fetch 22.23.5: refused, because its musl wrapper differs (the pattern did not match). This is the intended failure mode.
- Patched: 24.22.3, 26.13.1, and the fork's 26.13.1-Valetudo base. The final Valetudo binary was patched after `pkg`. Each patched binary differs from the original in 4 bytes.

### Risk assessment

The syscall still runs and fails, so discarded pages are **neither released
nor zero-filled**, while V8 believes they were discarded.

In the V8 code read so far (12.4, 13.6):
- zero-initialised memory comes from `OS::DecommitPages`, which uses `mmap(MAP_FIXED)` and is unaffected;
- `kAllocatedPagesCanBeUninitialized` / discard paths treat pages as uninitialised;
- `SetPermissions(kNoAccess)` still applies its `mprotect`.

Expected effect: **higher RSS, not corruption.**

This matches V8's public contract in `include/v8-platform.h`, identical in
12.4, 13.6 and main:
- `PageAllocator::DiscardSystemPages` "should be treated as a hint" and "does not guarantee that the pages will be discarded immediately or at all".
- Only `DecommitPages` promises zero-initialised memory. That path uses `mmap`, which the patch does not touch.
- `RecommitPages` makes no promise about the contents.

A discard that does nothing is therefore within the documented contract.

Not verified:
- Wasm `memory.discard`. Valetudo does not use Wasm.
- The sandbox and pointer-compression paths. These are off in Node by default.
- V8 14.6 in detail.

Observed: Valetudo's RSS stayed flat over the test window.

## Valetudo on the X1 (patched fork build, run from `/tmp`)

Config:
- `embedded: true`, `implementation: auto`, port 8080;
- NTP, updater and network advertisement off;
- started with `trap "" HUP` (busybox has no `nohup`).

| Item | Observed |
|---|---|
| Auto-detection | `Autodetected DeebotX1OmniValetudoRobot` |
| Runtime | `v26.13.1-Valetudo`, `--expose-gc --max-heap-size=64` |
| `/api/v2/robot` | Ecovacs / Deebot X1 OMNI |
| Firmware (`/robot/properties`) | 2.3.9 (from `/etc/fw.manifest`) |
| Battery | 100 %, `charged` (`rosnode getBatteryInfo` over the native socket client) |
| Status | `docked` (IOTtest getters; log: "Ecovacs status methods are available via wifihandler/IOTtest") |
| Identity (`sys0`) | firmware 2.3.9, class `1vxt52` on retry 2 (see below) |
| Hostname | `deboot` |
| Web UI from the Mac | reachable; System Information shows the values above |
| Startup | ~35 s from process start to "Webserver running" |
| Memory | RSS ~74–75 MiB, flat over 3 min; peak 79 MiB; 986 MiB total RAM |
| CPU at idle | about 1 % (4× Cortex-A53) |
| Warnings / errors | none, apart from the first `sys0` attempt |

The first `sys0` request timed out because Valetudo's own startup blocks the
event loop for about 30 s. The 5 s timer then fired before the reply was
processed. The adapter now retries with a growing delay (10 s steps, up to 10
attempts), and the second attempt succeeded.

After the test:
- no Valetudo process and no test files in `/tmp` or `/data`;
- medusa and deebot still running with unchanged PIDs;
- the battery query still answers.

## Consequences and open points

1. **Build:**
   - Add the patch step after `pkg` to the fork's aarch64 build, or patch the pkg base binary once and keep it as a build dependency.
   - Fail the build if the patcher does not find exactly one site.
   - Updating `pkg` from 6.6.0 (fork) to ≥ 6.26 gives pkg-fetch base binaries for Node 24.22.3 and 26.13.1. Upstream's own 26.13.1-Valetudo base already works.
2. **Size:** the Valetudo binary is 34.7 MiB, while the RootFS has only ~20 MiB headroom. This affects M3.4 (`/data` vs. upx vs. freeing space).
3. **Clock:** the robot clock sat in 2011 during the test (no time sync on the isolated LAN), so Valetudo log timestamps are wrong. Valetudo's NTP client was off.
4. **Startup:** ~35 s until the web server runs. Acceptable, but the boot start script needs a generous wait.
5. **Optional cleanup:** a kernel with `ADVISE_SYSCALLS` would remove the need for the patch. It is not needed for M3 and is the riskiest option (boot partition).

## Sources

- V8 `src/base/platform/platform-posix.cc` (branches 11.3, 12.4, 13.6, main): `OS::DiscardSystemPages`, `OS::SetPermissions`, `OS::RecommitPages`, `OS::DecommitPages`.
- [GrahamKowalski/ecovacs-x1-research](https://github.com/GrahamKowalski/ecovacs-x1-research): X1 reverse-engineering notes, `deploy/RUNBOOK.md`, `deploy/patch_madvise.py`.
- [GrahamKowalski/valetudo-ecovacs-x1](https://github.com/GrahamKowalski/valetudo-ecovacs-x1): X1 Valetudo fork (ROS/TCPROS transport, Node 18).
- [monosoul/Ecovacs-Valetudo](https://github.com/monosoul/Ecovacs-Valetudo): Valetudo fork for the T8 AIVI.
- [Home Assistant community thread](https://community.home-assistant.io/t/ecovacs-valetudo-got-my-ecovacs-deebot-x1-fully-local-in-home-assistant/1030619).
- Similar V8 aborts on `madvise` elsewhere: [carrick #1846](https://github.com/carrick-sh/carrick/issues/1846), [hermit #3537](https://github.com/rrnewton/hermit/issues/3537).
