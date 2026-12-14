"""Crypto-erase and full wipe, on image files (no root, no VeraCrypt)."""

import json
import os
import shutil

import pytest

from evactis_engine import erase, layout

MIB = 1024 * 1024


def image(tmp_path, mib=16, name="usb.img"):
    p = str(tmp_path / name)
    with open(p, "wb") as f:
        for _ in range(mib):
            f.write(os.urandom(MIB))
    return p


def read(p, off, n):
    with open(p, "rb") as f:
        f.seek(off)
        return f.read(n)


def is_zero(p, off, n):
    return not any(read(p, off, n))


def test_regions_merge_and_clip():
    size = 16 * MIB
    r = erase.erase_regions(size, 0, size)                       # layout A
    assert r == [(0, MIB), (size - MIB, size)]
    r = erase.erase_regions(size, MIB, size)                     # layout B, partition to the end
    assert r == [(0, MIB + 128 * 1024), (size - MIB, size)]
    r = erase.erase_regions(size, MIB, 10 * MIB)                 # partition ends early
    assert (10 * MIB - 128 * 1024, 10 * MIB) in r


def test_crypto_erase_layout_a(tmp_path):
    p = image(tmp_path)
    middle = read(p, 8 * MIB, 4096)
    rep = erase.crypto_erase(p)
    assert rep["verified"] and rep["volume_start"] == 0
    assert is_zero(p, 0, MIB) and is_zero(p, 15 * MIB, MIB)
    assert read(p, 8 * MIB, 4096) == middle                      # only the key areas are touched
    assert layout.detect(layout.read_sector0(p)) == layout.LAYOUT_A and not any(layout.read_sector0(p))


@pytest.mark.skipif(not shutil.which("sfdisk"), reason="needs sfdisk")
def test_crypto_erase_layout_b_hits_the_partition_header(tmp_path):
    p = image(tmp_path)
    layout.write_layout_b(p)
    assert layout.detect(layout.read_sector0(p)) == layout.LAYOUT_B
    vstart, vend = erase.volume_region(p)
    assert vstart == MIB and vend <= 16 * MIB
    assert any(read(p, MIB, 512))                                 # the volume header lives here
    erase.crypto_erase(p)
    assert is_zero(p, MIB, 128 * 1024)                            # beyond the first MiB: the B header
    assert is_zero(p, vend - 128 * 1024, 128 * 1024)
    assert layout.detect(layout.read_sector0(p)) == layout.LAYOUT_A   # no partition table left


def test_crypto_erase_fails_if_the_drive_does_not_keep_writes(tmp_path, monkeypatch):
    p = image(tmp_path)
    real = erase._write_zeros

    def lossy(path, a, b, **kw):            # a drive that silently drops the last region
        if b < os.path.getsize(path):
            real(path, a, b, **kw)
    monkeypatch.setattr(erase, "_write_zeros", lossy)
    with pytest.raises(erase.EraseError, match="destroy it physically"):
        erase.crypto_erase(p)


def test_full_wipe_zeroes_everything_and_reports_progress(tmp_path):
    p = image(tmp_path, mib=11)
    with open(p, "ab") as f:
        f.write(os.urandom(1536))                                 # size not a multiple of 4 KiB
    seen, stages = [], []
    rep = erase.full_wipe(p, stage=stages.append, progress=seen.append)
    assert rep["method"] == "wipe" and rep["verified"] and rep["bytes_overwritten"] == os.path.getsize(p)
    assert is_zero(p, 0, os.path.getsize(p))
    assert seen == sorted(seen) and seen[-1] == 100.0
    assert stages == ["destroying_keys", "verifying", "wiping", "verifying_wipe"]


def test_cancelled_wipe_has_already_destroyed_the_keys(tmp_path):
    p = image(tmp_path)
    with pytest.raises(erase.EraseError, match="cancelled"):
        erase.full_wipe(p, cancelled=lambda: True)
    assert is_zero(p, 0, MIB) and is_zero(p, 15 * MIB, MIB)


def _backup(store, ident, stamp):
    os.makedirs(store, exist_ok=True)
    base = os.path.join(store, "%s-%s.vchdr" % (ident.get("serial") or "noserial-%d" % ident["size_bytes"], stamp))
    with open(base, "wb") as f:
        f.write(os.urandom(131072))
    with open(base + ".json", "w") as f:
        json.dump({"identity": ident}, f)
    return base


IDENT = {"vendor": "SanDisk", "model": "Ultra", "serial": "4C53", "size_bytes": 16 * MIB, "transport": "usb"}


def test_header_backups_of_this_drive_are_deleted_others_kept(tmp_path):
    store = str(tmp_path / "headers")
    mine = [_backup(store, IDENT, "20261201T000000Z"), _backup(store, IDENT, "20261214T000000Z")]
    other = _backup(store, dict(IDENT, serial="9999"), "20261214T000000Z")
    lookalike = _backup(store, dict(IDENT, model="Cruzer"), "20261215T000000Z")
    os.rename(lookalike, os.path.join(store, "4C53-20261215T000000Z.vchdr"))   # same prefix,
    os.rename(lookalike + ".json", os.path.join(store, "4C53-20261215T000000Z.vchdr.json"))  # other model
    res = erase.delete_header_backups(store, IDENT)
    assert res == {"deleted": 2, "kept_ambiguous": 0}
    assert not any(os.path.exists(m) or os.path.exists(m + ".json") for m in mine)
    assert os.path.exists(other) and os.path.exists(os.path.join(store, "4C53-20261215T000000Z.vchdr"))


def test_serial_less_drive_with_several_candidates_keeps_them(tmp_path):
    store = str(tmp_path / "headers")
    ident = dict(IDENT, serial="")
    a = _backup(store, ident, "20261201T000000Z")
    _backup(store, ident, "20261214T000000Z")
    assert erase.delete_header_backups(store, ident) == {"deleted": 0, "kept_ambiguous": 2}
    assert os.path.exists(a)


def test_serial_less_drive_with_one_backup_deletes_it(tmp_path):
    store = str(tmp_path / "headers")
    ident = dict(IDENT, serial="")
    a = _backup(store, ident, "20261201T000000Z")
    assert erase.delete_header_backups(store, ident) == {"deleted": 1, "kept_ambiguous": 0}
    assert not os.path.exists(a)
