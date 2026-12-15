#!/usr/bin/env bash
# =============================================================================
# EVACTIS STATION installer (Jetson Nano / Ubuntu 18.04; also newer Ubuntu)
#
#   sudo deployment/install.sh [--mode desktop|kiosk] [--user NAME | --no-user]
#                              [--skip-apt] [--skip-veracrypt] [--no-enable] [--no-browser]
#                              [--offline]
#
#   --mode desktop  (default) EVACTIS Secure Station is a program in the
#                   applications menu; the Jetson stays a normal desktop.
#                   --user is the account allowed to use it (default: the
#                   account that ran sudo). Add more later with:
#                   sudo usermod -aG evactis-users NAME
#   --mode kiosk    a dedicated evactis-kiosk account shows only the Station,
#                   full screen; the desktop never sees USB drives.
#   --no-user       desktop mode without naming an account yet (package
#                   installs); unlocked drives are root-only until one is set.
#   --offline       use the VeraCrypt binary and Python wheels bundled in
#                   vendor/ (release packages) instead of downloading. Both
#                   are checked against SHA-256 sums before use.
#
# Installs to /opt/evactis, creates service users, the API virtualenv
# (Python 3.8), systemd units, udev rules and the launcher. Idempotent; run it
# again to switch mode. It never touches any USB drive.
# =============================================================================
set -euo pipefail

SKIP_APT=0; SKIP_VC=0; ENABLE=1; BROWSER=1; MODE=desktop; DESK_USER="${SUDO_USER:-}"; NO_USER=0; OFFLINE=0
while [ $# -gt 0 ]; do
  a="$1"; shift
  case "$a" in
    --mode) MODE="${1:-}"; shift || true ;;
    --mode=*) MODE="${a#--mode=}" ;;
    --user) DESK_USER="${1:-}"; shift || true ;;
    --user=*) DESK_USER="${a#--user=}" ;;
    --no-user) NO_USER=1; DESK_USER="" ;;
    --offline) OFFLINE=1 ;;
    --skip-apt) SKIP_APT=1 ;;
    --skip-veracrypt) SKIP_VC=1 ;;
    --no-enable) ENABLE=0 ;;
    --no-browser) BROWSER=0 ;;
    -h|--help) sed -n '2,27p' "$0"; exit 0 ;;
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
VENDOR="$SRC/vendor"
if [ "$OFFLINE" -eq 1 ]; then
  [ -f "$VENDOR/SHA256SUMS" ] || die "--offline: no bundled files in $VENDOR (use a release package)"
  (cd "$VENDOR" && sha256sum --quiet -c SHA256SUMS) || die "--offline: bundled files do not match their checksums"
fi
if [ ! -d /run/systemd/system ] && [ "$ENABLE" -eq 1 ]; then
  log "systemd is not running here: services are installed but not started"
  ENABLE=0
fi
case "$MODE" in
  desktop)
    if [ "$NO_USER" -eq 0 ]; then
      [ -n "$DESK_USER" ] && [ "$DESK_USER" != root ] || die "desktop mode: name the desktop account with --user NAME (not root), or --no-user"
      id "$DESK_USER" >/dev/null 2>&1 || die "desktop mode: account '$DESK_USER' does not exist"
    fi ;;
  kiosk) DESK_USER=evactis-kiosk ;;
  *) die "--mode must be desktop or kiosk" ;;
esac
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
  apt-cache show zenity >/dev/null 2>&1 && PKGS="$PKGS zenity"
  if [ "$BROWSER" -eq 1 ] && apt-cache show chromium-browser >/dev/null 2>&1; then PKGS="$PKGS chromium-browser"; fi
  log "installing packages"
  # shellcheck disable=SC2086
  apt-get install -y -qq --no-install-recommends $PKGS >/dev/null
fi

# --- 2. VeraCrypt (verified source build, or the bundled build of it) --------
if [ "$SKIP_VC" -eq 0 ]; then
  if veracrypt --text --version 2>/dev/null | grep -q "VeraCrypt ${VC_VERSION}"; then
    log "VeraCrypt ${VC_VERSION} already installed"
  elif [ "$OFFLINE" -eq 1 ]; then
    [ "$(uname -m)" = "$(cat "$VENDOR/veracrypt.arch")" ] || die "bundled VeraCrypt is for $(cat "$VENDOR/veracrypt.arch"), this machine is $(uname -m)"
    install -m 0755 "$VENDOR/veracrypt" /usr/local/bin/veracrypt
    install -d -m 0755 /etc/evactis
    echo "/usr/local/bin/veracrypt" > /etc/evactis/veracrypt-installed-by-evactis
    veracrypt --text --version 2>/dev/null | grep -q "VeraCrypt ${VC_VERSION}" || die "bundled VeraCrypt does not run (missing libraries?)"
    log "installed bundled VeraCrypt ${VC_VERSION} (built from signature-verified source; see vendor/VERACRYPT-BUILD.txt)"
  else
    log "building VeraCrypt ${VC_VERSION} (signature-verified source)"
    "$SRC/scripts/build-veracrypt.sh" --install --workdir /var/tmp/evactis-veracrypt-build
  fi
fi

# --- 3. users ---------------------------------------------------------------
getent group evactis >/dev/null || groupadd --system evactis
getent group evactis-users >/dev/null || groupadd --system evactis-users
id evactis-api >/dev/null 2>&1 || useradd --system --gid evactis-users --groups evactis --home-dir /nonexistent \
  --no-create-home --shell /usr/sbin/nologin evactis-api
usermod -g evactis-users -G evactis evactis-api       # upgrade from an older install
if [ "$MODE" = kiosk ]; then
  id evactis-kiosk >/dev/null 2>&1 || useradd --create-home --shell /bin/bash evactis-kiosk
fi
if [ -n "$DESK_USER" ]; then
  usermod -aG evactis-users "$DESK_USER"
  log "users: evactis-api (API service); $DESK_USER may use the Station (group evactis-users)"
else
  log "users: evactis-api (API service); no desktop account named yet"
fi

# --- 4. code ----------------------------------------------------------------
install -d -m 0755 "$PREFIX" "$PREFIX/engine" "$PREFIX/station" "$PREFIX/deployment" "$PREFIX/bin"
rm -rf "$PREFIX/engine/evactis_engine" "$PREFIX/station/evactis_station" "$PREFIX/deployment/kiosk"
cp -r "$SRC/jetson/engine/evactis_engine" "$PREFIX/engine/"
cp -r "$SRC/jetson/station/evactis_station" "$PREFIX/station/"
install -d -m 0755 "$PREFIX/share"
cp "$SRC/deployment/desktop/evactis-station.svg" "$PREFIX/share/"
cp "$SRC/jetson/station/requirements-api.txt" "$PREFIX/"
find "$PREFIX" -path "$PREFIX/venv" -prune -o -name __pycache__ -prune -exec rm -rf {} +
# The venv keeps its own modes (its scripts must stay executable on re-runs).
chown -R root:root "$PREFIX"
find "$PREFIX" -path "$PREFIX/venv" -prune -o -type d -exec chmod 0755 {} +
find "$PREFIX" -path "$PREFIX/venv" -prune -o -type f -exec chmod 0644 {} +
install -m 0755 -o root -g root "$SRC/deployment/bin/evactis-helper" "$SRC/deployment/bin/evactis-api" "$PREFIX/bin/"

# --- 5. API virtualenv (Python >= 3.8; 18.04's python3.8 venv cannot bootstrap pip) --
if python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then PYV=python3; else PYV=python3.8; fi
command -v "$PYV" >/dev/null || die "Python 3.8 or newer is required for the API"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PYV" -m venv --without-pip "$PREFIX/venv"
fi
if [ "$OFFLINE" -eq 1 ]; then
  # pip runs straight from its wheel to install itself, then the hash-locked wheels.
  WHEELS="$VENDOR/wheels"
  PIPWHL="$(ls "$WHEELS"/pip-*.whl | head -n1)"
  [ -x "$PREFIX/venv/bin/pip" ] || "$PREFIX/venv/bin/python" "$PIPWHL/pip" install -q --no-index --find-links "$WHEELS" pip
  "$PREFIX/venv/bin/pip" install -q --disable-pip-version-check --no-index --find-links "$WHEELS" \
    --require-hashes -r "$VENDOR/requirements.lock"
else
  if [ ! -x "$PREFIX/venv/bin/pip" ] && ! "$PREFIX/venv/bin/python" -m ensurepip -q >/dev/null 2>&1; then
    curl -fsSL -o /var/tmp/evactis-get-pip.py "$GET_PIP_URL"
    "$PREFIX/venv/bin/python" /var/tmp/evactis-get-pip.py -q "pip==25.0.1"   # last pip release supporting Python 3.8
    rm -f /var/tmp/evactis-get-pip.py
  fi
  "$PREFIX/venv/bin/pip" install -q --disable-pip-version-check -r "$PREFIX/requirements-api.txt"
fi
"$PREFIX/venv/bin/python" -c "import fastapi, uvicorn" || die "API dependencies failed to import"

# --- 6. self-check: the exact launchers systemd will run must import ------------
"$PREFIX/bin/evactis-helper" --help >/dev/null || die "evactis-helper failed to start (import error?)"
"$PREFIX/bin/evactis-api" --help >/dev/null || die "evactis-api failed to start (import error?)"

# --- 7. system integration ---------------------------------------------------
install -d -m 0755 /etc/udev/rules.d /etc/systemd/system /etc/evactis /usr/local/bin /usr/share/applications
install -m 0644 "$SRC/deployment/systemd/evactis-helper.service" /etc/systemd/system/
install -m 0644 "$SRC/deployment/systemd/evactis-api.service" /etc/systemd/system/
printf '# Written by the EVACTIS installer\nEVACTIS_MODE=%s\nEVACTIS_OWNER_USER=%s\n' "$MODE" "$DESK_USER" > /etc/evactis/station.env
chmod 0644 /etc/evactis/station.env
install -m 0755 "$SRC/deployment/desktop/evactis-station.sh" /usr/local/bin/evactis-station
install -m 0644 "$SRC/deployment/desktop/evactis-station.desktop" /usr/share/applications/
install -m 0644 "$SRC/deployment/udev/90-evactis-desktop.rules" /etc/udev/rules.d/
KIOSK_AUTOSTART=/home/evactis-kiosk/.config/autostart/evactis-kiosk.desktop
if [ "$MODE" = kiosk ]; then
  install -m 0644 "$SRC/deployment/udev/99-evactis-no-automount.rules" /etc/udev/rules.d/
  install -d -m 0700 -o evactis-kiosk -g evactis-kiosk /home/evactis-kiosk/.config /home/evactis-kiosk/.config/autostart
  install -m 0644 -o evactis-kiosk -g evactis-kiosk "$SRC/deployment/kiosk/evactis-kiosk.desktop" "$KIOSK_AUTOSTART"
else
  rm -f /etc/udev/rules.d/99-evactis-no-automount.rules "$KIOSK_AUTOSTART"
fi
install -d -m 0755 /media/evactis /media/evactis-staging

if [ "$ENABLE" -eq 1 ]; then
  udevadm control --reload-rules || true
  systemctl daemon-reload
  systemctl enable evactis-helper.service evactis-api.service
  systemctl restart evactis-helper.service evactis-api.service   # pick up new code, groups and owner
  log "services enabled and started"
else
  log "--no-enable: services installed but not started"
fi

# --- 8. warnings that need a human ---------------------------------------------
if swapon --show=NAME,TYPE --noheadings 2>/dev/null | grep -qv zram; then
  log "WARNING: disk-backed swap is active. Passwords could reach disk; disable swap files (zram is fine)."
fi
if [ "$MODE" = kiosk ]; then
  log "Kiosk: configure the display manager to auto-login 'evactis-kiosk' (see docs/installation.md)."
elif [ -z "$DESK_USER" ]; then
  log "Desktop: no account may use the Station yet. Allow yours with:"
  if [ -x /usr/sbin/evactis-station-setup ]; then
    log "         sudo evactis-station-setup --user YOUR_ACCOUNT"
  else
    log "         sudo deployment/install.sh --user YOUR_ACCOUNT"
  fi
else
  log "Desktop: $DESK_USER must sign out and back in once (new group), then open"
  log "         'EVACTIS Secure Station' from the applications menu."
fi
log "done"
