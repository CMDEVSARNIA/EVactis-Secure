"""Test stand-in for a USB drive: a disk-image file on loop devices.

The whole image is one loop device (`path`); partitions are offset loop
devices, because loop partition nodes are not available in containers.
"""

import os
import subprocess

from evactis_engine import layout


def sh(*args):
    return subprocess.check_output(args).decode().strip()


class ImageDisk(object):
    def __init__(self, image, serial=None):
        self.image = os.path.realpath(image)
        self.size = os.path.getsize(self.image)
        self.serial = serial or os.path.basename(self.image)
        self.path = sh("losetup", "-f", "--show", self.image)
        self._parts = {}

    def identity(self):
        return {"vendor": "test", "model": "image", "serial": self.serial,
                "size_bytes": self.size, "transport": "loop"}

    def check_safe(self):
        pass

    def _part(self, key):
        if key not in self._parts:
            off, size = layout.partition1_extent(self.size)
            self._parts[key] = sh("losetup", "-f", "--show", "-o", str(off),
                                  "--sizelimit", str(size), self.image)
        return self._parts[key]

    def volume_target(self):
        if layout.detect(layout.read_sector0(self.path)) == layout.LAYOUT_B:
            return self._part("enc")
        return self.path

    def write_plain_layout(self, after_zero=None):
        self.release()
        layout.zero_ends(self.path)
        if after_zero:
            after_zero()
        layout.write_plain_mbr(self.path)
        return self.plain_partition()

    def prepare_volume_target(self, chosen_layout):
        if chosen_layout == layout.LAYOUT_A:
            return self.path
        self.release()
        layout.write_layout_b(self.path)
        return self._part("enc")

    def plain_partition(self):
        return self._part("plain")

    def release(self):
        for dev in self._parts.values():
            subprocess.call(["losetup", "-d", dev])
        self._parts = {}
        subprocess.call(["blockdev", "--flushbufs", self.path])

    def close(self):
        self.release()
        subprocess.call(["losetup", "-d", self.path])


def dismount_volumes_of(image):
    """Dismount only VeraCrypt volumes belonging to this test: on loop devices
    backed by `image`, or container files next to it (staging). Never all."""
    image = os.path.realpath(image)
    loops = [l.split(":")[0] for l in sh("losetup", "-j", image).splitlines()]
    base = os.path.dirname(image) + os.sep
    try:
        listing = subprocess.check_output(["veracrypt", "--text", "--non-interactive", "-l"],
                                          stderr=subprocess.DEVNULL).decode()
    except subprocess.CalledProcessError:
        return
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) >= 2 and (parts[1] in loops or parts[1].startswith(base)):
            subprocess.call(["veracrypt", "--text", "--non-interactive", "--force", "-u", parts[1]],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def power_loss_cleanup(image, mount_base):
    """Approximate what a reboot does after a crash: every mapping, mount and
    loop device of the killed process disappears."""
    dismount_volumes_of(image)
    if os.path.isdir(mount_base):
        for root, dirs, _ in os.walk(mount_base, topdown=False):
            for d in dirs:
                p = os.path.join(root, d)
                if os.path.ismount(p):
                    subprocess.call(["umount", "-l", p])
    out = sh("losetup", "-j", os.path.realpath(image))
    for line in out.splitlines():
        subprocess.call(["losetup", "-d", line.split(":")[0]])


class LoopDisk(ImageDisk):
    """Wrap an already-attached loop device (as the helper sees it: a path)."""

    def __init__(self, loop_path, serial=None):
        back = sh("losetup", "-n", "-O", "BACK-FILE", loop_path)
        self.image = os.path.realpath(back)
        self.size = os.path.getsize(self.image)
        self.serial = serial or os.path.basename(self.image)
        self.path = loop_path
        self._parts = {}

    def check_safe(self):
        # The same device guard a real BlockDisk applies (mounted -> refused, ...).
        from evactis_engine import devices
        disks, protected = devices.collect()
        devices.check_eligible(devices.find(disks, self.path), protected, allow_loop=True)

    def identity(self):
        # Same source as the helper's drive list (lsblk), like a real BlockDisk.
        from evactis_engine import devices
        disks, _ = devices.collect()
        return devices.find(disks, self.path).identity()

    def close(self):
        self.release()          # the loop device itself belongs to the test
