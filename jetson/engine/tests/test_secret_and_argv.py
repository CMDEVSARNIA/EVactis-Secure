"""Secrets must never reach process arguments, and buffers must be wiped."""

import os
import subprocess

import pytest

from evactis_engine import veracrypt as vcmod
from evactis_engine.secret import Secret, read_secret_from_fd

PASSWORD = "Canary-Pa55word-do-not-leak"


def test_secret_repr_is_redacted():
    s = Secret(PASSWORD)
    assert PASSWORD not in repr(s) and PASSWORD not in str(s)


def test_secret_wipe_zeroes_buffer():
    s = Secret(PASSWORD)
    s.wipe()
    assert set(s._buf) == {0}


@pytest.mark.parametrize("bad", ["a\nb", "a\rb", "a\x00b"])
def test_secret_rejects_line_breaks(bad):
    with pytest.raises(ValueError):
        Secret(bad)


def test_read_secret_from_fd():
    r, w = os.pipe()
    os.write(w, (PASSWORD + "\n").encode())
    os.close(w)
    s = read_secret_from_fd(r)
    assert bytes(s._buf) == PASSWORD.encode()


class FakePopen(object):
    calls = []

    def __init__(self, args, stdin=None, stdout=None, stderr=None):
        self.args = args
        self.written = bytearray()
        FakePopen.calls.append(self)
        self.returncode = 0
        outer = self

        class _In(object):
            def write(self, b):
                outer.written += bytes(b)

            def close(self):
                pass

        class _Out(object):
            def read(self):
                if "--version" in args:
                    return b"VeraCrypt 1.26.31\n"
                if "--list" in args:
                    return ("1: %s /dev/mapper/veracrypt1 -\n" % args[-1]).encode()
                return b"The password has been changed.\nsuccessfully restored\n"

        self.stdin = _In()
        self.stdout = _Out()

    def communicate(self, data=None):
        return self.stdout.read(), b""

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


@pytest.fixture
def fake_vc(monkeypatch, tmp_path):
    FakePopen.calls = []
    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    return vcmod.VeraCrypt("veracrypt")


def _assert_no_leak():
    for call in FakePopen.calls:
        joined = " ".join(call.args)
        assert PASSWORD not in joined, "password leaked into argv: %r" % call.args


def test_create_open_change_restore_never_put_password_in_argv(fake_vc, monkeypatch, tmp_path):
    pw = Secret(PASSWORD)
    new = Secret(PASSWORD + "-new")
    monkeypatch.setattr(fake_vc, "is_open", lambda t: False)
    fake_vc.create("/dev/sdz", pw)
    assert fake_vc.open("/dev/sdz", pw) == "/dev/mapper/veracrypt1"
    fake_vc.change_password("/dev/sdz", pw, new)
    fake_vc.restore_headers_embedded("/dev/sdz", pw)
    fake_vc.restore_headers_external("/dev/sdz", str(tmp_path / "hdr"), pw)
    _assert_no_leak()
    # ...but it was delivered on stdin
    assert any(PASSWORD.encode() in c.written for c in FakePopen.calls)


def test_create_uses_full_format_and_allowed_kdf(fake_vc):
    fake_vc.create("/dev/sdz", Secret(PASSWORD))
    create = [c for c in FakePopen.calls if "--create" in c.args][0]
    assert "--quick" not in create.args
    assert "--hash=Argon2id" in create.args and "--encryption=AES" in create.args
    with pytest.raises(vcmod.VeraCryptError):
        fake_vc.create("/dev/sdz", Secret(PASSWORD), kdf="RIPEMD-160")


def test_unsupported_version_refused(monkeypatch):
    class Old(FakePopen):
        def communicate(self, data=None):
            return b"VeraCrypt 1.25.9\n", b""
    monkeypatch.setattr(subprocess, "Popen", Old)
    with pytest.raises(vcmod.VeraCryptError, match="not a validated version"):
        vcmod.VeraCrypt("veracrypt")
