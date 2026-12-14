# Installing Evactis Station

For the illustrated, user-facing version, see the [Evactis Secure setup guide (PDF)](setup/Evactis-Secure-Setup-Guide.pdf). This page is the technical reference.

Target: Jetson Nano with JetPack 4.6.x (Ubuntu 18.04, arm64). The installer also works on newer Ubuntu.
The Station is a **local-only appliance** (Decision D7). Its UI runs on the Jetson's own display, and nothing listens on the network.

## 1. Install

The Jetson needs internet access once, for packages and the VeraCrypt source:

```bash
git clone <repo> && cd EVactis-Secure
sudo deployment/install.sh
```

What it does (idempotent; safe to re-run):

| Step | Result |
|---|---|
| Packages | Python 3.8, FUSE, exFAT tools, VeraCrypt runtime libraries, Chromium |
| VeraCrypt | `scripts/build-veracrypt.sh`: PGP-verified 1.26.31 source build (about 15–30 min on a Nano) |
| Users | `evactis-api` (system user, runs the API), `evactis-kiosk` (display session), group `evactis` |
| Code | `/opt/evactis/{engine,station,deployment}`, root-owned, read-only to services |
| API runtime | `/opt/evactis/venv` (Python 3.8) with the pinned versions in `requirements-api.txt`. pip is bootstrapped with `get-pip.py` and pinned to 25.0.1, because 18.04's Python 3.8 cannot create a venv with pip |
| Services | `evactis-helper` (root, no network) and `evactis-api` (unprivileged, loopback only, sandboxed) |
| udev | `99-evactis-no-automount.rules`: the desktop never auto-mounts USB drives |
| Kiosk | Autostart entry for `evactis-kiosk` that opens Chromium full-screen on `http://127.0.0.1:8730/` |

Options: `--skip-apt`, `--skip-veracrypt`, `--no-enable` (install without starting), `--no-browser`.

## 2. Manual steps the installer does not do

1. **Display auto-login.** Configure the display manager to log in `evactis-kiosk` automatically. For gdm3, set `/etc/gdm3/custom.conf` → `[daemon] AutomaticLoginEnable=true`, `AutomaticLogin=evactis-kiosk`.
2. **Swap.** If the installer warned about disk-backed swap, remove the swap file. JetPack's default zram swap is RAM-based and acceptable.
3. **Network.** For production, disable SSH and leave the Station unplugged from networks (see SECURITY.md §3). The original Nano's kernel gets no security updates.

## 3. Check it works

```bash
systemctl status evactis-helper evactis-api
curl -s http://127.0.0.1:8730/api/session        # returns a JSON session token
journalctl -u evactis-helper -n 20               # "listening on /run/evactis/helper.sock (VeraCrypt 1.26.31)"
```

## 4. Where things are

| Path | Contents | Sensitive? |
|---|---|---|
| `/var/lib/evactis/headers/` | Header backups for recovery (D8). Useless without the recovery key | Back these up. Without them, recovery keys cannot work |
| `/var/lib/evactis/journal/` | Decryption journals: state and counts, no file names | — |
| `/var/lib/evactis/staging/` | Local staging location (encrypted containers only, removed after use) | — |
| `/var/lib/evactis-api/station.db` | History and known drives. No secrets | — |
| `/media/evactis/<drive>` | Where an unlocked drive's files appear (owned by `evactis-kiosk`) | Plaintext while unlocked |
| `/media/evactis-staging/` | Mount point for staging drives | — |
