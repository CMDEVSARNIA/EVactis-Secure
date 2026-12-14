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

Built: `jetson/poc` (Python 3.6-compatible CLI + engine), 34 unit tests, 9 integration tests on loop devices, and `scripts/build-veracrypt.sh`. Generated two Windows test images (not in git).
