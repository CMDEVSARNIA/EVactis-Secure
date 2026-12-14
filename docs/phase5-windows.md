# Phase 5: Evactis Unlocker (Windows)

Status: **built, and unit-tested on Linux. Not yet run on Windows.** Everything below marked *needs Windows* is unproven until the test plan in §6 is run.

## 1. What it does

A tray app for Windows 10/11, running in the user's session **without administrator rights**:

1. Watches for disk arrivals (`WM_DEVICECHANGE`, `GUID_DEVINTERFACE_DISK`).
2. Identifies Evactis candidates (§3) and shows a branded password prompt with the drive's make, model and serial.
3. Unlocks through the **installed, unmodified VeraCrypt driver** (Decision D5) and opens Explorer on the new drive letter.
4. Locks (dismounts), with a clear "files are still open" path. If an unlocked drive is unplugged, the app cleans up and warns.
5. **Does not create, format or decrypt drives.** "Decrypt drive" is shown but disabled, with an explanation: that happens on Evactis Station (D6).

## 2. How it talks to VeraCrypt (from VeraCrypt 1.26.31 source)

| Fact | Source | Confidence |
|---|---|---|
| Device `\\.\VeraCrypt`, opened with access 0 and shared read/write, like VeraCrypt.exe | `Common/Apidrvr.h:421`, `Common/Dlgcode.c` | Certain |
| `TC_IOCTL(n) = CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800+n, METHOD_BUFFERED, FILE_ANY_ACCESS)`: mount = 3 (0x22200C), unmount = 4, version = 1 | `Apidrvr.h:27–45` | Certain |
| Mount is **one** `DeviceIoControl` with `MOUNT_STRUCT` as both input and output; result in `nReturnCode` | `Dlgcode.c` `PerformMountIoctl` | Certain |
| `MOUNT_STRUCT` is `#pragma pack(1)`, 982 bytes; every field offset checked (§4) | `Apidrvr.h:140–188` | Certain |
| The driver rejects wrong struct sizes, passwords over 128 bytes and out-of-range PRF/PIM (STATUS_INVALID_PARAMETER), and **burns the password** from its buffer after mounting | `Driver/Ntdriver.c:2929–2958` | Certain |
| With `bMountManager = TRUE`, the **driver** creates the drive letter and notifies the mount manager. User mode then broadcasts `WM_DEVICECHANGE` and `SHChangeNotify` | `Ntdriver.c:4400–4415`, `Dlgcode.c:9024` | Certain |
| Passwords are **UTF-8**, max 128 bytes, the same as on Linux, so non-ASCII passwords work across Jetson and Windows | `Dlgcode.c:14459` `GetPassword` | Certain |
| KDF ids: SHA-512 = 1 … **Argon2 = 6**; 0 = autodetect (slow: tries every KDF) | `Common/Crypto.h:54–71` | Certain |
| The driver checks nothing about **which process** calls it. Access depends only on who may open `\\.\VeraCrypt` (created with plain `IoCreateDevice`, default security) | `Ntdriver.c:660–700, 792` | Likely. **Needs Windows**: confirm a standard user can open it |
| `TC_IOCTL_GET_DRIVER_VERSION` returns `0x0126` for **every** 1.26.x release, so the Unlocker also reads VeraCrypt's installed product version | `Common/Tcdefs.h:73` | Certain |

Rejected alternative: the VeraCrypt command line on Windows takes the password only as `/p <password>` on the command line, which other processes can read ([VeraCrypt docs](https://veracrypt.io/en/Command%20Line%20Usage%20for%20Windows.html)).

## 3. Recognising Evactis drives without admin rights

| Windows sees | Classified as | Volume path given to VeraCrypt |
|---|---|---|
| USB disk, MBR with exactly one partition of type **0xDA** | Evactis drive (layout B) | `\Device\HarddiskN\Partition1` |
| USB disk with **no partition table** (RAW) | *Possibly* Evactis (layout A): the prompt says so | `\Device\HarddiskN\Partition0` |
| Anything else, or not USB | Not offered | — |

Disk facts come from `IOCTL_STORAGE_QUERY_PROPERTY`, `IOCTL_DISK_GET_DRIVE_GEOMETRY_EX` and `IOCTL_DISK_GET_DRIVE_LAYOUT_EX` on `\\.\PhysicalDriveN`. All of them are **FILE_ANY_ACCESS**, so a handle opened with access 0 is enough [Certain from the IOCTL codes]. Whether Windows lets a standard user open `\\.\PhysicalDriveN` with access 0 [Likely] **needs Windows**.

## 4. Verification done here

- **Struct layout golden test.** `windows/tools/vc_struct_layout.py` extracts `MOUNT_STRUCT`, `UNMOUNT_STRUCT`, `VOLUME_PROPERTIES_STRUCT` and `Password` *verbatim* from VeraCrypt's headers, compiles them with **mingw-w64 (Windows x64 ABI)**, and records every `sizeof`/`offsetof`. A unit test checks all 35 hand-written offsets in `MountLayout` against it.
- **Windows storage structs**: the offsets the disk enumerator parses were checked the same way against mingw's `winioctl.h` (`windows/tools/winioctl_layout.c`).
- **31 unit tests** (run on Linux):
  - Serializer: every field, rejection of bad paths, drive numbers and password lengths, result parsing.
  - UTF-8 secret buffers: wiped after use; lone surrogates and NUL rejected.
  - Classification, drive-letter choice, version policy (fails closed).
  - Orchestration with a fake driver. The password **is** in the buffer during the call, the same buffer is all zeros afterwards, and unsupported VeraCrypt versions or non-candidate drives never reach the driver.
- The WPF app, the Windows adapters and the tests all **build** with warnings as errors.

## 5. Known limitations and open points

| Item | Status |
|---|---|
| Runs on Windows at all | **Needs Windows** (built here, never executed) |
| VeraCrypt must be installed, version **1.26.31** (allow-list; ≥ 1.26.29 is required for Argon2id). Newer versions are refused until validated | Decision D5 (fail closed). Each VeraCrypt release needs a re-validation of the struct layout (run the golden tool) |
| The "Windows wants to format this drive" prompt for layout A | Not suppressible by a normal app. The prompt text warns the user. D2's Windows test decides the layout |
| Drives unlocked by a previous session (after a crash) are not listed | Could be read with `TC_IOCTL_GET_MOUNTED_VOLUMES`; planned |
| Unsigned executable: SmartScreen warns | Code signing is a Phase 7 prerequisite (D11) |
| Starting at login | Installer adds an HKCU Run entry (Phase 7) |

## 6. Windows test plan (the next step)

Needs a Windows 10 and a Windows 11 PC, **VeraCrypt 1.26.31** installed, a **standard (non-admin) user**, and disposable drives created by the Station (or the test images in `windows-test-images/`).

| # | Test | Expected |
|---|---|---|
| W1 | Install the .NET 8 Desktop Runtime, unzip the preview, run `EvactisUnlocker.exe` as a standard user | Tray icon appears; no admin prompt |
| W2 | Tray → Evactis drives | "VeraCrypt is ready." (version check passed) |
| W3 | Plug in a layout-B test drive | Prompt shows make, model and serial |
| W4 | Wrong password | "Wrong password, or this is not an Evactis drive." Nothing mounted |
| W5 | Correct password | Explorer opens on a new letter (Z: or the next free one); `README-EVACTIS-TEST.txt` is readable |
| W6 | Write a file, Lock | Drive letter disappears; the file is there after re-unlocking (and on the Station) |
| W7 | Open a file on the drive, then Lock | "Files are open" dialog; Cancel keeps it mounted; OK force-locks |
| W8 | Unplug while unlocked | Balloon "removed without locking"; drive letter gone |
| W9 | Layout-A test drive | Prompt says "possibly"; unlock works via `Partition0` |
| W10 | Password with accents, e.g. `Café-Ünïcode-Test-2026` set on the Station | Unlocks on Windows (UTF-8 parity) |
| W11 | Process Explorer: search for the password while unlocking | Not found in the process command line or the environment |

Any failure in W3–W5 means the driver interface assumptions in §2 must be revisited **before** further work.
