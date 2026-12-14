# Testing

## How to run

```bash
cd jetson/poc
python3 -m pytest -m "not integration"   # unit tests: no root, no hardware
sudo python3 -m pytest                   # + integration: real VeraCrypt volumes on loop devices
```

Integration tests never touch USB drives. They build disk-image files and attach them as loop devices.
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

## Results

| Date | Environment | Result |
|---|---|---|
| 2026-12-14 | x86_64 Ubuntu 24.04 container, Python 3.13, VeraCrypt 1.26.31 (official .deb), exfatprogs 1.2.2, FUSE (no dm-crypt) | **43 passed** (34 unit + 9 integration), 5 min 42 s |
| 2026-12-14 | **Emulated Jetson userland**: qemu arm64 `ubuntu:18.04`, Python 3.6.9, VeraCrypt 1.26.31 built by `build-veracrypt.sh`, util-linux 2.31.1, exfat-utils 1.2.8, host kernel | 41 passed, **2 failed**: real bug (CLI crash on non-ASCII output under C locale, Python 3.6 only). Fixed. **Rerun under C locale: 38/38 passed** (all unit tests, both CLI tests, decryption end-to-end for layouts A and B on exfat-utils 1.2.8), 26 min |
| 2026-12-14 | x86_64 container (as row 1): **decryption suite** | End-to-end A + B: **2 passed** (4 min). Failure + power-loss suite: **17 passed, 1 skipped** (33 min). The skip was the RAM-staging test: a stacked `/dev/shm` mount defeated its skip check. Fixed in test and engine (`findmnt` last line = mount in effect). **Rerun: RAM-staging test passed** (staging on tmpfs refused). The same rerun repeated 13 more decryption tests, all passing until the run hit its time limit |
| — | Real Jetson Nano (JetPack 4.6.x, kernel 4.9, dm-crypt) | not run: needs hardware ([runbook](phase2-runbook.md) step 3) |
| — | Real USB drives on the Jetson | not run: runbook steps 5–7 |
| — | Windows 10 / 11 interoperability | not run: `windows-test-images/README.md` or runbook step 8 |

## Limits of what has been proven so far

- **Power-loss simulation is a process kill, not a real power cut.** Data the kernel had cached but not yet written still reaches the image file. The engine `fsync`s every staged file, the manifest and the journal, but only a real power cut (runbook step 12) proves the ordering.
- The CLI `decrypt` path on a real USB drive (`BlockDisk`: partition nodes, udev) is only exercised on hardware. The tests drive the same engine through `ImageDisk`.

- The emulated run uses the **host kernel**, not Jetson kernel 4.9. dm-crypt, USB and real flash behaviour are untested.
- No real USB flash drive has been written yet. Write speed, unexpected-removal behaviour and controller quirks are unknown.
- Windows behaviour (format prompt, mounting a Linux-made Argon2id volume) is untested.
