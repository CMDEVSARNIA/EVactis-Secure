"""Test stand-in for a USB drive: a disk-image file on loop devices.

The whole image is one loop device (`path`); partitions are offset loop
devices, because loop partition nodes are not available in containers.
"""

import os
import subprocess

from evactis_poc import layout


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


def power_loss_cleanup(image, mount_base):
    """Approximate what a reboot does after a crash: every mapping, mount and
    loop device of the killed process disappears."""
    subprocess.call(["veracrypt", "--text", "--non-interactive", "--unmount"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.path.isdir(mount_base):
        for root, dirs, _ in os.walk(mount_base, topdown=False):
            for d in dirs:
                p = os.path.join(root, d)
                if os.path.ismount(p):
                    subprocess.call(["umount", "-l", p])
    out = sh("losetup", "-j", os.path.realpath(image))
    for line in out.splitlines():
        subprocess.call(["losetup", "-d", line.split(":")[0]])
