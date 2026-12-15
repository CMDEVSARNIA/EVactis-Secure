# Testing

## How to run

```bash
cd jetson/engine
python3 -m pytest -m "not integration"   # unit tests: no root, no hardware
sudo python3 -m pytest                   # + integration: real VeraCrypt volumes on loop devices
```

Integration tests never touch USB drives. They build disk-image files and attach them as loop devices.
The full engine integration suite takes about 45 minutes. Where a runner limits job length, run it in batches:
`tests/integration/test_erase_volumes.py` (~1.5 min), `test_loop_volumes.py` (~8 min), then `test_decrypt.py` in three parts:
`-k "not power_loss"` (~14 min), `-k "power_loss and (stage_file or STAGED or REFORMATTING or zeroed)"` (~13 min),
`-k "power_loss and not (stage_file or STAGED or REFORMATTING or zeroed)"` (~10 min).
They need root, FUSE, `losetup`, `sfdisk`, `mkfs.exfat` and VeraCrypt 1.26.31.

## Test inventory

| Area | Test | Kind |
|---|---|---|
| Device guard | lsblk parsing (util-linux 2.31 strings and newer typed JSON); SD-root and **USB-boot** disks protected; swap and mounted disks protected; non-USB / partition / read-only / tiny devices rejected; loop devices only with a test flag; identity change detected | unit |
| Secrets | Redacted repr; wipe zeroes buffer; newline/NUL rejected; password **never in argv** for create/open/change/restore, delivered on stdin | unit |
| Engine rules | Full format only (no `--quick`); AES + Argon2id; disallowed KDF refused; unsupported VeraCrypt version refused | unit |
| Layout | Layout B detection needs 55AA **and** type 0xDA; sfdisk script | unit |
| Create + verify | Layout A with Argon2id and with PBKDF2-SHA-512; layout B. Probe written, read back read-only, hash compared; **probe plaintext absent from raw device** | integration |
| Wrong password | Rejected; nothing left open | integration |
| Accidental-format recovery | First 128 KiB zeroed → normal open fails → open via embedded backup header → `restore-headers` → data hash intact | integration |
| Password change / header backup | Old password fails (primary and embedded backup); new works; external backup (0600) revives old password; data intact | integration |
| Mount safety | Refuses non-empty mount point; detects "not actually mounted" | integration |
| CLI | `create` end to end on a loop device with fd-supplied password, output contains no password; wrong confirmation writes nothing | integration |
| **Decrypt: end to end** | Layouts A and B. Non-ASCII names, empty file, empty folder, deep nesting. Result is a standard MBR (type 0x07) + exFAT drive, hash-identical, mounted **without** VeraCrypt. Old volume can't be opened (primary or backup header). Staging destroyed. Journal holds no file names or password | integration |
| Decrypt: confirmation gate | Declining stops at `STAGED_VERIFIED` with the drive untouched; resume completes | integration |
| Decrypt: wrong drive / wrong password | Resume on a different drive refused; wrong password changes nothing | integration |
| Decrypt: insufficient space | Staging on a 16 MiB filesystem for 24 MiB of data: refused in `PREFLIGHT`, nothing changed | integration |
| Decrypt: RAM staging | Staging on tmpfs refused (a power cut would lose the only copy) | integration |
| Decrypt: corrupted staging copy | Detected by re-hash; job returns to `STAGING`; original untouched; resume completes | integration |
| Decrypt: failed final verification | Tampered restored file: success **not** reported; back to `RESTORING` with staging kept; resume completes | integration |
| **Decrypt: power loss ×11** | Child process SIGKILLed mid-staging, at `STAGED`, `STAGED_VERIFIED`, `REFORMATTING`, **after headers wiped but before the partition table** (A and B), at `RESTORING`, mid-restore (A and B), at `VERIFYING`, at `CLEANUP`. Then mappings, mounts and loops are torn down (simulated reboot) and the job resumes in a fresh process. Asserts: before the point of no return the encrypted drive still opens with identical content; after it the staging copy exists; every resume ends `COMPLETE` with hash-identical files | integration |

| **Erase: crypto-erase** | Real VeraCrypt volumes, layouts A and B (B with the volume at 1 MiB inside the 0xDA partition): open before (control); after crypto-erase, the right password opens **neither the primary nor the embedded backup header** | integration |
| Erase: regions and failures | Header areas found from the MBR for layout B; only key areas touched (the middle of the drive unchanged); a drive that drops writes fails the read-back with "destroy it physically"; a cancelled wipe has already destroyed the keys; size not a multiple of 4 KiB | unit |
| Erase: full wipe | Every byte zero and read back with `O_DIRECT` on a real block device (loop), so the check reads the device, not the page cache | integration |
| Erase: header backups | This drive's backups deleted (including metadata); another drive's and a same-serial different-model backup kept; a serial-less drive with several candidates keeps them all, and with one deletes it | unit |

### Station (`jetson/station`, Phase 4)

| Area | Test | Kind |
|---|---|---|
| Helper protocol | Valid request parses; bad JSON, unknown command, extra/missing args, non-`/dev` paths, `/dev/mmcblk0`, shell metacharacters, empty or newline passwords, short new passwords, bad layout, partial identity, wrong confirm word, path-traversal op id, oversize lines all rejected; secrets never echoed in errors | unit |
| Helper access control | Socket is 0660; an allowed uid gets answers; a non-allowed uid is refused (`forbidden`) | unit |
| API security | DNS-rebinding Host rejected; cross-origin POST rejected; POST without CSRF token rejected; CSP / no-store / X-Frame-Options set; 422 errors never echo the password; extra fields rejected; weak password refused before reaching the helper; history contains no password; recovery key released once; helper refusals map to 409; decrypt confirm needs the exact word; password policy table | unit |
| Recovery (D8) | Key format (8×4 Crockford base32, unique), forgiving input normalisation, garbage rejected, header backups found newest first; drive classification | unit |
| **Helper lifecycle** | On a real VeraCrypt volume, through the helper service: identity mismatch refused → encrypt with **proven recovery** (stages, progress 100 %, op event emitted) → key handed out once → unlock → write → refuse verify while unlocked → lock → wrong password fails cleanly → change password → recover with key typed sloppily → verify → read back → staging outside approved roots refused → decrypt, **cancel at the gate** (drive unchanged, staging destroyed) → decrypt again and confirm → plain drive. No password or key in logs, operation records or events | integration |
| Unexpected removal | An unlocked drive vanishes → monitor unmounts, closes the volume, emits `unexpected_removal` | integration |
| Staging drive | Plain exFAT drive mounted as staging, listed as a location, refused as an encryption target while mounted, unmounted | integration |
| Recovery engine | Create with proven recovery; key not present in any stored file; backup is 0600; recovery key is not the live password; recover after a "forgotten" password | integration |
| **Kiosk end to end** (`tests/e2e/run.sh`) | Headless Chromium against the real helper server, socket and API (running as a separate unprivileged user): wrong serial confirmation refused; weak password refused; encrypt (layout B) with progress; recovery key reveal (Done disabled until acknowledged); unlock, write a file, lock; forgot password → recovery key; decrypt with gate confirmation; history page shows no secrets; zero console or CSP errors | e2e |

### Windows Unlocker (`windows/`, Phase 5)

| Area | Test | Kind |
|---|---|---|
| Driver ABI | All 35 `MOUNT_STRUCT` offsets and `UNMOUNT_STRUCT` match a golden layout compiled from VeraCrypt 1.26.31's headers with mingw-w64 (Windows x64 ABI); IOCTL codes equal `CTL_CODE` values | unit (any OS) |
| Serializer | Every written field; bad drive numbers, non-disk paths, embedded NUL, over-long path or password, wrong buffer size rejected; driver results parsed | unit |
| Secrets | UTF-8 (accented and CJK), wiped on Dispose, lone surrogate / NUL / over-128-byte rejected | unit |
| Orchestration | Fake driver: correct volume path and letter; password present during the call, **same buffer zeroed after**; driver errors mapped; unsupported VeraCrypt or non-candidate drives never reach the driver; lock maps files-open; shell notified | unit |
| Policy | Version allow-list fails closed (missing, too old, unvalidated, driver mismatch) | unit |
| Build | Core, Windows adapters and WPF app build with warnings as errors (Microsoft .NET 8.0.428 SDK on Linux) | build |
| On Windows | W1–W11 in [phase5-windows.md](phase5-windows.md) §6 | **not run** |

## Results

| Date | Environment | Result |
|---|---|---|
| 2026-12-14 | x86_64 Ubuntu 24.04 container, Python 3.13, VeraCrypt 1.26.31 (official .deb), exfatprogs 1.2.2, FUSE (no dm-crypt) | **43 passed** (34 unit + 9 integration), 5 min 42 s |
| 2026-12-14 | **Emulated Jetson userland**: qemu arm64 `ubuntu:18.04`, Python 3.6.9, VeraCrypt 1.26.31 built by `build-veracrypt.sh`, util-linux 2.31.1, exfat-utils 1.2.8, host kernel | 41 passed, **2 failed**: real bug (CLI crash on non-ASCII output under C locale, Python 3.6 only). Fixed. **Rerun under C locale: 38/38 passed** (all unit tests, both CLI tests, decryption end-to-end for layouts A and B on exfat-utils 1.2.8), 26 min |
| 2026-12-14 | x86_64 container (as row 1): **decryption suite** | End-to-end A + B: **2 passed** (4 min). Failure + power-loss suite: **17 passed, 1 skipped** (33 min). The skip was the RAM-staging test: a stacked `/dev/shm` mount defeated its skip check. Fixed in test and engine (`findmnt` last line = mount in effect). **Rerun: RAM-staging test passed** (staging on tmpfs refused). The same rerun repeated 13 more decryption tests, all passing until the run hit its time limit |
| 2026-12-14 | x86_64 container (as row 1), after the erase feature: **whole engine suite**, run in batches | Unit **51 passed**. Integration **34 passed**: erase 3, loop volumes 11, decryption 20 (9 + 6 + 5, all 11 power-loss points) |
| 2026-12-14 | Emulated Jetson userland (Python 3.6.9, arm64 18.04): erase unit tests | **9 passed** |
| 2026-12-15 | Emulated Jetson OS (qemu arm64 `ubuntu:18.04`): **release `.deb`** | `dpkg -i` with every network route except apt poisoned: installs in 26 s from bundled, hash-checked VeraCrypt and wheels; desktop account from `SUDO_USER`; Station runs (401 without session, login, VeraCrypt 1.26.31); reinstall keeps the account; remove deletes everything it installed, including its VeraCrypt; purge deletes settings and History; `/var/lib/evactis` header backups kept both times. Not tested: refusal while an operation runs |
| 2026-12-15 | Windows installer (build host, Linux) | Builds (NSIS 3.09, 64-bit); payload is exactly the app, font licence and uninstaller (7-Zip listing); Authenticode signing hook verified with a throwaway self-signed certificate. **Not run on Windows**: Wine crashes on start in the build container |
| — | Real Jetson Nano (JetPack 4.6.x, kernel 4.9, dm-crypt) | not run: needs hardware ([runbook](phase2-runbook.md) step 3) |
| — | Real USB drives on the Jetson | not run: runbook steps 5–7 |
| 2026-12-14 | Windows Unlocker core (.NET 8, Linux) | **31 passed**; full solution builds |
| 2026-12-14 | Emulated Jetson OS: `install.sh` end to end (no systemd) | Install + idempotent re-run OK; API as `evactis-api` reaches the root helper; Host and CSRF guards active. **Found and fixed 5 deployment bugs** (see dev log) |
| — | Windows 10 / 11 interoperability | not run: `windows-test-images/README.md` or runbook step 8 |

## Limits of what has been proven so far

- **Power-loss simulation is a process kill, not a real power cut.** Data the kernel had cached but not yet written still reaches the image file. The engine `fsync`s every staged file, the manifest and the journal, but only a real power cut (runbook step 12) proves the ordering.
- The CLI `decrypt` path on a real USB drive (`BlockDisk`: partition nodes, udev) is only exercised on hardware. The tests drive the same engine through `ImageDisk`.

- The emulated run uses the **host kernel**, not Jetson kernel 4.9. dm-crypt, USB and real flash behaviour are untested.
- No real USB flash drive has been written yet. Write speed, unexpected-removal behaviour and controller quirks are unknown.
- Windows behaviour (format prompt, mounting a Linux-made Argon2id volume) is untested.
