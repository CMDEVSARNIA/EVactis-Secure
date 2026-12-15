# Installing Evactis Station

For the illustrated, user-facing version, see the [Evactis Secure setup guide (PDF)](setup/Evactis-Secure-Setup-Guide.pdf). This page is the technical reference.

Target: Jetson Nano with JetPack 4.6.x (Ubuntu 18.04, arm64). The installer also works on newer Ubuntu.
The Station is **local only** (Decision D7): its UI runs on the Jetson's own display, and nothing listens on the network.

It installs in one of two modes:

| Mode | What the Jetson is like | Choose it when |
|---|---|---|
| **desktop** (default) | A normal Ubuntu desktop. *EVACTIS Secure Station* is a program in the applications menu that opens in its own window. The Jetson can run other software at the same time | The Jetson is shared with other work |
| **kiosk** | A dedicated `evactis-kiosk` account shows only the Station, full screen, from power-on. The desktop never sees USB drives | The Jetson is a dedicated encryption station |

## 1. Install

### From the release package (recommended)

```bash
sha256sum -c --ignore-missing SHA256SUMS
sudo apt install ./evactis-station_0.5.0_arm64.deb
```

Internet is needed only for standard Ubuntu packages. VeraCrypt 1.26.31 and the API's Python wheels are inside the package and are checked against SHA-256 sums. The package runs the same installer as below (`evactis-station-setup` = `deployment/install.sh --skip-apt --offline`). Use `sudo evactis-station-setup --mode kiosk` or `--user NAME` to change mode or account later. Details: [release.md](release.md).

### From source

The Jetson needs internet access once, for packages and the VeraCrypt source:

```bash
git clone <repo> && cd EVactis-Secure
sudo deployment/install.sh                      # desktop mode, for the account that ran sudo
sudo deployment/install.sh --user alex          # desktop mode, for another account
sudo deployment/install.sh --mode kiosk         # dedicated kiosk
```

Re-running with the other `--mode` switches modes.

What it does (idempotent; safe to re-run):

| Step | Result |
|---|---|
| Packages | Python 3.8, FUSE, exFAT tools, VeraCrypt runtime libraries, Chromium |
| VeraCrypt | `scripts/build-veracrypt.sh`: PGP-verified 1.26.31 source build (about 15–30 min on a Nano) |
| Users | `evactis-api` (system user, runs the API). Group `evactis-users`: accounts allowed to open the Station (the `--user` account, or `evactis-kiosk` in kiosk mode). Group `evactis`: the API's access to the helper |
| Code | `/opt/evactis/{engine,station,deployment}`, root-owned, read-only to services |
| API runtime | `/opt/evactis/venv` (Python 3.8) with the pinned versions in `requirements-api.txt`. pip is bootstrapped with `get-pip.py` and pinned to 25.0.1, because 18.04's Python 3.8 cannot create a venv with pip |
| Services | `evactis-helper` (root, no network) and `evactis-api` (unprivileged, loopback only, sandboxed) |
| Launcher | `/usr/local/bin/evactis-station` and the *EVACTIS Secure Station* menu entry. Opens Chromium in its own window with a separate profile |
| Owner | `/etc/evactis/station.env`: `EVACTIS_OWNER_USER`, the account that owns unlocked drives |
| udev (both modes) | `90-evactis-desktop.rules`: USB drives are never mounted automatically (one click in the file manager mounts an ordinary drive). EVACTIS partitions, unrecognised whole drives and unlocked volumes are hidden from the desktop, so a disk utility cannot offer to format them. While the Station works on a drive, the helper hides that drive completely |
| udev (kiosk only) | `99-evactis-no-automount.rules`: the desktop ignores all USB drives |
| Kiosk only | Autostart entry for `evactis-kiosk` that runs `evactis-station --kiosk` |

Options: `--mode desktop|kiosk`, `--user NAME`, `--skip-apt`, `--skip-veracrypt`, `--no-enable` (install without starting), `--no-browser`.

### How the Station knows who may use it

Each time `evactis-api` starts, it writes a new random **launch token** to `/run/evactis-api/launch-token` (mode 0640, group `evactis-users`). The launcher reads it and gives it to the Station window, which exchanges it for a session cookie. Without it, the Station page shows "This window is signed out". The token never appears on a command line, because any local account can read process arguments. To allow another account: `sudo usermod -aG evactis-users NAME`, then that person signs out and in again.

## 2. Manual steps the installer does not do

1. **Desktop mode:** sign out and back in once, so the new group membership applies. Then open *EVACTIS Secure Station* from the applications menu. **Kiosk mode:** configure the display manager to log in `evactis-kiosk` automatically. For gdm3, set `/etc/gdm3/custom.conf` → `[daemon] AutomaticLoginEnable=true`, `AutomaticLogin=evactis-kiosk`.
2. **Swap.** If the installer warned about disk-backed swap, remove the swap file. JetPack's default zram swap is RAM-based and acceptable.
3. **Network.** For production, disable SSH and leave the Station unplugged from networks (see SECURITY.md §3). The original Nano's kernel gets no security updates.

## 3. Check it works

```bash
systemctl status evactis-helper evactis-api
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8730/api/session   # 401: running, and refuses windows without a session
ls -l /run/evactis-api/launch-token              # -rw-r----- evactis-api evactis-users
journalctl -u evactis-helper -n 20               # "listening on /run/evactis/helper.sock (VeraCrypt 1.26.31)"
```

## 4. Where things are

| Path | Contents | Sensitive? |
|---|---|---|
| `/var/lib/evactis/headers/` | Header backups for recovery (D8). Useless without the recovery key | Back these up. Without them, recovery keys cannot work |
| `/var/lib/evactis/journal/` | Decryption journals: state and counts, no file names | — |
| `/var/lib/evactis/staging/` | Local staging location (encrypted containers only, removed after use) | — |
| `/var/lib/evactis-api/station.db` | History and known drives. No secrets | — |
| `/media/evactis/<drive>` | Where an unlocked drive's files appear. Owned by the `EVACTIS_OWNER_USER` account, and no one else can open them (mode 0700) | Plaintext while unlocked |
| `/media/evactis-staging/` | Mount point for staging drives | — |
