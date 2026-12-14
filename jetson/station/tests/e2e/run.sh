#!/usr/bin/env bash
# End-to-end Station test: real helper + API + UI in headless Chromium, on a
# disk image. Needs root, VeraCrypt 1.26.31, FUSE, Node with Playwright.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
STATION="$(cd "$HERE/../.." && pwd)"
WORK="${E2E_WORK:-$(mktemp -d /tmp/evactis-e2e.XXXX)}"
SHOTS="${E2E_SHOTS:-$WORK/shots}"
mkdir -p "$WORK/state" "$SHOTS"; chmod 0755 "$WORK"
getent group evactis-e2e >/dev/null || groupadd --system evactis-e2e
id evactis-e2e-api >/dev/null 2>&1 || useradd --system --gid evactis-e2e --no-create-home --shell /usr/sbin/nologin evactis-e2e-api
UID_API="$(id -u evactis-e2e-api)"
SOCK="$WORK/run/helper.sock"
python3 "$HERE/run_station.py" --socket "$SOCK" --state "$WORK/state" --api-uid "$UID_API" \
  --group evactis-e2e --image "$WORK/usb.img" > "$WORK/helper.log" 2>&1 &
HPID=$!
rm -f /tmp/evactis-e2e-api.db*
trap 'kill $APID $HPID 2>/dev/null || true; sleep 2' EXIT   # the harness cleans up its own volumes
if curl -sf -o /dev/null http://127.0.0.1:8730/; then echo "port 8730 already in use; stop the other API first" >&2; exit 1; fi
for _ in $(seq 60); do [ -S "$SOCK" ] && break; sleep 0.5; done
chmod 0750 "$WORK/run"
install -d -m 0750 -o "$UID_API" "$WORK/api"     # launch token lives here, like /run/evactis-api
# setpriv execs (no wrapper process), so $APID is the API itself and the trap really stops it.
(cd / && exec setpriv --reuid "$UID_API" --regid "$(getent group evactis-e2e | cut -d: -f3)" --init-groups \
  env PYTHONPATH="$STATION" python3 -m evactis_station.api --helper-socket "$SOCK" \
  --db /tmp/evactis-e2e-api.db --port 8730 --token-file "$WORK/api/launch-token") > "$WORK/api.log" 2>&1 &
APID=$!
for _ in $(seq 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8730/api/session)" = 401 ] && break; sleep 0.5; done
[ "$(stat -c %a "$WORK/api/launch-token")" = 640 ] || { echo "launch token file is not 0640" >&2; exit 1; }
LAUNCH="$(cat "$WORK/api/launch-token")"
LOOP="$(grep -m1 '^LOOP=' "$WORK/helper.log" | cut -d= -f2)"
NODE_PATH="$(npm root -g 2>/dev/null)" SHOTS="$SHOTS" LOOP="$LOOP" WORK="$WORK" LAUNCH="$LAUNCH" node "$HERE/ui_flow.js"
echo "screenshots: $SHOTS"
