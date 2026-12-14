"""Runtime udev holds that keep a desktop automounter off drives in use."""

import os

import pytest

from evactis_station.helper import udevhold
from evactis_station.helper.udevhold import UdevHold, rule_text


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(udevhold, "_udevadm", lambda *a: seen.append(a))
    return seen


def test_rule_covers_disk_and_partitions():
    text = rule_text("sdb")
    assert 'KERNEL=="sdb", ENV{UDISKS_IGNORE}="1"' in text
    assert 'KERNEL=="sdb[0-9]*", ENV{UDISKS_IGNORE}="1"' in text


@pytest.mark.parametrize("bad", ['sdb", RUN+="/bin/sh', "../etc", "sd b", "", "SDB"])
def test_rule_refuses_odd_names(bad):
    with pytest.raises(ValueError):
        rule_text(bad)


def test_hold_and_release(tmp_path, calls):
    h = UdevHold(str(tmp_path / "rules.d"))
    k = h.hold("/dev/sdb")
    path = tmp_path / "rules.d" / "90-evactis-hold-sdb.rules"
    assert k == "sdb" and path.exists() and oct(path.stat().st_mode & 0o777) == "0o644"
    assert ("control", "--reload") in calls
    h.release(k)
    assert not path.exists()
    h.release(k)                                  # idempotent


def test_startup_clears_leftovers(tmp_path, calls):
    d = tmp_path / "rules.d"
    d.mkdir()
    (d / "90-evactis-hold-sdc.rules").write_text("x")
    (d / "70-unrelated.rules").write_text("keep")
    UdevHold(str(d)).release_all()
    assert sorted(os.listdir(str(d))) == ["70-unrelated.rules"]


def test_disabled_hold_does_nothing(calls):
    h = UdevHold(None)
    assert h.hold("/dev/sdb") is None
    h.release("sdb")
    h.release_all()
    assert calls == []
