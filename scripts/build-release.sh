#!/usr/bin/env bash
# =============================================================================
# Build the EVACTIS Secure release files into release/<version>/:
#
#   EvactisUnlocker-<v>-setup.exe        Windows installer (per-user, no admin)
#   EvactisUnlocker-<v>-win-x64.zip      the same app, portable
#   evactis-station_<v>_arm64.deb        Jetson package, installs offline
#   Evactis-Secure-Setup-Guide.pdf
#   SHA256SUMS
#
#   VERACRYPT_ARM64=/path/to/veracrypt VERACRYPT_LICENSE=/path/to/License.txt \
#     scripts/build-release.sh [--windows-only | --linux-only]
#
# VERACRYPT_ARM64 must be the aarch64 binary built by scripts/build-veracrypt.sh
# (PGP-verified source, pinned SOURCE_DATE_EPOCH) on Ubuntu 18.04 arm64, and
# VERACRYPT_LICENSE the License.txt from that source tree.
#
# Needs: Microsoft's .NET 8 SDK with Windows Desktop targets (DOTNET), makensis,
# dpkg-deb, python3 with pip (downloads the pinned wheels), node + playwright
# (installer images). Optional code signing: EVACTIS_SIGN_PFX and
# EVACTIS_SIGN_PASS_FILE sign the Windows binaries and installer with
# osslsigncode (timestamp server EVACTIS_SIGN_TSA, default DigiCert's; empty
# for none). Without them the Windows files are UNSIGNED.
# =============================================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(cat "$HERE/VERSION")"
DO_WIN=1; DO_LINUX=1
case "${1:-}" in
  --windows-only) DO_LINUX=0 ;;
  --linux-only) DO_WIN=0 ;;
  "") ;;
  *) echo "unknown option $1" >&2; exit 2 ;;
esac
OUT="$HERE/release/$VERSION"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/evactis-release.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
log() { printf '[release] %s\n' "$*"; }
die() { printf '[release] ERROR: %s\n' "$*" >&2; exit 1; }
mkdir -p "$OUT"

grep -q "<Version>$VERSION</Version>" "$HERE/windows/Directory.Build.props" \
  || die "VERSION ($VERSION) and windows/Directory.Build.props disagree"

sign() {   # sign <file>: Authenticode, if a certificate was provided
  [ -n "${EVACTIS_SIGN_PFX:-}" ] || return 0
  command -v osslsigncode >/dev/null || die "EVACTIS_SIGN_PFX set but osslsigncode is missing"
  local tsa=()
  [ -n "${EVACTIS_SIGN_TSA-http://timestamp.digicert.com}" ] && tsa=(-t "${EVACTIS_SIGN_TSA-http://timestamp.digicert.com}")
  osslsigncode sign -pkcs12 "$EVACTIS_SIGN_PFX" -readpass "$EVACTIS_SIGN_PASS_FILE" \
    -n "EVACTIS Unlocker" -h sha256 "${tsa[@]}" -in "$1" -out "$1.signed" >/dev/null
  mv "$1.signed" "$1"
}

# ------------------------------------------------------------------ Windows
if [ "$DO_WIN" -eq 1 ]; then
  DOTNET="${DOTNET:-dotnet}"
  PUB="$WORK/publish"
  log "publishing EVACTIS Unlocker $VERSION"
  "$DOTNET" publish "$HERE/windows/src/EvactisUnlocker" -c Release -r win-x64 --self-contained false \
    -o "$PUB" -p:DebugType=none -nologo -v quiet >/dev/null
  for f in "$PUB/EvactisUnlocker.exe" "$PUB"/Evactis*.dll; do sign "$f"; done
  log "installer images"
  NODE_PATH="$(npm root -g)" node "$HERE/windows/installer/make-bitmaps.js" "$WORK"
  python3 - "$WORK" "$HERE/windows/installer" <<'PY'
import sys
from PIL import Image
for n in ("welcome", "header"):
    Image.open("%s/%s.png" % (sys.argv[1], n)).convert("RGB").save("%s/%s.bmp" % (sys.argv[2], n))
PY
  SETUP="$OUT/EvactisUnlocker-$VERSION-setup.exe"
  makensis -V2 -DVERSION="$VERSION" -DPUBLISH="$PUB" -DOUTFILE="$SETUP" "$HERE/windows/installer/EvactisUnlocker.nsi"
  sign "$SETUP"
  (cd "$PUB" && rm -f "$OUT/EvactisUnlocker-$VERSION-win-x64.zip" && \
   python3 -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', '.')" "$OUT/EvactisUnlocker-$VERSION-win-x64")
fi

# -------------------------------------------------------------------- Linux
if [ "$DO_LINUX" -eq 1 ]; then
  : "${VERACRYPT_ARM64:?set VERACRYPT_ARM64 to the aarch64 VeraCrypt built by scripts/build-veracrypt.sh}"
  : "${VERACRYPT_LICENSE:?set VERACRYPT_LICENSE to License.txt from the VeraCrypt source}"
  file "$VERACRYPT_ARM64" | grep -q "ARM aarch64" || die "$VERACRYPT_ARM64 is not an aarch64 binary"
  ROOT="$WORK/deb"
  APP="$ROOT/usr/share/evactis-station"
  V="$APP/vendor"
  log "staging evactis-station $VERSION (arm64)"
  install -d "$APP/jetson/engine" "$APP/jetson/station" "$APP/scripts" "$V/wheels" \
    "$ROOT/usr/sbin" "$ROOT/usr/share/doc/evactis-station" "$ROOT/DEBIAN"
  cp -r "$HERE/jetson/engine/evactis_engine" "$APP/jetson/engine/"
  cp -r "$HERE/jetson/station/evactis_station" "$APP/jetson/station/"
  cp "$HERE/jetson/station/requirements-api.txt" "$APP/jetson/station/"
  cp -r "$HERE/deployment" "$APP/"
  cp "$HERE/scripts/build-veracrypt.sh" "$HERE/scripts/jetson-inspect.sh" "$APP/scripts/"
  find "$APP" -name __pycache__ -prune -exec rm -rf {} +

  log "bundling VeraCrypt and the API's wheels"
  install -m 0755 "$VERACRYPT_ARM64" "$V/veracrypt"
  echo aarch64 > "$V/veracrypt.arch"
  cp "$VERACRYPT_LICENSE" "$V/VERACRYPT-LICENSE.txt"
  {
    echo "VeraCrypt $(sed -n 's/^VC_VERSION="\(.*\)"/\1/p' "$HERE/scripts/build-veracrypt.sh") for aarch64, built by scripts/build-veracrypt.sh"
    echo "on Ubuntu 18.04 arm64 from the official source tarball:"
    echo "  source SHA-256:     $(sed -n 's/^VC_TARBALL_SHA256="\(.*\)"/\1/p' "$HERE/scripts/build-veracrypt.sh")"
    echo "  PGP key:            $(sed -n 's/^VC_KEY_FPR="\(.*\)"/\1/p' "$HERE/scripts/build-veracrypt.sh") (VeraCrypt Team)"
    echo "  SOURCE_DATE_EPOCH:  $(sed -n 's/^VC_SOURCE_DATE_EPOCH="\(.*\)"/\1/p' "$HERE/scripts/build-veracrypt.sh")"
    echo "  binary SHA-256:     $(sha256sum "$V/veracrypt" | cut -d' ' -f1)"
    echo "Unmodified. Licensed under the terms in VERACRYPT-LICENSE.txt."
  } > "$V/VERACRYPT-BUILD.txt"
  # Exactly the pinned set, no resolution: pip cannot misjudge Python-version
  # markers for another platform this way.
  python3 -m pip download -q --no-deps --only-binary=:all: --dest "$V/wheels" \
    --platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64 \
    --python-version 3.8 --implementation cp --abi cp38 \
    -r "$HERE/jetson/station/requirements-api.txt" "pip==25.0.1"
  python3 - "$HERE/jetson/station/requirements-api.txt" "$V/wheels" "$V/requirements.lock" <<'PY'
import hashlib, os, re, sys
req, wheels, out = sys.argv[1:]
pins = [l.split("#")[0].strip() for l in open(req)]
pins = [p for p in pins if p]
files = {}
for f in os.listdir(wheels):
    name = re.sub(r"[-_.]+", "-", f.split("-")[0]).lower()
    files[name] = f
lines = []
for p in pins:
    name, ver = p.split("==")
    f = files.get(re.sub(r"[-_.]+", "-", name).lower())
    if not f or ("-%s-" % ver) not in f:
        sys.exit("no wheel for %s" % p)
    h = hashlib.sha256(open(os.path.join(wheels, f), "rb").read()).hexdigest()
    lines.append("%s --hash=sha256:%s" % (p, h))
open(out, "w").write("# Generated by scripts/build-release.sh from requirements-api.txt\n" + "\n".join(lines) + "\n")
PY
  (cd "$V" && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)

  install -m 0755 "$HERE/packaging/debian/evactis-station-setup" "$ROOT/usr/sbin/"
  for s in postinst prerm postrm; do install -m 0755 "$HERE/packaging/debian/$s" "$ROOT/DEBIAN/"; done
  D="$ROOT/usr/share/doc/evactis-station"
  cp "$HERE/docs/installation.md" "$HERE/docs/user-guide.md" "$HERE/docs/recovery.md" "$HERE/SECURITY.md" \
     "$HERE/docs/setup/Evactis-Secure-Setup-Guide.pdf" "$D/"
  {
    echo "EVACTIS Secure Station $VERSION"
    echo
    echo "Bundled third-party software:"
    echo "- VeraCrypt: see /usr/share/evactis-station/vendor/VERACRYPT-LICENSE.txt and VERACRYPT-BUILD.txt"
    echo "- Poppins font: SIL Open Font License 1.1 (evactis_station/web/brand/fonts/OFL.txt)"
    echo "- Python packages in vendor/wheels: each wheel carries its own license"
  } > "$D/copyright"
  SIZE="$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)"
  sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" "$HERE/packaging/debian/control.in" > "$ROOT/DEBIAN/control"
  find "$ROOT" -type d -exec chmod 0755 {} +
  DEB="$OUT/evactis-station_${VERSION}_arm64.deb"
  dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$DEB" >/dev/null
  log "built $(basename "$DEB")"
fi

# --------------------------------------------------------------- the rest
cp "$HERE/docs/setup/Evactis-Secure-Setup-Guide.pdf" "$OUT/"
(cd "$OUT" && find . -maxdepth 1 -type f ! -name SHA256SUMS ! -name '*.md' -printf '%f\n' | sort | xargs sha256sum > SHA256SUMS)
log "release files in $OUT:"
(cd "$OUT" && ls -l)
