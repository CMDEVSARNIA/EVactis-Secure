#!/usr/bin/env bash
# =============================================================================
# Remove EVACTIS Station from this machine.
#
#   sudo deployment/uninstall.sh [--purge]
#
# Removes the services, udev rules, launcher and /opt/evactis. Refuses while an
# operation is running or a drive is unlocked.
#
# --purge also removes settings (/etc/evactis) and the History database
# (/var/lib/evactis-api).
#
# NEVER removed, even with --purge: /var/lib/evactis. It holds the header
# backups that recovery keys depend on, and the journals of any interrupted
# decryption. Back it up or delete it yourself, knowing that every recovery
# key for drives encrypted here stops working without it.
# =============================================================================
set -euo pipefail
PURGE=0; FORCE=0; CHECK_ONLY=0
for a in "$@"; do
  case "$a" in
    --purge) PURGE=1 ;;
    --check-only) CHECK_ONLY=1 ;;  # exit 1 if busy, change nothing (package upgrades)
    --force) FORCE=1 ;;      # skip the busy check (package removal after a failed install)
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done
log() { printf '[evactis-uninstall] %s\n' "$*"; }
die() { printf '[evactis-uninstall] ERROR: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run as root"

# Refuse while the helper is busy or holds unlocked drives.
if [ "$FORCE" -eq 0 ] && [ -S /run/evactis/helper.sock ] && [ -d /opt/evactis/station ]; then
  if ! python3 - <<'PY'
import sys
sys.path[:0] = ["/opt/evactis/station", "/opt/evactis/engine"]
from evactis_station.helperclient import HelperClient
c = HelperClient("/run/evactis/helper.sock")
try:
    running = [o for o in c.call("op_list") if o["state"] in ("running", "awaiting_confirmation")]
    unlocked = [d for d in c.call("list_drives") if d.get("unlocked")]
except Exception:
    sys.exit(0)                         # helper not answering: nothing to protect
if running:
    print("an operation is running (%s); wait for it to finish" % running[0]["kind"], file=sys.stderr)
    sys.exit(1)
if unlocked:
    print("drive %s is unlocked; lock it in the Station first" % unlocked[0]["path"], file=sys.stderr)
    sys.exit(1)
PY
  then
    die "not removing or upgrading EVACTIS Station now"
  fi
fi
[ "$CHECK_ONLY" -eq 1 ] && exit 0

if [ -d /run/systemd/system ]; then
  systemctl disable --now evactis-api.service evactis-helper.service >/dev/null 2>&1 || true
fi
rm -f /etc/systemd/system/evactis-helper.service /etc/systemd/system/evactis-api.service
rm -f /etc/udev/rules.d/90-evactis-desktop.rules /etc/udev/rules.d/99-evactis-no-automount.rules
rm -f /run/udev/rules.d/90-evactis-hold-*.rules
rm -f /usr/local/bin/evactis-station /usr/share/applications/evactis-station.desktop
rm -f /home/evactis-kiosk/.config/autostart/evactis-kiosk.desktop
if [ -f /etc/evactis/veracrypt-installed-by-evactis ]; then
  rm -f "$(cat /etc/evactis/veracrypt-installed-by-evactis)" /etc/evactis/veracrypt-installed-by-evactis
  log "removed the VeraCrypt build EVACTIS installed"
fi
rm -rf /opt/evactis
if [ -d /run/systemd/system ]; then systemctl daemon-reload || true; fi
udevadm control --reload-rules >/dev/null 2>&1 || true

if [ "$PURGE" -eq 1 ]; then
  rm -rf /etc/evactis /var/lib/evactis-api
  log "purged settings and History"
fi
# Accounts and groups are left in place, as Debian does for system users.
if [ -d /var/lib/evactis ]; then
  log "KEPT /var/lib/evactis: header backups (recovery keys need them) and decryption journals."
  log "Back it up, or delete it yourself if you are sure no drive needs it."
fi
log "done"
