"""Helper wire protocol: one JSON object per line over a Unix socket.

Request:  {"id": <int>, "cmd": "<name>", "args": {...}}
Response: {"id": <int>, "ok": true, "result": ...}
       or {"id": <int>, "ok": false, "error": {"code": "...", "message": "..."}}

Every command has an explicit argument schema. Unknown commands, unknown or
missing arguments, wrong types and over-long values are rejected before any
code touches a drive. Secrets arrive as strings and are converted to Secret
immediately by the dispatcher; they are never echoed in errors or logs.
"""

import json
import re

MAX_LINE = 64 * 1024

DEV_PATH = re.compile(r"^/dev/(sd[a-z]{1,3}|loop[0-9]{1,3}|disk/by-id/usb-[A-Za-z0-9_.:\-]{1,200})$")
OP_ID = re.compile(r"^[0-9a-f]{16}$")
SERIALISH = re.compile(r"^[\x20-\x7e]{0,128}$")
LABEL = re.compile(r"^[A-Za-z0-9 _\-]{1,11}$")
JOURNAL = re.compile(r"^/[^\x00\n]{1,4000}/decrypt-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.json$")  # dir enforced by service
ABS_PATH = re.compile(r"^/[^\x00\n]{0,4000}$")


class ProtocolError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


# ---- field validators ------------------------------------------------------

def _str(rx=None, max_len=256, min_len=0):
    def check(name, v):
        if not isinstance(v, str):
            raise ProtocolError("bad_argument", "%s must be a string" % name)
        if not (min_len <= len(v) <= max_len):
            raise ProtocolError("bad_argument", "%s has invalid length" % name)
        if rx is not None and not rx.match(v):
            raise ProtocolError("bad_argument", "%s has an invalid format" % name)
        return v
    return check


def _secret(min_len=1, max_len=128):
    def check(name, v):
        if not isinstance(v, str) or not (min_len <= len(v) <= max_len) \
                or any(c in v for c in "\r\n\x00"):
            # deliberately does not include the value
            raise ProtocolError("bad_argument", "%s is not acceptable" % name)
        return v
    return check


def _choice(*values):
    def check(name, v):
        if v not in values:
            raise ProtocolError("bad_argument", "%s must be one of %s" % (name, ", ".join(values)))
        return v
    return check


def _bool(name, v):
    if not isinstance(v, bool):
        raise ProtocolError("bad_argument", "%s must be true or false" % name)
    return v


def _int(lo, hi):
    def check(name, v):
        if not isinstance(v, int) or isinstance(v, bool) or not (lo <= v <= hi):
            raise ProtocolError("bad_argument", "%s out of range" % name)
        return v
    return check


def _identity(name, v):
    if not isinstance(v, dict) or set(v) != {"vendor", "model", "serial", "size_bytes", "transport"}:
        raise ProtocolError("bad_argument", "%s must be a full drive identity" % name)
    for k in ("vendor", "model", "serial", "transport"):
        _str(SERIALISH, 128)(k, v[k])
    _int(0, 1 << 60)("size_bytes", v["size_bytes"])
    return v


PATH = _str(DEV_PATH, 240)
PASSWORD = _secret(1, 128)
NEW_PASSWORD = _secret(14, 128)     # Phase 4 floor; strength estimation happens in the API/UI

# cmd -> {arg: (validator, required)}
SCHEMAS = {
    "ping": {},
    "list_drives": {},
    "events": {"since": (_int(0, 1 << 62), True)},
    "op_status": {"op_id": (_str(OP_ID, 16), True)},
    "op_list": {},
    "take_recovery_key": {"op_id": (_str(OP_ID, 16), True)},
    "encrypt": {"path": (PATH, True), "identity": (_identity, True), "password": (NEW_PASSWORD, True),
                "layout": (_choice("A", "B"), True), "kdf": (_choice("argon2id", "sha512"), False),
                "label": (_str(LABEL, 11), False)},
    "unlock": {"path": (PATH, True), "password": (PASSWORD, True), "readonly": (_bool, False)},
    "lock": {"path": (PATH, True)},
    "eject": {"path": (PATH, True)},
    "verify": {"path": (PATH, True), "password": (PASSWORD, True)},
    "change_password": {"path": (PATH, True), "password": (PASSWORD, True), "new_password": (NEW_PASSWORD, True)},
    "recover": {"path": (PATH, True), "recovery_key": (_secret(32, 64), True), "new_password": (NEW_PASSWORD, True)},
    "repair_header": {"path": (PATH, True), "password": (PASSWORD, True)},
    "header_backups": {"path": (PATH, True)},
    "staging_locations": {},
    "staging_mount": {"path": (PATH, True)},
    "staging_unmount": {"path": (PATH, True)},
    "decrypt_start": {"path": (PATH, True), "identity": (_identity, True), "password": (PASSWORD, True),
                      "staging_dir": (_str(ABS_PATH, 4000), True)},
    "decrypt_confirm": {"op_id": (_str(OP_ID, 16), True), "password": (PASSWORD, True),
                        "confirm": (_choice("DECRYPT"), True)},
    "decrypt_cancel": {"op_id": (_str(OP_ID, 16), True)},
    "decrypt_pending": {},
    "erase": {"path": (PATH, True), "identity": (_identity, True), "method": (_choice("crypto", "wipe"), True),
              "confirm": (_choice("ERASE"), True)},
    "op_cancel": {"op_id": (_str(OP_ID, 16), True)},
    "decrypt_resume": {"journal": (_str(JOURNAL, 4000), True), "path": (PATH, True),
                       "password": (PASSWORD, True)},
}

SECRET_FIELDS = ("password", "new_password", "recovery_key")


def parse_request(line):
    if len(line) > MAX_LINE:
        raise ProtocolError("too_large", "request too large")
    try:
        req = json.loads(line.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProtocolError("bad_json", "request is not valid JSON")
    if not isinstance(req, dict) or set(req) - {"id", "cmd", "args"}:
        raise ProtocolError("bad_request", "malformed request")
    rid = req.get("id", 0)
    if not isinstance(rid, int) or isinstance(rid, bool):
        raise ProtocolError("bad_request", "id must be an integer")
    cmd = req.get("cmd")
    if cmd not in SCHEMAS:
        raise ProtocolError("unknown_command", "unknown command")
    args = req.get("args", {})
    if not isinstance(args, dict):
        raise ProtocolError("bad_request", "args must be an object")
    schema = SCHEMAS[cmd]
    extra = set(args) - set(schema)
    if extra:
        raise ProtocolError("bad_argument", "unexpected argument(s): %s" % ", ".join(sorted(extra)))
    clean = {}
    for name, (check, required) in schema.items():
        if name not in args:
            if required:
                raise ProtocolError("bad_argument", "missing argument: %s" % name)
            continue
        clean[name] = check(name, args[name])
    return rid, cmd, clean


def ok(rid, result):
    return (json.dumps({"id": rid, "ok": True, "result": result}) + "\n").encode("utf-8")


def err(rid, code, message):
    return (json.dumps({"id": rid, "ok": False, "error": {"code": code, "message": message}}) + "\n").encode("utf-8")
