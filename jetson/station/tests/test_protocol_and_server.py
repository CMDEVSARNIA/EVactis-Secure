import json
import os
import threading

import pytest

from evactis_station.helper import protocol
from evactis_station.helper.protocol import ProtocolError
from evactis_station.helper.server import HelperServer
from evactis_station.helperclient import HelperClient, HelperError

IDENT = {"vendor": "SanDisk", "model": "Ultra", "serial": "4C53", "size_bytes": 16000000000, "transport": "usb"}


def req(cmd, **args):
    return json.dumps({"id": 7, "cmd": cmd, "args": args}).encode() + b"\n"


def test_valid_request_parses():
    rid, cmd, args = protocol.parse_request(req("encrypt", path="/dev/sdb", identity=IDENT,
                                                password="x" * 14, layout="B"))
    assert (rid, cmd, args["layout"]) == (7, "encrypt", "B")


@pytest.mark.parametrize("line,code", [
    (b"not json\n", "bad_json"),
    (req("format_everything"), "unknown_command"),
    (req("lock", path="/dev/sdb", extra=1), "bad_argument"),
    (req("lock"), "bad_argument"),
    (req("lock", path="/etc/passwd"), "bad_argument"),
    (req("lock", path="/dev/mmcblk0"), "bad_argument"),
    (req("lock", path="/dev/sdb; rm -rf /"), "bad_argument"),
    (req("unlock", path="/dev/sdb", password=""), "bad_argument"),
    (req("unlock", path="/dev/sdb", password="a\nb"), "bad_argument"),
    (req("encrypt", path="/dev/sdb", identity=IDENT, password="short", layout="A"), "bad_argument"),
    (req("encrypt", path="/dev/sdb", identity=IDENT, password="x" * 14, layout="C"), "bad_argument"),
    (req("encrypt", path="/dev/sdb", identity={"serial": "x"}, password="x" * 14, layout="A"), "bad_argument"),
    (req("decrypt_confirm", op_id="0" * 16, password="p", confirm="yes"), "bad_argument"),
    (req("op_status", op_id="../../etc"), "bad_argument"),
    (req("erase", path="/dev/sdb", identity=IDENT, method="crypto", confirm="erase"), "bad_argument"),
    (req("erase", path="/dev/sdb", identity=IDENT, method="shred", confirm="ERASE"), "bad_argument"),
    (req("erase", path="/dev/sdb", method="wipe", confirm="ERASE"), "bad_argument"),
    (req("erase", path="/dev/mmcblk0", identity=IDENT, method="wipe", confirm="ERASE"), "bad_argument"),
    (b"{" + b" " * protocol.MAX_LINE + b"}\n", "too_large"),
])
def test_rejections(line, code):
    with pytest.raises(ProtocolError) as e:
        protocol.parse_request(line)
    assert e.value.code == code


def test_secret_never_echoed_in_error():
    secret = "Hunter2-Do-Not-Echo\n"
    with pytest.raises(ProtocolError) as e:
        protocol.parse_request(req("unlock", path="/dev/sdb", password=secret))
    assert "Hunter2" not in str(e.value)


class StubService(object):
    def handle(self, cmd, args):
        return {"cmd": cmd}


def _serve(tmp_path, allowed):
    path = str(tmp_path / "h.sock")
    srv = HelperServer(path, StubService(), allowed)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, path


def test_socket_permissions_and_allowed_peer(tmp_path):
    srv, path = _serve(tmp_path, {os.geteuid()})
    try:
        assert oct(os.stat(path).st_mode & 0o777) == "0o660"
        assert HelperClient(path).call("ping") == {"cmd": "ping"}
    finally:
        srv.shutdown()


def test_peer_uid_not_allowed_is_rejected(tmp_path):
    srv, path = _serve(tmp_path, {os.geteuid() + 4242})
    try:
        with pytest.raises(HelperError) as e:
            HelperClient(path).call("ping")
        assert e.value.code == "forbidden"
    finally:
        srv.shutdown()


def test_socket_directory_reachable_by_group_despite_strict_umask(tmp_path):
    import grp as _grp
    old = os.umask(0o077)
    try:
        path = str(tmp_path / "rundir" / "h.sock")
        group = _grp.getgrgid(os.getegid()).gr_name
        srv = HelperServer(path, StubService(), {os.geteuid()}, group)
        try:
            assert oct(os.stat(os.path.dirname(path)).st_mode & 0o777) == "0o750"
        finally:
            srv.server_close()
    finally:
        os.umask(old)
