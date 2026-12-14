# Recovery Procedures

## 1. Permanent decryption was interrupted

Power cut, drive unplugged, crash or error: **do not panic, and do not format anything.**
Every decryption is journaled. Find it with:

```bash
sudo python3 -m evactis_engine decrypt-status
```

Then match the `state` it reports:

| State | Your encrypted drive | Your files | What to do |
|---|---|---|---|
| `PREFLIGHT` | Unchanged | On the encrypted drive | Fix the reported problem (e.g. a bigger staging drive), then resume, or delete the journal and start again |
| `STAGING`, `STAGED` | Unchanged | On the encrypted drive. The partial staging copy is discarded on resume | Resume. Staging restarts from the untouched original |
| `STAGED_VERIFIED` | Unchanged | On the encrypted drive **and** in a verified encrypted staging copy | Resume, then confirm with `DECRYPT`, or abandon (see §1.1) |
| `REFORMATTING`, `RESTORING`, `VERIFYING` | **Being converted.** Not usable yet | In the encrypted staging copy, which was verified before the drive was touched | **Keep the staging drive connected and resume.** The conversion restarts from the staging copy |
| `CLEANUP` | Decrypted and verified | On the decrypted drive (and still in staging) | Resume to destroy the staging copy |
| `COMPLETE` | Ordinary unencrypted drive | On the drive | Nothing |

Resume:
```bash
sudo python3 -m evactis_engine decrypt-resume <journal.json> /dev/disk/by-id/usb-<drive>
```

Rules the engine enforces on resume:
- It refuses to continue on a different drive (vendor, model, serial and size must match).
- It cleans up stale mounts and mappings left by the crash.
- It **never** reports success unless every file on the decrypted drive matches the SHA-256 manifest.
  A mismatch sends it back to `RESTORING` with the staging copy kept.

### 1.1 Abandoning a decryption
Only safe while the state is before `REFORMATTING`. The encrypted drive is unchanged, so you can delete:
1. the staging container `evactis-staging-<id>.hc` (shown by `decrypt-status`), and
2. the journal file.

**After `REFORMATTING`, never delete the staging container.** It's the only copy of your files until the engine reaches `COMPLETE`.

### 1.2 If the Station itself is lost mid-decryption
The staging container is a standard VeraCrypt volume protected by **your drive password**.
On any computer with VeraCrypt 1.26.29 or later:
1. Mount `evactis-staging-<id>.hc` with your password.
2. Copy out the `data/` folder. `.evactis-manifest.json` lists the SHA-256 hash of every file.

## 2. Encrypted drive won't unlock

| Symptom | Likely cause | Procedure |
|---|---|---|
| "Wrong password, or not an Evactis/VeraCrypt volume" | Wrong password, or the header was damaged (e.g. Windows "Format"/"Initialize" was clicked) | Try the password once more, then: `header-restore DEVICE`. This uses the backup header embedded at the end of the drive |
| Embedded restore fails | Both header areas damaged | `header-restore DEVICE --from <backup file>`. Needs the password that was current **when that backup was made** |
| Header restored, but some files are corrupt | A format overwrote data areas too | Header recovery can't repair overwritten data. Restore those files from your own backups |

**Never** let Windows format or initialise an Evactis drive. Cancel the prompt.

## 3. What is not recoverable

- **Forgotten password with no header backup and no recovery key**: the data can't be decrypted by anyone. That is the point of the encryption.
- **Destroyed staging container after `REFORMATTING`**: if the staging drive is lost or wiped before `COMPLETE`, the files are gone.
