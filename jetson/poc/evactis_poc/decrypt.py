"""Permanent decryption ("Decrypt Drive") - journaled, verify-before-destroy.

State machine (the journal is written atomically BEFORE each state's work):

  PREFLIGHT        read-only checks: identity, fsck, inventory, staging capacity
  STAGING          copy every file into an encrypted VeraCrypt container on the
                   staging location, hashing the SOURCE as it is read
  STAGED           re-open the container read-only and re-hash every file
  STAGED_VERIFIED  -- user confirmation gate (point of no return) --
  REFORMATTING     wipe both VeraCrypt headers, write a plain MBR (type 0x07)
  RESTORING        fresh exFAT, copy files back from staging, hash-checked
  VERIFYING        plain mount (no VeraCrypt) + re-hash everything + fsck
  CLEANUP          destroy the staging container (headers overwritten, unlinked)
  COMPLETE

Invariant: until REFORMATTING starts, the original encrypted drive is untouched.
From REFORMATTING on, the staging container holds a complete, verified copy and
is only destroyed after the decrypted drive has been verified.

Privacy: file names and hashes (the manifest) live only INSIDE the encrypted
staging container. The journal holds state, counts and the manifest's hash.
"""

import errno
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid

from . import devices, fs, layout
from .veracrypt import KDF_ARGON2ID, VeraCryptError

STATES = ("PREFLIGHT", "STAGING", "STAGED", "STAGED_VERIFIED", "REFORMATTING",
          "RESTORING", "VERIFYING", "CLEANUP", "COMPLETE")
POINT_OF_NO_RETURN = "REFORMATTING"

CHUNK = 1 << 20
CLUSTER_BOUND = 128 * 1024          # largest exFAT cluster mkfs picks for USB sizes
MANIFEST_NAME = ".evactis-manifest.json"
DATA_DIR = "data"
MTIME_TOLERANCE = 2.0               # exFAT stores modification time at 2 s / 10 ms granularity
RAM_FILESYSTEMS = ("tmpfs", "ramfs", "devtmpfs")


class DecryptError(Exception):
    def __init__(self, message, recovery=None):
        Exception.__init__(self, message)
        self.recovery = recovery or ""


# ------------------------------------------------------------------ helpers

def _enc(p):
    """bytes path -> str for JSON, lossless for any byte sequence."""
    return p.decode("utf-8", "surrogateescape")


def _dec(s):
    return s.encode("utf-8", "surrogateescape")


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path, data, mode=0o600):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(tmp, path)
    _fsync_dir(os.path.dirname(path) or ".")


def _round_up(n, unit):
    return ((n + unit - 1) // unit) * unit


def _filesystem_of(path):
    p = subprocess.Popen(["findmnt", "-n", "-o", "FSTYPE,SOURCE", "--target", path],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, _ = p.communicate()
    # With stacked mounts findmnt lists several lines; the last is the one in effect.
    lines = [l.split() for l in out.decode("utf-8", "replace").splitlines() if l.strip()]
    return (lines[-1][0], lines[-1][1]) if lines and len(lines[-1]) >= 2 else ("", "")


# ------------------------------------------------------------------ journal

class Journal(object):
    def __init__(self, path, data):
        self.path = path
        self.data = data

    @classmethod
    def create(cls, journal_dir, **fields):
        if not os.path.isdir(journal_dir):
            os.makedirs(journal_dir, 0o700)
        op_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8]
        data = {"op_id": op_id, "state": "PREFLIGHT", "history": [], "error": None}
        data.update(fields)
        j = cls(os.path.join(journal_dir, "decrypt-%s.json" % op_id), data)
        j.save()
        return j

    @classmethod
    def load(cls, path):
        with open(path) as f:
            return cls(path, json.load(f))

    @property
    def state(self):
        return self.data["state"]

    def save(self):
        _atomic_write(self.path, json.dumps(self.data, indent=2, sort_keys=True).encode("utf-8"))

    def transition(self, state, **fields):
        assert state in STATES
        self.data.update(fields)
        self.data["state"] = state
        self.data["error"] = None
        self.data["history"].append([state, int(time.time())])
        self.save()

    def fail(self, message):
        self.data["error"] = message
        self.save()


# --------------------------------------------------------------- the drive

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
            raise DecryptError("partition %s did not appear" % part,
                               "Unplug and re-insert the drive, then resume.")
        return part

    def release(self):
        pass


# ------------------------------------------------------------- tree copying

def inventory(root):
    """Walk a mounted filesystem. Returns (files, dirs, bytes, staging_bytes)."""
    files = dirs = total = need = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for d in dirnames:
            if os.path.islink(os.path.join(dirpath, d)):
                raise DecryptError("symbolic links are not supported: %r" % os.path.join(dirpath, d))
            dirs += 1
            need += CLUSTER_BOUND
        for name in filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            if not os.path.isfile(p) or os.path.islink(p):
                raise DecryptError("unsupported special file: %r" % p)
            files += 1
            total += st.st_size
            need += _round_up(max(st.st_size, 1), CLUSTER_BOUND)
    return files, dirs, total, need


def copy_tree(src_root, dst_root, expect=None, on_file=None):
    """Copy every directory/file, hashing the bytes as READ from src.

    Returns the manifest (list of entries). If `expect` (manifest) is given,
    every source file must match it (used when restoring from staging, so a
    corrupted staging copy is caught before it reaches the user's drive).
    """
    expected = dict((e["p"], e) for e in expect) if expect is not None else None
    manifest = []
    src_b, dst_b = os.fsencode(src_root), os.fsencode(dst_root)
    dir_times = []
    for dirpath, dirnames, filenames in os.walk(src_b):
        dirnames.sort()
        filenames.sort()
        rel_dir = os.path.relpath(dirpath, src_b)
        out_dir = dst_b if rel_dir == b"." else os.path.join(dst_b, rel_dir)
        if rel_dir != b".":
            st = os.stat(dirpath)
            os.mkdir(out_dir)
            manifest.append({"p": _enc(rel_dir), "t": "d", "m": st.st_mtime})
            dir_times.append((out_dir, st))
        for name in filenames:
            sp = os.path.join(dirpath, name)
            dp = os.path.join(out_dir, name)
            rel = _enc(os.path.relpath(sp, src_b))
            st = os.stat(sp)
            h = hashlib.sha256()
            size = 0
            with open(sp, "rb") as fi, open(dp, "xb") as fo:
                while True:
                    chunk = fi.read(CHUNK)
                    if not chunk:
                        break
                    h.update(chunk)
                    size += len(chunk)
                    fo.write(chunk)
                fo.flush()
                os.fsync(fo.fileno())
            os.utime(dp, (st.st_atime, st.st_mtime))
            entry = {"p": rel, "t": "f", "s": size, "h": h.hexdigest(), "m": st.st_mtime}
            if expected is not None:
                want = expected.get(rel)
                if not want or want["t"] != "f" or want["h"] != entry["h"] or want["s"] != size:
                    raise DecryptError("staging copy of %r does not match the manifest" % rel,
                                       "The staging copy is damaged. Do not delete it; contact support.")
            manifest.append(entry)
            if on_file:
                on_file(len(manifest))
    for out_dir, st in reversed(dir_times):
        os.utime(out_dir, (st.st_atime, st.st_mtime))
    return manifest


def verify_tree(root, manifest):
    """Exact comparison: same set of paths, same types, sizes and hashes."""
    want = dict((e["p"], e) for e in manifest)
    seen = set()
    mtime_drift = 0
    root_b = os.fsencode(root)
    for dirpath, dirnames, filenames in os.walk(root_b):
        for d in dirnames:
            rel = _enc(os.path.relpath(os.path.join(dirpath, d), root_b))
            e = want.get(rel)
            if not e or e["t"] != "d":
                raise DecryptError("unexpected directory %r" % rel)
            seen.add(rel)
        for name in filenames:
            p = os.path.join(dirpath, name)
            rel = _enc(os.path.relpath(p, root_b))
            e = want.get(rel)
            if not e or e["t"] != "f":
                raise DecryptError("unexpected file %r" % rel)
            h = hashlib.sha256()
            size = 0
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(CHUNK), b""):
                    h.update(chunk)
                    size += len(chunk)
            if size != e["s"] or h.hexdigest() != e["h"]:
                raise DecryptError("content mismatch in %r" % rel)
            if abs(os.stat(p).st_mtime - e["m"]) > MTIME_TOLERANCE:
                mtime_drift += 1
            seen.add(rel)
    missing = set(want) - seen
    if missing:
        raise DecryptError("%d item(s) missing, e.g. %r" % (len(missing), sorted(missing)[0]))
    return {"files": sum(1 for e in manifest if e["t"] == "f"),
            "dirs": sum(1 for e in manifest if e["t"] == "d"),
            "bytes": sum(e.get("s", 0) for e in manifest),
            "mtime_drift": mtime_drift}


def destroy_container(path):
    """Crypto-erase: overwrite both header areas (first and last 128 KiB), then unlink.

    Without its headers the container's master key is gone, so the data is
    unrecoverable even if flash wear-levelling keeps stale data blocks.
    """
    if not os.path.exists(path):
        return
    fd = os.open(path, os.O_RDWR)
    try:
        size = os.lseek(fd, 0, os.SEEK_END)
        for off in (0, max(size - 131072, 0)):
            os.lseek(fd, off, os.SEEK_SET)
            os.write(fd, os.urandom(131072))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.unlink(path)
    _fsync_dir(os.path.dirname(path))


# ------------------------------------------------------------------- the job

class DecryptJob(object):
    def __init__(self, vc, disk, journal, password, confirm=None, hook=None, fault=None):
        self.vc = vc
        self.disk = disk
        self.j = journal
        self.pw = password
        self.confirm = confirm or (lambda summary: False)
        self.hook = hook or (lambda state: None)
        # fault(point, n): test-only fault injection ("stage_file", "restore_file", "zeroed")
        self.fault = fault or (lambda point, n: None)
        self.mount_root = journal.data["mount_root"]
        self.mnt = dict((k, os.path.join(self.mount_root, k)) for k in ("src", "stg", "dst"))

    # ---- lifecycle

    @classmethod
    def start(cls, vc, disk, journal_dir, staging_dir, password, mount_base="/run/evactis", **kw):
        staging_dir = os.path.realpath(staging_dir)
        j = Journal.create(journal_dir, identity=disk.identity(), staging_dir=staging_dir,
                           container=None, veracrypt=vc.version)
        j.data["mount_root"] = os.path.join(mount_base, j.data["op_id"])
        j.save()
        return cls(vc, disk, j, password, **kw)

    @classmethod
    def resume(cls, vc, disk, journal_path, password, **kw):
        return cls(vc, disk, Journal.load(journal_path), password, **kw)

    def run(self):
        """Advance until COMPLETE, the confirmation gate, or an error."""
        steps = {
            "PREFLIGHT": self._preflight, "STAGING": self._stage, "STAGED": self._verify_staged,
            "STAGED_VERIFIED": self._gate, "REFORMATTING": self._reformat,
            "RESTORING": self._restore, "VERIFYING": self._verify_restored, "CLEANUP": self._cleanup,
        }
        self._release_everything()
        while self.j.state != "COMPLETE":
            state = self.j.state
            try:
                if steps[state]() is False:
                    return self.j.state          # stopped at the confirmation gate
            except Exception as e:
                self.j.fail("%s: %s" % (state, e))
                self._release_everything()
                if isinstance(e, DecryptError) and not e.recovery:
                    e.recovery = self.recovery_advice()
                raise
            self.hook(self.j.state)
        self._release_everything()
        return "COMPLETE"

    def recovery_advice(self):
        s = self.j.state
        if STATES.index(s) < STATES.index(POINT_OF_NO_RETURN):
            return ("Your encrypted drive has NOT been modified. Fix the reported problem and "
                    "resume, or abandon the operation; the drive stays encrypted and usable.")
        return ("Your files are safe in the encrypted staging copy at %s (unlock it with your "
                "drive password). Keep the staging location connected and resume this operation."
                % self.j.data.get("container"))

    def _release_everything(self):
        for k in ("dst", "stg", "src"):
            try:
                fs.unmount(self.mnt[k])
            except fs.FsError:
                pass
        for target in (self._source_target_or_none(), self.j.data.get("container")):
            if target:
                try:
                    self.vc.close(target)
                except VeraCryptError:
                    pass
        self.disk.release()

    def _source_target_or_none(self):
        try:
            if STATES.index(self.j.state) < STATES.index(POINT_OF_NO_RETURN):
                return self.disk.volume_target()
        except Exception:
            pass
        return None

    def _check_identity(self):
        if not devices.same_identity(self.j.data["identity"], self.disk.identity()):
            raise DecryptError("this is not the drive the operation started on",
                               "Connect the original drive, then resume.")

    # ---- PREFLIGHT

    def _preflight(self):
        self._check_identity()
        self.disk.check_safe()
        target = self.disk.volume_target()
        dev = self.vc.open(target, self.pw, readonly=True)
        try:
            fs.fsck_readonly(dev)
            vol_label = fs.label(dev) or "USB"
            fs.mount(dev, self.mnt["src"], readonly=True)
            try:
                files, dirs, total, need = inventory(self.mnt["src"])
            finally:
                fs.unmount(self.mnt["src"])
        finally:
            self.vc.close(target)

        staging_dir = self.j.data["staging_dir"]
        if not os.path.isdir(staging_dir):
            raise DecryptError("staging location %s does not exist" % staging_dir)
        fstype, source = _filesystem_of(staging_dir)
        if fstype in RAM_FILESYSTEMS:
            raise DecryptError("staging location is in RAM (%s); a power cut would lose the only copy"
                               % fstype, "Choose a staging location on a real drive.")
        container_size = max(_round_up(int(need * 1.10) + 32 * 1024 * 1024, 1024 * 1024), 16 * 1024 * 1024)
        if fstype in ("vfat", "msdos") and container_size >= 4 * 1024 ** 3:
            raise DecryptError("staging drive is FAT32 and cannot hold a file over 4 GiB",
                               "Use a staging drive formatted as exFAT, NTFS or ext4.")
        st = os.statvfs(staging_dir)
        free = st.f_bavail * st.f_frsize
        if free < container_size:
            raise DecryptError(
                "not enough space for a safe decryption: staging needs %.1f MB, %.1f MB free"
                % (container_size / 1e6, free / 1e6),
                "Connect a larger staging drive. Nothing has been changed.")
        container = os.path.join(staging_dir, "evactis-staging-%s.hc" % self.j.data["op_id"])
        self.j.transition("STAGING", files=files, dirs=dirs, bytes=total, label=vol_label,
                          container=container, container_size=container_size,
                          staging_fs=fstype, staging_source=source)

    # ---- STAGING

    def _stage(self):
        self._check_identity()
        container = self.j.data["container"]
        destroy_container(container)             # leftover from an interrupted attempt
        self.vc.create(container, self.pw, kdf=KDF_ARGON2ID, size=self.j.data["container_size"], quick=True)
        cdev = self.vc.open(container, self.pw)
        try:
            fs.mkfs_exfat(cdev, "EVSTAGE")
            fs.mount(cdev, self.mnt["stg"])
            try:
                target = self.disk.volume_target()
                sdev = self.vc.open(target, self.pw, readonly=True)
                try:
                    fs.mount(sdev, self.mnt["src"], readonly=True)
                    try:
                        data_dir = os.path.join(self.mnt["stg"], DATA_DIR)
                        os.mkdir(data_dir)
                        manifest = copy_tree(self.mnt["src"], data_dir,
                                             on_file=lambda n: self.fault("stage_file", n))
                    finally:
                        fs.unmount(self.mnt["src"])
                finally:
                    self.vc.close(target)
                blob = json.dumps(manifest, sort_keys=True).encode("utf-8")
                _atomic_write(os.path.join(self.mnt["stg"], MANIFEST_NAME), blob)
            finally:
                fs.unmount(self.mnt["stg"])
        finally:
            self.vc.close(container)
        files = sum(1 for e in manifest if e["t"] == "f")
        if files != self.j.data["files"]:
            raise DecryptError("file count changed during staging (%d vs %d)" % (files, self.j.data["files"]))
        self.j.transition("STAGED", manifest_sha256=hashlib.sha256(blob).hexdigest())

    def _open_staging_ro(self):
        container = self.j.data["container"]
        if not os.path.exists(container):
            raise DecryptError("staging copy %s is missing" % container,
                               "Reconnect the staging drive, then resume.")
        cdev = self.vc.open(container, self.pw, readonly=True)
        fs.mount(cdev, self.mnt["stg"], readonly=True)
        with open(os.path.join(self.mnt["stg"], MANIFEST_NAME), "rb") as f:
            blob = f.read()
        if hashlib.sha256(blob).hexdigest() != self.j.data["manifest_sha256"]:
            raise DecryptError("staging manifest does not match the journal")
        return json.loads(blob.decode("utf-8"))

    def _close_staging(self):
        fs.unmount(self.mnt["stg"])
        self.vc.close(self.j.data["container"])

    # ---- STAGED -> STAGED_VERIFIED

    def _verify_staged(self):
        try:
            manifest = self._open_staging_ro()
            try:
                stats = verify_tree(os.path.join(self.mnt["stg"], DATA_DIR), manifest)
            except DecryptError as e:
                # The original drive is untouched: discard the bad copy and stage again.
                self.j.transition("STAGING")
                raise DecryptError("staging copy failed verification: %s" % e,
                                   "Your encrypted drive has NOT been modified. Resume to copy again; "
                                   "if this repeats, the staging drive may be faulty.")
        finally:
            self._close_staging()
        self.j.transition("STAGED_VERIFIED", staged=stats)

    def _gate(self):
        summary = {"files": self.j.data["files"], "dirs": self.j.data["dirs"],
                   "bytes": self.j.data["bytes"], "staging": self.j.data["container"]}
        if not self.confirm(summary):
            return False
        self._check_identity()
        self.disk.check_safe()
        self.j.transition("REFORMATTING", confirmed_at=int(time.time()))

    # ---- point of no return

    def _reformat(self):
        self._check_identity()
        self.disk.check_safe()
        self.disk.write_plain_layout(after_zero=lambda: self.fault("zeroed", 0))
        self.j.transition("RESTORING")

    def _restore(self):
        part = self.disk.plain_partition()
        fs.mkfs_exfat(part, self.j.data.get("label") or "USB")   # clean slate on every attempt
        try:
            manifest = self._open_staging_ro()
            fs.mount(part, self.mnt["dst"])
            try:
                copy_tree(os.path.join(self.mnt["stg"], DATA_DIR), self.mnt["dst"], expect=manifest,
                          on_file=lambda n: self.fault("restore_file", n))
            finally:
                fs.unmount(self.mnt["dst"])
        finally:
            self._close_staging()
        self.j.transition("VERIFYING")

    def _verify_restored(self):
        part = self.disk.plain_partition()
        if not layout.is_plain_layout(layout.read_sector0(self.disk.path)):
            raise DecryptError("partition table is not a standard MBR exFAT partition")
        if fs.probe_type(part) != "exfat":
            raise DecryptError("partition does not contain a recognisable exFAT filesystem")
        fs.fsck_readonly(part)
        try:
            manifest = self._open_staging_ro()
            fs.mount(part, self.mnt["dst"], readonly=True)    # plain mount: no VeraCrypt involved
            try:
                try:
                    stats = verify_tree(self.mnt["dst"], manifest)
                except DecryptError as e:
                    # Never report success; go back and restore again from staging.
                    self.j.transition("RESTORING")
                    raise DecryptError("verification of the decrypted drive failed: %s" % e,
                                       "Your files are safe in the staging copy. Resume to restore again.")
            finally:
                fs.unmount(self.mnt["dst"])
        finally:
            self._close_staging()
        self.j.transition("CLEANUP", restored=stats)

    def _cleanup(self):
        destroy_container(self.j.data["container"])
        shutil.rmtree(self.mount_root, ignore_errors=True)
        self.j.transition("COMPLETE")


def find_unfinished(journal_dir):
    out = []
    if not os.path.isdir(journal_dir):
        return out
    for name in sorted(os.listdir(journal_dir)):
        if name.startswith("decrypt-") and name.endswith(".json"):
            try:
                j = Journal.load(os.path.join(journal_dir, name))
            except (ValueError, IOError, OSError) as e:
                if getattr(e, "errno", None) == errno.ENOENT:
                    continue
                raise
            if j.state != "COMPLETE":
                out.append(j)
    return out
