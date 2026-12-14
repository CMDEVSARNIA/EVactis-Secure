"""Full drive lifecycle through the helper service, on a loop device.

encrypt (with proven recovery) -> recovery key handed out once -> unlock ->
write files -> lock -> change password -> recover with key -> verify ->
decrypt (cancel at gate, then confirm) -> plain drive. Plus unexpected removal.
"""

import logging
import os
import shutil
import subprocess
import tempfile
import time

import pytest

from evactis_station.helper.protocol import ProtocolError
from evactis_station.helper.service import Config, HelperService

pytestmark = pytest.mark.integration

if os.geteuid() != 0 or not shutil.which("veracrypt"):
    pytest.skip("needs root and VeraCrypt", allow_module_level=True)

from imagedisk import LoopDisk, dismount_volumes_of   # noqa: E402

PW = "first password for the drive"
PW2 = "second password, later forgotten"
PW3 = "third password, set via recovery"


@pytest.fixture
def svc(tmp_path):
    cfg = Config(state_dir=str(tmp_path / "state"), media_root=str(tmp_path / "media"),
                 staging_mount_root=str(tmp_path / "staging-mounts"), mount_base=str(tmp_path / "ops"),
                 allow_loop=True, disk_factory=lambda p: LoopDisk(p))
    s = HelperService(cfg)
    yield s
    for info in list(s.unlocked.values()):
        subprocess.call(["umount", "-l", info["mountpoint"]])
        subprocess.call(["veracrypt", "--text", "--non-interactive", "--force", "-u", info["target"]],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@pytest.fixture
def loopdev(tmp_path):
    img = str(tmp_path / "usb.img")
    with open(img, "wb") as f:
        f.truncate(64 << 20)
    dev = subprocess.check_output(["losetup", "-f", "--show", img]).decode().strip()
    yield dev
    dismount_volumes_of(img)
    subprocess.call(["losetup", "-d", dev])


def wait(svc, op_id, until=("succeeded", "failed", "cancelled", "awaiting_confirmation"), timeout=900):
    t0 = time.time()
    seen_stages = []
    while time.time() - t0 < timeout:
        st = svc.handle("op_status", {"op_id": op_id})
        if not seen_stages or seen_stages[-1] != st["stage"]:
            seen_stages.append(st["stage"])
        if st["state"] in until:
            st["_stages"] = seen_stages
            return st
        time.sleep(0.2)
    raise AssertionError("operation timed out")


def drive(svc, path):
    return [d for d in svc.handle("list_drives", {}) if d["path"] == path][0]


def ok(svc, cmd, **args):
    st = wait(svc, svc.handle(cmd, dict(args))["op_id"])
    assert st["state"] == "succeeded", st
    return st


def test_full_lifecycle(svc, loopdev, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    d = drive(svc, loopdev)
    assert d["eligible"] and d["kind"] == "blank"
    ident = {k: d[k] for k in ("vendor", "model", "serial", "size_bytes", "transport")}

    # identity mismatch is refused before anything is written
    bad = dict(ident, serial="NOT-THIS-DRIVE")
    with pytest.raises(ProtocolError, match="identity"):
        svc.handle("encrypt", {"path": loopdev, "identity": bad, "password": PW, "layout": "A"})

    st = ok(svc, "encrypt", path=loopdev, identity=ident, password=PW, layout="A")
    assert st["result"]["verified"] and st["result"]["recovery_proven"] and st["progress"] == 100.0
    assert "encrypting" in st["_stages"] and "proving_recovery" in st["_stages"]
    events = svc.handle("events", {"since": 0})
    assert any(e["type"] == "op_succeeded" and e["data"]["kind"] == "encrypt" for e in events)
    key = svc.handle("take_recovery_key", {"op_id": st["op_id"]})["recovery_key"]
    with pytest.raises(ProtocolError):                       # shown once only
        svc.handle("take_recovery_key", {"op_id": st["op_id"]})
    assert drive(svc, loopdev)["kind"] == "evactis_a?"

    # unlock -> use -> lock
    st = ok(svc, "unlock", path=loopdev, password=PW)
    mp = st["result"]["mountpoint"]
    with open(os.path.join(mp, "report.txt"), "w") as f:
        f.write("quarterly numbers")
    assert drive(svc, loopdev)["kind"] == "evactis_unlocked"
    with pytest.raises(ProtocolError, match="lock the drive first|unfinished"):
        svc.handle("verify", {"path": loopdev, "password": PW})
    svc.handle("lock", {"path": loopdev})
    assert not os.path.ismount(mp)

    # wrong password fails cleanly
    st = wait(svc, svc.handle("unlock", {"path": loopdev, "password": "wrong password"})["op_id"])
    assert st["state"] == "failed" and "wrong password" in st["error"]["message"]

    # password change, then "forget" it and recover with the key
    ok(svc, "change_password", path=loopdev, password=PW, new_password=PW2)
    st = ok(svc, "recover", path=loopdev, recovery_key=key.lower().replace("-", " "), new_password=PW3)
    ok(svc, "verify", path=loopdev, password=PW3)
    st = ok(svc, "unlock", path=loopdev, password=PW3, readonly=True)
    with open(os.path.join(st["result"]["mountpoint"], "report.txt")) as f:
        assert f.read() == "quarterly numbers"
    svc.handle("lock", {"path": loopdev})

    # decrypt: staging outside approved roots refused
    with pytest.raises(ProtocolError, match="approved staging"):
        svc.handle("decrypt_start", {"path": loopdev, "identity": ident, "password": PW3, "staging_dir": "/etc"})
    staging = svc.handle("staging_locations", {})[0]["path"]
    st = wait(svc, svc.handle("decrypt_start", {"path": loopdev, "identity": ident, "password": PW3,
                                                "staging_dir": staging})["op_id"])
    assert st["state"] == "awaiting_confirmation" and st["result"]["files"] == 1
    assert svc.handle("decrypt_pending", {}) == []      # held at the gate: not "interrupted"
    assert svc.handle("decrypt_cancel", {"op_id": st["op_id"]})["drive_unchanged"]
    assert os.listdir(staging) == []
    ok(svc, "verify", path=loopdev, password=PW3)            # still encrypted and fine

    st = wait(svc, svc.handle("decrypt_start", {"path": loopdev, "identity": ident, "password": PW3,
                                                "staging_dir": staging})["op_id"])
    assert st["state"] == "awaiting_confirmation"
    st = wait(svc, svc.handle("decrypt_confirm", {"op_id": st["op_id"], "password": PW3,
                                                  "confirm": "DECRYPT"})["op_id"])
    assert st["state"] == "succeeded" and st["result"]["restored"]["files"] == 1, st
    # On a real USB drive the kernel exposes sdX1 and lsblk reports exFAT. This
    # container's kernel does not scan loop partitions, so only the MBR is
    # visible here. (The engine already verified the files on a plain mount.)
    assert drive(svc, loopdev)["kind"] in ("plain:exfat", "partitioned")
    assert svc.handle("decrypt_pending", {}) == []

    # No secret ever reached the logs or the operation records.
    text = caplog.text + repr(svc.handle("op_list", {})) + repr(svc.handle("events", {"since": 0}))
    for secret in (PW, PW2, PW3, key):
        assert secret not in text


def test_unexpected_removal_cleans_up(svc, loopdev, monkeypatch):
    d = drive(svc, loopdev)
    ident = {k: d[k] for k in ("vendor", "model", "serial", "size_bytes", "transport")}
    st = ok(svc, "encrypt", path=loopdev, identity=ident, password=PW, layout="A")
    svc.handle("take_recovery_key", {"op_id": st["op_id"]})
    st = ok(svc, "unlock", path=loopdev, password=PW)
    mp = st["result"]["mountpoint"]
    svc.poll_once()                                      # learn the current drives

    from evactis_engine import devices
    real = devices.collect

    def without_drive():
        disks, prot = real()
        return [x for x in disks if x.path != loopdev], prot
    monkeypatch.setattr(devices, "collect", without_drive)  # the USB stick is yanked
    svc.poll_once()
    types = [e["type"] for e in svc.handle("events", {"since": 0})]
    assert "unexpected_removal" in types and "drive_removed" in types
    assert loopdev not in svc.unlocked
    assert not os.path.ismount(mp)


def test_staging_drive_mount_and_unmount(svc, tmp_path):
    img = str(tmp_path / "staging.img")
    with open(img, "wb") as f:
        f.truncate(64 << 20)
    dev = subprocess.check_output(["losetup", "-f", "--show", img]).decode().strip()
    try:
        subprocess.check_call(["mkfs.exfat", dev], stdout=subprocess.DEVNULL)
        assert drive(svc, dev)["kind"] == "plain:exfat"
        res = svc.handle("staging_mount", {"path": dev})
        assert os.path.isdir(res["staging_dir"]) and res["fstype"] == "exfat"
        assert res["staging_dir"] in [s["path"] for s in svc.handle("staging_locations", {})]
        d = drive(svc, dev)
        assert d["staging"] == res["staging_dir"] and not d["eligible"]     # mounted: cannot be encrypted
        with pytest.raises(ProtocolError):
            svc.handle("encrypt", {"path": dev, "identity": {k: d[k] for k in
                       ("vendor", "model", "serial", "size_bytes", "transport")},
                       "password": PW, "layout": "A"})
        svc.handle("staging_unmount", {"path": dev})
        assert drive(svc, dev)["staging"] is None
    finally:
        subprocess.call(["umount", "-l", os.path.join(svc.cfg.staging_mount_root, os.path.basename(dev))],
                        stderr=subprocess.DEVNULL)
        subprocess.call(["losetup", "-d", dev])


def test_unlocked_drive_belongs_to_desktop_user_only(loopdev, tmp_path, monkeypatch):
    """Program mode: the desktop user can use its unlocked drive; other accounts cannot,
    and the desktop automounter is held off the drive while operations run."""
    from evactis_station.helper import udevhold
    monkeypatch.setattr(udevhold, "_udevadm", lambda *a: None)
    owner, stranger = 65534, 65533
    pub = tempfile.mkdtemp(prefix="evactis-owner-test.", dir="/tmp")    # world-traversable parent
    os.chmod(pub, 0o755)
    rules = str(tmp_path / "rules.d")
    held_during = []
    real_hold = udevhold.UdevHold.hold

    def spy(self, path):
        k = real_hold(self, path)
        held_during.append(sorted(os.listdir(rules)))
        return k
    monkeypatch.setattr(udevhold.UdevHold, "hold", spy)
    cfg = Config(state_dir=str(tmp_path / "state"), media_root=os.path.join(pub, "media"),
                 staging_mount_root=str(tmp_path / "staging-mounts"), mount_base=str(tmp_path / "ops"),
                 owner=(owner, owner), allow_loop=True, disk_factory=lambda p: LoopDisk(p),
                 udev_hold_dir=rules)
    s = HelperService(cfg)
    try:
        d = drive(s, loopdev)
        ident = {k: d[k] for k in ("vendor", "model", "serial", "size_bytes", "transport")}
        ok(s, "encrypt", path=loopdev, identity=ident, password=PW, layout="A")
        kname = os.path.basename(loopdev)
        assert held_during[0] == ["90-evactis-hold-%s.rules" % kname]
        assert os.listdir(rules) == []                              # released afterwards
        mp = ok(s, "unlock", path=loopdev, password=PW)["result"]["mountpoint"]

        def as_user(uid, script):
            return subprocess.call(["setpriv", "--reuid", str(uid), "--regid", str(uid), "--clear-groups",
                                    "sh", "-c", script, "sh", mp],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert as_user(owner, 'echo mine > "$1/owned.txt" && cat "$1/owned.txt" && ls "$1"') == 0
        assert as_user(stranger, 'ls "$1"') != 0
        assert as_user(stranger, 'cat "$1/owned.txt"') != 0
        s.handle("lock", {"path": loopdev})
    finally:
        for info in list(s.unlocked.values()):
            subprocess.call(["umount", "-l", info["mountpoint"]])
        shutil.rmtree(pub, ignore_errors=True)


def test_crypto_erase_and_wipe(svc, loopdev):
    """Encrypt -> crypto-erase: the password no longer opens it and the Station's
    header backups are gone. Then refusals, a stopped wipe and a full wipe."""
    d = drive(svc, loopdev)
    ident = {k: d[k] for k in ("vendor", "model", "serial", "size_bytes", "transport")}

    # nothing to destroy on a blank drive
    with pytest.raises(ProtocolError, match="no key to destroy"):
        svc.handle("erase", {"path": loopdev, "identity": ident, "method": "crypto", "confirm": "ERASE"})

    ok(svc, "encrypt", path=loopdev, identity=ident, password=PW, layout="A")
    assert len(svc.handle("header_backups", {"path": loopdev})) == 1

    # wrong identity and missing confirmation write nothing
    with pytest.raises(ProtocolError, match="identity"):
        svc.handle("erase", {"path": loopdev, "identity": dict(ident, size_bytes=1), "method": "crypto",
                             "confirm": "ERASE"})
    with pytest.raises(ProtocolError, match="ERASE"):
        svc.handle("erase", {"path": loopdev, "identity": ident, "method": "crypto", "confirm": "no"})
    # an unlocked drive is refused
    ok(svc, "unlock", path=loopdev, password=PW)
    with pytest.raises(ProtocolError, match="lock the drive first|mounted"):
        svc.handle("erase", {"path": loopdev, "identity": ident, "method": "crypto", "confirm": "ERASE"})
    svc.handle("lock", {"path": loopdev})

    st = ok(svc, "erase", path=loopdev, identity=ident, method="crypto", confirm="ERASE")
    r = st["result"]
    assert r["verified"] and r["header_backups_deleted"] == 1 and r["kind_before"] == "evactis_a?"
    assert svc.handle("header_backups", {"path": loopdev}) == []
    assert drive(svc, loopdev)["kind"] == "blank"
    st = wait(svc, svc.handle("unlock", {"path": loopdev, "password": PW})["op_id"])
    assert st["state"] == "failed"                                   # the key is gone

    # stopping a wipe: the keys are destroyed before the long pass starts
    with open(loopdev, "r+b") as f:
        f.write(os.urandom(4096))
    op_id = svc.handle("erase", {"path": loopdev, "identity": ident, "method": "wipe", "confirm": "ERASE"})["op_id"]
    svc.handle("op_cancel", {"op_id": op_id})
    st = wait(svc, op_id)
    if st["state"] == "cancelled":                                   # unless it already finished
        assert st["result"]["keys_destroyed"]
    else:
        assert st["state"] == "succeeded"
    with pytest.raises(ProtocolError, match="only a running wipe"):
        svc.handle("op_cancel", {"op_id": op_id})

    # full wipe: every byte zero, read back
    with open(loopdev, "r+b") as f:
        f.seek(20 << 20)
        f.write(os.urandom(1 << 20))
    st = ok(svc, "erase", path=loopdev, identity=ident, method="wipe", confirm="ERASE")
    assert st["result"]["verified"] and st["result"]["bytes_overwritten"] == ident["size_bytes"]
    assert st["progress"] == 100.0
    with open(loopdev, "rb") as f:
        assert not any(f.read())
