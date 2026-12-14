import json

import pytest

from evactis_engine import devices
from evactis_engine.devices import GuardError


def lsblk(*disks):
    return json.dumps({"blockdevices": list(disks)})


# Ubuntu 18.04 (util-linux 2.31): all values are strings.
OLD_STYLE_USB = {
    "name": "sda", "kname": "sda", "pkname": None, "type": "disk", "size": "15938355200",
    "rm": "1", "ro": "0", "tran": "usb", "vendor": "SanDisk ", "model": "Ultra           ",
    "serial": "4C530001230811", "fstype": None, "mountpoint": None,
}
# Newer util-linux: booleans and integers.
NEW_STYLE_SD_ROOT = {
    "name": "mmcblk0", "kname": "mmcblk0", "pkname": None, "type": "disk", "size": 63864569856,
    "rm": False, "ro": False, "tran": None, "vendor": None, "model": None, "serial": "0x1234",
    "fstype": None, "mountpoint": None,
    "children": [{"name": "mmcblk0p1", "kname": "mmcblk0p1", "pkname": "mmcblk0", "type": "part",
                  "size": 63000000000, "rm": False, "ro": False, "tran": None, "vendor": None,
                  "model": None, "serial": None, "fstype": "ext4", "mountpoint": "/"}],
}


def test_parses_both_lsblk_styles():
    disks = devices.parse_lsblk(lsblk(OLD_STYLE_USB, NEW_STYLE_SD_ROOT))
    usb, sd = disks
    assert usb.size == 15938355200 and usb.removable is True and usb.vendor == "SanDisk"
    assert usb.model == "Ultra" and usb.path == "/dev/sda"
    assert sd.size == 63864569856 and sd.removable is False
    assert sd.children[0].mountpoint == "/"


def test_usb_drive_is_eligible_and_sd_root_is_protected():
    disks = devices.parse_lsblk(lsblk(OLD_STYLE_USB, NEW_STYLE_SD_ROOT))
    protected = devices.protected_disks(disks, "/dev/mmcblk0p1", [])
    assert protected == {"mmcblk0"}
    assert devices.check_eligible(disks[0], protected)
    with pytest.raises(GuardError):
        devices.check_eligible(disks[1], protected)


def test_usb_boot_disk_is_protected():
    """Some Jetsons boot from a USB drive: it must never be a target."""
    boot = dict(OLD_STYLE_USB, children=[dict(OLD_STYLE_USB, name="sda1", kname="sda1",
                                              type="part", mountpoint="/", fstype="ext4")])
    disks = devices.parse_lsblk(lsblk(boot))
    protected = devices.protected_disks(disks, "/dev/sda1", [])
    with pytest.raises(GuardError, match="operating system"):
        devices.check_eligible(disks[0], protected)


def test_root_source_alone_protects_parent_disk():
    # Even if lsblk misses the mountpoint, the findmnt root source protects the disk.
    disks = devices.parse_lsblk(lsblk(OLD_STYLE_USB))
    protected = devices.protected_disks(disks, "/dev/sda2", [])
    assert "sda" in protected


def test_swap_disk_is_protected():
    disks = devices.parse_lsblk(lsblk(OLD_STYLE_USB))
    protected = devices.protected_disks(disks, "/dev/mmcblk0p1", ["/dev/sda3"])
    assert "sda" in protected


def test_mounted_partition_blocks():
    d = dict(OLD_STYLE_USB, children=[dict(OLD_STYLE_USB, name="sda1", kname="sda1", type="part",
                                           mountpoint="/media/user/STICK", fstype="vfat")])
    disks = devices.parse_lsblk(lsblk(d))
    with pytest.raises(GuardError):
        devices.check_eligible(disks[0], devices.protected_disks(disks, "/dev/mmcblk0p1", []))


@pytest.mark.parametrize("field,value,msg", [
    ("tran", "sata", "not attached over USB"),
    ("type", "part", "not a whole disk"),
    ("ro", "1", "read-only"),
    ("size", "1048576", "smaller than 64 MiB"),
])
def test_guard_rejections(field, value, msg):
    disks = devices.parse_lsblk(lsblk(dict(OLD_STYLE_USB, **{field: value})))
    with pytest.raises(GuardError, match=msg):
        devices.check_eligible(disks[0], set())


def test_loop_only_with_explicit_test_flag():
    loop = {"name": "loop3", "kname": "loop3", "type": "loop", "size": 67108864, "rm": False,
            "ro": False, "tran": None, "mountpoint": None}
    disks = devices.parse_lsblk(lsblk(loop))
    with pytest.raises(GuardError, match="loop"):
        devices.check_eligible(disks[0], set())
    assert devices.check_eligible(disks[0], set(), allow_loop=True)


def test_identity_change_detected():
    a = devices.parse_lsblk(lsblk(OLD_STYLE_USB))[0]
    b = devices.parse_lsblk(lsblk(dict(OLD_STYLE_USB, serial="DIFFERENT")))[0]
    assert devices.same_identity(a, a.identity())
    assert not devices.same_identity(a, b)


@pytest.mark.parametrize("kname,disk", [
    ("sda1", "sda"), ("sdab12", "sdab"), ("mmcblk0p1", "mmcblk0"),
    ("nvme0n1p2", "nvme0n1"), ("loop0p1", "loop0"), ("sda", "sda"), ("mmcblk0", "mmcblk0"),
])
def test_strip_partition(kname, disk):
    assert devices._strip_partition(kname) == disk


@pytest.mark.parametrize("disk,part", [
    ("/dev/sda", "/dev/sda1"), ("/dev/mmcblk1", "/dev/mmcblk1p1"), ("/dev/loop0", "/dev/loop0p1"),
])
def test_partition_node(disk, part):
    assert devices.partition_node(disk) == part
