# Releases

## What a release contains

`scripts/build-release.sh` builds everything into `release/<version>/` (not committed):

| File | For | What it is |
|---|---|---|
| `EvactisUnlocker-<v>-setup.exe` | Windows 10/11 x64 | Installer for EVACTIS Unlocker. Per-user, no administrator rights. Checks for VeraCrypt 1.26.31 and the .NET 8 Desktop Runtime and says what is missing; never installs them itself. Start menu entry, optional start at sign-in, optional desktop shortcut, uninstaller (also in *Settings > Apps*). Silent: `/S` |
| `EvactisUnlocker-<v>-win-x64.zip` | Windows | The same app, portable |
| `evactis-station_<v>_arm64.deb` | Jetson Nano, JetPack 4.6 (Ubuntu 18.04 arm64) | EVACTIS Station. Installs **offline** apart from standard Ubuntu packages: VeraCrypt and the API's Python wheels are bundled and checked against SHA-256 sums before use |
| `Evactis-Secure-Setup-Guide.pdf` | everyone | The setup guide |
| `SHA256SUMS` | everyone | Checksums of all of the above |

Version: the `VERSION` file. The build refuses to run if `windows/Directory.Build.props` disagrees.

## Building

```bash
# VeraCrypt for the Jetson: build it once on Ubuntu 18.04 arm64 (a Jetson, or an
# emulated arm64 18.04 container) with the verified-source script:
sudo scripts/build-veracrypt.sh --workdir /var/tmp/vc
#   -> /var/tmp/vc/src-tree/src/Main/veracrypt and /var/tmp/vc/src-tree/License.txt

DOTNET=/path/to/microsoft/dotnet \
VERACRYPT_ARM64=/var/tmp/vc/src-tree/src/Main/veracrypt VERACRYPT_LICENSE=/var/tmp/vc/src-tree/License.txt \
  scripts/build-release.sh                 # or --windows-only / --linux-only
```

Needs: Microsoft's .NET 8 SDK (Ubuntu's lacks the Windows Desktop targets), NSIS (`makensis`), `dpkg-deb`, Python 3 with pip and Pillow, Node with Playwright (installer images).

The Python wheels are downloaded with `--no-deps` from the complete pinned list in `jetson/station/requirements-api.txt`. Dependency resolution for another platform cannot be trusted: for Python 3.8, pip on the build machine left out `exceptiongroup`, which `anyio` needs, and the offline install would have failed on the Jetson. `vendor/requirements.lock` adds a SHA-256 hash for every wheel, and the install uses `--require-hashes`.

## Code signing (Windows)

**The Windows files are unsigned unless you provide a certificate.** Unsigned, Windows SmartScreen warns on first run, and users must check the SHA-256 by hand. For a security product, sign before distributing beyond testers:

```bash
EVACTIS_SIGN_PFX=codesign.pfx EVACTIS_SIGN_PASS_FILE=pfx-password.txt scripts/build-release.sh --windows-only
```

This signs `EvactisUnlocker.exe`, the Evactis DLLs and the installer (Authenticode, SHA-256, timestamped via `EVACTIS_SIGN_TSA`, DigiCert's by default) with `osslsigncode`. Tested with a throwaway self-signed certificate: `osslsigncode verify` succeeds for the installer and for the app inside it. An OV or EV code-signing certificate in the organisation's name is needed for real distribution; SmartScreen reputation builds faster with EV.

## The Station package

- Payload in `/usr/share/evactis-station` (code, `deployment/`, `vendor/`). `postinst` runs `evactis-station-setup` (= `deployment/install.sh --skip-apt --offline`), which installs to `/opt/evactis` exactly like a source install.
- Desktop account: kept from an existing installation; otherwise the account that ran `sudo apt install`; otherwise none yet (`sudo evactis-station-setup --user NAME`).
- `prerm` refuses to upgrade or remove while an operation is running or a drive is unlocked.
- `/var/lib/evactis` (header backups, decryption journals) is **never** removed, not even by `apt purge`. Without it, recovery keys for drives encrypted on that Station stop working.
- VeraCrypt goes to `/usr/local/bin/veracrypt` only if VeraCrypt 1.26.31 is not already installed, and is removed again with the package.
- The bundled VeraCrypt is VeraCrypt's unmodified source, built by `scripts/build-veracrypt.sh`. `vendor/VERACRYPT-BUILD.txt` records the source hash, PGP key, `SOURCE_DATE_EPOCH` and binary hash, with VeraCrypt's licence alongside. **Open item:** legal review of redistributing VeraCrypt binaries (decisions.md).

## Verifying a download

```bash
sha256sum -c --ignore-missing SHA256SUMS            # Linux
Get-FileHash .\EvactisUnlocker-<v>-setup.exe        # Windows, compare with SHA256SUMS
```

`SHA256SUMS` itself is not yet signed. Publish it through a channel users trust, or sign it (for example with a project PGP key) before wide distribution.
