import json

import pytest

from evactis_engine import devices, recovery


def test_recovery_key_format_and_entropy():
    keys = set()
    for _ in range(200):
        k = bytes(recovery.generate_recovery_key()._buf).decode()
        groups = k.split("-")
        assert len(groups) == 8 and all(len(g) == 4 for g in groups)
        assert all(c in recovery.ALPHABET for c in k.replace("-", ""))
        keys.add(k)
    assert len(keys) == 200


def test_normalize_accepts_human_typing():
    k = bytes(recovery.generate_recovery_key()._buf).decode()
    typed = " " + k.lower().replace("-", " ").replace("0", "o").replace("1", "l") + " "
    assert bytes(recovery.normalize_recovery_key(typed)._buf).decode() == k


@pytest.mark.parametrize("bad", ["", "ABCD", "UUUU-" * 7 + "UUUU", "!" * 32])
def test_normalize_rejects_garbage(bad):
    with pytest.raises(recovery.RecoveryError):
        recovery.normalize_recovery_key(bad)


def test_find_header_backups_newest_first(tmp_path):
    ident = {"serial": "ABC/123", "size_bytes": 1}
    for stamp in ("20260101T000000Z", "20261214T000000Z"):
        (tmp_path / ("ABC_123-%s.vchdr" % stamp)).write_bytes(b"x")
    (tmp_path / "OTHER-20261214T000000Z.vchdr").write_bytes(b"x")
    found = recovery.find_header_backups(str(tmp_path), ident)
    assert [p.split("/")[-1] for p in found] == ["ABC_123-20261214T000000Z.vchdr",
                                                  "ABC_123-20260101T000000Z.vchdr"]


def _disk(**kw):
    raw = {"name": "sdb", "kname": "sdb", "type": "disk", "size": "1000000000", "tran": "usb"}
    raw.update(kw)
    return devices.parse_lsblk(json.dumps({"blockdevices": [raw]}))[0]


def _sector(sig=b"\x00\x00", ptype=0, fill=0):
    s = bytearray([fill]) * 512
    s[450] = ptype
    s[510:512] = sig
    return bytes(s)


def test_classify():
    assert devices.classify(_disk(), _sector(b"\x55\xaa", 0xDA)) == "evactis_b"
    plain = _disk(children=[{"name": "sdb1", "kname": "sdb1", "type": "part", "fstype": "vfat"}])
    assert devices.classify(plain, _sector(b"\x55\xaa", 0x0C)) == "plain:vfat"
    assert devices.classify(_disk(), _sector(b"\x55\xaa", 0x83)) == "partitioned"
    assert devices.classify(_disk(), _sector()) == "blank"
    assert devices.classify(_disk(), _sector(fill=0x5A)) == "evactis_a?"
