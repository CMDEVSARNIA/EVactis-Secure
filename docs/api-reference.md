# EVACTIS Secure: API reference

Every interface the software exposes or uses. **Nothing calls an outside or cloud service at run time**; the only internet use is the one-time installation (§6).

`jetson/station/tests/test_api_reference.py` fails if an endpoint or helper command exists in the code but is missing here, so this list stays complete.

```
Station window ──HTTP 127.0.0.1:8730──► evactis-api ──Unix socket──► evactis-helper (root) ──► VeraCrypt CLI, Linux tools, kernel
   (§1)                                   (§1)            (§2)              (§3)

Evactis Unlocker (Windows) ──DeviceIoControl──► VeraCrypt driver, Windows storage stack   (§4)
```

## 1. Station web API (`evactis-api`)

Source: `jetson/station/evactis_station/api/app.py`. Python 3.8, FastAPI.

**Who can call it.**
- **Address and host.** Bound to `127.0.0.1:8730` only, and the `Host` header must be `127.0.0.1` or `localhost`.
- **Session.** Every `/api/*` call except `POST /api/login` needs the `evx_session` cookie (HttpOnly, SameSite=Strict, 12 hours).
- **Changes.** Every `POST` also needs `X-Evactis-CSRF: <token>`, using the token returned by `/api/login` or `/api/session`. A cross-origin `Origin` header is refused.

**Formats.**
- Requests and responses are JSON. Unknown fields are rejected.
- Paths must be `/dev/sdX` or `/dev/disk/by-id/usb-*`. `op_id` is 16 hex characters.
- **Validation errors** (422) list field names only, never the submitted values.
- **Helper errors** map to 409 (busy or refused), 404 (not found), 400 (bad argument) or 502 (anything else). Their body is `{"detail": {"code", "message"}}`.
- **503** means the helper is not reachable. **401** with `not_signed_in` means no session.

`identity` is the drive as the user confirmed it: `{"vendor", "model", "serial", "size_bytes", "transport"}`. The helper refuses the operation if the drive in the slot no longer matches it.

### Sign-in

| Method and path | Body or query | Returns |
|---|---|---|
| `POST /api/login` | `{token}`: the launch token from `/run/evactis-api/launch-token` (0640, group `evactis-users`; new on every API start) | `{csrf}`, and sets the session cookie. 401 `bad_token` if wrong |
| `GET /api/session` | — | `{csrf, veracrypt, test_mode}` |

### Drives

| Method and path | Body or query | What it does |
|---|---|---|
| `GET /api/drives` | — | Connected USB drives: identity, `kind` (blank, plain, evactis_b, evactis_a?, unlocked…), eligibility, busy, staging, and `known` (from History) |
| `POST /api/drives/encrypt` | `{path, identity, password, password_confirm, layout: "B"\|"A", kdf: "argon2id"\|"sha512", label}` | **Destructive.** Encrypts the whole drive, proves the recovery key, then verifies. Returns `{op_id}`; the recovery key is fetched once afterwards (Operations) |
| `POST /api/drives/unlock` | `{path, password, readonly}` | Opens the drive and mounts it at `/media/evactis/<drive>` for the owner account |
| `POST /api/drives/lock` | `{path}` | Unmounts and closes |
| `POST /api/drives/eject` | `{path}` | Flushes and powers the drive down for removal |
| `POST /api/drives/verify` | `{path, password}` | Writes, reads back and removes a test file |
| `POST /api/drives/change-password` | `{path, password, new_password, new_password_confirm}` | Changes and re-checks the password |
| `POST /api/drives/recover` | `{path, recovery_key, new_password, new_password_confirm}` | Restores access with the recovery key and the Station's header backup |
| `POST /api/drives/repair-header` | `{path, password}` | Restores the header from the copy embedded at the end of the drive |
| `GET /api/drives/header-backups` | `?path=` | The Station's header backups for the drive: `[{file, created}]` |
| `POST /api/drives/erase` | `{path, identity, method: "crypto"\|"wipe", confirm: "ERASE"}` | **Destructive.** Crypto-erase (destroy the keys) or full wipe (zero and read back every byte). Deletes the Station's header backups for the drive |

Password rules (enforced here, before the helper): at least 14 characters with 3 character classes, or a passphrase of 5 or more words. Common words and sequences are rejected.

### Staging (for permanent decryption)

| Method and path | Body | What it does |
|---|---|---|
| `GET /api/staging` | — | Where a temporary copy can go (the Station's own storage, or mounted staging drives) and the free space |
| `POST /api/staging/mount` | `{path}` | Mounts an ordinary USB drive as a staging drive |
| `POST /api/staging/unmount` | `{path}` | Stops using it |

### Permanent decryption

| Method and path | Body | What it does |
|---|---|---|
| `POST /api/decrypt/start` | `{path, identity, password, staging_dir}` | Copies every file to an encrypted staging container and checks it. The drive is not changed yet. Returns `{op_id}`, which stops at `awaiting_confirmation` |
| `POST /api/decrypt/confirm` | `{op_id, password, confirm: "DECRYPT"}` | **Destructive.** The point of no return: reformat, restore, verify, destroy the staging copy |
| `POST /api/decrypt/cancel` | `{op_id}` | Only while awaiting confirmation. Destroys the staging copy; the drive is unchanged |
| `GET /api/decrypt/pending` | — | Interrupted decryptions (for example after a power cut) |
| `POST /api/decrypt/resume` | `{journal, path, password}` | Resumes one from its journal |

### Operations

Long tasks run in the background; the UI polls them.

| Method and path | What it does |
|---|---|
| `GET /api/ops` | All operations since the helper started |
| `GET /api/ops/{op_id}` | `{op_id, kind, path, state, stage, progress, result, error, started, finished, recovery_key_available}`. `state` is `running`, `awaiting_confirmation`, `succeeded`, `failed` or `cancelled` |
| `POST /api/ops/{op_id}/recovery-key` | Returns `{recovery_key}` **once** after an encryption, then wipes it. Never stored |
| `POST /api/ops/{op_id}/cancel` | Stops a running wipe. The keys are destroyed before the long pass starts, so a stopped wipe is still crypto-erased |

### Records

| Method and path | Query | Returns |
|---|---|---|
| `GET /api/events` | `?since=<seq>` | Helper events: drive added or removed, operation finished, and so on |
| `GET /api/history` | `?limit=` (1–1000, default 200) | The audit log: time, action, outcome, drive and non-secret details. Passwords, keys and file names are never recorded |

Static files: `GET /` serves the Station UI. There is no OpenAPI or docs page; both are disabled.

## 2. Helper protocol (`evactis-helper`)

Source: `jetson/station/evactis_station/helper/protocol.py`. Python 3.6, standard library only.

- **Transport.** Unix socket `/run/evactis/helper.sock`: directory 0750, socket 0660 `root:evactis`.
- **Who may connect.** `SO_PEERCRED` user ID allow-list: `root` and `evactis-api`.
- **Framing.** One JSON object per line, at most 64 KiB.
  - Request: `{"id": <int>, "cmd": "<name>", "args": {...}}`
  - Response: `{"id", "ok": true, "result": ...}` or `{"id", "ok": false, "error": {"code", "message"}}`
- **Validation.** Each command has a fixed schema. Unknown commands or arguments are rejected. Secrets are wiped from memory after use and never echoed in errors.
- **Concurrency.** One operation runs at a time.

| Command | Arguments | Purpose |
|---|---|---|
| `ping` | — | VeraCrypt version, test mode |
| `list_drives` | — | Drives and their state |
| `events` | `since` | Event feed |
| `op_status` | `op_id` | One operation |
| `op_list` | — | All operations |
| `take_recovery_key` | `op_id` | Hand out the recovery key once |
| `encrypt` | `path, identity, password, layout, kdf?, label?` | Encrypt (destructive) |
| `unlock` | `path, password, readonly?` | Open and mount |
| `lock` | `path` | Unmount and close |
| `eject` | `path` | Power down for removal |
| `verify` | `path, password` | Write and read-back test |
| `change_password` | `path, password, new_password` | Change password |
| `recover` | `path, recovery_key, new_password` | Recovery-key access |
| `repair_header` | `path, password` | Restore the embedded backup header |
| `header_backups` | `path` | List the Station's header backups |
| `staging_locations` | — | Staging candidates |
| `staging_mount` | `path` | Mount a staging drive |
| `staging_unmount` | `path` | Unmount it |
| `decrypt_start` | `path, identity, password, staging_dir` | Stage and verify |
| `decrypt_confirm` | `op_id, password, confirm="DECRYPT"` | Point of no return |
| `decrypt_cancel` | `op_id` | Cancel before the point of no return |
| `decrypt_pending` | — | Interrupted journals |
| `decrypt_resume` | `journal, path, password` | Resume |
| `erase` | `path, identity, method="crypto"\|"wipe", confirm="ERASE"` | Erase (destructive) |
| `op_cancel` | `op_id` | Stop a running wipe |

## 3. What the helper uses on Linux

| Interface | Used for |
|---|---|
| **VeraCrypt 1.26.31 CLI** (`veracrypt --text`) | Create, open and close volumes, change passwords, back up and restore headers. Secrets go in on standard input, never as arguments |
| `lsblk`, `findmnt` | Drive inventory, mounts, the device guard |
| `sfdisk`, `blockdev` | Partition tables, re-reading them, flushing buffers |
| `mount`, `umount`, `mount.exfat-fuse`, `mkfs.exfat`, `fsck.exfat` | Filesystems on unlocked, staging and decrypted drives |
| `udevadm` | Runtime rules that hide a drive from the desktop while it is in use |
| Raw block-device reads and writes (`O_DIRECT` for wipes) | Layout detection, erasing, wiping and the read-back check |
| `/sys/block/<drive>/device/delete` | Safe removal |
| `SO_PEERCRED` | Identify who connects to the socket |

## 4. Windows Unlocker

Source: `windows/src/Evactis.Unlocker.Windows/NativeMethods.cs`, `WindowsAdapters.cs`. .NET 8, runs as a normal user (no administrator rights).

| Interface | Used for |
|---|---|
| **VeraCrypt driver** `\\.\VeraCrypt`: `TC_IOCTL_GET_DRIVER_VERSION`, `TC_IOCTL_MOUNT_VOLUME`, `TC_IOCTL_UNMOUNT_VOLUME` | Mounting and unmounting. This is the driver's own interface, not a documented public API: the structure layout is checked byte for byte against VeraCrypt's source (`windows/tools/vc_struct_layout.py`), and only tested VeraCrypt versions are accepted |
| `CreateFileW`, `DeviceIoControl` with `IOCTL_STORAGE_GET_DEVICE_NUMBER`, `IOCTL_STORAGE_QUERY_PROPERTY`, `IOCTL_DISK_GET_DRIVE_GEOMETRY_EX`, `IOCTL_DISK_GET_DRIVE_LAYOUT_EX` | Finding USB drives and their identity and layout (read-only) |
| `GetLogicalDrives` | Free drive letters |
| `RegisterDeviceNotificationW`, `UnregisterDeviceNotification` | USB plug and unplug |
| `SHChangeNotify`, `SendMessageTimeoutW` (`WM_DEVICECHANGE`) | Telling Explorer that a drive letter appeared or went |
| Registry (`HKLM`, read-only) | Finding the VeraCrypt installation |
| `explorer.exe` | Opening the unlocked drive |

## 5. Services and accounts involved

| Account or group | Role |
|---|---|
| `root` (`evactis-helper`) | The only process that touches drives. No network (`PrivateNetwork=yes`) |
| `evactis-api` | Runs the web API: primary group `evactis-users`, supplementary group `evactis` |
| `evactis` group | Access to the helper socket |
| `evactis-users` group | Accounts that may open the Station (they can read the launch token) |

## 6. Internet, during installation only

| Host | Why |
|---|---|
| Ubuntu package mirrors | System packages (Python 3.8, FUSE, exFAT tools, Chromium…) |
| PyPI (`pypi.org`, `files.pythonhosted.org`) | API dependencies pinned in `requirements-api.txt` (FastAPI, Uvicorn, Pydantic, Starlette…) |
| `bootstrap.pypa.io` | `get-pip.py` for Python 3.8 on Ubuntu 18.04 |
| `github.com/veracrypt` | VeraCrypt 1.26.31 source (SHA-256 checked) |
| `www.idrix.fr` | VeraCrypt's PGP key (fingerprint checked) |

After installation the Station runs fully offline.
