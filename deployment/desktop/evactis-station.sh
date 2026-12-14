#!/bin/bash
# EVACTIS Secure Station launcher: opens the Station in its own window.
#
#   evactis-station            normal resizable window (desktop mode)
#   evactis-station --kiosk    full screen, for the kiosk account
#
# The Station service only accepts windows that present its launch token,
# which only members of the evactis-users group can read. The token must not
# appear on a command line (any local account can read /proc/*/cmdline), so it
# goes into a one-shot redirect page in this user's private runtime directory,
# and the browser is pointed at that file. The page is deleted seconds later.
set -eu
TOKEN_FILE="${EVACTIS_TOKEN_FILE:-/run/evactis-api/launch-token}"
BASE="${EVACTIS_URL:-http://127.0.0.1:8730/}"
KIOSK=0
[ "${1:-}" = "--kiosk" ] && KIOSK=1

fail() {
  if command -v zenity >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    zenity --error --title="EVACTIS Secure Station" --width=420 --text="$1" 2>/dev/null || true
  fi
  echo "evactis-station: $1" >&2
  exit 1
}

if [ "$KIOSK" -eq 1 ]; then          # kiosk session starts before the services: wait
  i=0; until [ -r "$TOKEN_FILE" ] || [ $i -ge 120 ]; do sleep 1; i=$((i + 1)); done
fi
if [ ! -r "$TOKEN_FILE" ]; then
  # The token's folder is closed to other accounts, so check the group first.
  if ! id -nG | tr ' ' '\n' | grep -qx evactis-users; then
    fail "This account may not use EVACTIS Secure Station. An administrator can allow it with: sudo usermod -aG evactis-users $(id -un)  (then sign out and back in)."
  fi
  fail "The EVACTIS Station service is not running. Ask an administrator to check: systemctl status evactis-api"
fi
TOKEN="$(cat "$TOKEN_FILE")"
case "$TOKEN" in *[!A-Za-z0-9_-]*|"") fail "The Station launch token is unreadable. Restart the service: sudo systemctl restart evactis-api";; esac

BROWSER="${EVACTIS_BROWSER:-}"
if [ -z "$BROWSER" ]; then
  for b in chromium-browser chromium google-chrome; do
    if command -v "$b" >/dev/null 2>&1; then BROWSER="$b"; break; fi
  done
fi
[ -n "$BROWSER" ] || fail "Chromium is not installed. Install it with: sudo apt install chromium-browser"

umask 077
RUNDIR="${XDG_RUNTIME_DIR:-}"
if [ -z "$RUNDIR" ] || [ ! -d "$RUNDIR" ] || [ ! -O "$RUNDIR" ]; then
  RUNDIR="$HOME/.cache"; mkdir -p "$RUNDIR"
fi
DIR="$RUNDIR/evactis-station"
mkdir -p "$DIR"; chmod 0700 "$DIR"
[ -O "$DIR" ] || fail "$DIR is not owned by this account"
OPEN="$(mktemp "$DIR/open.XXXXXX")"
mv "$OPEN" "$OPEN.html"; OPEN="$OPEN.html"
cat > "$OPEN" <<HTML
<!DOCTYPE html><meta charset="utf-8"><title>EVACTIS Secure Station</title>
<meta http-equiv="refresh" content="0;url=${BASE}#launch=${TOKEN}">
HTML
( sleep 20; rm -f "$OPEN" ) >/dev/null 2>&1 &

# Own browser profile: cookies and cache stay apart from the user's browsing,
# and nothing is saved (--incognito).
PROFILE="$DIR/browser"
set -- --app="file://$OPEN" --user-data-dir="$PROFILE" --incognito --class=evactis-station \
  --no-first-run --no-default-browser-check --disable-sync --password-store=basic \
  --disable-translate --disable-features=TranslateUI,PasswordManager,AutofillServerCommunication \
  --check-for-update-interval=31536000
if [ "$KIOSK" -eq 1 ]; then
  xset s off -dpms 2>/dev/null || true
  set -- --kiosk --noerrdialogs --overscroll-history-navigation=0 --disable-pinch "$@"
else
  set -- --window-size=1100,760 "$@"
fi
exec "$BROWSER" "$@"
