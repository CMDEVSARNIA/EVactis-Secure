# Development Log

## 2026-12-14 — Phase 1 (research, no hardware)

- The repository was empty. The Jetson was not available, so the on-device inspection was deferred (owner's instruction).
- Wrote `scripts/jetson-inspect.sh` (read-only). It passes ShellCheck and was dry-run on a non-Jetson Linux host, where every section degraded gracefully.
- Research findings:
  - JetPack 4.6.6 / L4T R32.7.6 is the final release for the original Nano. JetPack 4 is EOL (Nov 2024). Ubuntu 18.04 / kernel 4.9.
  - VeraCrypt 1.26.31 (2 Nov 2026) is current. Official arm64 `.deb`s exist only for Ubuntu 24.04/26.04 and Debian 13, so the original Nano needs a source build.
  - VeraCrypt Windows CLI accepts passwords only through `/p` on the command line. Linux CLI supports `--stdin`.
  - VeraCrypt recommends against wear-levelling media for volumes (old headers survive password changes).
  - VeraCrypt has Argon2id for non-system volumes (≈1.26.29). cryptsetup's TCRYPT support covers PBKDF2-based VeraCrypt volumes only.
  - VeraCrypt GUI has "Permanently Decrypt" for partitions and drives. Resume semantics are undocumented, so we won't automate it.
- Proposed: VeraCrypt device-hosted volume. Windows integration through the VeraCrypt driver interface (not the CLI). Jetson-only permanent decryption with LUKS2 staging that is crypto-erased afterwards.
- Opened decisions D1–D11.

## 2026-12-14 — Phase 2 prep (no hardware)

Owner approved D1–D6 as recommended.

Environment: cloud container (x86_64 Ubuntu 24.04, root, loop devices, FUSE, **no device-mapper**), plus Docker with qemu arm64 emulation of `ubuntu:18.04`. That gives the Jetson Nano's userland and CPU architecture, with the host kernel.

Findings:
- **VeraCrypt 1.26.31 builds on Ubuntu 18.04 arm64** (`NOGUI=1`, GCC 7, wxBase 3.0.4, libfuse 2.9.7) and passes `--test`. 7.5 min under emulation.
  - Upstream's `source_date_epoch.sh` fails on 18.04. `build-veracrypt.sh` pins `SOURCE_DATE_EPOCH` to the release date. Worth reporting upstream.
- Source tarball and `.deb` verified with PGP against the pinned key `5069A233D55A0EEB174A5FC3821ACD02680D16DE`.
- **Argon2id** is selected with `--hash=Argon2id`. Cross-architecture: an arm64-created Argon2id volume opens on x86, and an x86-created one opens on arm64.
- **VeraCrypt on Linux uses kernel dm-crypt by default** and FUSE only as a fallback (`nokernelcrypto`). So Argon2id costs nothing in Jetson unlock speed. This removes the main D3 trade-off.
- Linux CLI: `--stdin` works for create and mount. Change-password, header backup and header restore have **no non-interactive mode**, so they are driven by answers on stdin, in the prompt order verified for 1.26.31. Hence the strict version pin.
  - Header restore and backup need `--random-source` (otherwise VeraCrypt asks for 320 typed characters).
- Verified behaviours:
  - The embedded backup header recovers a volume whose first 128 KiB was zeroed (simulated accidental format).
  - A password change also re-keys the embedded backup header, so the old password fails on both.
  - An **external header backup revives the password current at backup time**. Confirms the D8 mechanism and the "password change ≠ revocation" limitation.
  - Wrong password and "not a volume" are indistinguishable, as expected.
- **Lesson:** an early manual test "passed" while writing to the plain mount-point directory, because the mount had failed. `fs.verify_mounted()` now fails closed unless the mount point really is the decrypted device. A test covers it.
- Layout B: an MBR with a single 0xDA partition at 1 MiB is written with `sfdisk --wipe always`. The VeraCrypt volume lives in partition 1, and the partition table survives volume creation.

Built: `jetson/engine` (Python 3.6-compatible CLI + engine), 34 unit tests, 9 integration tests on loop devices, and `scripts/build-veracrypt.sh`. Generated two Windows test images (not in git).

## 2026-12-14 — Phase 3 prep: permanent decryption engine (no hardware)

- Emulated-Jetson run of the Phase 2 suite: 41/43 passed. **Both failures were a real bug.** Python 3.6 in a C/POSIX locale (SSH sessions, systemd services) encodes stdout as ASCII, so the CLI crashed printing "—". Fixes: CLI output is ASCII-only, and stdout/stderr are wrapped as UTF-8 with replacement on Python 3.6. Python ≥ 3.7 never shows this (UTF-8 locale coercion), which is why only the emulated stack caught it.
- **D6 amended (owner-approved):** staging is a VeraCrypt container file, not LUKS2. LUKS2 needs device-mapper, which the build environment lacks, so it could only be tested on the Jetson.
- Built `evactis_engine/decrypt.py`: a journaled state machine, `PREFLIGHT → STAGING → STAGED → STAGED_VERIFIED → [confirm] → REFORMATTING → RESTORING → VERIFYING → CLEANUP → COMPLETE`.
  - Journal writes are atomic (temp file + fsync + rename + directory fsync). The journal holds no file names, no hashes and no password; the manifest lives inside the encrypted staging container.
  - Walks raw **byte** paths, so it's independent of locale, and non-UTF-8 names round-trip.
  - Self-healing: a bad staging copy returns to `STAGING` (original untouched); a failed final verification returns to `RESTORING` (staging kept). Success is never reported without a full hash match on a plain, non-VeraCrypt mount.
  - Reformat wipes the first and last 1 MiB (both VeraCrypt header areas), then writes an MBR with one type-0x07 partition at 1 MiB and a fresh exFAT that keeps the original label.
  - Staging container: Argon2id, quick format (file only; quick format on drives is refused in code). It's destroyed by overwriting both 128 KiB header areas, then unlinked.
  - Preflight refuses staging in RAM (tmpfs), FAT32 staging for containers ≥ 4 GiB, and insufficient space (budget: files rounded up to 128 KiB clusters, +10 %, +32 MiB).
- Fixed: `fsck.exfat -V` exits 16 even on success, so the exfatprogs/exfat-utils detection now keys on output, not exit code.
- New CLI commands: `decrypt`, `decrypt-resume`, `decrypt-status`. Added `docs/recovery.md` and Phase 3 hardware steps to the runbook.

## 2026-12-14 — Phase 4: Evactis Station (no hardware)

Owner decisions: D7 = local only (kiosk on the Jetson's display, API on loopback); D8 = recovery key shown once plus a header backup on the Station.

- `evactis_poc` was renamed `evactis_engine` (now a library, plus an admin CLI). The drive abstraction moved to `disk.py`, with `prepare_volume_target()` for layout B.
- **Recovery (D8)** in `recovery.py`: a 160-bit Crockford-base32 key (no I/L/O/U; typing is forgiving).
  - The volume is created with the key, the header is backed up under the key, and the password is set to the user's.
  - **Recovery is proven at creation** (backup restored once, then the password re-set and verified).
  - Test: change the password, "forget" it, recover with the key typed in lowercase with spaces.
- VeraCrypt create progress is parsed from its `Done: NN%` output.
- **evactis-helper** (root, stdlib, Python 3.6): JSON-lines over a Unix socket, SO_PEERCRED allow-list, per-field schemas, one running operation at a time, drive monitor with unexpected-removal cleanup, the decryption confirmation gate (password re-entered at confirm), and staging-drive mounting.
- **evactis-api** (FastAPI 0.124.4 / Pydantic 2.10.6 / Uvicorn 0.33.0 on Python 3.8, **verified to install on Ubuntu 18.04 arm64**): loopback only; Host/Origin/CSRF checks; validation errors never echo input; password policy; SQLite history.
- **Kiosk UI**: vanilla JS, strict CSP, drive strings via `textContent` only. A recovery-key reveal that must be acknowledged; a typed-serial confirmation for erasing; a typed `DECRYPT` plus password at the decryption gate.
- **Deployment**: systemd units (helper: no network, capability limit; API: full sandbox), a udev no-automount rule, a kiosk launcher, and an idempotent `install.sh`.
- Bugs found by tests while building:
  - `emit(kind, **data)` collided with `kind=` in operation events, so **every operation-finished event raised and was lost** (the API history never recorded outcomes). Fixed; tests now fail on any exception in a background thread.
  - The API's audit helper had a duplicate `path` argument. It would have crashed every drive endpoint.
  - SQLite UPSERT needs 3.24; Ubuntu 18.04 has 3.22. Replaced with INSERT OR IGNORE + UPDATE.
  - pip < 25 needs `distutils`, which 18.04's Python 3.8 lacks. Pinned pip 25.0.1 (the last release for 3.8).
  - lsblk reports filesystem types only via udev; the helper now probes with `blkid -p` when they're missing.
  - Whole-disk exFAT/FAT also ends sector 0 with 55AA, so classification checks filesystems before partition tables.
  - Found while writing the docs: there was no way to mount a second USB drive as a staging location. Added `staging_mount`/`staging_unmount`.
- Test-hygiene lessons: never call `veracrypt -u` without a target in shared environments (it dismounts every volume, and it killed a parallel run). All cleanups are now scoped to the test's own image. Never `pgrep -f` a pattern that also matches the shell wrapper.

## 2026-12-14 — Phase 4 deployment fixes, Phase 5: Windows Unlocker

Deployment bugs found by the emulated Ubuntu 18.04 arm64 install test, all fixed:
1. `python -I` ignores `PYTHONPATH`, so **neither systemd service could start**. Added isolated launchers in `/opt/evactis/bin`.
2. `python3.8-distutils` is a virtual package on 18.04 (provided by `python3-distutils`); without it pip cannot bootstrap. My first diagnosis (the pip version) was wrong and was corrected by a direct probe.
3. `/etc/udev/rules.d` may not exist; the installer now creates it.
4. `~/.config` of the kiosk user was created root-owned (Chromium could not write its profile).
5. The helper created `/run/evactis` with mode 0700 (strict umask), so **the API could not reach the socket**. The E2E harness had masked this by fixing the mode itself. Now explicit `0750`. The API now returns 503 "drive service not reachable" instead of 500.

E2E harness: an ambiguous Playwright selector (`text=Restore access` also matched a heading) stalled the browser test. Submit buttons are now selected structurally.

Phase 5 (Windows Unlocker):
- Read VeraCrypt 1.26.31 driver and GUI source for the mount interface (single `TC_IOCTL_MOUNT_VOLUME` with packed `MOUNT_STRUCT`; the driver creates the drive letter; UTF-8 passwords; no caller check in the driver).
- **Golden layout tool**: extracts structs verbatim from VeraCrypt's headers, compiles them with mingw-w64 for the Windows x64 ABI, and reads the offsets back from assembly. All 35 hand-written offsets matched on first comparison. Same approach for the Windows storage structs.
- .NET 8 solution: Core (platform-neutral, tested), Windows adapters, WPF tray app (asInvoker, never admin). 31 tests. Ubuntu's source-built SDK lacks WPF targets, so Microsoft's SDK was used to build the app.
- Dropped the versioned Windows TFM: it pulled a 23 MB WinRT projection DLL the app never uses.
- Not run on Windows yet: test plan W1–W11 in `docs/phase5-windows.md`.

## 2026-12-14 — EVACTIS brand applied (Station, Unlocker, setup guide)

- Found the established EVACTIS brand in the owner's own material, not in this repo:
  - The pinned *EVACTIS Email Signatures* artifact: doorway-E logo geometry, the navy-panel-with-green-sill motif, Poppins, and the "Safe plans. Clear paths." tagline.
  - The phone-launcher `colors.xml` in Drive: palette sampled from evactis.ca. Navy `#0A2F5B`, greens `#71B143`/`#5D9518`/`#4C7B15`.
  - The owner chose this over the website-redesign direction.
- `shared/brand/`: logo and mark SVGs (on dark and on light) generated from that geometry, `tokens.css`, and Poppins bundled under the SIL OFL so the offline Station needs no web fonts. Note: the logo is **redrawn** from the signature artwork, not the master file.
- Station kiosk: navy header with the logo and green sill, Poppins, and brand colours. A test keeps its copy of the brand files identical to `shared/brand`. Buttons stay navy because white text on the brand green is below AA contrast at kiosk sizes.
- Windows Unlocker: brand brushes, Poppins embedded as resources, the logo as XAML paths generated from the same SVG, and an app/tray icon of the mark. Builds; not yet seen on Windows.
- Setup guide: rebuilt in the brand, with new screenshots. Caught and fixed a CSS rule that stretched the logo inside the Windows illustration.

## 2026-12-14 — Program mode: the Station as a desktop application (D7 amended)

Request: "run more as a program, so the Jetson can do other stuff as well". Desktop mode is now the default and kiosk an install option (`install.sh --mode desktop|kiosk --user NAME`).

A shared desktop means other local accounts and processes exist, and the old API trusted anything on loopback. Changes:
- **Sign-in.** Each API start writes a random launch token to `/run/evactis-api/launch-token` (0640, group `evactis-users`). `POST /api/login` exchanges it for an HttpOnly, SameSite=Strict session cookie; CSRF tokens are now per session. All other `/api` calls return 401 without a session; the UI shows "This window is signed out".
- **Launcher** `evactis-station` and an applications-menu entry, with a separate Chromium profile in its own window. Caught in design: passing the token in the URL argument would expose it to every local account through `/proc/*/cmdline`. The launcher instead writes a one-shot redirect page into the user's 0700 runtime directory. The E2E test runs the real launcher and fails if the token appears in the browser's arguments.
- **Drive ownership.** Unlocked drives are mounted for `EVACTIS_OWNER_USER` (from `/etc/evactis/station.env`), umask 077. Latent bug found by the new test: the helper created `/media/evactis` at 0700, so the owner could not reach its own files. Only the installer's pre-created 0755 directory had hidden this. The helper now enforces 0755 itself; the test was confirmed to fail without the fix.
- **Desktop isolation (udev).** USB drives are never automounted. EVACTIS partitions (0xDA), unrecognised whole drives (Layout A looks like random data) and VeraCrypt mappings are hidden from the desktop, so a disk utility never offers to format them. While an operation runs, the helper adds a runtime rule in `/run/udev/rules.d` hiding that drive completely, so the desktop cannot mount a half-restored exFAT partition a second time during decryption. Rules pass `udevadm verify` (systemd 255); needs re-checking on the Jetson's systemd 237.

Tests: API 24 (no-session 401, wrong token, forged cookie, cross-session CSRF, cookie flags, token file 0640); udev hold 9; helper lifecycle 4 with the new owner-only access test (owner can write and read; another uid cannot list or read); browser E2E passes through the real launcher.

Not verifiable here: a real GNOME/Unity session with udisks2 on the Jetson (automount behaviour, file manager showing `/media/evactis/*`), Chromium `--app` windows on JetPack, and whether its Chromium is a deb or a snap (a snap could not read the redirect page in `/run/user`).

Emulated Jetson install (Ubuntu 18.04 arm64 under QEMU): both modes, both switches (desktop → kiosk → desktop), and an idempotent rerun all pass. Desktop mode without `--user` refuses. Token file `-rw-r----- evactis-api evactis-users`. The launcher works for the desktop account: redirect page 0600 in a 0700 directory, token not on the command line. API: 401 without a session, login and session OK, 403 without CSRF, 400 for a foreign Host. Found: an account outside `evactis-users` was told "service not running", because it cannot see into `/run/evactis-api`. The launcher now checks the group first. Test-harness note: 18.04 has no `setpriv`; `su` gives the same groups. Offline use is now recommended in both modes. The guide adds a clock check, because an offline Jetson cannot set its time and History records times.

## 2026-12-14 — Erase: crypto-erase and full wipe

Request: a way to "nuke" a drive from the Station. Built:
- `evactis_engine/erase.py`.
  - **Crypto-erase** zeroes the VeraCrypt header areas at both ends of the volume, plus the first and last MiB of the drive, then reads them back. Caught while reading the layout code: on Layout B the header sits at 1 MiB, at the partition start. A plain "zero the first MiB" (what `layout.zero_ends` does for decryption) would have missed it. The erase reads the partition's position from the MBR.
  - **Full wipe** crypto-erases first, then writes zeros over the whole drive with O_DIRECT and reads it all back, also O_DIRECT, so the check reads the drive and not the page cache. Zeros rather than random data, so the check is exact and the drive reads as blank afterwards.
- **Header backups** for the drive are deleted once the keys are verifiably gone; files are overwritten before unlinking. For a serial-less drive with several candidate backups, all are kept and the user is told why.
- Helper `erase` and `op_cancel` (stopping a wipe; keys are already destroyed by then). API `POST /api/drives/erase` and `POST /api/ops/{id}/cancel`. UI under **Erase**, with typed serial digits and `ERASE`. A stopped or failed wipe still reports that the keys were destroyed.
- Pre-existing bug found by a new test: a malformed op id in `/api/ops/{id}` paths raised an unhandled validation error (500). These are now validated path parameters (422).

Tests: engine 9 unit tests (image files) and 3 integration tests. With real VeraCrypt volumes, Layout A and B no longer open after crypto-erase, from the primary or the embedded backup header; the controls open before the erase. The wipe on a loop device uses O_DIRECT for all 6 data opens. Helper: one integration test covering refusals (blank drive, wrong identity, no confirmation, unlocked), crypto-erase (backup deleted, password fails, drive reads blank), stopping a wipe, and a full wipe. API: 5 tests. Browser E2E: wipe step, including the lowercase `erase` refusal.
