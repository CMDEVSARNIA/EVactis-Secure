"""The physical drive abstraction used by every operation.

Tests substitute an image-backed implementation with the same methods.
"""

import os

from . import devices, layout


class DiskError(Exception):
    pass


class BlockDisk(object):
    """A real USB drive. Identity is re-read from the system on every check."""

    def __init__(self, path, allow_loop=False):
        self.path = os.path.realpath(path)
        self.allow_loop = allow_loop

    def _snapshot(self):
        disks, protected = devices.collect()
        return devices.find(disks, self.path), protected

    def identity(self):
        return self._snapshot()[0].identity()

    def check_safe(self):
        disk, protected = self._snapshot()
        devices.check_eligible(disk, protected, allow_loop=self.allow_loop)

    def volume_target(self):
        if layout.detect(layout.read_sector0(self.path)) == layout.LAYOUT_B:
            return devices.partition_node(self.path)
        return self.path

    def write_plain_layout(self, after_zero=None):
        layout.zero_ends(self.path)
        if after_zero:
            after_zero()
        layout.write_plain_mbr(self.path)
        layout.reread_partitions(self.path)
        return self.plain_partition()

    def plain_partition(self):
        part = devices.partition_node(self.path)
        if not os.path.exists(part):
            layout.reread_partitions(self.path)
        if not os.path.exists(part):
            raise DiskError("partition %s did not appear; unplug and re-insert the drive" % part)
        return part

    def release(self):
        pass

    def prepare_volume_target(self, chosen_layout):
        """Return where the VeraCrypt volume goes. Layout B writes the partition table first. DESTRUCTIVE."""
        if chosen_layout == layout.LAYOUT_A:
            return self.path
        layout.write_layout_b(self.path)
        layout.reread_partitions(self.path)
        part = devices.partition_node(self.path)
        if not os.path.exists(part):
            raise DiskError("partition %s did not appear; unplug and re-insert the drive" % part)
        return part
