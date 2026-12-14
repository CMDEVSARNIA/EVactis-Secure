"""Crypto-erase and full wipe against real VeraCrypt volumes.

The test that matters: after crypto-erase, the volume cannot be opened with
the right password, from either its primary or its embedded backup header.
"""

import os
import shutil
import subprocess

import pytest

from evactis_engine import erase, layout
from evactis_engine.secret import Secret
from evactis_engine.veracrypt import KDF_PBKDF2_SHA512, VeraCrypt, VeraCryptError

pytestmark = pytest.mark.integration
PW = "correct horse battery staple"
MIB = 1024 * 1024

if os.geteuid() != 0 or not shutil.which("veracrypt") or not os.path.exists("/dev/fuse"):
    pytest.skip("needs root, VeraCrypt and FUSE", allow_module_level=True)

from imagedisk import dismount_volumes_of   # noqa: E402


@pytest.fixture
def vc():
    return VeraCrypt()


def opens(vc, path, backup=False):
    try:
        vc.open(path, Secret(PW), readonly=True, use_backup_header=backup)
    except VeraCryptError:
        return False
    vc.close(path)
    return True


def container(vc, path, mib):
    vc.create(path, Secret(PW), kdf=KDF_PBKDF2_SHA512, size=mib * MIB, quick=True)
    return path


def test_crypto_erase_layout_a_volume_no_longer_opens(vc, tmp_path):
    img = container(vc, str(tmp_path / "a.img"), 24)
    try:
        assert opens(vc, img) and opens(vc, img, backup=True)         # control
        erase.crypto_erase(img)
        assert not opens(vc, img) and not opens(vc, img, backup=True)
    finally:
        dismount_volumes_of(img)


def test_crypto_erase_layout_b_volume_no_longer_opens(vc, tmp_path):
    """Layout B: the volume starts at 1 MiB, inside the 0xDA partition."""
    vol = container(vc, str(tmp_path / "vol.img"), 24)
    disk = str(tmp_path / "b.img")
    with open(disk, "wb") as f:
        f.truncate(MIB + os.path.getsize(vol))
    layout.write_layout_b(disk)
    with open(vol, "rb") as src, open(disk, "r+b") as dst:
        dst.seek(MIB)
        shutil.copyfileobj(src, dst)
    assert erase.volume_region(disk) == (MIB, MIB + os.path.getsize(vol))

    def extract(name):
        out = str(tmp_path / name)
        with open(disk, "rb") as src, open(out, "wb") as dst:
            src.seek(MIB)
            shutil.copyfileobj(src, dst)
        return out
    try:
        before = extract("before.img")
        assert opens(vc, before) and opens(vc, before, backup=True)  # control
        erase.crypto_erase(disk)
        after = extract("after.img")
        assert not opens(vc, after) and not opens(vc, after, backup=True)
    finally:
        for p in (vol, disk):
            dismount_volumes_of(p)


def test_full_wipe_on_a_block_device(tmp_path):
    """Exercises the O_DIRECT path on a real block device (loop)."""
    img = str(tmp_path / "w.img")
    with open(img, "wb") as f:
        for _ in range(20):
            f.write(os.urandom(MIB))
    dev = subprocess.check_output(["losetup", "-f", "--show", img]).decode().strip()
    try:
        rep = erase.full_wipe(dev)
        assert rep["verified"] and rep["bytes_overwritten"] == 20 * MIB
    finally:
        subprocess.call(["losetup", "-d", dev])
    with open(img, "rb") as f:
        assert not any(f.read())
