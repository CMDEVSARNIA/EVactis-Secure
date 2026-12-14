"""On-drive layouts (Decision D2).

Layout A: VeraCrypt volume starts at sector 0 of the raw device. No partition table.
Layout B: one MBR partition (type 0xDA "non-FS data", start 1 MiB, rest of the
          drive) that hosts the VeraCrypt volume. Only the 512-byte MBR is plaintext.
"""

import os
import subprocess

LAYOUT_A = "A"
LAYOUT_B = "B"
LAYOUTS = (LAYOUT_A, LAYOUT_B)

PARTITION_TYPE = 0xDA
PARTITION_START_SECTOR = 2048          # 1 MiB alignment
MBR_SIG_OFFSET = 510
MBR_SIG = b"\x55\xaa"
MBR_PART1_TYPE_OFFSET = 446 + 4


class LayoutError(Exception):
    pass


def read_sector0(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        return os.read(fd, 512)
    finally:
        os.close(fd)


def has_mbr_signature(sector0):
    return len(sector0) >= 512 and sector0[MBR_SIG_OFFSET:MBR_SIG_OFFSET + 2] == MBR_SIG


def detect(sector0):
    """Best-effort: B if the sector holds our single-0xDA-partition MBR, else A.

    A layout-A header has a 1/65536 chance of random 55AA at 510, so B also
    requires the partition type byte; layout-A creation re-salts until no
    signature is present (see engine.fix_layout_a_signature).
    """
    if has_mbr_signature(sector0) and bytearray(sector0)[MBR_PART1_TYPE_OFFSET] == PARTITION_TYPE:
        return LAYOUT_B
    return LAYOUT_A


def sfdisk_script():
    return "label: dos\nstart=%d, type=%x\n" % (PARTITION_START_SECTOR, PARTITION_TYPE)


def write_layout_b(disk_path):
    """Write a fresh MBR with one 0xDA partition. DESTRUCTIVE."""
    p = subprocess.Popen(["sfdisk", "--quiet", "--wipe", "always", disk_path],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = p.communicate(sfdisk_script().encode("ascii"))
    if p.returncode != 0:
        raise LayoutError("sfdisk failed: " + out.decode("utf-8", "replace").strip())
    s0 = read_sector0(disk_path)
    if detect(s0) != LAYOUT_B:
        raise LayoutError("partition table did not verify after writing")


def reread_partitions(disk_path):
    for args in (["blockdev", "--rereadpt", disk_path], ["udevadm", "settle", "--timeout=10"]):
        try:
            subprocess.call(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            pass


# ----------------------------------------------------------- decrypted layout

PLAIN_PARTITION_TYPE = 0x07            # "HPFS/NTFS/exFAT": what Windows expects for exFAT


def plain_sfdisk_script():
    return "label: dos\nstart=%d, type=%x\n" % (PARTITION_START_SECTOR, PLAIN_PARTITION_TYPE)


def zero_ends(disk_path, nbytes=1024 * 1024):
    """Overwrite the first and last `nbytes` of a device. DESTRUCTIVE.

    Removes the VeraCrypt primary and embedded backup headers, so the old
    volume can no longer be opened or mistaken for an encrypted drive.
    """
    fd = os.open(disk_path, os.O_RDWR)
    try:
        size = os.lseek(fd, 0, os.SEEK_END)
        zeros = b"\x00" * nbytes
        for off in (0, max(size - nbytes, 0)):
            os.lseek(fd, off, os.SEEK_SET)
            os.write(fd, zeros)
        os.fsync(fd)
    finally:
        os.close(fd)


def write_plain_mbr(disk_path):
    """One type-0x07 partition from 1 MiB to the end of the drive. DESTRUCTIVE."""
    p = subprocess.Popen(["sfdisk", "--quiet", "--wipe", "always", disk_path],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = p.communicate(plain_sfdisk_script().encode("ascii"))
    if p.returncode != 0:
        raise LayoutError("sfdisk failed: " + out.decode("utf-8", "replace").strip())
    if not is_plain_layout(read_sector0(disk_path)):
        raise LayoutError("plain partition table did not verify after writing")


def is_plain_layout(sector0):
    return has_mbr_signature(sector0) and bytearray(sector0)[MBR_PART1_TYPE_OFFSET] == PLAIN_PARTITION_TYPE


def partition1_extent(disk_size):
    """(offset, size) in bytes of partition 1 as written by our sfdisk scripts."""
    start = PARTITION_START_SECTOR * 512
    return start, disk_size - start
