# Optional early Windows test (no Jetson needed)

Two 32 MiB images created on Linux by `evactis-engine` (VeraCrypt 1.26.31, AES-256-XTS, **Argon2id**, exFAT).
They answer the open part of **D2** (does layout B avoid the Windows "format this disk" prompt?) and confirm that Linux-made drives open on Windows.

| File | Layout | SHA-256 |
|---|---|---|
| `evactis-test-layoutA-32MiB.img` | A: raw whole device, no partition table | `8f7c615f…669b` (see `SHA256SUMS`) |
| `evactis-test-layoutB-32MiB.img` | B: MBR + one type-0xDA partition | `b77953d9…c457` |

**Test password (test data only):** `Evactis-Test-Drive-2026`

The images are **not committed to git**. They are sent separately.

## You need
- A Windows 10 or 11 PC with **VeraCrypt 1.26.31** installed (Argon2id needs ≥ 1.26.29).
- One **disposable** USB stick. Writing an image **erases the whole stick**.
- A raw-image writer, e.g. balenaEtcher or Rufus.

## Steps (repeat for A, then B)
1. Check the file: `certutil -hashfile evactis-test-layoutA-32MiB.img SHA256` must match `SHA256SUMS`.
2. Write the image to the disposable stick with the image writer.
3. Remove the stick, wait 5 s, and plug it in again. **Record:**
   - Does Explorer show a drive letter for it?
   - Does Windows show **"You need to format the disk"**? (Click **Cancel**. Never Format.)
   - Open Disk Management (`diskmgmt.msc`). Does it ask to **initialise** the disk? (Cancel.) What does it show for the disk?
4. In VeraCrypt: *Select Device* → pick the stick → *Mount*. Note the device path it shows. For A it's usually `\Device\HarddiskN\Partition0`; for B, `…\Partition1`.
   Enter the test password. Leave PIM empty. The KDF should auto-detect as Argon2id.
5. Open the mounted drive. Can you read `README-EVACTIS-TEST.txt`?
   Then create a folder and a file, edit the file, and dismount.
6. Mount again and check your changes are still there. Dismount.

## Report back (copy this table)

| Check | Layout A | Layout B |
|---|---|---|
| Windows version (winver) | | |
| Drive letter shown on insert? | | |
| "Format the disk" prompt? | | |
| Disk Management asks to initialise? | | |
| VeraCrypt device path used | | |
| Mounts with test password? | | |
| README readable? | | |
| Write + remount OK? | | |

Note: the images are only 32 MiB, so most of the stick is left as it was. In the format-prompt check, Windows still judges the drive by its first sectors, which is what we're testing [Likely].
