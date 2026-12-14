# Evactis Secure — Architecture

Status: **Approved (D1–D8). Phase 4 implemented** in `jetson/engine` (drive engine) and `jetson/station` (helper, API, kiosk UI). Hardware validation pending. Decisions referenced as D1–D11 are in
[docs/decisions.md](docs/decisions.md). The evidence behind each choice is in
[docs/phase1-assessment.md](docs/phase1-assessment.md).

## 1. System overview

```
┌────────────────────────── Evactis Station (Jetson) ───────────────────────────┐
│                                                                               │
│  Station window ─HTTP(127.0.0.1)──► evactis-api (FastAPI, user "evactis")    │
│  (local display)                     │  input validation, sessions, SQLite   │
│                                      │  metadata, audit log, progress        │
│                                      ▼                                        │
│                         Unix socket, peer-credential checked                  │
│                                      ▼                                        │
│                       evactis-helper (root, small, no network)                │
│                       ├─ device guard (identity + system-disk exclusion)     │
│                       ├─ engine: veracrypt CLI (--stdin), cryptsetup          │
│                       ├─ operation journal (crash-safe state machine)         │
│                       └─ udev monitor (pyudev)                                 │
│                                      │                                        │
└──────────────────────────────────────┼────────────────────────────────────────┘
                                       ▼
                         USB drive (VeraCrypt device-hosted volume)
                                       │ (carried to)
┌──────────────────────── Windows PC ──┴────────────────────────────────────────┐
│  Evactis Unlocker (WPF, .NET 8, user session, tray)                          │
│  ├─ device detection (Windows device notifications + storage APIs)          │
│  ├─ branded password prompt (SecureString-free: pinned byte buffer, zeroed) │
│  └─ mount via official VeraCrypt driver interface (DeviceIoControl)         │
│                      ▼                                                       │
│         veracrypt.sys (unmodified, IDRIX-signed) ──► drive letter ──► Explorer │
└───────────────────────────────────────────────────────────────────────────────┘
```

## 2. Design principles

1. **No custom cryptography.** VeraCrypt (cipher, KDF, header format) does all the cryptography, including the temporary staging container used by permanent decryption (D6 amended).
2. **The engine is separate from the UI.** The web process never touches block devices. Only `evactis-helper` does, through a narrow, typed command set.
3. **Fail closed.** Unknown device, unknown VeraCrypt version, verification mismatch: stop and explain.
4. **Verify before claim.** No "encrypted", "decrypted" or "complete" status is shown until a verification step has passed.
5. **Never destroy the only verified copy** (see §5).
6. **Secrets never touch argv, environment, logs, disk or the database.**

## 3. Drive format (VeraCrypt device-hosted volume)

| Parameter | Value |
|---|---|
| Layout | D2: A (raw whole device) or B (MBR + single non-mountable partition) |
| Cipher | AES-256-XTS |
| KDF | D3: Argon2id, or PBKDF2-HMAC-SHA-512 at default PIM |
| Inner filesystem | D4: exFAT (default) |
| Format | Full (data area filled with ciphertext). Quick format never used |
| Recovery | Embedded backup header (VeraCrypt built-in) + external header backup protected by a recovery key (D8) |
| Identification | None stored on the drive. The Station keeps a local registry: USB serial, size, creation date, header-backup reference |

## 4. Evactis Station components

### 4.1 `evactis-helper` (privileged)
- Runs as a systemd service with `ProtectSystem=strict`, `PrivateNetwork=yes`, `NoNewPrivileges=yes`, and a minimal capability set (`CAP_SYS_ADMIN` for device-mapper and mounts, `CAP_DAC_OVERRIDE` only if needed).
- Listens on `/run/evactis/helper.sock` (mode 0660, group `evactis`). Checks `SO_PEERCRED` on each connection.
- Commands: `list_devices`, `identify`, `init_volume`, `unlock`, `lock`, `change_password`, `backup_header`, `restore_header`, `verify`, `decrypt_*` state steps. **No generic "run command" verb.**
- Passes secrets to VeraCrypt with `--non-interactive --stdin` and to cryptsetup through `--key-file=-` (stdin). Never through argv.

### 4.2 Device guard (runs before **every** destructive step)
A device is eligible only if **all** of these hold:
1. Bus is USB (`ID_BUS=usb`), type is `disk`, and it shows up as `/dev/disk/by-id/usb-*`.
2. It is not the device, or a parent of the device, holding `/`, `/boot`, any swap, or anything currently mounted. This is computed at runtime, never assumed to be `mmcblk0`, because some Nanos boot from USB.
3. Vendor, model, serial and size match the values the user confirmed. Re-read just before writing.
4. It can be opened `O_EXCL`, so nothing else has it open.
5. Its USB serial is non-empty. If empty or duplicated (cheap drives), the user must confirm with a warning.

### 4.3 `evactis-api` (unprivileged)
- FastAPI on Python ≥ 3.8 in a venv, bound to `127.0.0.1` (D7).
- Server-side session after a local admin PIN. CSRF token on mutating requests. Strict Pydantic validation.
- Progress through Server-Sent Events.
- SQLite (WAL mode) holds non-sensitive metadata only: device registry, operation history, audit log.

### 4.4 Frontend
Static HTML/CSS/JS served by the API, shown by the `evactis-station` launcher in its own Chromium window (desktop mode) or full screen (kiosk mode). Sections: Dashboard, Drives, Encrypt, Unlock, Decrypt, Security, History.

## 5. Operation engines

### 5.1 Initialise and encrypt
`identify → guard → confirm (type the last 4 characters of the serial) → [optional capacity test, D10] → create layout → veracrypt create (full format, filesystem=none) → open → mkfs → recovery-key/header-backup procedure (D8) → close → verify: reopen with the user password, mount, write+read+delete a probe file, check the header backup opens → (layout A) check that sector 0 doesn't contain 55AA at offset 510, else re-key the header → mark "Encrypted ✓"`

### 5.2 Unlock / Lock
- Unlock: guard (non-destructive variant) → open → mount read-write under `/media/evactis/<id>` → expose to UI.
- Lock: sync → unmount → close mapping → confirm that no mapping remains → "safe to remove".
- Unexpected removal: the udev `remove` event triggers a forced cleanup of the stale mapping and mount, an audit entry, and a UI alert.

### 5.3 Permanent decryption
The journaled state machine in assessment §5.1. Journal: `/var/lib/evactis/journal/<op-id>.json`, written with write-temp, fsync, rename. On helper start-up, any journal not in `COMPLETE` triggers a **Recovery** screen. Nothing resumes automatically without the user re-authenticating.

### 5.4 Password change and header backup
VeraCrypt CLI `--change` and `--backup-headers` / `--restore-headers` through stdin. Each is followed by a verification reopen with the new credential **before** the old one is reported as replaced.

## 6. Evactis Unlocker (Windows)

- .NET 8 WPF tray app. Starts at login (per-user Run key). Not a service. No admin rights at runtime.
- Detection: `CM_Register_Notification` / `WM_DEVICECHANGE` for disk arrival. Classifies USB disks with RAW / no recognised filesystem (or the D2-B partition type) as candidates.
- Mount: `DeviceIoControl` to the VeraCrypt driver with the mount request. Mounted as a removable medium. Supported driver versions are checked first, and the app fails closed on unknown versions.
- Password handling: kept in a pinned `byte[]`, zeroed straight after the call. Never a `string`, never logged, never persisted.
- Lock: flush, dismount through the driver (forced dismount only after a warning), then offer "Safe to remove".
- Unexpected removal: the device-removal notification triggers a dismount and a user notification.
- **No** create, format or decrypt functions (D6).

## 7. Repository layout

```
ARCHITECTURE.md  SECURITY.md  README.md
docs/            phase1-assessment.md, decisions.md, development-log.md (+ later: installation, recovery, testing, user-guide)
scripts/         jetson-inspect.sh (read-only)
jetson/          backend/ helper/ frontend/ usb_manager/ encryption/ decryption/ security/ tests/   (Phase 2+)
windows/         EvactisUnlocker/ device_detection/ encryption_integration/ tests/                 (Phase 5)
shared/          device_format/ (layout spec, test vectors) protocol/ (helper command schema)
deployment/      systemd units, installer scripts                                                (Phase 7)
```


## 8. As built (Phase 4)

| Component | Code | Runs as | Python | Notes |
|---|---|---|---|---|
| Drive engine | `jetson/engine/evactis_engine` | (library) | 3.6+ | VeraCrypt wrapper, device guard, layouts, recovery (D8), permanent decryption |
| evactis-helper | `jetson/station/evactis_station/helper` | root, `PrivateNetwork=yes` | system 3.6 | Unix socket `/run/evactis/helper.sock` (0660 root:evactis) + SO_PEERCRED allow-list. Fixed command set with per-field schemas. One running operation at a time. Drive monitor every 2 s with unexpected-removal cleanup |
| evactis-api | `jetson/station/evactis_station/api` | `evactis-api`, fully sandboxed | 3.8 venv | FastAPI on 127.0.0.1:8730. Host check, launch-token sessions, Origin and per-session CSRF checks. Validation errors never echo input. SQLite history (no secrets) |
| Station UI | `jetson/station/evactis_station/web` | Chromium window of a member of `evactis-users` (desktop user, or `evactis-kiosk`) | — | Signs in with the launch token from the `evactis-station` launcher; HttpOnly session cookie. Vanilla JS. CSP `default-src 'self'`. Drive strings only via `textContent` |

Full endpoint and command list: [docs/api-reference.md](docs/api-reference.md).

Operation flow: UI → `POST /api/...` → API validates (password policy, identity) → helper validates again → background operation → UI polls `/api/ops/{id}` → the result. For encryption, the recovery key is released **once** via `POST /api/ops/{id}/recovery-key`.

Staging for decryption: the Station's own storage (`/var/lib/evactis/staging`), or a second plain USB drive mounted by the helper (`staging_mount`) at `/media/evactis-staging/<dev>/evactis-staging`. Nothing else is accepted.
