"""Client for the evactis-helper socket (used by the API; also by tests)."""

import itertools
import json
import socket
import threading


class HelperError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class HelperClient(object):
    def __init__(self, path="/run/evactis/helper.sock", timeout=30.0):
        self.path = path
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def call(self, cmd, **args):
        """One request per connection: simple, and no shared state across threads."""
        rid = next(self._ids)
        payload = (json.dumps({"id": rid, "cmd": cmd, "args": args}) + "\n").encode("utf-8")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
            s.sendall(payload)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        finally:
            s.close()
            payload = None
        if not buf:
            raise HelperError("no_response", "the Evactis helper did not respond")
        resp = json.loads(buf.decode("utf-8"))
        if not resp.get("ok"):
            e = resp.get("error") or {}
            raise HelperError(e.get("code", "failed"), e.get("message", "failed"))
        return resp["result"]
