# Phase 1 — Technical Assessment

Status: **DRAFT, awaiting approval.** No destructive code exists in this repository.
Date: 2026-12-14

Confidence tags used throughout:

- **[Certain]**: backed by a primary source (vendor documentation or release notes) cited below.
- **[Likely]**: strong inference from documentation or well-known platform behaviour, not yet tested on our hardware.
- **[Guessing]**: plausible but unverified. Must be tested in Phase 2 before anything depends on it.

> **Important limitation of this assessment.** The Jetson was not available during Phase 1,
> so **no hardware was inspected**. Section 1 describes the board family from public
> specifications, not from the device. Run `scripts/jetson-inspect.sh` on the Jetson
> (read-only) and send back the report. Section 1 will then be replaced with measured facts.

---

## 1. Hardware findings (pending inspection)

### 1.1 First open question: which "Jetson Nano"?

The brief assumes the original Jetson Nano. NVIDIA sells two very different boards under the "Nano" name, and the whole software plan depends on which one you have:

| | Original Jetson Nano (2019) | Jetson Orin Nano (2023+) |
|---|---|---|
| CPU | 4× Cortex-A57 @ 1.43 GHz (ARMv8-A, with AES/SHA crypto extensions) [Likely] | 6× Cortex-A78AE [Likely] |
| RAM | 4 GB, or 2 GB on the 2GB dev kit [Likely] | 4 or 8 GB [Likely] |
| Newest software | JetPack 4.6.6 / L4T R32.7.6 (final release) [Certain] | JetPack 6.x, Ubuntu 22.04, kernel 5.15 [Likely] |
| OS | Ubuntu 18.04, kernel 4.9 [Certain] | Ubuntu 22.04 [Likely] |
| Vendor support | **End of life.** JetPack 4 security updates ended Nov 2024 [Certain] | Supported [Likely] |
| USB | 4GB dev kit: 4× USB 3.0 behind one internal hub, sharing 5 Gbit/s. 2GB dev kit: 1× USB 3.0 + 2× USB 2.0 [Likely] | 4× USB 3.2 [Likely] |
| Boot storage | microSD (dev kit) or 16 GB eMMC (production module) [Likely] | microSD / NVMe [Likely] |

`cat /proc/device-tree/model` answers this. The inspection script records it.

### 1.2 What the GPU contributes

Nothing. [Likely] Disk encryption runs on the CPU, either through the ARMv8 AES instructions in the kernel or through VeraCrypt's own code. The CUDA GPU is not used. This matters for Decision D1: a Jetson is a valid host for this product, but its main selling point (the GPU) is irrelevant here.

### 1.3 Expected throughput

USB flash write speed will be the bottleneck, not cryptography. [Likely] Cheap USB 3.0 sticks sustain roughly 15–80 MB/s of writes. A full-device encryption has to write every sector, so:

| Drive size | At 20 MB/s | At 80 MB/s |
|---|---|---|
| 32 GB | ~27 min | ~7 min |
| 128 GB | ~1 h 47 min | ~27 min |
| 256 GB | ~3 h 33 min | ~53 min |

The UI must be designed for operations that take hours, including the risk of a power failure during them.

---

## 2. Operating system findings

| Item | Original Nano | Source |
|---|---|---|
| Final JetPack | 4.6.6 (L4T R32.7.6), described by NVIDIA as the final JetPack 4 release | [Certain] NVIDIA EOL announcement |
| Base OS | Ubuntu 18.04 LTS, kernel 4.9 | [Certain] NVIDIA |
| Kernel security updates | **None** after JetPack 4 EOL (Nov 2024). NVIDIA points to paid third parties (Timesys, Codethink) | [Certain] NVIDIA / Canonical |
| Userspace security updates | Possible until 2028 through Ubuntu Pro ESM | [Certain] Canonical blog |
| Default Python | 3.6 (too old for current FastAPI and Pydantic). Python 3.8 is in the Ubuntu 18.04 archive | [Likely] |
| glibc | 2.27 | [Likely] |
| exFAT | No in-kernel driver in 4.9. Needs `exfat-fuse` + `exfat-utils` from universe | [Likely] |
| cryptsetup | 2.0.2 in the 18.04 archive. Can **open** VeraCrypt volumes (`--type tcrypt --veracrypt`) | [Likely] |
| Swap | Jetson images enable zram swap by default (compressed RAM, not disk) | [Likely] |

**Consequence:** the original Nano runs a kernel that will not get security fixes again. That is acceptable **only** if the Station is treated as an offline appliance: no inbound network services, no internet browsing, local UI only. See SECURITY.md §3 and Decision D1.

---

## 3. Encryption technology comparison

The constraint that settles this: **the Jetson must create the volume, and stock Windows 10/11 must open it.**

| Option | Jetson can create? | Windows can open? | Whole device? | Verdict |
|---|---|---|---|---|
| **VeraCrypt volume** | Yes, with the VeraCrypt Linux CLI (needs a source build on 18.04 arm64; see §6) [Likely] | Yes, with VeraCrypt's signed driver [Certain] | Yes. Device-hosted volumes can use a raw device or a partition [Certain] | **Recommended** |
| LUKS2 / dm-crypt | Yes, natively [Certain] | **No** maintained, signed Windows driver. LibreCrypt is abandoned [Likely] | Yes | Rejected: fails the Windows requirement. Used only for internal staging (§5) |
| BitLocker To Go | **No.** No Linux tool creates BitLocker volumes [Likely] | Yes, natively | Partition only | Rejected: Jetson cannot create |
| Custom format with our own crypto code | — | — | — | Rejected: the brief forbids it |

### 3.1 How a VeraCrypt device-hosted volume uses the drive [Certain: VeraCrypt volume-format spec]

```
offset 0          64 KiB          128 KiB                                   end-128 KiB     end
| primary header | hidden-volume  | ENCRYPTED DATA AREA (AES-256-XTS)        | backup header | backup hidden |
| (salt+enc.)    | header area    | contains the inner filesystem            | (embedded)    | header area   |
```

- **Headers**: salt plus encrypted header. No plaintext signature or magic bytes, so the drive is indistinguishable from random data.
- **Embedded backup header** at the end of the device. It allows recovery if the primary header is overwritten.
- **Partition table**: VeraCrypt neither needs one nor creates one. Whether we write one is Decision D2.
- **Filesystem metadata**: lives inside the encrypted data area. Fully encrypted.
- **Unused space**: encrypted only with a **full (non-quick) format**, which fills the data area with ciphertext. Quick format leaves earlier plaintext readable. **We will never use quick format.**

### 3.2 Can we honestly claim "the entire physical device is encrypted"?

Every host-addressable sector holds either encrypted headers or encrypted data, so the claim holds at the level of what the computer can read, **with two caveats that must appear in the product's documentation**:

1. **Wear-levelling.** [Certain] VeraCrypt's own documentation says flash controllers keep old copies of remapped blocks, which the host cannot address. It recommends **not** storing VeraCrypt volumes on wear-levelling devices, because old headers can survive a password change. Two consequences:
   - Plaintext that was on the stick *before* encryption may survive in remapped NAND cells. A forensic lab desoldering the chip could recover it. **Only use new or never-sensitive drives.**
   - **"Change password" does not revoke the old password** against an attacker who can read raw NAND, because the data key is unchanged. Real revocation requires re-encrypting with a new key (see §5.4).
2. **Controller metadata** (vendor, model, serial number, capacity) is never encrypted. These are USB descriptors, not stored data.

Proposed product wording: *"All data the drive stores, including the file system, is encrypted. The drive's identity (make, model, serial number, size) is not."* Decision D2 slightly changes this wording.

### 3.3 Algorithms and parameters (no custom choices)

| Parameter | Proposal | Reasoning |
|---|---|---|
| Cipher | AES-256 in XTS mode (VeraCrypt "AES") | Standard, hardware-accelerated on both platforms [Certain] |
| Key derivation | **Argon2id** if Phase 2 shows the Jetson build supports it, else **PBKDF2-HMAC-SHA-512 at the default PIM** | See Decision D3 |
| Random source | VeraCrypt's built-in RNG seeded from `/dev/urandom` | Vendor-supplied [Likely] |
| Format | Full format, never quick | §3.1 |
| Inner filesystem | exFAT (default) | See Decision D4 |

About Argon2id [Certain: VeraCrypt release notes / Argon2id page]: VeraCrypt recently added Argon2id as a memory-hard alternative KDF for non-system volumes. Third-party coverage places it in 1.26.29 [Likely]. Trade-offs:

- **For:** much more resistant to GPU password cracking than PBKDF2. This matters because the drive is portable and can be stolen.
- **Against:** every Windows PC needs VeraCrypt ≥ 1.26.29. Ubuntu 18.04's cryptsetup can't open such volumes, so unlocking on the Jetson must use VeraCrypt itself (slower FUSE path) instead of the kernel's dm-crypt [Likely]. A current VeraCrypt build on Ubuntu 18.04 arm64 is unverified [Guessing].
- *Update (Phase 2 prep):* VeraCrypt on Linux maps volumes through kernel dm-crypt by default, falling back to FUSE only when dm-crypt is missing [Certain: source code], so there's no unlock-speed penalty. VeraCrypt 1.26.31 builds and self-tests on Ubuntu 18.04 arm64 [Certain in emulation; Likely on the real board]. Argon2id was approved (D3).

---

## 4. Windows compatibility assessment

### 4.1 Mounting engine

VeraCrypt on Windows is a kernel driver signed by its publisher (IDRIX). Windows will only load drivers signed through Microsoft. **We therefore cannot ship a modified driver. We must drive the official, unmodified VeraCrypt driver.** [Certain about Windows driver signing. Likely about the practical consequence.]

Integration options:

| Option | Password exposure | Effort | Verdict |
|---|---|---|---|
| A. Call `VeraCrypt.exe /q /s /v <device> /p <password>` | **Password in the process command line**, visible to other processes. VeraCrypt itself flags `/p` as "may be insecure". Windows CLI has **no stdin option** [Certain] | Low | **Rejected.** Violates the "never expose secrets in process arguments" requirement |
| B. Script VeraCrypt's own password dialog (UI automation) | Low | Medium, fragile | Rejected: breaks on any VeraCrypt UI change |
| C. **Talk to the VeraCrypt driver directly** (`DeviceIoControl` mount request, the same interface VeraCrypt's GUI uses) | Password only in our process memory and the kernel request | Medium-high | **Recommended.** Pin supported VeraCrypt versions and check the driver version at runtime |
| D. Implement VeraCrypt format in user mode (WinFsp + our own XTS) | — | High | Rejected: re-implements crypto, against the brief |

Option C risks to test in Phase 5 [Guessing]:
- The driver's mount interface is not a public, stable API. It can change between VeraCrypt releases, so Evactis Unlocker must refuse to run against untested driver versions.
- We must confirm the driver accepts mount requests from a process other than VeraCrypt.exe.
- Drive-letter assignment and mount-manager notification must be replicated.

### 4.2 Prerequisites on each Windows PC

- VeraCrypt must be **installed**, not portable. The driver installs once, with administrator rights. After that, mounting does not need admin [Likely].
- Evactis Unlocker runs as a normal user-session tray app. It starts at login, not autorun from the stick (Windows blocks autorun from USB) [Certain].
- **Code-signing certificate** for Evactis Unlocker. Without one, SmartScreen warns users on install [Likely].

### 4.3 Detecting an Evactis drive on Windows

A VeraCrypt drive has **no signature by design**, so detection is heuristic:
- A USB disk that has no recognised partition table and no recognised filesystem (Windows reports it as "RAW"), or has the Evactis partition layout from Decision D2, gets flagged as "possibly an Evactis drive".
- The password attempt is the real test. Like VeraCrypt itself, we **cannot** tell "wrong password" from "not an encrypted drive". The UI must phrase errors carefully.
- Reading raw sectors (`\\.\PhysicalDriveN`) needs admin rights, so the non-admin Unlocker can't inspect sector content [Likely]. Detection uses Windows storage APIs instead.

### 4.4 The "You need to format the disk" hazard ⚠

This is the biggest data-safety risk in the whole product. [Likely; reported widely by VeraCrypt users]

When Windows sees a USB disk it cannot read, Explorer offers to **format** it, and Disk Management offers to **initialise** it. One wrong click destroys the drive's contents:
- The primary header is overwritten. The embedded backup header usually survives [Likely].
- The new filesystem's structures overwrite parts of the encrypted data area. **Even after restoring the header, some files or folders may be corrupted.** [Likely]

There's a further [Likely] edge case: with true whole-device layout, about 1 in 65,536 drives will randomly carry the bytes `55 AA` at offset 510. Windows would then parse random bytes as a partition table. Station would detect this after creation and re-key the header.

Decision D2 directly addresses this hazard.

### 4.5 Permanent decryption on Windows

**Recommendation: not in Evactis Unlocker v1. Permanent decryption happens only on Evactis Station.** Technical reasons:
1. It needs raw-disk writes and repartitioning, so it needs administrator rights. Unlocker is a least-privilege user app, and the brief forbids it from reformatting drives.
2. A safe conversion needs a staging copy. On Windows that copy would be plaintext on the PC's internal disk, where it cannot be reliably erased afterwards. The Jetson uses an encrypted, crypto-erasable staging area (§5).
3. Power-loss resumption needs a journal held in a trusted place we control. The Station appliance is that place.

VeraCrypt's own GUI offers "Volumes → Permanently Decrypt" for partitions and drives [Certain]. Its interruption and resume behaviour is not documented on that page, so we will not automate it. Unlocker will show *"Permanent decryption is done on Evactis Station."*

---

## 5. Permanent decryption feasibility

**Feasible, using a staging-based, verify-before-destroy design.** The brief's idea of staging on the same USB does **not** work with whole-device encryption: there is no free unencrypted space on it, and making some would break the whole-device property. **Staging always needs separate storage.**

### 5.1 Recommended workflow (state machine, journaled on the Station)

| State | What happens | Original encrypted drive | If interrupted |
|---|---|---|---|
| `PREFLIGHT` | Authenticate. Open volume **read-only**. Read-only filesystem check. Count files and bytes. Check staging capacity ≥ used + 10% margin. Check drive health (read errors) | untouched | Nothing to recover. Restart |
| `STAGING` | Create a temporary encrypted container (**VeraCrypt container file**, per the D6 amendment; originally LUKS2) on the staging device. Its passphrase is the user's drive password, so a power cut cannot lock the user out. Copy all files. Build a SHA-256 manifest from the **source** | untouched | Discard staging. Restart |
| `STAGED_VERIFIED` | Flush caches. Re-read every staged file. Compare against the manifest. **Hard stop on any mismatch** | untouched | Resume from verify |
| **Final confirmation** | Show the summary (N files, X GB, all verified). User confirms again. **This is the point of no return** | untouched | — |
| `REFORMATTING` | Write the new partition table and plain filesystem to the USB drive | **destroyed** (only copy is now the verified staging copy) | Resume: reformat again from staging |
| `RESTORING` | Copy files from staging to the USB | — | Resume: wipe the partial restore and copy again |
| `VERIFYING` | Unmount, flush, remount. Re-hash every file on the USB against the manifest. Run `fsck`. **Never report success if this fails** | — | Staging still intact. Retry |
| `COMPLETE` | Crypto-erase the staging volume (`luksErase` destroys its key slots). Write the audit record | — | — |

Properties:
- At every moment at least one verified, complete copy exists. That copy is the original encrypted drive until the user confirms the point of no return, and the verified staging copy after it.
- The staging copy is encrypted. Crypto-erase makes it unrecoverable even on wear-levelling flash. This was why staging was planned as LUKS2 (now a VeraCrypt container file; same property): it never leaves the Jetson, so Windows compatibility does not matter for it.
- The journal holds only state, paths and hashes, never passwords or file contents.

### 5.2 Where the staging area lives

- A **second USB drive or SSD** attached to the Station. Default, and required when data exceeds local free space.
- Or a container on the Jetson's own storage, if it has enough free space. On a microSD card this is slow and wears the card.

### 5.3 What is preserved

| Preserved [Likely] | Not guaranteed |
|---|---|
| File contents (hash-verified) | NTFS ACLs, alternate data streams, compression flags (if NTFS chosen) |
| Folder structure, file names | Exact on-disk layout and fragmentation |
| Modification times | exFAT creation and access times. Linux exFAT-FUSE tools may not preserve them [Guessing] |
| Empty directories (recorded in manifest) | Hidden/system attribute bits [Guessing] |

An alternative, **image-level staging** (copy the whole decrypted filesystem block by block), keeps all metadata bit-exactly. The cost: the staging device must be as large as the USB drive, not just the used space. Part of Decision D6.

### 5.4 Related finding: password change versus key rotation

A VeraCrypt password change only re-encrypts the header. The data key stays the same [Certain]. Combined with wear-levelling (§3.2), anyone who knew an old password **and** obtained an old header copy can still decrypt. Real revocation requires **"Re-key Drive"**: decrypt to staging, then re-encrypt with a new key. This reuses the §5.1 engine. It is proposed for a later phase (Decision D9).

---

## 6. Required dependencies

### Jetson (Evactis Station)

| Dependency | Purpose | Availability on Ubuntu 18.04 arm64 |
|---|---|---|
| **VeraCrypt (console build)** | Create volumes, change passwords, back up and restore headers | No official arm64 package for 18.04. Official arm64 `.deb`s exist only for Ubuntu 24.04/26.04 and Debian 13, plus an aarch64 AppImage, probably built against a newer glibc [Certain for the list; Likely for glibc]. **Plan: build 1.26.31 from source with `NOGUI=1`** (`scripts/build-veracrypt.sh`). *Update:* builds and passes self-tests on Ubuntu 18.04 arm64 under emulation [Certain]. Needs runtime packages `libwxbase3.0-0v5 libfuse2 libpcsclite1` |
| cryptsetup | Optional (no longer required: staging uses VeraCrypt; VeraCrypt itself drives dm-crypt) | 2.0.2 in archive [Likely]. LUKS2 supported since 2.0 [Certain] |
| libfuse 2.x | VeraCrypt Linux mounting | In archive [Likely] |
| exfat-fuse, exfat-utils | exFAT on kernel 4.9 | universe [Likely] |
| ntfs-3g | Only if NTFS is chosen | In archive [Likely] |
| Python ≥ 3.8 + venv | FastAPI backend | python3.8 in archive [Likely] |
| FastAPI, Uvicorn, Pydantic, pyudev | Backend | pip in a venv, versions pinned to the last releases supporting Python 3.8 |
| SQLite | Non-sensitive metadata | Built in |
| Chromium (kiosk) | Local UI on the HDMI display | In archive [Likely] |

### Windows (Evactis Unlocker)

| Dependency | Notes |
|---|---|
| .NET 8 (LTS), WPF | Windows 10 22H2 and Windows 11 [Likely] |
| VeraCrypt (installed, pinned version range) | Installed separately or chained from our installer. See licensing |
| Code-signing certificate | For the installer and executables |

### Licensing [Certain: VeraCrypt License page; Likely: interpretation, needs legal review]
- VeraCrypt is dual-licensed: Apache 2.0 for newer code, TrueCrypt License 3.0 for inherited code. TC-3.0 is **not** OSI- or DFSG-approved (Debian excludes VeraCrypt from `main`).
- Redistributing **unmodified** VeraCrypt is allowed with the license text included.
- We may **not** use the VeraCrypt or IDRIX names or logos as our branding. "Powered by VeraCrypt" style attribution needs care. **Legal review is needed before shipping a bundled installer.**
- Evactis's own code is a separate program that talks to VeraCrypt through its driver or CLI. It does not need to adopt VeraCrypt's license [Likely; confirm with counsel].

---

## 7. Security concerns (summary — full list in SECURITY.md)

1. **Unpatched Jetson kernel** (if original Nano). Mitigate by running as an offline appliance.
2. **Windows format prompt** can destroy a drive with one click (§4.4).
3. **Wear-levelling**: password change ≠ revocation, and pre-encryption plaintext may survive (§3.2).
4. **Python cannot reliably wipe secrets from memory.** Passwords will live briefly in Python process memory. Mitigate by minimising their lifetime, keeping secrets out of the web process (§ARCHITECTURE privileged helper), and keeping swap off-disk.
5. **Wrong-device selection** is the main way the Station itself could destroy data. Mitigate with by-id + serial + size binding, re-verification just before writing, exclusive open, and refusing any device that holds the root filesystem or anything mounted.
6. **Counterfeit-capacity flash drives** (common) silently lose data past their real size. Mitigate with an optional capacity test before initialisation.
7. **Recovery credential = permanent master access** until the drive is re-keyed.
8. **The Windows driver interface is not a stable public API.** Pin versions and fail closed.

---

## 8. Development roadmap (revised)

| Phase | Deliverable | Needs |
|---|---|---|
| 1 ✅ (except hardware) | This assessment, architecture, inspection script | — |
| 1b | Run `jetson-inspect.sh`. Update §1–2 with measured facts | Jetson |
| 2 | CLI proof of concept: build VeraCrypt on the Jetson. Create **both** D2 layouts on disposable drives. Open them on Windows 10 **and** 11 with stock VeraCrypt. Read/write round trip. Record the format-prompt behaviour. Benchmarks | Jetson, Win10 + Win11 PCs, ≥ 3 disposable USB drives of different brands |
| 3 | Decryption PoC: the §5.1 state machine as a CLI. Fault injection (pull the drive or cut power at every state). Show hash-verified preservation | + a disposable staging drive |
| 4 | Evactis Station (backend, privileged helper, UI) | — |
| 5 | Evactis Unlocker: first spike the driver interface (go/no-go), then the app | Windows dev machine, Visual Studio |
| 6 | Security hardening and review | — |
| 7 | Packaging, installers, documentation | Code-signing cert, legal review |

---

## 9. Decisions requiring your approval

See **docs/decisions.md**. Each item has options and a recommendation.

---

## Sources

- [NVIDIA — End of Life for JetPack 4 with JetPack 4.6.6](https://forums.developer.nvidia.com/t/announcing-end-of-life-for-nvidia-jetpack-4-with-the-release-of-jetpack-4-6-6/314301)
- [NVIDIA — JetPack 4.6.6](https://developer.nvidia.com/jetpack-sdk-466)
- [Canonical — JetPack 4 EOL: keeping userspace secure](https://ubuntu.com/blog/jetpack-4-eol)
- [VeraCrypt — Downloads (1.26.31; arm64 packages)](https://veracrypt.io/en/Downloads.html)
- [VeraCrypt — Release notes](https://veracrypt.io/en/Release%20Notes.html)
- [VeraCrypt — Argon2id](https://veracrypt.io/en/Argon2id.html)
- [VeraCrypt — Removing Encryption](https://veracrypt.io/en/Removing%20Encryption.html)
- [VeraCrypt — Command Line Usage for Windows](https://veracrypt.io/en/Command%20Line%20Usage%20for%20Windows.html)
- [VeraCrypt — Command Line Usage for Linux/macOS (`--stdin`)](https://veracrypt.io/en/Command%20Line%20Usage%20for%20Unix.html)
- [VeraCrypt — Wear-Leveling](https://veracrypt.io/en/Wear-Leveling.html)
- [VeraCrypt — License](https://veracrypt.io/en/VeraCrypt%20License.html)
- [cryptsetup(8) man page — TCRYPT/VeraCrypt support](https://man7.org/linux/man-pages/man8/cryptsetup.8.html)
- [cryptsetup 2.4.0 release notes](https://www.kernel.org/pub/linux/utils/cryptsetup/v2.4/v2.4.0-ReleaseNotes)
- [Debian ITP discussion on VeraCrypt licensing](https://lists.debian.org/debian-wnpp/2016/02/msg00482.html)
- [VeraCrypt ticket — Windows "format disk" prompt on raw volumes](https://sourceforge.net/p/veracrypt/tickets/116/)
