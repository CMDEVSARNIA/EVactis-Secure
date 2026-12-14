"""Recovery credentials (Decision D8).

At initialisation:
  1. A random RECOVERY KEY (160 bits) is generated.
  2. The volume is created with the recovery key as its password.
  3. A header backup is taken; it is therefore protected by the recovery key.
  4. The password is changed to the user's password.
  5. Recovery is PROVEN once: the backup is restored (recovery key works),
     then the user's password is set again and verified.
The recovery key is returned to the caller to show ONCE; it is never stored.
The header backup is kept on the Station (useless without the key).

Recovery later: restore the backup with the recovery key, set a new password.
Consequence (documented in SECURITY.md): recovery key + header backup open
the drive until it is re-keyed.
"""

import json
import os
import re
import time

from . import engine
from .secret import Secret

# Crockford base32: no I, L, O, U (avoids confusion when read from paper).
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
GROUPS, GROUP_LEN = 8, 4           # 32 symbols x 5 bits = 160 bits


class RecoveryError(Exception):
    pass


def generate_recovery_key():
    raw = bytearray(os.urandom(20))
    bits = int.from_bytes(bytes(raw), "big")
    for i in range(len(raw)):
        raw[i] = 0
    symbols = []
    for _ in range(GROUPS * GROUP_LEN):
        symbols.append(ALPHABET[bits & 31])
        bits >>= 5
    text = "-".join("".join(symbols[i:i + GROUP_LEN]) for i in range(0, len(symbols), GROUP_LEN))
    return Secret(text)


def normalize_recovery_key(typed):
    """Accept what a person types: any case, spaces/dashes anywhere, O/I/L look-alikes."""
    s = re.sub(r"[\s\-]", "", typed.upper())
    s = s.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(s) != GROUPS * GROUP_LEN or any(c not in ALPHABET for c in s):
        raise RecoveryError("that is not a valid recovery key (expected %d groups of %d characters)"
                            % (GROUPS, GROUP_LEN))
    return Secret("-".join(s[i:i + GROUP_LEN] for i in range(0, len(s), GROUP_LEN)))


def _safe_name(identity):
    base = identity.get("serial") or "noserial-%d" % identity.get("size_bytes", 0)
    return re.sub(r"[^A-Za-z0-9_.-]", "_", base)[:64]


def initialize_with_recovery(vc, target, password, chosen_layout, kdf, header_store,
                             identity, label="EVACTIS", progress=None, stage=None):
    """Create an Evactis volume with a proven recovery path. DESTRUCTIVE.

    Returns (report, recovery_key: Secret, header_backup_path).
    `stage(name)` is called as each step starts (for UI progress text).
    """
    stage = stage or (lambda name: None)
    if not os.path.isdir(header_store):
        os.makedirs(header_store, 0o700)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = os.path.join(header_store, "%s-%s.vchdr" % (_safe_name(identity), stamp))

    rk = generate_recovery_key()
    try:
        stage("encrypting")
        report = engine.initialize(vc, target, rk, chosen_layout, kdf, label=label, progress=progress)
        stage("backing_up_header")
        vc.backup_headers(target, rk, backup)
        stage("setting_password")
        vc.change_password(target, rk, password)
        stage("proving_recovery")
        vc.restore_headers_external(target, backup, rk)
        vc.open(target, rk, readonly=True)
        vc.close(target)
        vc.change_password(target, rk, password)
        stage("verifying")
        report["verify"] = engine.verify_roundtrip(vc, target, password)
    except Exception:
        rk.wipe()
        raise
    meta = {"identity": identity, "created_utc": stamp, "layout": chosen_layout, "kdf": kdf,
            "veracrypt": vc.version, "header_backup": os.path.basename(backup)}
    _write_json(backup + ".json", meta)
    report["recovery_proven"] = True
    report["header_backup"] = backup
    return report, rk, backup


def recover_access(vc, target, header_backup, recovery_key, new_password):
    """Restore the recovery-key header, then set and verify a new password."""
    if not os.path.isfile(header_backup):
        raise RecoveryError("no header backup found for this drive on this Station")
    vc.restore_headers_external(target, header_backup, recovery_key)
    vc.change_password(target, recovery_key, new_password)
    vc.open(target, new_password, readonly=True)
    vc.close(target)


def find_header_backups(header_store, identity):
    """Header backups for this drive, newest first."""
    if not os.path.isdir(header_store):
        return []
    prefix = _safe_name(identity) + "-"
    out = [os.path.join(header_store, n) for n in os.listdir(header_store)
           if n.startswith(prefix) and n.endswith(".vchdr")]
    return sorted(out, reverse=True)


def _write_json(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
