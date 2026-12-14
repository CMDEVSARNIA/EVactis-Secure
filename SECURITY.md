# Evactis Secure — Security Model

Status: **PROPOSED (Phase 1).** It will be revised in Phase 6.

## 1. What Evactis protects against

| Threat | Protected? |
|---|---|
| Lost or stolen USB drive, attacker without the password | **Yes.** All stored data is encrypted with AES-256-XTS. The strength depends on the password and the KDF (D3) |
| Attacker reads the drive on another computer | Yes. The drive looks like random data |
| Accidental exposure by copying files to an unencrypted stick | No. Out of scope |
| Malware on the Windows PC while the drive is unlocked | **No.** An unlocked drive is readable by any process of that user. Same for any disk-encryption product |
| Keylogger on the Windows PC | **No.** It captures the password |
| Attacker with the old password + raw NAND access after a password change | **No** (wear-levelling). Use "Re-key Drive" (D9) or a fresh drive |
| Data that was on the stick before encryption | **Not guaranteed erased** (wear-levelling). Use new drives |
| Holder of the recovery key + header backup | Has full access by design until re-key |

## 2. Secret-handling rules (enforced by code review and tests)

1. Passwords and keys never appear in process arguments, environment variables, log lines, exception messages, the SQLite database, temporary files or crash dumps.
2. Secrets go to VeraCrypt or cryptsetup only through **stdin**.
3. Secrets are held in mutable buffers (`bytearray` / pinned `byte[]`) and overwritten after use. **Known limitation:** Python and .NET runtimes may leave copies we cannot wipe. Their lifetime is kept short, and the web process never holds a drive password longer than one request.
4. The Station has no disk-backed swap (zram only, or none). Core dumps are disabled for the Evactis services.
5. The recovery key is displayed once and never stored by Evactis.
6. Logs record operation, device identity, result and timestamps only. A test greps all log output for injected canary passwords.

## 3. Station hardening

- Local access only (D7): desktop program (default) or kiosk. API bound to loopback. No inbound network services required. SSH off in production images.
- Privilege split: a sandboxed, unprivileged API, plus a small root helper with a fixed command set, peer-credential checks, no network and a capability limit (no mount-namespace sandboxing; see §3a).
- Desktop auto-mount (udisks2/GNOME automount) disabled for USB drives. EVACTIS partitions and unlocked volumes are hidden from the desktop, and a drive the Station is working on is hidden completely for the duration (runtime udev rule). Otherwise the desktop could mount a half-restored partition a second time during decryption and corrupt it.
- **If running on the original Jetson Nano (D1-a):** kernel 4.9 receives no security fixes. The appliance must stay offline and unexposed. Userspace patches come through Ubuntu Pro ESM until 2028.

## 3a. Local API and helper (Phase 4)

| Threat | Control |
|---|---|
| Network attacker | API bound to 127.0.0.1 only; `IPAddressAllow=localhost`; helper has no network (`PrivateNetwork=yes`) |
| Malicious web page / DNS rebinding | Host header allow-list; Origin check; session cookie `SameSite=Strict`, `HttpOnly`; per-session `X-Evactis-CSRF` token on every state change; CSP `default-src 'self'`; `frame-ancestors 'none'` |
| Other local accounts (shared desktop) | Every `/api` call needs a session. Sessions come only from the per-start launch token in `/run/evactis-api/launch-token` (0640, group `evactis-users`). The launcher passes it through a one-shot page in the user's 0700 runtime directory, never on a command line (`/proc/*/cmdline` is world-readable). Unlocked drives are mounted `uid=<owner>,umask=077`. Tested: no-session 401, wrong token, forged cookie, cross-session CSRF, token not in browser arguments, another account cannot list or read an unlocked drive |
| Other local users or processes reaching the helper | Helper socket 0660 root:evactis **and** SO_PEERCRED uid allow-list (root, evactis-api) |
| Malformed or hostile requests | Strict schemas at both API (Pydantic, `extra=forbid`) and helper (own validators). Paths restricted to `/dev/sdX`, `/dev/disk/by-id/usb-*` |
| Hostile USB descriptors (vendor/model strings) | UI inserts them only as text, never HTML |
| Passwords echoed or logged | Validation errors return field names only. Helper and API logs carry no secrets (tested by scanning logs, operation records, events and history for the passwords and recovery key) |
| Weak passwords | Policy: ≥ 14 characters with 3 character classes, or a ≥ 5-word passphrase; common words and sequences rejected |
| Recovery key exposure | Generated in the helper, held in memory only until the UI fetches it once, then wiped. Never stored |

Known limitations:
- The helper is **not** mount-namespace sandboxed (`ProtectSystem` etc.). Doing so would hide unlocked drives from the desktop user. Its capability set must be re-validated on hardware (Phase 6).
- Python cannot guarantee that every copy of a password is wiped from memory (str objects, HTTP buffers). Lifetimes are kept short and no copies are persisted.
- Anyone with physical access to a signed-in desktop of an `evactis-users` account can use the Station, as can any program running as that account (it can read the launch token, and the unlocked drive's files). Treat the Station account like the drives: lock the screen, and do not run untrusted software under it. In kiosk mode, anyone at the screen can use it. A Station PIN could be added if required.
- In desktop mode the rest of the Jetson (other programs, browser) shares the machine with the Station. That widens what can attack it locally compared with the kiosk. Offline operation is recommended in **both** modes. Offline removes network attackers, but not software you install and run on the Jetson: anything running as the Station account can use the Station and read unlocked drives. Install only software you trust, ideally under a separate account that is not in `evactis-users`.

## 4. Destructive-operation safeguards

- Device guard (ARCHITECTURE §4.2) before every write.
- Explicit confirmation: the user types the last characters of the drive's serial number.
- No auto-format, ever. Not on the Station, not in Unlocker.
- Journaled, resumable permanent decryption that never destroys the last verified copy.
- No success status without verification.
- Erasing (crypto-erase or full wipe): guard, identity match, typed serial digits **and** `ERASE`, checked at the UI, the API and the helper. The drive must be locked and not mounted, and is hidden from the desktop while it runs. Keys are destroyed and read back before anything else. The Station's header backups for the drive are deleted only after that check, so the recovery key cannot revive it. Backups are kept when ambiguous (a serial-less drive with several candidates), so another drive's only recovery path is never deleted.
- Claims are limited to what software can do on flash: "erased", never "unrecoverable". NIST SP 800-88 classes overwriting USB flash media as *clear*, not *purge*; physical destruction is the purge. Remapped blocks may keep pre-encryption data and older header copies (the latter useless without a matching password or recovery key). Exported header backups and archives of the header store are outside the Station's reach.

## 5. Known product limitations (must appear in user documentation)

1. Windows shows a "format this disk" prompt for drives it can't read (layout A, possibly B). **Never click Format.**
2. A password change is not a revocation on flash media.
3. Make, model, serial and capacity of the drive are visible without the password.
4. The Windows PC needs VeraCrypt installed.
5. Permanent decryption needs a second storage device at least as large as the data.

## 6. Reporting vulnerabilities

To be defined before release (contact address and disclosure policy).
