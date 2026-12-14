# Evactis Station: user guide

Evactis Station is the screen and USB ports on your Evactis appliance. Plug a USB drive in, select it on the screen, and choose what to do.

Each drive appears as a plate showing its maker, model, size and **serial number**. The serial number identifies the exact drive in your hand. Check it before doing anything that erases a drive.

## Encrypt a drive

1. Plug in the drive and select it. It shows as *Empty drive* or *Not encrypted*.
2. Choose **Encrypt this drive…**
3. Choose a password: at least 14 characters mixing letters, digits and symbols, or a passphrase of 5 or more words.
4. Type the last 4 characters of the serial number to confirm, then choose **Erase and encrypt**.
   **Everything on the drive is erased.** Every sector is overwritten, which takes from minutes to hours depending on drive size.
5. When it finishes, the Station shows your **recovery key** once. Write it down or print it, and keep it away from the drive. Without it, a forgotten password cannot be recovered.

## Unlock, use, lock

- **Unlock**: enter the password. Your files open on the Station.
- **Lock drive**: always lock before unplugging. Then use **Safely remove**.
- If a drive is unplugged while unlocked, the Station closes it and records it in History. Recently written files may be incomplete.

## If something goes wrong

| Situation | What to do |
|---|---|
| Forgot the password | **Forgot password**: enter the recovery key and choose a new password. Only works on the Station where the drive was encrypted |
| Windows was allowed to format or initialise the drive | **Repair after accidental format**: restores the drive's header from its built-in backup. Files in areas Windows overwrote may be damaged |
| Want to confirm the drive is healthy | **Check drive**: writes, reads back and removes a test file |
| A decryption was interrupted | A yellow banner appears. Reconnect the drive (and the staging drive), enter the password and choose **Resume** |

## Remove encryption permanently ("Decrypt drive")

Use this when you no longer want password protection. The drive becomes an ordinary USB drive that works on any computer.

1. You need space for a temporary copy of all files: either on the Station itself, or on a second USB drive (select it and choose **Use as staging drive**).
2. Select the encrypted drive, choose **Decrypt drive permanently…**, pick the staging location and enter the password.
3. The Station copies every file to an encrypted temporary copy and checks each one. **Your drive is not changed yet.**
4. Review the summary. Enter the password again and type `DECRYPT` to continue, or choose **Stop, keep the drive encrypted**.
5. The Station removes encryption, copies the files back, checks every file again, and only then destroys the temporary copy.

If the power fails during step 5, your files are safe in the temporary copy. Keep the staging drive and resume.

## Erase a drive

Two ways, both under **Erase** on a selected, locked drive. Both ask you to type the last 4 characters of the serial number and `ERASE`.

| | **Erase: destroy the key** | **Wipe every byte** |
|---|---|---|
| For | Evactis-encrypted drives | Any drive |
| What it does | Overwrites the drive's encryption key (both copies, at the start and end of the drive) and its partition table, then reads them back to check | Destroys any key first, then writes zeros over the whole drive and reads every byte back |
| Time | Seconds | Roughly as long as filling the drive twice (about an hour for 64 GB on a typical stick) |
| Afterwards | The drive is blank. Its old contents are encrypted noise that nothing can decrypt, not the password and not the recovery key | The drive is blank and reads as zeros |

Both also delete the Station's **header backups** for the drive, so the recovery key cannot bring it back. Exception: for a drive with **no serial number**, if the Station holds several backups that could be its own, they are kept, because they may belong to another drive of the same make and size. The result screen says so.

You can stop a wipe. The key is destroyed before the long pass starts, so a stopped wipe has still made the old contents unreadable.

What erasing cannot do:
- **Copies outside the Station.** Header backups you exported, or archives of `/var/lib/evactis/headers` (setup guide, chapter 8), still open the drive together with its recovery key. Delete them as well.
- **Spare memory inside the drive.** Flash drives keep spare blocks that no software can reach. Data written to the drive *before* it was encrypted may survive there, and so may an old copy of the key. Reading those blocks needs the memory chip removed in a lab, and an old key copy is useless without a password or recovery key that matched it. For drives that held highly sensitive data, physically destroy them (shred, or drill through the memory chip) after erasing.
- **The Station's own memory card.** Deleted header backups are overwritten in place, but the memory card is flash too, and may keep old blocks.

## What the Station records

**History** lists every operation: what, when, which drive and the result, including erasures and how many header backups were deleted. Passwords, recovery keys and file names are never recorded.

## Things to know

- Use only new USB drives, or drives that never held sensitive data. Flash drives can keep hidden copies of old data that encryption cannot reach.
- Changing a password does not fully revoke the old one on a flash drive. If a password was exposed, decrypt and re-encrypt the drive.
- On Windows, never click **Format** or **Initialize** when Windows offers it for an Evactis drive. Choose Cancel.
