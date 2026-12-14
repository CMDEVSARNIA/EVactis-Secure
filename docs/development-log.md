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
