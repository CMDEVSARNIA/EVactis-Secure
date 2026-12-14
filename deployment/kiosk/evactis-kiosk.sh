#!/bin/sh
# Kiosk session for the evactis-kiosk user: one full-screen browser window
# on the local API. Started from the user's X session autostart.
URL="http://127.0.0.1:8730/"
until wget -q -O /dev/null "${URL}api/session" 2>/dev/null; do sleep 1; done
xset s off -dpms 2>/dev/null || true
exec chromium-browser --kiosk --app="$URL" --incognito --no-first-run --noerrdialogs \
  --disable-translate --disable-features=TranslateUI,PasswordManager,AutofillServerCommunication \
  --disable-sync --password-store=basic --overscroll-history-navigation=0 \
  --disable-pinch --check-for-update-interval=31536000
