# Phase 2 Runbook — Encryption Proof of Concept on real hardware

Everything that could be prepared without hardware is done (see [testing.md](testing.md)).
This runbook covers the remaining steps. Steps marked **⚠ DESTRUCTIVE** erase a USB drive.
They require explicit approval for **each drive**, and only disposable drives may be used.

## What you need

| Item | Notes |
|---|---|
| Jetson Nano with JetPack 4.6.x, keyboard and display or SSH | Must be on the internet once, to install packages |
| 3+ **disposable** USB sticks, different brands, 8–64 GB | Label them T1, T2, T3. Nothing on them you need |
| 1 extra disposable drive | For Phase 3 staging. Not used yet |
| Windows 10 PC **and** Windows 11 PC | VeraCrypt 1.26.31 installed on both |

## Step 1 — Inspect (read-only)
```bash
git clone <repo> && cd EVactis-Secure
sudo bash scripts/jetson-inspect.sh        # plug in stick T1 first
```
Send back `evactis-inspect-*.txt`. Section 1 of the assessment is then replaced with real data.

## Step 2 — Build VeraCrypt (installs packages, touches no drives)
```bash
sudo scripts/build-veracrypt.sh --install
```
Expected: `PGP signature OK`, `SHA-256 OK`, `Self-tests of all algorithms passed`.
This took 7.5 min under emulation; expect about 15–30 min on the Nano. The script limits parallel compile jobs on 2 GB / 4 GB boards to avoid running out of memory.

## Step 3 — Runtime packages + automated tests (loop devices only, touches no drives)
```bash
sudo apt-get install -y exfat-fuse exfat-utils python3-pip fuse
sudo python3 -m pip install "pytest==7.0.1"
cd jetson/engine && sudo python3 -m pytest -v
```
All tests must pass on the real board. This is the first run with **real kernel dm-crypt** (the container fell back to FUSE) and real ARM AES instructions.

## Step 4 — Identify the test drive (read-only)
```bash
sudo python3 -m evactis_engine list
```
Check that T1 shows as `eligible` and that the SD card / boot disk shows as **not listed or BLOCKED**.

## Step 5 — ⚠ DESTRUCTIVE: create layout B on T1
```bash
sudo python3 -m evactis_engine create /dev/disk/by-id/usb-<T1 id> --layout B
```
You will be asked to type the last 4 characters of the serial, then a password twice (≥ 14 characters).
Record the JSON report: create time, write and read MiB/s.

## Step 6 — ⚠ DESTRUCTIVE: create layout A on T2
Same as step 5, with `--layout A`.

## Step 7 — Jetson round trip
```bash
sudo python3 -m evactis_engine verify /dev/disk/by-id/usb-<T1 id>
sudo python3 -m evactis_engine unlock /dev/disk/by-id/usb-<T1 id> /mnt/t1
#   ... copy some files in, note their sha256sum ...
sudo python3 -m evactis_engine lock   /dev/disk/by-id/usb-<T1 id> /mnt/t1
```

## Step 8 — Windows 10 and 11
Follow `windows-test-images/README.md`, steps 3–6, but with T1 and T2 instead of images. Additionally:
- Verify the files and hashes from step 7.
- Add and modify files, dismount, then bring the drive back to the Jetson, unlock it, and check the Windows changes are there.
- Record the format-prompt observations. **They decide D2.**

## Step 9 — Recovery drills on T2 (⚠ partially destructive to T2's header)
1. `header-backup` to a file.
2. `passwd`.
3. Simulate an accidental format on Windows: Disk Management → *Initialize* → MBR. **Only on T2.**
4. Back on the Jetson: `header-restore` (embedded). Check the files are still there. Expected: the header is recovered; any data under the sectors Windows rewrote may be damaged.
5. `header-restore --from <file>`: check the old password works again.

## Step 10 — Report
Fill in the Phase 2 results table in [testing.md](testing.md). Then: D2 final choice, and go/no-go for Phase 3.

---

# Phase 3 on hardware: permanent decryption

The engine is built and fault-tested on disk images ([testing.md](testing.md)). On hardware, we also prove it with real flash drives and real pulled cables.

## Step 11 — ⚠ DESTRUCTIVE (to T1's encryption): decrypt T1
1. Unlock T1 and put a known set of files on it: include a > 4 GB file, many small files and non-English file names. Record `sha256sum` of everything.
2. Plug in the **staging drive** S1 (exFAT or ext4, mounted, larger than the data on T1).
3. Run:
   ```bash
   sudo python3 -m evactis_engine decrypt /dev/disk/by-id/usb-<T1 id> --staging-dir /media/<S1>/evactis
   ```
   Type `DECRYPT` at the gate.
4. Plug T1 into a Windows PC **without** VeraCrypt or Evactis. The files must open, with matching hashes.

## Step 12 — Real interruption drills (repeat for each line, re-encrypting T1 first)
| Drill | When | Expected |
|---|---|---|
| Pull T1's cable | During staging | Fails with "encrypted drive has NOT been modified"; T1 still unlocks normally; `decrypt-resume` completes |
| Pull S1's cable | During restore | Fails with "files are safe in the staging copy"; reconnect S1 → resume completes |
| Pull the Jetson's power plug | During restore | After reboot: `decrypt-status` shows `RESTORING`; resume completes |
| Answer anything but `DECRYPT` | At the gate | Stops; T1 untouched |
| Staging drive too small | Before start | Refused in `PREFLIGHT`; nothing changed |
