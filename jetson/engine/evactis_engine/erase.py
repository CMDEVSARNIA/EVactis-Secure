"""Erasing drives: crypto-erase (EVACTIS drives) and full wipe (any drive). DESTRUCTIVE.

Crypto-erase
    A VeraCrypt volume's data is encrypted with a master key stored only in its
    headers: 128 KiB at the start of the volume and 128 KiB at its end
    (normal + hidden header areas each). Overwriting both areas destroys the
    key; the rest of the drive becomes undecryptable noise. The Station's own
    header backups for the drive are deleted too, or the drive could be
    brought back with the recovery key (D8).

Full wipe
    Crypto-erase first, then every byte of the drive is overwritten with zeros
    and read back. Zeros, not random data, so the result can be verified and the
    drive afterwards reads as blank rather than as "maybe encrypted".

Limits (stated in the UI and SECURITY.md): USB flash controllers remap worn
blocks and keep spare capacity that software cannot address. Neither method
reaches those cells, so the honest claim is "erased", not "unrecoverable".
Physical destruction is the only purge for flash drives (NIST SP 800-88).

Python 3.6 compatible (runs in the root helper on JetPack 4.6).
"""

import io
import json
import mmap
import os
import struct
import subprocess
import time

from . import layout

HEADER_AREA = 128 * 1024               # VeraCrypt: normal + hidden header area, each end
EDGE = 1024 * 1024                     # partition table, alignment gap, GPT backup
CHUNK = 4 * 1024 * 1024
ALIGN = 4096


class EraseError(Exception):
    pass


class EraseCancelled(EraseError):
    cancelled = True


def device_size(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


def volume_region(path, size=None):
    """(start, end) byte offsets of the VeraCrypt volume: the 0xDA partition, else the whole drive."""
    size = device_size(path) if size is None else size
    s0 = layout.read_sector0(path)
    if layout.detect(s0) == layout.LAYOUT_B:
        entry = 446
        lba, count = struct.unpack("<II", bytes(s0[entry + 8:entry + 16]))
        start, end = lba * 512, (lba + count) * 512
        if 0 < start < end <= size:
            return start, end
    return 0, size


def erase_regions(size, vstart, vend):
    """Byte ranges a crypto-erase overwrites, merged and clipped to the drive."""
    ranges = [(0, EDGE), (max(size - EDGE, 0), size),
              (vstart, vstart + HEADER_AREA), (max(vend - HEADER_AREA, 0), vend)]
    ranges = sorted((max(0, a), min(size, b)) for a, b in ranges if b > a)
    merged = []
    for a, b in ranges:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


# ----------------------------------------------------------------- raw I/O

def _flush_device(path):
    for args in (["sync"], ["blockdev", "--flushbufs", path]):
        try:
            subprocess.call(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def _drop_cache(fd):
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        pass


def _write_zeros(path, start, end, progress=None, cancelled=None):
    """Zero [start, end). Uses O_DIRECT where the device allows it, so the
    data really goes to the drive and not only to the page cache."""
    buf = mmap.mmap(-1, CHUNK)                   # page-aligned, zero-filled
    view = None
    direct = getattr(os, "O_DIRECT", 0)
    fd = -1
    if direct and start % ALIGN == 0:
        try:
            fd = os.open(path, os.O_WRONLY | direct)
        except OSError:
            fd = -1
    use_direct = fd >= 0
    if not use_direct:
        fd = os.open(path, os.O_WRONLY)
    try:
        pos = start
        os.lseek(fd, pos, os.SEEK_SET)
        while pos < end:
            if cancelled is not None and cancelled():
                raise EraseCancelled("cancelled after %d of %d bytes" % (pos - start, end - start))
            n = min(CHUNK, end - pos)
            if use_direct and n % ALIGN:
                os.close(fd)                         # unaligned tail: finish buffered
                fd = os.open(path, os.O_WRONLY)
                use_direct = False
                os.lseek(fd, pos, os.SEEK_SET)
            if view is not None:
                view.release()
            view = memoryview(buf)[:n]
            done = 0
            while done < n:
                w = os.write(fd, view[done:])
                if w <= 0:
                    raise EraseError("write failed at byte %d" % (pos + done))
                done += w
            pos += n
            if progress:
                progress(pos - start, end - start)
        os.fsync(fd)
        _drop_cache(fd)
    finally:
        os.close(fd)
        if view is not None:
            view.release()
        buf.close()


def _check_zeros(path, start, end, progress=None, cancelled=None):
    """Read [start, end) back from the drive; return the first non-zero offset or None."""
    _flush_device(path)
    buf = mmap.mmap(-1, CHUNK)
    view = None
    direct = getattr(os, "O_DIRECT", 0)
    raw = None
    if direct and start % ALIGN == 0:
        try:
            raw = io.FileIO(os.open(path, os.O_RDONLY | direct), "rb", closefd=True)
        except OSError:
            raw = None
    use_direct = raw is not None
    if not use_direct:
        raw = io.FileIO(path, "rb")
        _drop_cache(raw.fileno())
    zero = bytes(CHUNK)
    try:
        pos = start
        raw.seek(pos)
        while pos < end:
            if cancelled is not None and cancelled():
                raise EraseCancelled("verification cancelled")
            n = min(CHUNK, end - pos)
            if use_direct and n % ALIGN:
                raw.close()
                raw = io.FileIO(path, "rb")
                _drop_cache(raw.fileno())
                use_direct = False
                raw.seek(pos)
            if view is not None:
                view.release()
            view = memoryview(buf)[:n]
            got = 0
            while got < n:
                r = raw.readinto(view[got:])
                if not r:
                    raise EraseError("drive ended early at byte %d" % (pos + got))
                got += r
            if view != zero[:n]:
                data = bytes(view)
                for i in range(n):
                    if data[i]:
                        return pos + i
            pos += n
            if progress:
                progress(pos - start, end - start)
        return None
    finally:
        raw.close()
        if view is not None:
            view.release()
        buf.close()


# ---------------------------------------------------------- header backups

def _shred_file(path):
    """Overwrite a small file in place, then delete it. On flash storage the
    old blocks may survive; the file system gives no stronger guarantee."""
    try:
        fd = os.open(path, os.O_WRONLY)
    except FileNotFoundError:
        return
    try:
        size = os.fstat(fd).st_size
        os.write(fd, bytes(size))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.unlink(path)


def backups_for(header_store, identity):
    """Header backups whose recorded identity matches this drive.

    Returns (paths, ambiguous). A drive without a serial number cannot be told
    apart from another drive of the same make, model and size; if backups from
    more than one creation exist for such a drive, they are ambiguous.
    """
    from . import devices, recovery
    found = []
    for b in recovery.find_header_backups(header_store, identity):
        meta = {}
        try:
            with open(b + ".json") as f:
                meta = json.load(f).get("identity", {})
        except (OSError, ValueError):
            pass
        try:
            match = not meta or devices.same_identity(meta, identity)
        except KeyError:
            match = False
        if match:
            found.append(b)
    ambiguous = not identity.get("serial") and len(found) > 1
    return found, ambiguous


def delete_header_backups(header_store, identity):
    """Delete the Station's header backups for this drive.

    Returns {"deleted": n, "kept_ambiguous": n}. Ambiguous backups (serial-less
    drive, several candidates) are kept: deleting them could remove another
    drive's only recovery path.
    """
    paths, ambiguous = backups_for(header_store, identity)
    if ambiguous:
        return {"deleted": 0, "kept_ambiguous": len(paths)}
    for p in paths:
        _shred_file(p)
        _shred_file(p + ".json")
    if paths:
        fd = os.open(header_store, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return {"deleted": len(paths), "kept_ambiguous": 0}


# -------------------------------------------------------------- operations

def crypto_erase(path, stage=None):
    """Destroy the drive's key headers and partition table, then verify. DESTRUCTIVE.

    The caller must have run the device guard and confirmed the drive's identity.
    """
    stage = stage or (lambda name: None)
    size = device_size(path)
    if size < 2 * EDGE:
        raise EraseError("drive is too small to be an EVACTIS drive")
    vstart, vend = volume_region(path, size)
    regions = erase_regions(size, vstart, vend)
    stage("destroying_keys")
    for a, b in regions:
        _write_zeros(path, a, b)
    _flush_device(path)
    stage("verifying")
    for a, b in regions:
        bad = _check_zeros(path, a, b)
        if bad is not None:
            raise EraseError("the drive did not keep the erase (byte %d still holds data); "
                             "it may be failing: destroy it physically" % bad)
    layout.reread_partitions(path)
    return {"method": "crypto", "size_bytes": size, "volume_start": vstart, "volume_end": vend,
            "bytes_overwritten": sum(b - a for a, b in regions), "verified": True}


def full_wipe(path, stage=None, progress=None, cancelled=None, after_keys=None):
    """Crypto-erase, then zero the whole drive and read it all back. DESTRUCTIVE.

    progress(percent) covers both passes (writing 0-60 %, reading back 60-100 %).
    after_keys() runs once the keys are verifiably gone (delete header backups).
    If cancelled, the keys are already gone; the drive is partly zeroed.
    """
    stage = stage or (lambda name: None)
    report = crypto_erase(path, stage=stage)
    if after_keys:
        after_keys()
    size = report["size_bytes"]
    t0 = time.time()
    stage("wiping")
    _write_zeros(path, 0, size, cancelled=cancelled,
                 progress=(lambda d, t: progress(60.0 * d / t)) if progress else None)
    write_secs = time.time() - t0
    stage("verifying_wipe")
    bad = _check_zeros(path, 0, size, cancelled=cancelled,
                       progress=(lambda d, t: progress(60.0 + 40.0 * d / t)) if progress else None)
    if bad is not None:
        raise EraseError("byte %d still holds data after the wipe; the drive may be failing "
                         "or not storing what it is sent: destroy it physically" % bad)
    layout.reread_partitions(path)
    report.update({"method": "wipe", "bytes_overwritten": size, "verified": True,
                   "write_mb_per_s": round(size / 1e6 / write_secs, 1) if write_secs > 0 else None})
    return report
