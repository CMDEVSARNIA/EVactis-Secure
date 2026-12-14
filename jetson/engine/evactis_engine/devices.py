"""USB drive discovery and the destructive-operation device guard.

Pure functions operate on parsed `lsblk` data so they can be unit-tested
with fixtures; `collect()` is the only part that touches the live system.

Compatible with util-linux 2.31 (Ubuntu 18.04: every JSON value is a string)
and newer versions (booleans/integers). The PATH column does not exist in
2.31, so device paths are built from NAME.
"""

import json
import os
import re
import subprocess

LSBLK_COLUMNS = "NAME,KNAME,PKNAME,TYPE,SIZE,RM,RO,TRAN,VENDOR,MODEL,SERIAL,FSTYPE,MOUNTPOINT"


class GuardError(Exception):
    """A device failed a safety check. The message is safe to show to users."""


def _s(v):
    if v is None:
        return ""
    return str(v).strip()


def _b(v):
    if isinstance(v, bool):
        return v
    return _s(v) in ("1", "true", "True")


def _i(v):
    try:
        return int(_s(v))
    except ValueError:
        return 0


class Device(object):
    """A block device node from lsblk (disk, partition or loop)."""

    def __init__(self, raw, parent=None):
        self.name = _s(raw.get("name"))
        self.kname = _s(raw.get("kname")) or self.name
        self.type = _s(raw.get("type"))
        self.size = _i(raw.get("size"))
        self.removable = _b(raw.get("rm"))
        self.readonly = _b(raw.get("ro"))
        self.tran = _s(raw.get("tran")) or (parent.tran if parent else "")
        self.vendor = _s(raw.get("vendor"))
        self.model = _s(raw.get("model"))
        self.serial = _s(raw.get("serial"))
        self.fstype = _s(raw.get("fstype"))
        self.mountpoint = _s(raw.get("mountpoint"))
        self.parent = parent
        self.children = [Device(c, self) for c in raw.get("children", []) or []]

    @property
    def path(self):
        return "/dev/" + self.kname

    def walk(self):
        yield self
        for c in self.children:
            for d in c.walk():
                yield d

    def identity(self):
        return {
            "path": self.path,
            "vendor": self.vendor,
            "model": self.model,
            "serial": self.serial,
            "size_bytes": self.size,
            "transport": self.tran,
        }

    def describe(self):
        gb = self.size / 1e9
        return "%s  %s %s  serial=%s  %.1f GB  (%s)" % (
            self.path, self.vendor or "?", self.model or "?",
            self.serial or "<none>", gb, self.tran or self.type)


def parse_lsblk(text):
    data = json.loads(text)
    return [Device(d) for d in data.get("blockdevices", [])]


_PART_P = re.compile(r"^((?:mmcblk|loop)\d+|nvme\d+n\d+)p\d+$")
_PART_N = re.compile(r"^([shv]d[a-z]+)\d+$")


def _strip_partition(kname):
    """sda1 -> sda, mmcblk0p1 -> mmcblk0, nvme0n1p2 -> nvme0n1, loop0p1 -> loop0."""
    for rx in (_PART_P, _PART_N):
        m = rx.match(kname)
        if m:
            return m.group(1)
    return kname


def protected_disks(disks, root_source, swap_sources):
    """Return knames of whole disks that must never be touched.

    A disk is protected if it, or any child, is mounted (including /), is used
    as swap, or holds the root filesystem source. This is computed from the
    live system every time; it never assumes the OS lives on mmcblk0, because
    some Jetsons boot from USB.
    """
    protected = set()
    sources = set([os.path.basename(root_source)] + [os.path.basename(s) for s in swap_sources])
    for disk in disks:
        for d in disk.walk():
            if d.mountpoint or d.kname in sources or d.fstype == "swap":
                protected.add(disk.kname)
    for s in sources:
        if s:
            protected.add(_strip_partition(s))
    return protected


def check_eligible(disk, protected, allow_loop=False):
    """Raise GuardError unless `disk` may be the target of a destructive op."""
    if disk.type == "loop":
        if not allow_loop:
            raise GuardError("%s is a loop device (test-only targets are disabled)" % disk.path)
    else:
        if disk.type != "disk":
            raise GuardError("%s is not a whole disk (type=%s)" % (disk.path, disk.type))
        if disk.tran != "usb":
            raise GuardError("%s is not attached over USB (transport=%r)" % (disk.path, disk.tran or "unknown"))
    if disk.kname in protected:
        raise GuardError("%s holds the operating system, swap or a mounted filesystem" % disk.path)
    for d in disk.walk():
        if d.mountpoint:
            raise GuardError("%s is mounted at %s; unmount it first" % (d.path, d.mountpoint))
    if disk.readonly:
        raise GuardError("%s is read-only (write-protect switch?)" % disk.path)
    if disk.size < 64 * 1024 * 1024:
        raise GuardError("%s is smaller than 64 MiB" % disk.path)
    return True


def same_identity(a, b):
    """True if two snapshots describe the same physical device."""
    keys = ("vendor", "model", "serial", "size_bytes", "transport")
    ia, ib = a if isinstance(a, dict) else a.identity(), b if isinstance(b, dict) else b.identity()
    return all(ia[k] == ib[k] for k in keys)


# ---------------------------------------------------------------- live system

def _run(args):
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = p.communicate()
    if p.returncode != 0:
        raise RuntimeError("%s failed: %s" % (args[0], err.decode("utf-8", "replace").strip()))
    return out.decode("utf-8", "replace")


def root_source():
    try:
        return _run(["findmnt", "-n", "-o", "SOURCE", "/"]).strip()
    except Exception:
        return ""


def swap_sources():
    out = []
    try:
        with open("/proc/swaps") as f:
            next(f, None)
            for line in f:
                parts = line.split()
                if parts and parts[0].startswith("/dev/"):
                    out.append(parts[0])
    except IOError:
        pass
    return out


def collect():
    """Snapshot of all block devices + the protected set."""
    disks = parse_lsblk(_run(["lsblk", "-J", "-b", "-o", LSBLK_COLUMNS]))
    return disks, protected_disks(disks, root_source(), swap_sources())


def find(disks, path):
    real = os.path.realpath(path)
    for disk in disks:
        for d in disk.walk():
            if d.path == real:
                return d
    raise GuardError("no such block device: %s" % path)


def by_id_links(kname):
    out = []
    base = "/dev/disk/by-id"
    if os.path.isdir(base):
        for n in sorted(os.listdir(base)):
            if os.path.basename(os.path.realpath(os.path.join(base, n))) == kname:
                out.append(os.path.join(base, n))
    return out


def partition_node(disk_path, number=1):
    """Kernel naming: /dev/sda -> /dev/sda1, /dev/mmcblk0 / loop0 -> ...p1."""
    if disk_path[-1].isdigit():
        return "%sp%d" % (disk_path, number)
    return "%s%d" % (disk_path, number)


# ------------------------------------------------------------ classification

def classify(disk, sector0):
    """What is on this drive, as far as can be told without a password.

    A VeraCrypt volume is indistinguishable from random data by design, so
    "encrypted?" for layout A is a guess; layout B is recognisable by its
    single 0xDA partition.
    """
    from . import layout as _layout
    if _layout.detect(sector0) == _layout.LAYOUT_B:
        return "evactis_b"
    fstypes = sorted(set(d.fstype for d in disk.walk() if d.fstype))
    if fstypes:
        return "plain:" + ",".join(fstypes)
    if _layout.has_mbr_signature(sector0):
        return "partitioned"
    if not any(bytearray(sector0)):
        return "blank"
    return "evactis_a?"


def eject(disk):
    """Flush and power down a USB disk so it can be unplugged safely."""
    if disk.tran != "usb" or disk.type != "disk":
        raise GuardError("only USB disks can be ejected")
    for d in disk.walk():
        if d.mountpoint:
            raise GuardError("%s is still mounted at %s" % (d.path, d.mountpoint))
    subprocess.call(["sync"])
    subprocess.call(["blockdev", "--flushbufs", disk.path])
    with open("/sys/block/%s/device/delete" % disk.kname, "w") as f:
        f.write("1")
