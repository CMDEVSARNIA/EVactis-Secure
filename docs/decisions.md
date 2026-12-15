# Decisions Requiring Approval

Status key: **PENDING** (awaiting the product owner) · **APPROVED** · **REJECTED**

D1–D6 were approved by the product owner on 2026-12-14 as recommended. D7–D11 are still pending; each is needed before the phase noted.

---

## D1 — Station hardware platform · **APPROVED 2026-12-14**: (a) original Nano for development/PoC; choose (b) or (c) before shipping

The original Jetson Nano is stuck on Ubuntu 18.04 with kernel 4.9. Both are end-of-life, and the kernel gets no more security fixes. The GPU does nothing for this workload.

| Option | Pros | Cons |
|---|---|---|
| a. Original Nano as an **offline appliance** (no inbound network, local kiosk UI, Ubuntu Pro ESM for userspace) | Uses the hardware you have | Unpatched kernel. Old toolchain makes the VeraCrypt build riskier. Python 3.8 is EOL as well |
| b. Jetson Orin Nano (JetPack 6, Ubuntu 22.04) | Supported. Current packages. Official VeraCrypt arm64 builds are closer | New hardware cost |
| c. Any supported arm64/x86 mini-PC (e.g. Ubuntu 24.04) | Official VeraCrypt packages. Cheapest supported path | Not a Jetson. Branding implications |

**Recommendation:** (a) for development and the proof of concept, since the hardware is on hand. Before any product ships, decide between (b) and (c). Write the code so it runs on all three (no Jetson-specific dependencies).

---

## D2 — On-drive layout · **APPROVED 2026-12-14**: build and test both. Choose **B** if Windows testing confirms it avoids the format prompt

| Option | What's on the drive | Honest claim | Windows behaviour (to verify in Phase 2) |
|---|---|---|---|
| **A. True whole-device** | VeraCrypt header at sector 0. No partition table. Every byte random-looking | "The entire device is encrypted" | Disk is RAW. Explorer offers to **format** it and Disk Management offers to **initialise** it. One click destroys data [Likely] |
| **B. Single protected partition** | 512-byte MBR with one partition of a non-Windows type (e.g. `0xDA` "non-FS data") spanning the drive from 1 MiB. VeraCrypt volume fills that partition | "All stored data, including the file system, is encrypted. Only a standard partition table is unencrypted" | No recognised partition type, so Windows assigns no drive letter and shows **no format prompt** [Guessing]. Stable VeraCrypt mount path |

In option B, the plaintext partition table reveals only "one partition of type X, size Y". The size is visible from the USB descriptors anyway. It contains no user data and no filesystem. It does **not** meet the strict reading of "entire physical device encrypted", so marketing must say "all stored data" instead.

**Recommendation:** Phase 2 builds **both** and tests them on real Windows 10 and 11 machines. **Choose B if it removes the format prompt.** The prompt is the most likely way users lose data, and data preservation is a top-level requirement. Choose A only if the literal "entire device" claim matters more to you than that risk.

---

## D3 — Password key-derivation function · **APPROVED 2026-12-14**: Argon2id, conditional on the Jetson build (condition met in emulation, see dev log). Fallback: PBKDF2-SHA-512

| Option | Pros | Cons |
|---|---|---|
| a. **Argon2id** (VeraCrypt ≥ 1.26.29) | Memory-hard: far stronger against GPU cracking of a stolen drive | Every Windows PC needs VeraCrypt ≥ 1.26.29. Jetson must unlock through VeraCrypt (FUSE), not kernel dm-crypt. Needs a recent VeraCrypt to build on 18.04 |
| b. PBKDF2-HMAC-SHA-512, default PIM (500k iterations) | Works with every VeraCrypt ≥ 1.17 and with the Jetson's built-in cryptsetup (fast kernel unlock) | Weaker against offline GPU attacks. Relies more on password strength |

**Recommendation:** (a) if Phase 2 shows VeraCrypt 1.26.31 builds and runs reliably on the Jetson. Otherwise (b), with a stricter password policy (minimum 14 characters, or a 5-word passphrase, checked with a strength estimator).

---

## D4 — Inner filesystem · **APPROVED 2026-12-14**: exFAT

| Option | Pros | Cons |
|---|---|---|
| **a. exFAT** | Native on Windows, macOS and modern Linux. No 4 GB file limit | No journal: more corruption risk on unexpected removal. Kernel 4.9 needs FUSE tools |
| b. NTFS | Journaled, more resilient to yanking | Linux needs ntfs-3g (slower on the Jetson). macOS read-only |
| c. FAT32 | Universal | 4 GB file limit. No journal |

**Recommendation:** (a) exFAT, with Unlocker mounting the volume as a *removable medium* so Windows disables write caching on it [Likely]. Unexpected-removal handling is tested in Phase 6.

---

## D5 — Windows unlock integration · **APPROVED 2026-12-14**: VeraCrypt driver interface; (i) user-installed VeraCrypt for pilots, (ii) after legal review

*Implementation (Phase 5):* mount and unmount through `DeviceIoControl` on `\\.\VeraCrypt`, with the struct layout verified against VeraCrypt 1.26.31 headers. Allow-list: 1.26.31 only, so each new VeraCrypt release needs re-validation. See docs/phase5-windows.md.

**Recommendation:** use the VeraCrypt driver's mount interface directly from Evactis Unlocker (assessment §4.1, option C). The CLI is rejected because it puts the password in the process command line.

Sub-decision: **how does VeraCrypt reach the user's PC?**
- (i) User installs VeraCrypt themselves. We document a supported version range.
- (ii) Our installer runs the **unmodified** official VeraCrypt installer. Needs legal review of TrueCrypt License 3.0 obligations and the trademark limits.

Recommendation: (i) for pilot users, (ii) for the commercial product after legal review.

---

## D6 — Permanent decryption design · **APPROVED 2026-12-14, amended same day**: Station only; staging is a **VeraCrypt container file** (was LUKS2) on a second drive; file-level copy by default

1. **Where:** Station only. Unlocker shows "Use Evactis Station" (assessment §4.5). **Recommended.**
2. **Staging target:** a second USB drive or SSD by default, with an encrypted LUKS2 staging volume that is crypto-erased afterwards. The Jetson's local storage is allowed only when it has enough free space. **Recommended.**
   - *Amendment (owner-approved 2026-12-14):* the staging area is a VeraCrypt container **file** on an existing filesystem of the staging drive, not LUKS2.
     - Same engine as the product. Fully testable without device-mapper (LUKS2 could not be tested in the build environment).
     - The staging drive is not reformatted. It needs ≥ used size + 10% + 32 MiB, must not be in RAM, and cannot be FAT32 if the container exceeds 4 GiB.
     - Crypto-erase: both header areas are overwritten, then the file is deleted.
3. **Copy method:**
   - **File-level** (staging needs only the used space; hash manifest per file). **Recommended default.**
   - Image-level (bit-exact metadata; staging needs the full drive size). Offered as an "exact copy" option.

---

## D7 — How users reach the Station UI · **APPROVED 2026-12-14**: (a) local only. Kiosk browser on the Jetson's own display; API bound to 127.0.0.1; no network UI

**Amended 2026-12-14 (user request: "run more as a program, so the Jetson can do other stuff"):** still local only, but the default is now **desktop mode**: the Station is a program in the applications menu on a normal desktop, and the kiosk becomes an install option. A shared desktop means other local accounts and processes exist, so the API now requires a session obtained with a launch token that only members of `evactis-users` can read (SECURITY.md §3a).

| Option | Notes |
|---|---|
| **a. Local kiosk only** (HDMI display + keyboard/mouse or touchscreen; backend bound to 127.0.0.1) | Smallest attack surface. Passwords never cross a network. **Recommended**, essential if D1 = (a) |
| b. LAN web UI | Needs TLS, user authentication, CSRF protection, rate limiting. Passwords cross the network |

---

## D8 — Recovery credential model · **APPROVED 2026-12-14**: recovery key shown once (never stored) + header backup kept on the Station and exportable

Proposal (all standard VeraCrypt operations, no custom crypto):

1. At initialisation the Station generates a **recovery key**: high entropy, ≥ 128 bits, shown as word groups.
2. Create the volume with the recovery key. Take a **header backup**, which is protected by the recovery key. Then change the volume password to the user's password.
3. Recovery = restore the header from the backup using the recovery key, then set a new password.
4. The header backup file is stored on the Station (it is useless without the recovery key) and can be exported. The recovery key is shown **once**, for the user to print or write down. **The Station does not keep it.**

The consequence you must accept: whoever holds the recovery key plus the header backup can open that drive **forever**, until it is re-keyed (D9).

---

## D9 — Key rotation ("Re-key Drive") · PENDING · can defer to after v1

A password change does not revoke old passwords on flash media (assessment §3.2, §5.4). Proposal: add a "Re-key Drive" operation built on the decryption staging engine (decrypt to staging, re-initialise, restore). **Recommendation:** after v1. Document the limitation in v1.

---

## D10 — Optional pre-initialisation capacity test · PENDING

Fake-capacity USB sticks are common and lose data silently. Proposal: an optional (default-on for unknown brands) **destructive** write-and-read-back test before encryption. Cost: roughly doubles initialisation time.

---

## D11 — Commercial prerequisites · PENDING · before Phase 7

- Code-signing certificate for Windows binaries (OV or EV).
- Legal review: VeraCrypt licensing (Apache 2.0 + TrueCrypt 3.0), **including redistribution of the VeraCrypt binary bundled in the Station `.deb`** (unmodified, licence included; see docs/release.md), trademark use, export-control rules for encryption products in your jurisdiction.
