"""evactis-api: loopback-only HTTP API + Station UI (Decision D7: local only).

Defences, in order:
  1. Bound to 127.0.0.1 only (uvicorn --host 127.0.0.1).
  2. Host header must be 127.0.0.1/localhost (defeats DNS rebinding).
  3. Login: the Jetson may be a shared desktop, so every /api call needs a
     session. A session is obtained with the per-start LAUNCH TOKEN, which is
     written to a file only members of the evactis-users group can read; the
     Station launcher passes it to the window once. Session cookie: HttpOnly,
     SameSite=Strict. Other local accounts cannot read the token.
  4. State-changing requests need the X-Evactis-CSRF header matching the
     session's token, and a same-origin Origin header if one is sent.
     A custom header forces a CORS preflight, which this API never approves.
  4. Strict request models; validation errors never echo the submitted input
     (FastAPI's default would echo passwords back).
  5. Runs as an unprivileged user; drive access only via the helper socket.
"""

import hmac
import os
import secrets
import stat
import threading
import time

from fastapi import FastAPI, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from ..helperclient import HelperError
from . import policy
from .store import Store

DEV = r"^/dev/(sd[a-z]{1,3}|loop[0-9]{1,3}|disk/by-id/usb-[A-Za-z0-9_.:\-]{1,200})$"
OPID = r"^[0-9a-f]{16}$"
Password = Field(..., min_length=1, max_length=128)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class Identity(Model):
    vendor: str = Field(..., max_length=128)
    model: str = Field(..., max_length=128)
    serial: str = Field(..., max_length=128)
    size_bytes: int = Field(..., ge=0)
    transport: str = Field(..., max_length=16)


class PathReq(Model):
    path: str = Field(..., pattern=DEV)


class EncryptReq(Model):
    path: str = Field(..., pattern=DEV)
    identity: Identity
    password: str = Password
    password_confirm: str = Password
    layout: str = Field("B", pattern=r"^[AB]$")
    kdf: str = Field("argon2id", pattern=r"^(argon2id|sha512)$")
    label: str = Field("EVACTIS", pattern=r"^[A-Za-z0-9 _\-]{1,11}$")


class UnlockReq(Model):
    path: str = Field(..., pattern=DEV)
    password: str = Password
    readonly: bool = False


class PasswordReq(Model):
    path: str = Field(..., pattern=DEV)
    password: str = Password


class ChangePasswordReq(Model):
    path: str = Field(..., pattern=DEV)
    password: str = Password
    new_password: str = Password
    new_password_confirm: str = Password


class RecoverReq(Model):
    path: str = Field(..., pattern=DEV)
    recovery_key: str = Field(..., min_length=32, max_length=64)
    new_password: str = Password
    new_password_confirm: str = Password


class DecryptStartReq(Model):
    path: str = Field(..., pattern=DEV)
    identity: Identity
    password: str = Password
    staging_dir: str = Field(..., min_length=1, max_length=4000)


class DecryptConfirmReq(Model):
    op_id: str = Field(..., pattern=OPID)
    password: str = Password
    confirm: str = Field(..., max_length=16)


class EraseReq(Model):
    path: str = Field(..., pattern=DEV)
    identity: Identity
    method: str = Field(..., pattern=r"^(crypto|wipe)$")
    confirm: str = Field(..., max_length=16)


class LoginReq(Model):
    token: str = Field(..., min_length=16, max_length=128)


class OpReq(Model):
    op_id: str = Field(..., pattern=OPID)


class DecryptResumeReq(Model):
    journal: str = Field(..., max_length=4000)
    path: str = Field(..., pattern=DEV)
    password: str = Password


def _helper_error(e):
    status = {"busy": 409, "refused": 409, "not_found": 404, "bad_argument": 400}.get(e.code, 502)
    return HTTPException(status, detail={"code": e.code, "message": str(e)})


SESSION_COOKIE = "evx_session"
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 16


def write_launch_token(path, token):
    """Write the token readable by owner and group only (group = evactis-users)."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    try:
        os.write(fd, token.encode("ascii"))
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def create_app(helper, db_path, web_dir=None, port=8730, start_event_pump=True,
               launch_token=None, token_file=None):
    app = FastAPI(title="Evactis Station", docs_url=None, redoc_url=None, openapi_url=None)
    store = Store(db_path)
    launch_token = launch_token or secrets.token_urlsafe(32)
    if token_file:
        write_launch_token(token_file, launch_token)
    sessions = {}                       # session id -> (csrf token, expiry)
    allowed_hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port, "127.0.0.1", "localhost"}
    allowed_origins = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}
    app.state.store = store
    app.state.helper = helper

    # ---------------------------------------------------------------- guards

    def current_session(request):
        sid = request.cookies.get(SESSION_COOKIE, "")
        entry = sessions.get(sid)
        if entry is None or entry[1] < time.time():
            sessions.pop(sid, None)
            return None
        return entry

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in allowed_hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=400)
        path = request.url.path
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if origin is not None and origin not in allowed_origins:
                return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        if path.startswith("/api/") and path != "/api/login":
            entry = current_session(request)
            if entry is None:
                return JSONResponse({"detail": {"code": "not_signed_in",
                                                "message": "Open EVACTIS Secure Station from the applications menu."}},
                                    status_code=401)
            if request.method not in ("GET", "HEAD"):
                token = request.headers.get("x-evactis-csrf", "")
                if not hmac.compare_digest(token.encode(), entry[0].encode()):
                    return JSONResponse({"detail": "missing or invalid CSRF token"}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Field names and reasons only. Never the submitted values.
        fields = sorted(set(".".join(str(p) for p in e.get("loc", ())[1:]) for e in exc.errors()))
        return JSONResponse({"detail": {"code": "invalid_input", "fields": fields}}, status_code=422)

    def call(cmd, _audit=None, **args):
        """_audit = (action, drive path, drive serial) to record in the audit log."""
        try:
            res = helper.call(cmd, **args)
        except HelperError as e:
            if _audit:
                store.audit(_audit[0], "refused", _audit[1], _audit[2], error=str(e))
            raise _helper_error(e)
        except OSError:
            # Socket missing, refused or permission denied: say so plainly.
            raise HTTPException(503, detail={"code": "helper_unavailable",
                                             "message": "The Evactis drive service is not reachable."})
        if _audit:
            store.audit(_audit[0], "requested", _audit[1], _audit[2], op_id=(res or {}).get("op_id"))
        return res

    def require_policy(pw, confirm):
        probs = policy.problems(pw, confirm)
        if probs:
            raise HTTPException(400, detail={"code": "weak_password", "problems": probs})

    # ---------------------------------------------------------------- routes

    @app.post("/api/login")
    def login(r: LoginReq):
        if not hmac.compare_digest(r.token.encode(), launch_token.encode()):
            store.audit("login", "refused")
            raise HTTPException(401, detail={"code": "bad_token", "message": "This Station window is out of date. Open it again from the applications menu."})
        now = time.time()
        for old in [k for k, v in sessions.items() if v[1] < now]:
            del sessions[old]
        while len(sessions) >= MAX_SESSIONS:          # oldest window is signed out
            del sessions[min(sessions, key=lambda k: sessions[k][1])]
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        sessions[sid] = (csrf, now + SESSION_SECONDS)
        store.audit("login", "ok")
        resp = JSONResponse({"csrf": csrf})
        resp.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="strict", max_age=SESSION_SECONDS, path="/")
        return resp

    @app.get("/api/session")
    def session(request: Request):
        ping = call("ping")
        return {"csrf": current_session(request)[0], "veracrypt": ping.get("veracrypt"),
                "test_mode": ping.get("test_mode")}

    @app.get("/api/drives")
    def drives():
        out = call("list_drives")
        for d in out:
            store.seen_drive(d)
            d["known"] = store.known_drive(d["serial"]) if d.get("serial") else None
        return out

    @app.post("/api/drives/encrypt")
    def encrypt(r: EncryptReq):
        require_policy(r.password, r.password_confirm)
        return call("encrypt", ("encrypt", r.path, r.identity.serial), path=r.path,
                    identity=r.identity.model_dump(), password=r.password, layout=r.layout,
                    kdf=r.kdf, label=r.label)

    @app.post("/api/drives/unlock")
    def unlock(r: UnlockReq):
        return call("unlock", ("unlock", r.path, None), path=r.path, password=r.password, readonly=r.readonly)

    @app.post("/api/drives/lock")
    def lock(r: PathReq):
        res = call("lock", path=r.path)
        store.audit("lock", "succeeded", r.path)
        return res

    @app.post("/api/drives/eject")
    def eject(r: PathReq):
        res = call("eject", path=r.path)
        store.audit("eject", "succeeded", r.path)
        return res

    @app.post("/api/drives/verify")
    def verify(r: PasswordReq):
        return call("verify", ("verify", r.path, None), path=r.path, password=r.password)

    @app.post("/api/drives/change-password")
    def change_password(r: ChangePasswordReq):
        require_policy(r.new_password, r.new_password_confirm)
        return call("change_password", ("change_password", r.path, None), path=r.path,
                    password=r.password, new_password=r.new_password)

    @app.post("/api/drives/recover")
    def recover(r: RecoverReq):
        require_policy(r.new_password, r.new_password_confirm)
        return call("recover", ("recover", r.path, None), path=r.path, recovery_key=r.recovery_key,
                    new_password=r.new_password)

    @app.post("/api/drives/repair-header")
    def repair_header(r: PasswordReq):
        return call("repair_header", ("repair_header", r.path, None), path=r.path, password=r.password)

    @app.get("/api/drives/header-backups")
    def header_backups(path: str):
        PathReq(path=path)
        return call("header_backups", path=path)

    @app.get("/api/staging")
    def staging():
        return call("staging_locations")

    @app.post("/api/staging/mount")
    def staging_mount(r: PathReq):
        res = call("staging_mount", path=r.path)
        store.audit("staging_mount", "succeeded", r.path)
        return res

    @app.post("/api/staging/unmount")
    def staging_unmount(r: PathReq):
        res = call("staging_unmount", path=r.path)
        store.audit("staging_unmount", "succeeded", r.path)
        return res

    @app.post("/api/decrypt/start")
    def decrypt_start(r: DecryptStartReq):
        return call("decrypt_start", ("decrypt", r.path, r.identity.serial), path=r.path,
                    identity=r.identity.model_dump(), password=r.password, staging_dir=r.staging_dir)

    @app.post("/api/decrypt/confirm")
    def decrypt_confirm(r: DecryptConfirmReq):
        if r.confirm != "DECRYPT":
            raise HTTPException(400, detail={"code": "not_confirmed", "message": "type DECRYPT to confirm"})
        return call("decrypt_confirm", ("decrypt_confirm", None, None), op_id=r.op_id,
                    password=r.password, confirm="DECRYPT")

    @app.post("/api/decrypt/cancel")
    def decrypt_cancel(r: OpReq):
        res = call("decrypt_cancel", op_id=r.op_id)
        store.audit("decrypt_cancel", "succeeded", op_id=r.op_id)
        return res

    @app.post("/api/drives/erase")
    def erase_drive(r: EraseReq):
        if r.confirm != "ERASE":
            raise HTTPException(400, detail={"code": "not_confirmed", "message": "type ERASE to confirm"})
        return call("erase", ("erase_" + r.method, r.path, r.identity.serial), path=r.path,
                    identity=r.identity.model_dump(), method=r.method, confirm="ERASE")

    @app.post("/api/ops/{op_id}/cancel")
    def op_cancel(op_id: str = Path(..., pattern=OPID)):
        res = call("op_cancel", op_id=op_id)
        store.audit("wipe_stop", "requested", op_id=op_id)
        return res

    @app.get("/api/decrypt/pending")
    def decrypt_pending():
        return call("decrypt_pending")

    @app.post("/api/decrypt/resume")
    def decrypt_resume(r: DecryptResumeReq):
        return call("decrypt_resume", ("decrypt_resume", r.path, None), journal=r.journal, path=r.path,
                    password=r.password)

    @app.get("/api/ops")
    def ops():
        return call("op_list")

    @app.get("/api/ops/{op_id}")
    def op(op_id: str = Path(..., pattern=OPID)):
        return call("op_status", op_id=op_id)

    @app.post("/api/ops/{op_id}/recovery-key")
    def recovery_key(op_id: str = Path(..., pattern=OPID)):
        res = call("take_recovery_key", op_id=op_id)
        store.audit("recovery_key_shown", "succeeded", op_id=op_id)
        return res

    @app.get("/api/events")
    def events(since: int = 0):
        return call("events", since=max(0, since))

    @app.get("/api/history")
    def history(limit: int = 200):
        return store.history(min(max(limit, 1), 1000))

    # ---------------------------------------------------- event pump -> audit

    def pump():
        since = int(store.get_meta("event_seq", 0))
        while True:
            try:
                for e in helper.call("events", since=since):
                    since = e["seq"]
                    d = e["data"]
                    if e["type"].startswith("op_"):
                        outcome = e["type"][3:]
                        store.audit(d.get("kind", "op"), outcome, d.get("path"), op_id=d.get("op_id"))
                        if d.get("kind") == "encrypt" and outcome == "succeeded":
                            st = helper.call("op_status", op_id=d["op_id"])
                            lay = (st.get("result") or {}).get("layout")
                            for drv in helper.call("list_drives"):
                                if drv["path"] == d.get("path"):
                                    store.mark_encrypted(drv.get("serial"), lay)
                        if (d.get("kind") or "").startswith("erase_") and outcome in ("succeeded", "cancelled"):
                            st = helper.call("op_status", op_id=d["op_id"])
                            res = st.get("result") or {}
                            store.audit("header_backups_deleted", "succeeded", d.get("path"),
                                        header_backups_deleted=res.get("header_backups_deleted"),
                                        header_backups_kept_ambiguous=res.get("header_backups_kept_ambiguous"))
                            for drv in helper.call("list_drives"):
                                if drv["path"] == d.get("path"):
                                    store.mark_erased(drv.get("serial"))
                    else:
                        store.audit(e["type"], "observed", d.get("path"))
                    store.set_meta("event_seq", since)
            except Exception:
                pass
            time.sleep(2)

    if start_event_pump:
        threading.Thread(target=pump, name="event-pump", daemon=True).start()

    if web_dir and os.path.isdir(web_dir):
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app
