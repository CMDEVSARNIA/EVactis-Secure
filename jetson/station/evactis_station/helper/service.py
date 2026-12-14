"""evactis-helper service: every drive operation the Station can perform.

Rules:
  * One long operation at a time (encryption and decryption saturate USB anyway).
  * No operation on a drive that is unlocked, busy, or fails the device guard.
  * Destructive operations re-check the drive identity the user confirmed.
  * Secrets are Secret objects, wiped when the operation ends. The recovery
    key is held only until the UI fetches it once (take_recovery_key).
  * Unlocked drives that disappear are cleaned up and reported.
"""

import logging
import os
import subprocess
import threading
import time
import uuid

from evactis_engine import decrypt, devices, engine, erase, fs, layout, recovery
from evactis_engine.disk import BlockDisk
from evactis_engine.secret import Secret
from evactis_engine.veracrypt import KDF_ARGON2ID, KDF_PBKDF2_SHA512, VeraCrypt, VeraCryptError

from .protocol import ProtocolError
from .udevhold import UdevHold

log = logging.getLogger("evactis.helper")

FINAL = ("succeeded", "failed", "cancelled")
DECRYPT_STAGE_WEIGHT = {"PREFLIGHT": 0, "STAGING": 2, "STAGED": 45, "STAGED_VERIFIED": 50,
                        "REFORMATTING": 52, "RESTORING": 55, "VERIFYING": 90, "CLEANUP": 98, "COMPLETE": 100}


class Config(object):
    def __init__(self, state_dir="/var/lib/evactis", media_root="/media/evactis",
                 staging_mount_root="/media/evactis-staging", mount_base="/run/evactis/ops",
                 owner=None, allow_loop=False, veracrypt="veracrypt", disk_factory=None,
                 extra_staging_roots=(), udev_hold_dir=None):
        self.state_dir = state_dir
        self.header_store = os.path.join(state_dir, "headers")
        self.journal_dir = os.path.join(state_dir, "journal")
        self.local_staging = os.path.join(state_dir, "staging")
        self.media_root = media_root
        self.staging_mount_root = staging_mount_root
        self.mount_base = mount_base
        self.owner = owner                  # (uid, gid) of the desktop/kiosk user, for unlocked drives
        self.udev_hold_dir = udev_hold_dir  # /run/udev/rules.d in production; None = no holds
        self.allow_loop = allow_loop        # TEST ONLY
        self.veracrypt = veracrypt
        self.disk_factory = disk_factory or (lambda path: BlockDisk(path, allow_loop=allow_loop))
        self.staging_roots = [self.local_staging, staging_mount_root] + list(extra_staging_roots)


class Operation(object):
    def __init__(self, kind, path):
        self.id = uuid.uuid4().hex[:16]
        self.kind = kind
        self.path = path
        self.state = "running"
        self.stage = "starting"
        self.progress = None
        self.result = None
        self.error = None
        self.started = time.time()
        self.finished = None
        self.recovery_key = None            # Secret, encrypt only, handed out once
        self.journal = None                 # decrypt only
        self.cancel_requested = False       # erase (wipe) only

    def public(self):
        return {"op_id": self.id, "kind": self.kind, "path": self.path, "state": self.state,
                "stage": self.stage, "progress": self.progress, "result": self.result,
                "error": self.error, "started": int(self.started),
                "finished": int(self.finished) if self.finished else None,
                "recovery_key_available": self.recovery_key is not None}


class HelperService(object):
    def __init__(self, config):
        self.cfg = config
        self.vc = VeraCrypt(config.veracrypt)
        self.lock = threading.RLock()
        self.ops = {}
        self.unlocked = {}                  # disk path -> {"target", "mountpoint", "readonly", "since"}
        self.events = []
        self.seq = 0
        self._known = {}
        self._stop = threading.Event()
        for d in (config.state_dir, config.header_store, config.journal_dir, config.local_staging):
            if not os.path.isdir(d):
                os.makedirs(d, 0o700)
        self.udev = UdevHold(config.udev_hold_dir)
        self.udev.release_all()
        self.staging_holds = {}             # staging drive path -> held kname

    # ---------------------------------------------------------------- events

    def emit(self, event_type, **data):
        with self.lock:
            self.seq += 1
            self.events.append({"seq": self.seq, "time": int(time.time()), "type": event_type, "data": data})
            del self.events[:-500]

    # -------------------------------------------------------------- dispatch

    def handle(self, cmd, args):
        secrets = []
        try:
            for f in ("password", "new_password", "recovery_key"):
                if f in args:
                    if f == "recovery_key":
                        args[f] = recovery.normalize_recovery_key(args[f])
                    else:
                        args[f] = Secret(args[f])
                    secrets.append(args[f])
            return getattr(self, "cmd_" + cmd)(**args)
        except (devices.GuardError, recovery.RecoveryError) as e:
            raise ProtocolError("refused", str(e))
        finally:
            # Ops took their own copies; anything left here is wiped now.
            for s in secrets:
                s.wipe()

    # ----------------------------------------------------------- operations

    def _busy_paths(self):
        return set(o.path for o in self.ops.values() if o.state not in FINAL)

    def _start(self, kind, path, fn):
        with self.lock:
            if any(o.state == "running" for o in self.ops.values()):
                raise ProtocolError("busy", "another operation is running; wait for it to finish")
            if path in self._busy_paths():
                raise ProtocolError("busy", "this drive has an unfinished operation")
            if path in self.unlocked and kind not in ("lock",):
                raise ProtocolError("refused", "lock the drive first")
            op = Operation(kind, path)
            self.ops[op.id] = op
        t = threading.Thread(target=self._run, args=(op, fn), name="op-" + op.id)
        t.daemon = True
        t.start()
        log.info("op %s %s started on %s", op.id, kind, path)
        return {"op_id": op.id}

    def _run(self, op, fn):
        held = None
        try:
            held = self.udev.hold(op.path) if op.kind not in ("lock", "eject") else None
            result = fn(op)
            with self.lock:
                if op.state == "running":
                    op.state = "succeeded"
                    op.result = result
        except Exception as e:     # report everything; never claim success
            with self.lock:
                op.state = "cancelled" if getattr(e, "cancelled", False) else "failed"
                op.error = {"message": str(e) or e.__class__.__name__,
                            "recovery": getattr(e, "recovery", "")}
            log.warning("op %s %s failed: %s", op.id, op.kind, e)
        finally:
            try:
                self.udev.release(held)
            except Exception as e:      # noqa: BLE001 - never mask the operation's own result
                log.warning("could not release udev hold for %s: %s", op.path, e)
            with self.lock:
                if op.state in FINAL:
                    op.finished = time.time()
            self.emit("op_" + op.state, op_id=op.id, kind=op.kind, path=op.path)
            log.info("op %s %s -> %s", op.id, op.kind, op.state)

    def _disk(self, path, identity=None, require_safe=True):
        disk = self.cfg.disk_factory(path)
        if require_safe:
            disk.check_safe()
        if identity is not None and not devices.same_identity(identity, disk.identity()):
            raise devices.GuardError("drive identity does not match what was confirmed; re-select the drive")
        return disk

    def _media_root(self):
        """The owner must be able to walk to its mount; the mount itself is umask=077."""
        root = self.cfg.media_root
        os.makedirs(root, 0o755, exist_ok=True)
        os.chmod(root, 0o755)
        return root

    def _owned(self, secret):
        """Copy a Secret for use in a background operation (the dispatcher wipes the original)."""
        return Secret(bytes(secret._buf))

    # ------------------------------------------------------------- commands

    def cmd_ping(self):
        return {"veracrypt": self.vc.version, "test_mode": self.cfg.allow_loop}

    def cmd_events(self, since):
        with self.lock:
            return [e for e in self.events if e["seq"] > since]

    def cmd_op_status(self, op_id):
        op = self.ops.get(op_id)
        if not op:
            raise ProtocolError("not_found", "no such operation")
        return op.public()

    def cmd_op_list(self):
        return [o.public() for o in sorted(self.ops.values(), key=lambda o: o.started)]

    def cmd_take_recovery_key(self, op_id):
        with self.lock:
            op = self.ops.get(op_id)
            if not op or op.recovery_key is None:
                raise ProtocolError("not_found", "no recovery key is waiting for this operation")
            key, op.recovery_key = op.recovery_key, None
        try:
            return {"recovery_key": bytes(key._buf).decode("ascii")}
        finally:
            key.wipe()

    @staticmethod
    def _probe_fstypes(disk):
        """Fill in filesystem types lsblk does not know (no or stale udev data)."""
        for d in disk.walk():
            if not d.fstype and os.path.exists(d.path):
                d.fstype = fs.probe_type(d.path)

    def cmd_list_drives(self):
        disks, protected = devices.collect()
        busy = self._busy_paths()
        out = []
        for d in disks:
            if d.tran != "usb" and not (self.cfg.allow_loop and d.type == "loop" and not _is_vc_aux(d.kname)):
                continue
            self._probe_fstypes(d)
            entry = d.identity()
            smp = os.path.join(self.cfg.staging_mount_root, d.kname)
            entry.update({"kname": d.kname, "by_id": devices.by_id_links(d.kname),
                          "unlocked": self.unlocked.get(d.path), "busy": d.path in busy,
                          "staging": os.path.join(smp, "evactis-staging") if os.path.ismount(smp) else None})
            try:
                devices.check_eligible(d, protected, allow_loop=self.cfg.allow_loop)
                entry["eligible"], entry["blocked_reason"] = True, None
            except devices.GuardError as e:
                entry["eligible"], entry["blocked_reason"] = False, str(e)
            try:
                entry["kind"] = devices.classify(d, layout.read_sector0(d.path))
            except OSError:
                entry["kind"] = "unreadable"
            if entry["unlocked"]:
                entry["kind"] = "evactis_unlocked"
            out.append(entry)
        return out

    def cmd_encrypt(self, path, identity, password, layout, kdf="argon2id", label="EVACTIS"):
        pw = self._owned(password)
        disk = self._disk(path, identity)

        def run(op):
            try:
                target = disk.prepare_volume_target(layout)
                report, rk, backup = recovery.initialize_with_recovery(
                    self.vc, target, pw, layout, KDF_ARGON2ID if kdf == "argon2id" else KDF_PBKDF2_SHA512,
                    self.cfg.header_store, identity, label=label,
                    progress=lambda pct: setattr(op, "progress", round(pct * 0.9, 1)),
                    stage=lambda s: setattr(op, "stage", s))
                op.recovery_key = rk
                op.progress = 100.0
                return {"layout": layout, "kdf": kdf, "header_backup": os.path.basename(backup),
                        "create_seconds": report.get("create_seconds"),
                        "verified": bool(report["verify"]["probe_sha256_match"]),
                        "recovery_proven": report["recovery_proven"]}
            finally:
                pw.wipe()
        return self._start("encrypt", path, run)

    def cmd_unlock(self, path, password, readonly=False):
        pw = self._owned(password)
        disk = self._disk(path)

        def run(op):
            try:
                op.stage = "deriving_key"
                target = disk.volume_target()
                dev = self.vc.open(target, pw, readonly=readonly)
                mp = os.path.join(self._media_root(), os.path.basename(path))
                op.stage = "mounting"
                try:
                    fs.mount(dev, mp, readonly=readonly, owner=self.cfg.owner)
                except Exception:
                    self.vc.close(target)
                    raise
                with self.lock:
                    self.unlocked[path] = {"target": target, "mountpoint": mp, "readonly": readonly,
                                           "since": int(time.time())}
                self.emit("drive_unlocked", path=path)
                return {"mountpoint": mp, "readonly": readonly}
            finally:
                pw.wipe()
        return self._start("unlock", path, run)

    def cmd_lock(self, path):
        with self.lock:
            info = self.unlocked.get(path)
            if not info:
                raise ProtocolError("refused", "drive is not unlocked")
            fs.unmount(info["mountpoint"])
            self.vc.close(info["target"])
            del self.unlocked[path]
        self.emit("drive_locked", path=path)
        return {"locked": True}

    def cmd_eject(self, path):
        if path in self.unlocked or path in self._busy_paths():
            raise ProtocolError("refused", "lock the drive and wait for operations to finish first")
        disks, _ = devices.collect()
        devices.eject(devices.find(disks, path))
        self.emit("drive_ejected", path=path)
        return {"ejected": True}

    def cmd_verify(self, path, password):
        pw = self._owned(password)
        disk = self._disk(path)

        def run(op):
            try:
                op.stage = "verifying"
                r = engine.verify_roundtrip(self.vc, disk.volume_target(), pw)
                return {"verified": r["probe_sha256_match"], "write_mib_s": r.get("write_mib_s"),
                        "read_mib_s": r.get("read_mib_s")}
            finally:
                pw.wipe()
        return self._start("verify", path, run)

    def cmd_change_password(self, path, password, new_password):
        old, new = self._owned(password), self._owned(new_password)
        disk = self._disk(path)

        def run(op):
            try:
                target = disk.volume_target()
                op.stage = "changing"
                self.vc.change_password(target, old, new)
                op.stage = "verifying"
                self.vc.open(target, new, readonly=True)
                self.vc.close(target)
                return {"changed": True}
            finally:
                old.wipe()
                new.wipe()
        return self._start("change_password", path, run)

    def cmd_recover(self, path, recovery_key, new_password):
        rk, new = self._owned(recovery_key), self._owned(new_password)
        disk = self._disk(path)

        def run(op):
            try:
                backups = recovery.find_header_backups(self.cfg.header_store, disk.identity())
                if not backups:
                    raise recovery.RecoveryError("this Station has no header backup for this drive")
                target = disk.volume_target()
                last = None
                for b in backups:
                    op.stage = "restoring:" + os.path.basename(b)
                    try:
                        recovery.recover_access(self.vc, target, b, rk, new)
                        return {"recovered": True, "header_backup": os.path.basename(b)}
                    except VeraCryptError as e:
                        last = e
                raise recovery.RecoveryError("the recovery key did not match any header backup (%s)" % last)
            finally:
                rk.wipe()
                new.wipe()
        return self._start("recover", path, run)

    def cmd_repair_header(self, path, password):
        pw = self._owned(password)
        disk = self._disk(path)

        def run(op):
            try:
                target = disk.volume_target()
                op.stage = "restoring_embedded_backup"
                self.vc.restore_headers_embedded(target, pw)
                self.vc.open(target, pw, readonly=True)
                self.vc.close(target)
                return {"repaired": True}
            finally:
                pw.wipe()
        return self._start("repair_header", path, run)

    def cmd_header_backups(self, path):
        disk = self._disk(path, require_safe=False)
        return [{"file": os.path.basename(b), "created": os.path.basename(b).rsplit("-", 1)[-1][:-6]}
                for b in recovery.find_header_backups(self.cfg.header_store, disk.identity())]

    # ------------------------------------------------------- staging drives

    def cmd_staging_mount(self, path):
        """Mount an ordinary USB drive as a staging location for decryption."""
        if path in self.unlocked or path in self._busy_paths():
            raise ProtocolError("refused", "this drive is in use")
        disks, protected = devices.collect()
        disk = devices.find(disks, path)
        devices.check_eligible(disk, protected, allow_loop=self.cfg.allow_loop)
        self._probe_fstypes(disk)
        candidates = [d for d in disk.walk() if d.fstype]
        if not candidates:
            raise ProtocolError("refused", "this drive has no ordinary filesystem; it cannot be used for staging")
        part = candidates[0]
        mp = os.path.join(self.cfg.staging_mount_root, disk.kname)
        held = self.udev.hold(path)
        try:
            fs.mount_plain(part.path, mp, part.fstype)
        except Exception:
            self.udev.release(held)
            raise
        self.staging_holds[path] = held
        work = os.path.join(mp, "evactis-staging")
        if not os.path.isdir(work):
            os.mkdir(work, 0o700)
        self.emit("staging_mounted", path=path)
        return {"staging_dir": work, "fstype": part.fstype}

    def cmd_staging_unmount(self, path):
        mp = os.path.join(self.cfg.staging_mount_root, os.path.basename(os.path.realpath(path)))
        if not os.path.ismount(mp):
            raise ProtocolError("refused", "this drive is not mounted as a staging drive")
        if any(o.kind == "decrypt" and o.state not in FINAL for o in self.ops.values()):
            raise ProtocolError("refused", "a decryption may still need this staging drive")
        fs.unmount(mp)
        self.udev.release(self.staging_holds.pop(path, None))
        self.emit("staging_unmounted", path=path)
        return {"unmounted": True}

    # ------------------------------------------------------------ decryption

    def _staging_allowed(self, staging_dir):
        real = os.path.realpath(staging_dir)
        return any(real == os.path.realpath(r) or real.startswith(os.path.realpath(r) + os.sep)
                   for r in self.cfg.staging_roots)

    def cmd_staging_locations(self):
        out = []
        cands = [self.cfg.local_staging]
        root = self.cfg.staging_mount_root
        if os.path.isdir(root):
            cands += [os.path.join(root, n, "evactis-staging") for n in sorted(os.listdir(root))
                      if os.path.ismount(os.path.join(root, n))
                      and os.path.isdir(os.path.join(root, n, "evactis-staging"))]
        cands += [r for r in self.cfg.staging_roots[2:] if os.path.isdir(r)]
        for c in cands:
            st = os.statvfs(c)
            out.append({"path": c, "free_bytes": st.f_bavail * st.f_frsize,
                        "local": c == self.cfg.local_staging})
        return out

    def _decrypt_hooks(self, op, total_files_ref):
        def hook(state):
            op.stage = state
            op.progress = DECRYPT_STAGE_WEIGHT.get(state, op.progress)

        def fault(point, n):          # used as a per-file progress callback
            total = max(total_files_ref[0], 1)
            if point == "stage_file":
                op.progress = round(2 + 43.0 * n / total, 1)
            elif point == "restore_file":
                op.progress = round(55 + 35.0 * n / total, 1)
        return hook, fault

    def _run_decrypt(self, op, job, total_ref):
        total_ref[0] = job.j.data.get("files") or 0
        try:
            state = job.run()
        except decrypt.DecryptError as e:
            e.recovery = e.recovery or job.recovery_advice()
            raise
        if state == "STAGED_VERIFIED":
            with self.lock:
                op.state = "awaiting_confirmation"
                op.stage = state
                op.result = {"files": job.j.data["files"], "dirs": job.j.data["dirs"],
                             "bytes": job.j.data["bytes"], "journal": job.j.path}
            return None
        return {"decrypted": True, "restored": job.j.data.get("restored")}

    def cmd_decrypt_start(self, path, identity, password, staging_dir):
        if not self._staging_allowed(staging_dir):
            raise ProtocolError("refused", "staging location is not an approved staging location")
        pw = self._owned(password)
        disk = self._disk(path, identity)

        def run(op):
            total = [0]
            hook, fault = self._decrypt_hooks(op, total)
            try:
                job = decrypt.DecryptJob.start(self.vc, disk, self.cfg.journal_dir, staging_dir, pw,
                                               mount_base=self.cfg.mount_base,
                                               confirm=lambda s: False, hook=hook, fault=fault)
                op.journal = job.j.path
                # preflight fills in the file count; refresh before copying starts
                orig_hook = job.hook

                def hook2(state):
                    total[0] = job.j.data.get("files") or total[0]
                    orig_hook(state)
                job.hook = hook2
                return self._run_decrypt(op, job, total)
            finally:
                pw.wipe()
        return self._start("decrypt", path, run)

    def _continue_decrypt(self, op_or_none, path, journal, password, confirmed):
        pw = self._owned(password)
        disk = self._disk(path, require_safe=False)

        def run(op):
            total = [0]
            hook, fault = self._decrypt_hooks(op, total)
            op.journal = journal
            try:
                job = decrypt.DecryptJob.resume(self.vc, disk, journal, pw,
                                                confirm=lambda s: confirmed, hook=hook, fault=fault)
                return self._run_decrypt(op, job, total)
            finally:
                pw.wipe()

        if op_or_none is None:
            return self._start("decrypt", path, run)
        op = op_or_none
        with self.lock:
            if any(o.state == "running" for o in self.ops.values()):
                raise ProtocolError("busy", "another operation is running")
            op.state, op.stage = "running", "confirmed"
        t = threading.Thread(target=self._run, args=(op, run))
        t.daemon = True
        t.start()
        return {"op_id": op.id}

    def cmd_decrypt_confirm(self, op_id, password, confirm):
        op = self.ops.get(op_id)
        if not op or op.kind != "decrypt" or op.state != "awaiting_confirmation":
            raise ProtocolError("refused", "no decryption is waiting for confirmation")
        return self._continue_decrypt(op, op.path, op.journal, password, confirmed=(confirm == "DECRYPT"))

    def cmd_decrypt_cancel(self, op_id):
        with self.lock:
            op = self.ops.get(op_id)
            if not op or op.kind != "decrypt" or op.state != "awaiting_confirmation":
                raise ProtocolError("refused", "only a decryption waiting for confirmation can be cancelled")
            j = decrypt.Journal.load(op.journal)
            if j.state != "STAGED_VERIFIED":
                raise ProtocolError("refused", "past the point of no return; it can only be resumed")
            decrypt.destroy_container(j.data["container"])
            os.unlink(op.journal)
            op.state, op.finished = "cancelled", time.time()
        self.emit("op_cancelled", op_id=op_id, path=op.path)
        return {"cancelled": True, "drive_unchanged": True}

    # ----------------------------------------------------------------- erasing

    ERASABLE_BY_KEY = ("evactis_b", "evactis_a?")

    def cmd_erase(self, path, identity, method, confirm):
        """Crypto-erase (EVACTIS drives) or full wipe (any drive). DESTRUCTIVE.

        The Station's header backups for the drive are deleted as soon as the
        keys are verifiably gone, so the recovery key cannot bring it back.
        """
        if confirm != "ERASE":
            raise ProtocolError("not_confirmed", "type ERASE to confirm")
        disk = self._disk(path, identity)
        disks, _ = devices.collect()
        kind = devices.classify(devices.find(disks, disk.path), layout.read_sector0(disk.path))
        if method == "crypto" and kind not in self.ERASABLE_BY_KEY:
            raise ProtocolError("refused", "this drive is not encrypted, so there is no key to destroy; "
                                           "use Wipe drive instead")
        target = disk.path

        def run(op):
            backups = {}

            def after_keys():
                backups.update(erase.delete_header_backups(self.cfg.header_store, identity))
                # Kept even if a wipe is stopped or fails later: the keys are already gone.
                op.result = {"method": method, "keys_destroyed": True,
                             "header_backups_deleted": backups.get("deleted", 0),
                             "header_backups_kept_ambiguous": backups.get("kept_ambiguous", 0)}

            def stage(s):
                op.stage = s
            if method == "crypto":
                report = erase.crypto_erase(target, stage=stage)
                after_keys()
            else:
                report = erase.full_wipe(target, stage=stage, after_keys=after_keys,
                                         progress=lambda pct: setattr(op, "progress", round(pct, 1)),
                                         cancelled=lambda: op.cancel_requested)
            op.progress = 100.0
            self.emit("drive_erased", path=path, method=method)
            return {"method": method, "kind_before": kind, "verified": report["verified"],
                    "size_bytes": report["size_bytes"], "bytes_overwritten": report["bytes_overwritten"],
                    "write_mb_per_s": report.get("write_mb_per_s"),
                    "header_backups_deleted": backups.get("deleted", 0),
                    "header_backups_kept_ambiguous": backups.get("kept_ambiguous", 0)}
        return self._start("erase_" + method, path, run)

    def cmd_op_cancel(self, op_id):
        """Stop a running wipe. The keys are destroyed first, so a stopped wipe is still crypto-erased."""
        with self.lock:
            op = self.ops.get(op_id)
            if not op or op.kind != "erase_wipe" or op.state != "running":
                raise ProtocolError("refused", "only a running wipe can be stopped")
            op.cancel_requested = True
        return {"stopping": True}

    def cmd_decrypt_pending(self):
        """Unfinished decryptions that need the user: not ones this helper is
        running or holding at the confirmation gate right now."""
        active = set(os.path.realpath(o.journal) for o in self.ops.values()
                     if o.journal and o.state not in FINAL)
        return [{"journal": j.path, "state": j.state, "error": j.data.get("error"),
                 "identity": j.data.get("identity"), "staging": j.data.get("container")}
                for j in decrypt.find_unfinished(self.cfg.journal_dir)
                if os.path.realpath(j.path) not in active]

    def cmd_decrypt_resume(self, journal, path, password):
        real = os.path.realpath(journal)
        if os.path.dirname(real) != os.path.realpath(self.cfg.journal_dir) or not os.path.isfile(real):
            raise ProtocolError("refused", "unknown decryption journal")
        return self._continue_decrypt(None, path, real, password, confirmed=False)

    # ---------------------------------------------------------------- monitor

    def poll_once(self):
        """Detect plugged/unplugged drives; clean up unlocked drives that vanished."""
        try:
            disks, _ = devices.collect()
        except Exception as e:
            log.warning("drive scan failed: %s", e)
            return
        present = {}
        for d in disks:
            if d.tran == "usb" or (self.cfg.allow_loop and d.type == "loop" and not _is_vc_aux(d.kname)):
                present[d.path] = d.serial
        for p in set(present) - set(self._known):
            self.emit("drive_added", path=p)
        for p in set(self._known) - set(present):
            self.emit("drive_removed", path=p)
        self._known = present
        with self.lock:
            gone = [p for p in self.unlocked if p not in present]
            for p in gone:
                info = self.unlocked.pop(p)
                subprocess.call(["umount", "-l", info["mountpoint"]],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                subprocess.call([self.cfg.veracrypt, "--text", "--non-interactive", "--force",
                                 "--unmount", info["target"]],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                log.warning("unlocked drive %s was removed without locking; cleaned up", p)
                self.emit("unexpected_removal", path=p)

    def run_monitor(self, interval=2.0):
        while not self._stop.wait(interval):
            self.poll_once()

    def stop(self):
        self._stop.set()


def _is_vc_aux(kname):
    """Test mode only: loop devices that are not stand-ins for whole drives
    (VeraCrypt's own FUSE loops, and offset loops standing in for partitions)."""
    try:
        with open("/sys/block/%s/loop/backing_file" % kname) as f:
            if ".veracrypt_aux" in f.read():
                return True
        with open("/sys/block/%s/loop/offset" % kname) as f:
            return f.read().strip() not in ("", "0")
    except IOError:
        return False
