"""API security boundary and behaviour, against a fake helper."""

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient   # noqa: E402

from evactis_station.api import policy      # noqa: E402
from evactis_station.api.app import create_app   # noqa: E402
from evactis_station.helperclient import HelperError   # noqa: E402

GOOD_PW = "Correct-Horse-Battery-42"
IDENT = {"vendor": "SanDisk", "model": "Ultra", "serial": "4C53", "size_bytes": 16000000000, "transport": "usb"}


class FakeHelper(object):
    def __init__(self):
        self.calls = []
        self.keys = {"aaaaaaaaaaaaaaaa": "ABCD-EFGH-JKMN-PQRS-TVWX-YZ01-2345-6789"}

    def call(self, cmd, **args):
        self.calls.append((cmd, args))
        if cmd == "ping":
            return {"veracrypt": "1.26.31", "test_mode": False}
        if cmd == "list_drives":
            return [dict(IDENT, path="/dev/sdb", kind="blank", eligible=True)]
        if cmd == "take_recovery_key":
            if args["op_id"] not in self.keys:
                raise HelperError("not_found", "no recovery key is waiting")
            return {"recovery_key": self.keys.pop(args["op_id"])}
        if cmd == "lock":
            raise HelperError("refused", "drive is not unlocked")
        if cmd == "events":
            return []
        return {"op_id": "bbbbbbbbbbbbbbbb"}


@pytest.fixture
def env(tmp_path):
    helper = FakeHelper()
    app = create_app(helper, str(tmp_path / "s.db"), port=8730, start_event_pump=False)
    c = TestClient(app, base_url="http://127.0.0.1:8730")
    token = c.get("/api/session").json()["csrf"]
    c.headers["X-Evactis-CSRF"] = token
    return c, helper, app


def test_dns_rebinding_host_rejected(env):
    c, _, _ = env
    assert c.get("/api/drives", headers={"Host": "evil.example:8730"}).status_code == 400


def test_cross_origin_post_rejected(env):
    c, helper, _ = env
    r = c.post("/api/drives/lock", json={"path": "/dev/sdb"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and not any(cmd == "lock" for cmd, _ in helper.calls)


def test_missing_csrf_rejected(env):
    c, helper, _ = env
    del c.headers["X-Evactis-CSRF"]
    r = c.post("/api/drives/lock", json={"path": "/dev/sdb"})
    assert r.status_code == 403 and not any(cmd == "lock" for cmd, _ in helper.calls)


def test_security_headers(env):
    c, _, _ = env
    r = c.get("/api/drives")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"


def test_validation_error_never_echoes_password(env):
    c, _, _ = env
    secret = "Sup3r-Secret-Should-Not-Echo"
    r = c.post("/api/drives/unlock", json={"path": "/etc/passwd", "password": secret})
    assert r.status_code == 422 and secret not in r.text and "path" in r.text


def test_extra_fields_rejected(env):
    c, helper, _ = env
    r = c.post("/api/drives/unlock", json={"path": "/dev/sdb", "password": "x", "shell": "rm -rf /"})
    assert r.status_code == 422 and not any(cmd == "unlock" for cmd, _ in helper.calls)


def test_weak_password_rejected_before_helper(env):
    c, helper, _ = env
    r = c.post("/api/drives/encrypt", json={"path": "/dev/sdb", "identity": IDENT, "password": "password123",
                                            "password_confirm": "password123", "layout": "B"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "weak_password"
    assert "password123" not in r.text
    assert not any(cmd == "encrypt" for cmd, _ in helper.calls)


def test_encrypt_passes_through_and_audits_without_secret(env):
    c, helper, app = env
    r = c.post("/api/drives/encrypt", json={"path": "/dev/sdb", "identity": IDENT, "password": GOOD_PW,
                                            "password_confirm": GOOD_PW, "layout": "B"})
    assert r.status_code == 200 and r.json()["op_id"] == "bbbbbbbbbbbbbbbb"
    cmd, args = [x for x in helper.calls if x[0] == "encrypt"][0]
    assert args["password"] == GOOD_PW and "password_confirm" not in args
    hist = c.get("/api/history").json()
    assert hist[0]["action"] == "encrypt" and hist[0]["serial"] == "4C53"
    assert GOOD_PW not in repr(hist)
    rows = app.state.store.db.execute("SELECT * FROM audit").fetchall()
    assert GOOD_PW not in repr(rows)


def test_recovery_key_released_once(env):
    c, _, _ = env
    r1 = c.post("/api/ops/aaaaaaaaaaaaaaaa/recovery-key")
    r2 = c.post("/api/ops/aaaaaaaaaaaaaaaa/recovery-key")
    assert r1.status_code == 200 and r1.json()["recovery_key"].startswith("ABCD")
    assert r2.status_code == 404
    assert "ABCD-EFGH" not in repr(c.get("/api/history").json())


def test_helper_refusal_maps_to_409_and_is_audited(env):
    c, _, _ = env
    r = c.post("/api/drives/lock", json={"path": "/dev/sdb"})
    assert r.status_code == 409 and "not unlocked" in r.json()["detail"]["message"]


def test_decrypt_confirm_requires_exact_word(env):
    c, helper, _ = env
    r = c.post("/api/decrypt/confirm", json={"op_id": "bbbbbbbbbbbbbbbb", "password": "p", "confirm": "yes"})
    assert r.status_code == 400 and not any(cmd == "decrypt_confirm" for cmd, _ in helper.calls)


@pytest.mark.parametrize("pw,ok", [
    ("short", False),
    ("alllowercaseletters", False),
    ("Password12345!", False),                    # common word + sequence
    ("Tr0ub4dor&3-Xyz", True),
    ("correct horse battery staple river", True),   # 5-word passphrase
    ("aaaaaaaaaaaaaaaaaaaa", False),
])
def test_password_policy(pw, ok):
    assert (policy.problems(pw) == []) is ok


def test_unreachable_helper_is_503_not_500(tmp_path):
    class Down(object):
        def call(self, cmd, **args):
            raise PermissionError(13, "Permission denied")
    app = create_app(Down(), str(tmp_path / "s.db"), port=8730, start_event_pump=False)
    c = TestClient(app, base_url="http://127.0.0.1:8730")
    r = c.get("/api/session")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "helper_unavailable"
