#!/usr/bin/env bash
# =============================================================================
# EVACTIS SECURE — build the VeraCrypt console binary from verified source.
#
# Target: Jetson Nano (Ubuntu 18.04 / L4T R32.7.x, aarch64). Also works on
# newer Ubuntu/Debian and on x86_64.
#
# What it does:
#   1. Installs build dependencies with apt (unless --no-deps).
#   2. Downloads the pinned VeraCrypt source tarball + detached signature
#      (or uses files given with --source/--sig for offline machines).
#   3. Verifies the PGP signature against the PINNED VeraCrypt signing-key
#      fingerprint. Aborts on any mismatch.
#   4. Builds the console-only binary (NOGUI=1).
#   5. Runs a self-test and, with --install, installs to /usr/local/bin.
#
# It does NOT touch any block device.
#
# Usage:
#   sudo scripts/build-veracrypt.sh [--install] [--no-deps]
#        [--workdir DIR] [--source TARBALL --sig SIGFILE --key KEYFILE]
# =============================================================================
set -euo pipefail

VC_VERSION="1.26.31"
VC_TARBALL="VeraCrypt_${VC_VERSION}_Source.tar.bz2"
VC_URL_BASE="https://github.com/veracrypt/VeraCrypt/releases/download/VeraCrypt_${VC_VERSION}"
VC_KEY_URL="https://www.idrix.fr/VeraCrypt/VeraCrypt_PGP_public_key.asc"
# VeraCrypt Team signing key ("2018 - Supersedes Key ID=0x54DDD393").
VC_KEY_FPR="5069A233D55A0EEB174A5FC3821ACD02680D16DE"
# SHA-256 of the tarball as verified on 2026-12-14 (defence in depth: the
# PGP check is authoritative, this catches a silently swapped re-release).
VC_TARBALL_SHA256="6e9447c63a3a9c6f2b17ae4341caf973ed327bf7c9458b7d0c8f4f7b20a62da2"
# Release date from Common/Tcdefs.h (2026-11-02T00:00:00Z). VeraCrypt's own
# helper that derives this fails on Ubuntu 18.04, so it is pinned here; it
# only affects embedded timestamps (reproducible builds), not the code.
VC_SOURCE_DATE_EPOCH="1793577600"

INSTALL=0
DEPS=1
WORKDIR="${PWD}/build/veracrypt"
SRC=""; SIG=""; KEY=""

while [ $# -gt 0 ]; do
  case "$1" in
    --install) INSTALL=1 ;;
    --no-deps) DEPS=0 ;;
    --workdir) WORKDIR="$2"; shift ;;
    --source)  SRC="$2"; shift ;;
    --sig)     SIG="$2"; shift ;;
    --key)     KEY="$2"; shift ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

log() { printf '[build-veracrypt] %s\n' "$*"; }
die() { printf '[build-veracrypt] ERROR: %s\n' "$*" >&2; exit 1; }

ARCH="$(uname -m)"
log "VeraCrypt ${VC_VERSION}, arch=${ARCH}"

# --- 1. dependencies ----------------------------------------------------------
if [ "$DEPS" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "dependency install needs root (or pass --no-deps)"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  PKGS="build-essential pkg-config libfuse-dev libwxbase3.0-dev libpcsclite-dev gnupg curl ca-certificates bzip2 file"
  # wxBase package name changed after Ubuntu 22.04 (3.0 -> 3.2).
  if ! apt-cache show libwxbase3.0-dev >/dev/null 2>&1; then
    PKGS="${PKGS/libwxbase3.0-dev/libwxgtk3.2-dev}"
  fi
  case "$ARCH" in x86_64|i?86) PKGS="$PKGS yasm" ;; esac
  log "installing: $PKGS"
  # shellcheck disable=SC2086
  apt-get install -y -qq --no-install-recommends $PKGS >/dev/null
fi

mkdir -p "$WORKDIR"
cd "$WORKDIR"

# --- 2. fetch -----------------------------------------------------------------
if [ -z "$SRC" ]; then
  SRC="$WORKDIR/$VC_TARBALL"; SIG="$SRC.sig"; KEY="$WORKDIR/veracrypt-key.asc"
  [ -f "$SRC" ] || curl -fsSL --retry 3 -o "$SRC" "$VC_URL_BASE/$VC_TARBALL"
  [ -f "$SIG" ] || curl -fsSL --retry 3 -o "$SIG" "$VC_URL_BASE/$VC_TARBALL.sig"
  [ -f "$KEY" ] || curl -fsSL --retry 3 -o "$KEY" "$VC_KEY_URL"
fi
for f in "$SRC" "$SIG" "$KEY"; do [ -s "$f" ] || die "missing input file: $f"; done

# --- 3. verify ----------------------------------------------------------------
GNUPGHOME="$(mktemp -d)"; export GNUPGHOME
trap 'rm -rf "$GNUPGHOME"' EXIT
gpg --batch --quiet --import "$KEY" 2>/dev/null || die "cannot import signing key"
gpg --batch --with-colons --fingerprint 2>/dev/null | grep -q "^fpr:::::::::${VC_KEY_FPR}:" \
  || die "imported key does not contain pinned fingerprint ${VC_KEY_FPR}"
STATUS="$(gpg --batch --status-fd 1 --verify "$SIG" "$SRC" 2>/dev/null || true)"
echo "$STATUS" | grep -q "^\[GNUPG:\] VALIDSIG ${VC_KEY_FPR} " \
  || die "PGP signature does not verify against pinned key — refusing to build"
log "PGP signature OK (key ${VC_KEY_FPR})"
echo "${VC_TARBALL_SHA256}  ${SRC}" | sha256sum -c --quiet - \
  || die "tarball SHA-256 differs from the value pinned in this script"
log "SHA-256 OK"

# --- 4. build -----------------------------------------------------------------
rm -rf "$WORKDIR/src-tree"; mkdir -p "$WORKDIR/src-tree"
tar -xjf "$SRC" -C "$WORKDIR/src-tree"
TOP="$(find "$WORKDIR/src-tree" -maxdepth 3 -type f -name Makefile -path '*/src/Makefile' | head -n1)"
[ -n "$TOP" ] || die "src/Makefile not found in tarball"
SRCDIR="$(dirname "$TOP")"
JOBS="$(nproc 2>/dev/null || echo 2)"
# Jetson Nano 2GB/4GB: cap parallelism to avoid OOM during C++ compilation.
MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
if [ "$MEM_MB" -lt 6000 ] && [ "$JOBS" -gt 2 ]; then JOBS=2; fi
log "building in $SRCDIR with -j$JOBS (NOGUI=1)"
SOURCE_DATE_EPOCH="$VC_SOURCE_DATE_EPOCH" make -C "$SRCDIR" NOGUI=1 -j"$JOBS" >"$WORKDIR/build.log" 2>&1 \
  || { tail -n 40 "$WORKDIR/build.log" >&2; die "build failed (full log: $WORKDIR/build.log)"; }

BIN="$SRCDIR/Main/veracrypt"
[ -x "$BIN" ] || die "binary not produced"

# --- 5. self-test -------------------------------------------------------------
"$BIN" --text --version
"$BIN" --text --test >"$WORKDIR/selftest.log" 2>&1 \
  || { cat "$WORKDIR/selftest.log" >&2; die "VeraCrypt self-test failed"; }
log "self-test passed: $(tail -n1 "$WORKDIR/selftest.log")"
file "$BIN" || true
cp "$BIN" "$WORKDIR/veracrypt"

if [ "$INSTALL" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "--install needs root"
  install -m 0755 "$BIN" /usr/local/bin/veracrypt
  log "installed /usr/local/bin/veracrypt"
fi
log "done: $WORKDIR/veracrypt"
