"""End-to-end tests against real VeraCrypt volumes on loop devices.

No USB hardware: each test builds a disk image file, attaches it to a loop
device and runs the same engine code the Jetson uses. Requires root, FUSE,
losetup, sfdisk, mkfs.exfat and VeraCrypt 1.26.31.
"""

import os
import shutil
import subprocess
import sys

import pytest

from evactis_engine import engine, fs, layout
from evactis_engine.secret import Secret
from evactis_engine.veracrypt import KDF_ARGON2ID, KDF_PBKDF2_SHA512, VeraCrypt, VeraCryptError

pytestmark = pytest.mark.integration

PW = "correct horse battery staple"
IMG_MIB = 64


def _missing():
    if os.geteuid() != 0:
        return "needs root"
    for tool in ("veracrypt", "losetup", "sfdisk", "mkfs.exfat"):
        if not shutil.which(tool):
            return "missing " + tool
    if not os.path.exists("/dev/fuse"):
        return "missing /dev/fuse"
    return None


if _missing():
    pytest.skip(_missing(), allow_module_level=True)


def sh(*args):
    return subprocess.check_output(args).decode().strip()


@pytest.fixture
def vc():
    return VeraCrypt()


@pytest.fixture
def image(tmp_path):
    path = str(tmp_path / "disk.img")
    with open(path, "wb") as f:
        f.truncate(IMG_MIB * 1024 * 1024)
    return path


@pytest.fixture
def loops():
    attached = []

    def attach(path, offset=0, size=None):
        args = ["losetup", "-f", "--show"]
        if offset:
            args += ["-o", str(offset)]
        if size:
            args += ["--sizelimit", str(size)]
        dev = sh(*(args + [path]))
        attached.append(dev)
        return dev

    yield attach
    for dev in attached:
        subprocess.call(["veracrypt", "--text", "--non-interactive", "--unmount", dev],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.call(["losetup", "-d", dev])


def pw(s=PW):
    return Secret(s)


def write_files(vc, target, password, tmp_path):
    mnt = str(tmp_path / "mnt")
    dev = vc.open(target, password)
    try:
        fs.mount(dev, mnt)
        with open(os.path.join(mnt, "doc.txt"), "w") as f:
            f.write("evactis test document")
        os.makedirs(os.path.join(mnt, "dir", "sub"))
        with open(os.path.join(mnt, "dir", "sub", "blob.bin"), "wb") as f:
            f.write(os.urandom(512 * 1024))
        manifest = engine._sha256_file(os.path.join(mnt, "dir", "sub", "blob.bin"))
        fs.unmount(mnt)
    finally:
        vc.close(target)
    return manifest


def read_blob_hash(vc, target, password, tmp_path, **open_kw):
    mnt = str(tmp_path / "mnt")
    dev = vc.open(target, password, readonly=True, **open_kw)
    try:
        fs.mount(dev, mnt, readonly=True)
        try:
            return engine._sha256_file(os.path.join(mnt, "dir", "sub", "blob.bin"))
        finally:
            fs.unmount(mnt)
    finally:
        vc.close(target)


# --------------------------------------------------------------------- tests

@pytest.mark.parametrize("kdf", [KDF_ARGON2ID, KDF_PBKDF2_SHA512])
def test_layout_a_create_verify(vc, image, loops, kdf):
    dev = loops(image)
    report = engine.initialize(vc, dev, pw(), layout.LAYOUT_A, kdf)
    assert report["header_resalts"] >= 0
    assert not layout.has_mbr_signature(layout.read_sector0(dev))
    v = engine.verify_roundtrip(vc, dev, pw(), probe_mib=2, scan_raw=True)
    assert v["probe_sha256_match"] and v["plaintext_on_raw_device"] is False


def test_layout_b_create_verify(vc, image, loops):
    layout.write_layout_b(image)
    assert layout.detect(layout.read_sector0(image)) == layout.LAYOUT_B
    start = layout.PARTITION_START_SECTOR * 512
    part = loops(image, offset=start, size=IMG_MIB * 1024 * 1024 - start)
    engine.initialize(vc, part, pw(), layout.LAYOUT_B, KDF_ARGON2ID)
    v = engine.verify_roundtrip(vc, part, pw(), probe_mib=2, scan_raw=True)
    assert v["probe_sha256_match"]
    # the partition table survived volume creation
    assert layout.detect(layout.read_sector0(image)) == layout.LAYOUT_B


def test_wrong_password_rejected(vc, image, loops):
    dev = loops(image)
    engine.initialize(vc, dev, pw(), layout.LAYOUT_A, KDF_ARGON2ID)
    with pytest.raises(VeraCryptError, match="wrong password"):
        vc.open(dev, pw("not the password at all"))
    assert not vc.is_open(dev)


def test_destroyed_primary_header_recovers_from_embedded_backup(vc, image, loops, tmp_path):
    """Simulates an accidental Windows format overwriting the start of the drive."""
    dev = loops(image)
    engine.initialize(vc, dev, pw(), layout.LAYOUT_A, KDF_ARGON2ID)
    before = write_files(vc, dev, pw(), tmp_path)
    with open(dev, "r+b") as f:
        f.write(b"\x00" * 128 * 1024)
        f.flush()
        os.fsync(f.fileno())
    with pytest.raises(VeraCryptError):
        vc.open(dev, pw())
    assert read_blob_hash(vc, dev, pw(), tmp_path, use_backup_header=True) == before
    vc.restore_headers_embedded(dev, pw())
    assert read_blob_hash(vc, dev, pw(), tmp_path) == before


def test_password_change_and_external_header_backup(vc, image, loops, tmp_path):
    dev = loops(image)
    engine.initialize(vc, dev, pw(), layout.LAYOUT_A, KDF_ARGON2ID)
    before = write_files(vc, dev, pw(), tmp_path)
    backup = str(tmp_path / "header.bak")
    vc.backup_headers(dev, pw(), backup)
    assert oct(os.stat(backup).st_mode & 0o777) == "0o600"

    new = "a completely new passphrase 42"
    vc.change_password(dev, pw(), pw(new))
    with pytest.raises(VeraCryptError):
        vc.open(dev, pw())                                 # old password: rejected
    with pytest.raises(VeraCryptError):
        vc.open(dev, pw(), use_backup_header=True)         # embedded backup updated too
    assert read_blob_hash(vc, dev, pw(new), tmp_path) == before

    # External backup revives the password current at backup time (recovery-key
    # mechanism, D8) — and is why a password change is not a revocation.
    vc.restore_headers_external(dev, backup, pw())
    assert read_blob_hash(vc, dev, pw(), tmp_path) == before


def test_mount_refuses_nonempty_dir_and_detects_fake_mount(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "x").write_text("plain")
    with pytest.raises(fs.FsError, match="not empty"):
        fs.mount("/dev/null", str(d))
    with pytest.raises(fs.FsError, match="not a mount point"):
        fs.verify_mounted("/dev/null", str(d))


def test_cli_create_on_loop_end_to_end(image, loops, tmp_path):
    dev = loops(image)
    token = os.path.basename(dev)[-4:]
    r, w = os.pipe()
    os.write(w, (PW + "\n").encode())
    os.close(w)
    env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    p = subprocess.Popen([sys.executable, "-m", "evactis_engine", "--allow-loop", "--password-fd", str(r),
                          "create", dev, "--layout", "A", "--confirm", token],
                         pass_fds=(r,), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    out = p.communicate()[0].decode()
    os.close(r)
    assert p.returncode == 0, out
    assert "RESULT: encrypted and verified." in out
    assert PW not in out


def test_cli_wrong_confirmation_writes_nothing(image, loops):
    dev = loops(image)
    with open(image, "rb") as f:
        before = f.read(1 << 20)
    env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    p = subprocess.Popen([sys.executable, "-m", "evactis_engine", "--allow-loop", "create", dev,
                          "--layout", "A", "--confirm", "WRONG"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    out = p.communicate()[0].decode()
    assert p.returncode != 0 and "nothing was written" in out
    with open(image, "rb") as f:
        assert f.read(1 << 20) == before


def test_recovery_key_restores_access_after_forgotten_password(vc, image, loops, tmp_path):
    """D8: create with proven recovery, change password, 'forget' it, recover."""
    from evactis_engine import recovery
    dev = loops(image)
    store = str(tmp_path / "headers")
    stages = []
    report, rk, backup = recovery.initialize_with_recovery(
        vc, dev, pw(), layout.LAYOUT_A, KDF_ARGON2ID, store,
        {"serial": "TEST123", "size_bytes": IMG_MIB << 20}, stage=stages.append)
    assert report["recovery_proven"] and report["verify"]["probe_sha256_match"]
    assert stages == ["encrypting", "backing_up_header", "setting_password", "proving_recovery", "verifying"]
    key_text = bytes(rk._buf).decode()
    # The recovery key is not stored anywhere in the header store.
    for name in os.listdir(store):
        with open(os.path.join(store, name), "rb") as f:
            assert key_text.encode() not in f.read()
    assert oct(os.stat(backup).st_mode & 0o777) == "0o600"
    with pytest.raises(VeraCryptError):
        vc.open(dev, rk)                               # recovery key is NOT the live password

    vc.change_password(dev, pw(), pw("a later password I will forget"))
    typed = key_text.lower().replace("-", " ")         # as a person might type it
    recovery.recover_access(vc, dev, backup, recovery.normalize_recovery_key(typed),
                            pw("brand new password after recovery"))
    vc.open(dev, pw("brand new password after recovery"), readonly=True)
    vc.close(dev)
    with pytest.raises(VeraCryptError):
        vc.open(dev, pw("a later password I will forget"))


def test_create_reports_progress(vc, image, loops):
    dev = loops(image)
    seen = []
    vc.create(dev, pw(), progress=seen.append)
    assert seen and seen[-1] == 100.0 and seen == sorted(seen)
