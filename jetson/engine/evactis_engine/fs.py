"""Inner filesystem helpers (exFAT) with mount verification.

Kernel 4.9 (Jetson Nano) has no exFAT driver: exfat-fuse/exfat-utils are used.
Newer kernels (>= 5.7) use the in-kernel driver and exfatprogs.
"""

import os
import subprocess


class FsError(Exception):
    pass


def _run(args):
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError:
        return 127, ""
    out, _ = p.communicate()
    return p.returncode, out.decode("utf-8", "replace")


def _kernel_has_exfat():
    try:
        with open("/proc/filesystems") as f:
            for line in f:
                parts = line.split()
                if parts and parts[-1] == "exfat" and parts[0] != "nodev":
                    return True
    except IOError:
        pass
    return False


def mkfs_exfat(device, label="EVACTIS"):
    label = label[:11]
    rc, out = _run(["mkfs.exfat", "-V"])
    # exfatprogs uses -L, exfat-utils (Ubuntu 18.04) uses -n
    flag = "-L" if "exfatprogs" in out else "-n"
    rc, out = _run(["mkfs.exfat", flag, label, device])
    if rc != 0:
        raise FsError("mkfs.exfat failed: " + out.strip().splitlines()[-1] if out.strip() else "mkfs.exfat failed")


def mount_source(mountpoint):
    rc, out = _run(["findmnt", "-n", "-o", "SOURCE", "--mountpoint", mountpoint])
    return out.strip() if rc == 0 else ""


def mount(device, mountpoint, readonly=False, owner=None):
    """Mount exFAT. owner=(uid, gid) makes files accessible to that user only."""
    if not os.path.isdir(mountpoint):
        os.makedirs(mountpoint, 0o700)
    if os.path.ismount(mountpoint):
        raise FsError("%s is already a mount point" % mountpoint)
    if os.listdir(mountpoint):
        raise FsError("%s is not empty; refusing to mount over files" % mountpoint)
    opts = "nosuid,nodev,noexec" + (",ro" if readonly else "")
    if owner is not None:
        opts += ",uid=%d,gid=%d,umask=077" % (int(owner[0]), int(owner[1]))
    if _kernel_has_exfat():
        args = ["mount", "-t", "exfat", "-o", opts, device, mountpoint]
    else:
        args = ["mount.exfat-fuse", "-o", opts, device, mountpoint]
    rc, out = _run(args)
    if rc != 0:
        raise FsError("mount failed: " + out.strip())
    verify_mounted(device, mountpoint)


def mount_plain(device, mountpoint, fstype):
    """Mount an ordinary (unencrypted) filesystem for staging: rw, no exec/suid/dev."""
    if fstype == "exfat":
        return mount(device, mountpoint)
    if fstype not in ("vfat", "ext4", "ext3", "ext2"):
        raise FsError("staging drives must be exFAT, FAT32 or ext4 (found %s)" % (fstype or "nothing"))
    if not os.path.isdir(mountpoint):
        os.makedirs(mountpoint, 0o700)
    if os.path.ismount(mountpoint) or os.listdir(mountpoint):
        raise FsError("%s is not an empty, unused mount point" % mountpoint)
    rc, out = _run(["mount", "-t", fstype, "-o", "nosuid,nodev,noexec", device, mountpoint])
    if rc != 0:
        raise FsError("mount failed: " + out.strip())
    verify_mounted(device, mountpoint)


def verify_mounted(device, mountpoint):
    """Fail closed unless `mountpoint` really is `device`.

    Without this, a failed mount silently leaves a plain directory and data
    "written to the encrypted drive" lands unencrypted on the host instead.
    """
    if not os.path.ismount(mountpoint):
        raise FsError("%s is not a mount point after mounting" % mountpoint)
    src = mount_source(mountpoint)
    if os.path.realpath(src) != os.path.realpath(device):
        raise FsError("%s is mounted from %r, expected %r" % (mountpoint, src, device))


def unmount(mountpoint):
    _run(["sync"])
    if not os.path.ismount(mountpoint):
        return
    rc, out = _run(["umount", mountpoint])
    if rc != 0 or os.path.ismount(mountpoint):
        raise FsError("unmount failed: " + out.strip())


def _version_tuple(text):
    import re
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def fsck_readonly(device):
    """Check an UNMOUNTED exFAT filesystem without repairing anything."""
    rc, out = _run(["fsck.exfat", "-V"])     # exits non-zero even on success
    if "exfatprogs" in out:
        args = ["fsck.exfat", "-n", device]
    else:
        rc, out = _run(["exfatfsck", "-V"])
        if rc == 127:
            raise FsError("no exFAT checker installed (exfatprogs or exfat-utils)")
        # exfat-utils < 1.3 cannot repair at all; >= 1.3 needs -n for no-repair
        args = ["exfatfsck"] + (["-n"] if _version_tuple(out) >= (1, 3, 0) else []) + [device]
    rc, out = _run(args)
    if rc != 0:
        raise FsError("filesystem check reported problems: " + (out.strip().splitlines() or ["?"])[-1])


def label(device):
    rc, out = _run(["blkid", "-p", "-o", "value", "-s", "LABEL", device])
    return out.strip() if rc == 0 else ""


def probe_type(device):
    rc, out = _run(["blkid", "-p", "-o", "value", "-s", "TYPE", device])
    return out.strip() if rc == 0 else ""
