# -*- coding: utf-8 -*-
"""Permanent decryption: end to end, power loss at every stage, and failures.

Every test uses disk images on loop devices. No USB hardware is touched.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from imagedisk import ImageDisk, power_loss_cleanup   # noqa: E402

from evactis_engine import engine, fs, layout              # noqa: E402
from evactis_engine.decrypt import DecryptError, DecryptJob, Journal   # noqa: E402
from evactis_engine.secret import Secret                   # noqa: E402
from evactis_engine.veracrypt import KDF_ARGON2ID, VeraCrypt, VeraCryptError   # noqa: E402

pytestmark = pytest.mark.integration

if os.geteuid() != 0 or not shutil.which("veracrypt"):
    pytest.skip("needs root and VeraCrypt", allow_module_level=True)

PW = "correct horse battery staple"
IMG_MIB = 64

SAMPLE = {
    u"doc.txt": b"evactis test document\n",
    u"Résumé — final.txt": b"non-ascii file name\n",
    u"日本語/メモ.txt": u"こんにちは".encode("utf-8"),
    u"deep/a/b/c/file.bin": os.urandom(1536 * 1024),
    u"empty.txt": b"",
    u"photo.jpg": os.urandom(3 * 1024 * 1024),
}
SAMPLE_DIRS = [u"emptydir", u"deep", u"deep/a", u"deep/a/b", u"deep/a/b/c", u"日本語"]


def pw(s=PW):
    return Secret(s)


class Stop(Exception):
    pass


def stop_at(state):
    def hook(s):
        if s == state:
            raise Stop(s)
    return hook


# ------------------------------------------------------------------ fixtures

@pytest.fixture
def env(tmp_path):
    d = {k: str(tmp_path / k) for k in ("staging", "journal", "mnt", "check")}
    os.makedirs(d["staging"])
    yield d
    # Test hygiene: tear down anything a failed or killed run left behind.
    for name in os.listdir(str(tmp_path)):
        if name.endswith(".img"):
            power_loss_cleanup(str(tmp_path / name), d["mnt"])


def make_encrypted_image(tmp_path, chosen_layout="A", sample=SAMPLE, dirs=SAMPLE_DIRS, mib=IMG_MIB):
    image = str(tmp_path / ("usb-%s.img" % chosen_layout))
    with open(image, "wb") as f:
        f.truncate(mib * 1024 * 1024)
    if chosen_layout == "B":
        layout.write_layout_b(image)
    disk = ImageDisk(image)
    vc = VeraCrypt()
    target = disk.volume_target()
    engine.initialize(vc, target, pw(), chosen_layout, KDF_ARGON2ID)
    mnt = str(tmp_path / "fill")
    dev = vc.open(target, pw())
    fs.mount(dev, mnt)
    # bytes paths: independent of the process locale (Python 3.6 + C locale)
    mb = os.fsencode(mnt)
    for d in dirs:
        os.makedirs(os.path.join(mb, d.encode("utf-8")), exist_ok=True)
    for name, data in sample.items():
        p = os.path.join(mb, name.encode("utf-8"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    fs.unmount(mnt)
    vc.close(target)
    disk.close()
    return image


def tree_hashes(root):
    out = {}
    rb = os.fsencode(root)
    for dirpath, dirnames, filenames in os.walk(rb):
        for d in dirnames:
            out[os.path.relpath(os.path.join(dirpath, d), rb).decode("utf-8")] = "dir"
        for n in filenames:
            p = os.path.join(dirpath, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, rb).decode("utf-8")] = hashlib.sha256(f.read()).hexdigest()
    return out


def expected(sample=SAMPLE, dirs=SAMPLE_DIRS):
    out = {d: "dir" for d in dirs}
    for name, data in sample.items():
        out[name] = hashlib.sha256(data).hexdigest()
    return out


def assert_still_encrypted_and_intact(image, mnt, sample=SAMPLE, dirs=SAMPLE_DIRS):
    disk = ImageDisk(image)
    vc = VeraCrypt()
    target = disk.volume_target()
    try:
        dev = vc.open(target, pw(), readonly=True)
        fs.mount(dev, mnt, readonly=True)
        try:
            assert tree_hashes(mnt) == expected(sample, dirs)
        finally:
            fs.unmount(mnt)
            vc.close(target)
    finally:
        disk.close()


def assert_plain_drive_ok(image, mnt, sample=SAMPLE, dirs=SAMPLE_DIRS):
    """The result must be an ordinary exFAT drive: no VeraCrypt, no password."""
    disk = ImageDisk(image)
    vc = VeraCrypt()
    try:
        assert layout.is_plain_layout(layout.read_sector0(disk.path))
        part = disk.plain_partition()
        assert fs.probe_type(part) == "exfat"
        fs.mount(part, mnt, readonly=True)
        try:
            assert tree_hashes(mnt) == expected(sample, dirs)
        finally:
            fs.unmount(mnt)
        # the old encrypted volume is really gone (primary and embedded backup headers)
        for kw in ({}, {"use_backup_header": True}):
            with pytest.raises(VeraCryptError):
                vc.open(disk.path, pw(), readonly=True, **kw)
    finally:
        disk.close()


def run_job(image, env, confirm=True, hook=None, journal=None, password=None, serial=None):
    disk = ImageDisk(image, serial=serial)
    vc = VeraCrypt()
    try:
        if journal:
            job = DecryptJob.resume(vc, disk, journal, password or pw(),
                                    confirm=lambda s: confirm, hook=hook)
        else:
            job = DecryptJob.start(vc, disk, env["journal"], env["staging"], password or pw(),
                                   mount_base=env["mnt"], confirm=lambda s: confirm, hook=hook)
        try:
            return job.run(), job.j.path
        except Exception as e:
            e.journal = job.j.path
            raise
    finally:
        disk.close()


# --------------------------------------------------------------------- tests

@pytest.mark.parametrize("chosen_layout", ["A", "B"])
def test_decrypt_end_to_end(tmp_path, env, chosen_layout):
    image = make_encrypted_image(tmp_path, chosen_layout)
    state, journal = run_job(image, env)
    assert state == "COMPLETE"
    assert_plain_drive_ok(image, env["check"])
    assert os.listdir(env["staging"]) == []                 # staging destroyed
    j = Journal.load(journal).data
    assert j["restored"]["files"] == len(SAMPLE) and j["restored"]["mtime_drift"] == 0
    text = open(journal).read()
    assert PW not in text
    for name in list(SAMPLE) + [u"emptydir"]:               # no file names on the Station
        base = os.path.basename(name)
        assert base not in text and json.dumps(base)[1:-1] not in text


def test_stops_at_confirmation_gate_and_drive_is_untouched(tmp_path, env):
    image = make_encrypted_image(tmp_path)
    state, journal = run_job(image, env, confirm=False)
    assert state == "STAGED_VERIFIED"
    assert_still_encrypted_and_intact(image, env["check"])
    state, _ = run_job(image, env, journal=journal)
    assert state == "COMPLETE"
    assert_plain_drive_ok(image, env["check"])


def test_wrong_drive_is_refused_on_resume(tmp_path, env):
    image = make_encrypted_image(tmp_path)
    _, journal = run_job(image, env, confirm=False)
    with pytest.raises(DecryptError, match="not the drive"):
        run_job(image, env, journal=journal, serial="SOMEONE-ELSES-DRIVE")
    assert_still_encrypted_and_intact(image, env["check"])


def test_wrong_password_changes_nothing(tmp_path, env):
    image = make_encrypted_image(tmp_path)
    with pytest.raises(VeraCryptError):
        run_job(image, env, password=pw("wrong password entirely"))
    assert_still_encrypted_and_intact(image, env["check"])


def test_insufficient_staging_space_stops_before_any_change(tmp_path, env):
    big = {u"big.bin": os.urandom(24 * 1024 * 1024)}
    image = make_encrypted_image(tmp_path, sample=big, dirs=[])
    small = str(tmp_path / "small.img")
    with open(small, "wb") as f:
        f.truncate(16 * 1024 * 1024)
    loop = subprocess.check_output(["losetup", "-f", "--show", small]).decode().strip()
    try:
        fs.mkfs_exfat(loop, "SMALL")
        fs.mount(loop, env["staging"] + "-small")
        with pytest.raises(DecryptError, match="not enough space") as ei:
            run_job(image, dict(env, staging=env["staging"] + "-small"))
        assert "Nothing has been changed" in ei.value.recovery
        assert Journal.load(ei.value.journal).state == "PREFLIGHT"
        fs.unmount(env["staging"] + "-small")
    finally:
        subprocess.call(["losetup", "-d", loop])
    assert_still_encrypted_and_intact(image, env["check"], sample=big, dirs=[])


def test_staging_in_ram_is_refused(tmp_path, env):
    shm = "/dev/shm"
    if not os.path.isdir(shm) or subprocess.check_output(
            ["findmnt", "-n", "-o", "FSTYPE", "--target", shm]).decode().split()[-1:] != ["tmpfs"]:
        pytest.skip("no tmpfs available")
    image = make_encrypted_image(tmp_path)
    with pytest.raises(DecryptError, match="in RAM"):
        run_job(image, dict(env, staging=shm))


def test_corrupted_staging_copy_is_detected_and_restaged(tmp_path, env):
    image = make_encrypted_image(tmp_path)
    with pytest.raises(Stop) as ei:
        run_job(image, env, hook=stop_at("STAGED"))
    journal = ei.value.journal
    # Corrupt one file inside the staging container (decrypts fine, wrong content).
    container = Journal.load(journal).data["container"]
    vc = VeraCrypt()
    dev = vc.open(container, pw())
    fs.mount(dev, env["check"])
    with open(os.path.join(env["check"], "data", "photo.jpg"), "r+b") as f:   # ascii name
        f.write(b"CORRUPTED")
    fs.unmount(env["check"])
    vc.close(container)

    with pytest.raises(DecryptError, match="staging copy failed verification") as ei2:
        run_job(image, env, journal=journal)
    assert "NOT been modified" in ei2.value.recovery
    assert Journal.load(journal).state == "STAGING"
    assert_still_encrypted_and_intact(image, env["check"])
    state, _ = run_job(image, env, journal=journal)
    assert state == "COMPLETE"
    assert_plain_drive_ok(image, env["check"])


def test_failed_final_verification_never_reports_success(tmp_path, env):
    image = make_encrypted_image(tmp_path)
    with pytest.raises(Stop) as ei:
        run_job(image, env, hook=stop_at("VERIFYING"))
    journal = ei.value.journal
    # Damage the freshly restored plain drive before verification runs.
    disk = ImageDisk(image)
    part = disk.plain_partition()
    fs.mount(part, env["check"])
    with open(os.path.join(env["check"], "doc.txt"), "wb") as f:
        f.write(b"tampered")
    fs.unmount(env["check"])
    disk.close()

    with pytest.raises(DecryptError, match="verification of the decrypted drive failed"):
        run_job(image, env, journal=journal)
    j = Journal.load(journal)
    assert j.state == "RESTORING" and os.path.exists(j.data["container"])   # staging kept
    state, _ = run_job(image, env, journal=journal)
    assert state == "COMPLETE"
    assert_plain_drive_ok(image, env["check"])


# Power loss: the child process SIGKILLs itself at each point; then we simulate
# the reboot (mappings, mounts, loops gone) and resume in a fresh process.
CRASH_POINTS = [
    ("A", {"kill_point": "stage_file", "kill_n": 3}),        # half-way through copying out
    ("A", {"kill_state": "STAGED"}),
    ("A", {"kill_state": "STAGED_VERIFIED"}),
    ("A", {"kill_state": "REFORMATTING"}),                   # confirmed, nothing written yet
    ("A", {"kill_point": "zeroed", "kill_n": 0}),            # headers wiped, no partition table
    ("B", {"kill_point": "zeroed", "kill_n": 0}),
    ("A", {"kill_state": "RESTORING"}),
    ("A", {"kill_point": "restore_file", "kill_n": 3}),      # half-way through copying back
    ("B", {"kill_point": "restore_file", "kill_n": 3}),
    ("A", {"kill_state": "VERIFYING"}),
    ("A", {"kill_state": "CLEANUP"}),                        # verified, staging not yet destroyed
]


@pytest.mark.parametrize("chosen_layout,kill", CRASH_POINTS,
                         ids=["%s-%s" % (l, k.get("kill_state") or "%s@%s" % (k["kill_point"], k["kill_n"]))
                              for l, k in CRASH_POINTS])
def test_power_loss_then_resume(tmp_path, env, chosen_layout, kill):
    image = make_encrypted_image(tmp_path, chosen_layout)
    params = dict(kill, image=image, journal_dir=env["journal"], staging_dir=env["staging"],
                  mount_base=env["mnt"])
    pfile = str(tmp_path / "params.json")
    json.dump(params, open(pfile, "w"))
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "decrypt_runner.py"), pfile],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.communicate((PW + "\n").encode())[0].decode()
    assert p.returncode == -9, out                          # died like a power cut
    journal = out.splitlines()[0]
    power_loss_cleanup(image, env["mnt"])

    j = Journal.load(journal)
    if j.state in ("PREFLIGHT", "STAGING", "STAGED", "STAGED_VERIFIED", "REFORMATTING") and \
            "zeroed" not in json.dumps(kill):
        assert_still_encrypted_and_intact(image, env["check"])   # before the point of no return
    else:
        assert os.path.exists(j.data["container"])            # after it, staging must hold the data

    state, _ = run_job(image, env, journal=journal)
    assert state == "COMPLETE"
    assert_plain_drive_ok(image, env["check"])
    assert os.listdir(env["staging"]) == []
