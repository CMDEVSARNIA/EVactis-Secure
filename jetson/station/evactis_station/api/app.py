"""evactis-api: loopback-only HTTP API + kiosk UI (Decision D7: local only).

Defences, in order:
  1. Bound to 127.0.0.1 only (uvicorn --host 127.0.0.1).
  2. Host header must be 127.0.0.1/localhost (defeats DNS rebinding).
  3. State-changing requests need the X-Evactis-CSRF header matching the
     per-process token, and a same-origin Origin header if one is sent.
     A custom header forces a CORS preflight, which this API never approves.
  4. Strict request models; validation errors never echo the submitted input
     (FastAPI's default would echo passwords back).
  5. Runs as an unprivileged user; drive access only via the helper socket.
"""

import hmac
import os
import secrets
import threading
import time

from fastapi import FastAPI, HTTPException, Request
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


class OpReq(Model):
    op_id: str = Field(..., pattern=OPID)


class DecryptResumeReq(Model):
    journal: str = Field(..., max_length=4000)
    path: str = Field(..., pattern=DEV)
    password: str = Password


def _helper_error(e):
    status = {"busy": 409, "refused": 409, "not_found": 404, "bad_argument": 400}.get(e.code, 502)
    return HTTPException(status, detail={"code": e.code, "message": str(e)})


def create_app(helper, db_path, web_dir=None, port=8730, start_event_pump=True):
    app = FastAPI(title="Evactis Station", docs_url=None, redoc_url=None, openapi_url=None)
    store = Store(db_path)
    csrf = secrets.token_urlsafe(32)
    allowed_hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port, "127.0.0.1", "localhost"}
    allowed_origins = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}
    app.state.store = store
    app.state.helper = helper

    # ---------------------------------------------------------------- guards

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in allowed_hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=400)
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if origin is not None and origin not in allowed_origins:
                return JSONResponse({"detail": "forbidden origin"}, status_code=403)
            token = request.headers.get("x-evactis-csrf", "")
            if not hmac.compare_digest(token.encode(), csrf.encode()):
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

    @app.get("/api/session")
    def session():
        ping = call("ping")
        return {"csrf": csrf, "veracrypt": ping.get("veracrypt"), "test_mode": ping.get("test_mode")}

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
    def op(op_id: str):
        OpReq(op_id=op_id)
        return call("op_status", op_id=op_id)

    @app.post("/api/ops/{op_id}/recovery-key")
    def recovery_key(op_id: str):
        OpReq(op_id=op_id)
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
