#!/usr/bin/env bash
# =============================================================================
# EVACTIS STATION installer (Jetson Nano / Ubuntu 18.04; also newer Ubuntu)
#
#   sudo deployment/install.sh [--skip-apt] [--skip-veracrypt] [--no-enable] [--no-browser]
#
# Installs to /opt/evactis, creates service users, the API virtualenv
# (Python 3.8), systemd units and the udev no-automount rule. Idempotent.
# It never touches any USB drive.
# =============================================================================
set -euo pipefail

SKIP_APT=0; SKIP_VC=0; ENABLE=1; BROWSER=1
for a in "$@"; do
  case "$a" in
    --skip-apt) SKIP_APT=1 ;;
    --skip-veracrypt) SKIP_VC=1 ;;
    --no-enable) ENABLE=0 ;;
    --no-browser) BROWSER=0 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done

SRC="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX=/opt/evactis
VC_VERSION=1.26.31
GET_PIP_URL=https://bootstrap.pypa.io/pip/3.8/get-pip.py
log() { printf '[evactis-install] %s\n' "$*"; }
die() { printf '[evactis-install] ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root"
. /etc/os-release
log "target: ${PRETTY_NAME}, $(uname -m)"

# --- 1. packages -------------------------------------------------------------
if [ "$SKIP_APT" -eq 0 ]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  PKGS="python3 curl wget ca-certificates util-linux libfuse2 fuse libpcsclite1"
  # Version of the distro's default python3, from apt (python3 may not be installed yet).
  PY3_CAND="$(apt-cache policy python3 | awk '/Candidate:/ {print $2}' | cut -d. -f1,2)"
  if [ "$(printf '%s\n3.8\n' "$PY3_CAND" | sort -V | head -n1)" != "3.8" ] && apt-cache show python3.8 >/dev/null 2>&1; then
    # Ubuntu 18.04: system python3 is 3.6. The API needs 3.8. "python3.8-distutils"
    # is a virtual package (provided by python3-distutils); without it pip cannot bootstrap.
    PKGS="$PKGS python3.8 python3.8-venv python3.8-distutils"
  else
    PKGS="$PKGS python3-venv"
  fi
  if apt-cache show exfat-utils >/dev/null 2>&1; then PKGS="$PKGS exfat-fuse exfat-utils"; else PKGS="$PKGS exfatprogs exfat-fuse"; fi
  if apt-cache show libwxbase3.0-0v5 >/dev/null 2>&1; then PKGS="$PKGS libwxbase3.0-0v5"; else PKGS="$PKGS libwxbase3.2-1t64"; fi
  apt-cache show fdisk >/dev/null 2>&1 && PKGS="$PKGS fdisk"
  if [ "$BROWSER" -eq 1 ] && apt-cache show chromium-browser >/dev/null 2>&1; then PKGS="$PKGS chromium-browser"; fi
  log "installing packages"
  # shellcheck disable=SC2086
  apt-get install -y -qq --no-install-recommends $PKGS >/dev/null
fi

# --- 2. VeraCrypt (verified source build) -----------------------------------
if [ "$SKIP_VC" -eq 0 ]; then
  if veracrypt --text --version 2>/dev/null | grep -q "VeraCrypt ${VC_VERSION}"; then
    log "VeraCrypt ${VC_VERSION} already installed"
  else
    log "building VeraCrypt ${VC_VERSION} (signature-verified source)"
    "$SRC/scripts/build-veracrypt.sh" --install --workdir /var/tmp/evactis-veracrypt-build
  fi
fi

# --- 3. users ---------------------------------------------------------------
getent group evactis >/dev/null || groupadd --system evactis
id evactis-api >/dev/null 2>&1 || useradd --system --gid evactis --home-dir /nonexistent \
  --no-create-home --shell /usr/sbin/nologin evactis-api
id evactis-kiosk >/dev/null 2>&1 || useradd --create-home --shell /bin/bash evactis-kiosk
log "users: evactis-api (API service), evactis-kiosk (display session)"

# --- 4. code ----------------------------------------------------------------
install -d -m 0755 "$PREFIX" "$PREFIX/engine" "$PREFIX/station" "$PREFIX/deployment" "$PREFIX/bin"
rm -rf "$PREFIX/engine/evactis_engine" "$PREFIX/station/evactis_station" "$PREFIX/deployment/kiosk"
cp -r "$SRC/jetson/engine/evactis_engine" "$PREFIX/engine/"
cp -r "$SRC/jetson/station/evactis_station" "$PREFIX/station/"
cp -r "$SRC/deployment/kiosk" "$PREFIX/deployment/"
cp "$SRC/jetson/station/requirements-api.txt" "$PREFIX/"
find "$PREFIX" -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root "$PREFIX"
find "$PREFIX" -type d -exec chmod 0755 {} +
find "$PREFIX" -type f -exec chmod 0644 {} +
chmod 0755 "$PREFIX/deployment/kiosk/evactis-kiosk.sh"
install -m 0755 -o root -g root "$SRC/deployment/bin/evactis-helper" "$SRC/deployment/bin/evactis-api" "$PREFIX/bin/"

# --- 5. API virtualenv (Python >= 3.8; 18.04's python3.8 venv cannot bootstrap pip) --
if python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then PYV=python3; else PYV=python3.8; fi
command -v "$PYV" >/dev/null || die "Python 3.8 or newer is required for the API"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PYV" -m venv --without-pip "$PREFIX/venv"
fi
if [ ! -x "$PREFIX/venv/bin/pip" ] && ! "$PREFIX/venv/bin/python" -m ensurepip -q >/dev/null 2>&1; then
  curl -fsSL -o /var/tmp/evactis-get-pip.py "$GET_PIP_URL"
  "$PREFIX/venv/bin/python" /var/tmp/evactis-get-pip.py -q "pip==25.0.1"   # last pip release supporting Python 3.8
  rm -f /var/tmp/evactis-get-pip.py
fi
"$PREFIX/venv/bin/pip" install -q --disable-pip-version-check -r "$PREFIX/requirements-api.txt"
"$PREFIX/venv/bin/python" -c "import fastapi, uvicorn" || die "API dependencies failed to import"

# --- 6. self-check: the exact launchers systemd will run must import ------------
"$PREFIX/bin/evactis-helper" --help >/dev/null || die "evactis-helper failed to start (import error?)"
"$PREFIX/bin/evactis-api" --help >/dev/null || die "evactis-api failed to start (import error?)"

# --- 7. system integration ---------------------------------------------------
install -d -m 0755 /etc/udev/rules.d /etc/systemd/system
install -m 0644 "$SRC/deployment/systemd/evactis-helper.service" /etc/systemd/system/
install -m 0644 "$SRC/deployment/systemd/evactis-api.service" /etc/systemd/system/
install -m 0644 "$SRC/deployment/udev/99-evactis-no-automount.rules" /etc/udev/rules.d/
install -d -m 0700 -o evactis-kiosk -g evactis-kiosk /home/evactis-kiosk/.config /home/evactis-kiosk/.config/autostart
install -m 0644 -o evactis-kiosk -g evactis-kiosk "$SRC/deployment/kiosk/evactis-kiosk.desktop" \
  /home/evactis-kiosk/.config/autostart/
install -d -m 0755 /media/evactis /media/evactis-staging

if [ "$ENABLE" -eq 1 ]; then
  udevadm control --reload-rules || true
  systemctl daemon-reload
  systemctl enable --now evactis-helper.service evactis-api.service
  log "services enabled and started"
else
  log "--no-enable: services installed but not started"
fi

# --- 8. warnings that need a human ---------------------------------------------
if swapon --show=NAME,TYPE --noheadings 2>/dev/null | grep -qv zram; then
  log "WARNING: disk-backed swap is active. Passwords could reach disk; disable swap files (zram is fine)."
fi
log "Kiosk: configure the display manager to auto-login 'evactis-kiosk' (see docs/installation.md)."
log "done"
