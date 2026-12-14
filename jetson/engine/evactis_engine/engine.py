"""Operation engine: initialise, verify, benchmark.

Every step that claims success re-checks the result (verify-before-claim).
"""

import hashlib
import os
import shutil
import tempfile
import time

from . import fs, layout


class EngineError(Exception):
    pass


def fix_layout_a_signature(vc, target, password, max_tries=5):
    """Layout A: re-salt the header if sector 0 randomly ends in 55AA.

    A password "change" to the same password re-encrypts the header with a
    fresh salt; the master key and data are untouched.
    """
    for attempt in range(max_tries + 1):
        if not layout.has_mbr_signature(layout.read_sector0(target)):
            return attempt
        if attempt == max_tries:
            break
        vc.change_password(target, password, password)
    raise EngineError("sector 0 still carries an MBR signature after re-salting")


def format_inner(vc, target, password, label="EVACTIS"):
    dev = vc.open(target, password)
    try:
        fs.mkfs_exfat(dev, label)
    finally:
        vc.close(target)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_roundtrip(vc, target, password, probe_mib=4, mount_root=None, scan_raw=False):
    """Write a probe, lock, re-unlock read-only, compare, delete. Returns a report."""
    mount_root = mount_root or tempfile.mkdtemp(prefix="evactis-verify-")
    mnt = os.path.join(mount_root, "m")
    marker = os.urandom(32)
    report = {"probe_mib": probe_mib}
    data = marker + os.urandom(probe_mib * 1024 * 1024 - len(marker))
    expected = hashlib.sha256(data).hexdigest()

    # 1. write
    dev = vc.open(target, password)
    try:
        fs.mount(dev, mnt)
        try:
            probe = os.path.join(mnt, ".evactis-probe")
            t0 = time.time()
            with open(probe, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            report["write_mib_s"] = round(probe_mib / max(time.time() - t0, 1e-6), 1)
        finally:
            fs.unmount(mnt)
    finally:
        vc.close(target)

    # 2. plaintext must not be visible on the raw device (small devices / tests only)
    if scan_raw:
        found = _raw_contains(target, marker)
        report["plaintext_on_raw_device"] = found
        if found:
            raise EngineError("probe plaintext found on raw device - encryption NOT effective")

    # 3. re-open read-only and compare
    dev = vc.open(target, password, readonly=True)
    try:
        fs.mount(dev, mnt, readonly=True)
        try:
            t0 = time.time()
            actual = _sha256_file(os.path.join(mnt, ".evactis-probe"))
            report["read_mib_s"] = round(probe_mib / max(time.time() - t0, 1e-6), 1)
        finally:
            fs.unmount(mnt)
    finally:
        vc.close(target)
    if actual != expected:
        raise EngineError("probe read back differs from what was written")
    report["probe_sha256_match"] = True

    # 4. clean up the probe
    dev = vc.open(target, password)
    try:
        fs.mount(dev, mnt)
        try:
            os.remove(os.path.join(mnt, ".evactis-probe"))
        finally:
            fs.unmount(mnt)
    finally:
        vc.close(target)
    shutil.rmtree(mount_root, ignore_errors=True)
    return report


def _raw_contains(path, needle):
    fd = os.open(path, os.O_RDONLY)
    try:
        tail = b""
        while True:
            chunk = os.read(fd, 4 << 20)
            if not chunk:
                return False
            if needle in tail + chunk:
                return True
            tail = chunk[-len(needle):]
    finally:
        os.close(fd)


def initialize(vc, target, password, chosen_layout, kdf, label="EVACTIS", show_progress=False,
               progress=None):
    """Create the encrypted volume on `target` (raw disk for A, partition for B).

    The caller is responsible for the device guard, confirmation and (layout B)
    for writing the partition table first. DESTRUCTIVE.
    """
    report = {"layout": chosen_layout, "kdf": kdf, "target": target}
    t0 = time.time()
    vc.create(target, password, kdf=kdf, show_progress=show_progress, progress=progress)
    report["create_seconds"] = round(time.time() - t0, 1)
    if chosen_layout == layout.LAYOUT_A:
        report["header_resalts"] = fix_layout_a_signature(vc, target, password)
    format_inner(vc, target, password, label)
    return report
