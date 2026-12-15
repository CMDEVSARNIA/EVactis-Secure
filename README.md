# EVACTIS SECURE

A USB encryption appliance (**Evactis Station**, on a Jetson) and a Windows companion app (**Evactis Unlocker**).

- **Station** creates, unlocks, locks, verifies and permanently decrypts encrypted USB drives.
- **Unlocker** lets Windows 10/11 users unlock and lock those drives through a branded interface.

Encryption is provided by **VeraCrypt** (AES-256-XTS) using its documented volume format. Evactis contains no custom cryptography.

## Project status

**Phase 4 (Evactis Station) built and tested without hardware. Hardware validation pending.**
Decisions D1–D8 are approved ([docs/decisions.md](docs/decisions.md)).

| Part | Where | State |
|---|---|---|
| Drive engine: encryption, unlock, recovery key, permanent decryption | `jetson/engine/` | Tested on disk images; emulated Jetson OS for key paths |
| Station helper (root, the only process that touches drives) | `jetson/station/evactis_station/helper/` | Tested: protocol, access control, full drive lifecycle |
| Station API (loopback only) and UI (desktop program or kiosk) | `jetson/station/evactis_station/{api,web}/` | Tested: security boundary, browser end-to-end |
| Installer and services | `deployment/` | Tested in emulated Ubuntu 18.04 arm64 (no systemd) |
| Windows Unlocker | `windows/` | Built; 31 unit tests incl. driver-layout golden test; **not yet run on Windows** ([docs/phase5-windows.md](docs/phase5-windows.md)) |

| Document | Contents |
|---|---|
| [docs/setup/Evactis-Secure-Setup-Guide.pdf](docs/setup/Evactis-Secure-Setup-Guide.pdf) | **Branded setup guide** (Station, Windows Unlocker, first drive). Source: `docs/setup/guide.html`, rebuild with `docs/setup/build.sh` |
| [docs/installation.md](docs/installation.md) | Installing the Station |
| [docs/release.md](docs/release.md) | Release files (Windows installer, Jetson `.deb`), building them, code signing |
| [docs/api-reference.md](docs/api-reference.md) | Every API: the Station web API, the helper protocol, Linux and Windows interfaces used, install-time downloads |
| [docs/recovery.md](docs/recovery.md) | What to do when something goes wrong |
| [docs/phase2-runbook.md](docs/phase2-runbook.md) | Hardware validation steps |
| [docs/testing.md](docs/testing.md) | Test inventory and results |
| [docs/decisions.md](docs/decisions.md) | Decisions D1–D11 |
| [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md) | Design and threat model |
| [docs/development-log.md](docs/development-log.md) | Running log |

## Next step for the product owner

When the Jetson is available:
1. `bash scripts/jetson-inspect.sh` (read-only) and send back the report. It contains serial numbers, so review it first.
2. `sudo deployment/install.sh`. See [docs/installation.md](docs/installation.md).
3. Work through [docs/phase2-runbook.md](docs/phase2-runbook.md) with **disposable** USB drives only.

Without the Jetson: the Windows test images in `windows-test-images/` answer the remaining part of D2.
