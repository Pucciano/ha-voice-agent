#!/usr/bin/env bash
set -euo pipefail

# Reproducibility build of the static AArch64 Dropbear used on the X1 OMNI.
# This re-creates the binary from the pinned source recipe for PROVENANCE; it
# does NOT deploy and must NOT replace the running, tested binary on the robot
# (push a rebuild deliberately with scripts/x1_push.sh only after review).
#
# Recipe (see docs/x1_omni_m2.md):
#   source  : official Dropbear 2026.94 release tarball (sha256 pinned below)
#   builder : alpine:3.23, platform linux/arm64, in Docker
#   configure: LDFLAGS="-static -no-pie" ./configure --enable-static --disable-zlib
#   build   : make -j2 PROGRAMS="dropbear dropbearkey" MULTI=1
#
# Note: a byte-identical rebuild is not guaranteed (ELF BuildID, debug info and
# timestamps vary); this pins the recipe and records hashes, not bit-identity.
#
#   X1_ALPINE_REF=alpine@sha256:<digest> \
#   X1_BUILD_DEPS="build-base=<ver> zlib-dev=<ver>" \
#     scripts/x1_build_dropbear.sh
#   X1_ALLOW_UNPINNED=1 scripts/x1_build_dropbear.sh   # explicit trial only
#
# Open: the exact digest and package versions of the M2.1 build were not
# recorded at the time, so the pins for a reproducible rebuild still have to be
# chosen and recorded; until then every rebuild is an explicit unpinned trial.

umask 077

VERSION="2026.94"
SRC_SHA256="e098034a843699200c8c977a991fff73159735bf795d5f72ef672c41a6b1ae81"
# Reproducibility requires BOTH a builder image pinned by digest AND every
# toolchain package pinned to an exact version; the build fails closed unless
# both hold. X1_ALLOW_UNPINNED=1 is the only, explicit opt-out (for a
# provenance-free trial build); the defaults below are deliberately unpinned,
# so a plain run is refused until X1_ALPINE_REF and X1_BUILD_DEPS are set, e.g.
#   X1_ALPINE_REF=alpine@sha256:<64 hex>
#   X1_BUILD_DEPS="build-base=<ver> zlib-dev=<ver>"   (from that image's apk
#   index; apk then refuses any other version)
ALPINE_REF="${X1_ALPINE_REF:-alpine:3.23}"
BUILD_DEPS="${X1_BUILD_DEPS:-build-base zlib-dev}"
# The last-recorded good binary (M2.1); printed for comparison, never required.
KNOWN_GOOD_SHA256="678d36e172916779477c0c4a7f9819cc42309a5a0e8f98b5a7d17e2d89d312b3"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${X1_BUILD_DIR:-${REPO_ROOT}/build/dropbear}"
TARBALL="${X1_DROPBEAR_TARBALL:-${OUT_DIR}/dropbear-${VERSION}.tar.bz2}"
URL="https://matt.ucc.asn.au/dropbear/releases/dropbear-${VERSION}.tar.bz2"

# 0. Enforce the pins before touching the network or Docker.
PIN_ERRORS=()
if [[ ! "${ALPINE_REF}" =~ @sha256:[0-9a-f]{64}$ ]]; then
  PIN_ERRORS+=("builder '${ALPINE_REF}' is not pinned by @sha256:<digest>")
fi
read -r -a DEPS <<<"${BUILD_DEPS}"
if [[ ${#DEPS[@]} -eq 0 ]]; then
  PIN_ERRORS+=("X1_BUILD_DEPS is empty")
fi
for dep in ${DEPS[@]+"${DEPS[@]}"}; do
  if [[ ! "${dep}" =~ ^[a-z0-9][a-z0-9+._-]*=[0-9][A-Za-z0-9+._-]*$ ]]; then
    PIN_ERRORS+=("package '${dep}' is not pinned as name=version")
  fi
done
if [[ ${#PIN_ERRORS[@]} -gt 0 ]]; then
  if [[ "${X1_ALLOW_UNPINNED:-0}" == "1" ]]; then
    printf 'warning: unpinned build (X1_ALLOW_UNPINNED=1): %s\n' \
      "${PIN_ERRORS[@]}" >&2
  else
    printf 'refusing an unreproducible build: %s\n' "${PIN_ERRORS[@]}" >&2
    echo "pin X1_ALPINE_REF=alpine@sha256:<digest> and" >&2
    echo "X1_BUILD_DEPS='build-base=<ver> zlib-dev=<ver>'," >&2
    echo "or set X1_ALLOW_UNPINNED=1 for an explicitly unpinned trial." >&2
    exit 1
  fi
fi

command -v docker >/dev/null || { echo "docker is required" >&2; exit 1; }

mkdir -p "${OUT_DIR}"

# 1. Obtain the source tarball and verify its sha256 before use.
if [[ ! -f "${TARBALL}" ]]; then
  echo "Downloading Dropbear ${VERSION} ..." >&2
  curl -fsSL -o "${TARBALL}" "${URL}"
fi
echo "${SRC_SHA256}  ${TARBALL}" | shasum -a 256 -c - \
  || { echo "source tarball sha256 mismatch; refusing to build" >&2; exit 1; }

# 2. Build inside the pinned Alpine arm64 container. The tarball is bind-mounted
#    read-only; only the built binary is copied out. BUILD_DEPS is expanded by
#    the outer shell so pinned versions reach apk.
docker run --rm --platform linux/arm64 \
  -e BUILD_DEPS="${BUILD_DEPS}" \
  -v "${TARBALL}:/src/dropbear.tar.bz2:ro" \
  -v "${OUT_DIR}:/out" \
  "${ALPINE_REF}" sh -eu -c '
    apk add --no-cache ${BUILD_DEPS} >/dev/null
    # Record the toolchain versions actually installed (to pin next time).
    for dep in ${BUILD_DEPS}; do apk info -v "${dep%%=*}" | head -n1; done >&2
    cd /tmp
    tar xjf /src/dropbear.tar.bz2
    cd dropbear-*
    LDFLAGS="-static -no-pie" ./configure --enable-static --disable-zlib
    make -j2 PROGRAMS="dropbear dropbearkey" MULTI=1
    cp dropbearmulti /out/dropbearmulti
  '

# Record the digest actually used so a tag build can be pinned next time.
RESOLVED_DIGEST="$(docker image inspect --format '{{index .RepoDigests 0}}' \
  "${ALPINE_REF}" 2>/dev/null || true)"
[[ -n "${RESOLVED_DIGEST}" ]] && \
  echo "builder digest: ${RESOLVED_DIGEST} (pin this as X1_ALPINE_REF)" >&2

BIN="${OUT_DIR}/dropbearmulti"
echo
echo "Built: ${BIN}"
file "${BIN}" || true
echo "sha256     : $(shasum -a 256 "${BIN}" | cut -d' ' -f1)"
echo "known-good : ${KNOWN_GOOD_SHA256} (M2.1; may differ, see note above)"
echo
echo "This is a provenance rebuild. Do NOT replace the running binary on the"
echo "robot with it unless you have reviewed and decided to; deploy with"
echo "scripts/x1_push.sh --dest /data/local/bin/dropbearmulti --mode 755 ..."
