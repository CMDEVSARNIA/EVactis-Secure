"""SQLite store for NON-SENSITIVE metadata: audit log and known drives.

Never stored: passwords, recovery keys, file names, file hashes.
"""

import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      INTEGER NOT NULL,
    action  TEXT NOT NULL,
    outcome TEXT NOT NULL,
    path    TEXT,
    serial  TEXT,
    detail  TEXT
);
CREATE TABLE IF NOT EXISTS drives (
    serial      TEXT PRIMARY KEY,
    vendor      TEXT, model TEXT, size_bytes INTEGER,
    first_seen  INTEGER, last_seen INTEGER, last_kind TEXT,
    encrypted_at INTEGER, layout TEXT
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""

ALLOWED_DETAIL_KEYS = {"op_id", "layout", "kdf", "state", "stage", "error", "files", "dirs", "bytes",
                       "mountpoint", "readonly", "verified", "type", "kind", "header_backup",
                       "method", "header_backups_deleted", "header_backups_kept_ambiguous"}


class Store(object):
    def __init__(self, path):
        self._lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def audit(self, action, outcome, path=None, serial=None, **detail):
        clean = {k: v for k, v in detail.items() if k in ALLOWED_DETAIL_KEYS}
        with self._lock:
            self.db.execute("INSERT INTO audit (ts, action, outcome, path, serial, detail) VALUES (?,?,?,?,?,?)",
                            (int(time.time()), action, outcome, path, serial,
                             json.dumps(clean, sort_keys=True) if clean else None))

    def history(self, limit=200):
        with self._lock:
            rows = self.db.execute("SELECT id, ts, action, outcome, path, serial, detail FROM audit "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r[0], "ts": r[1], "action": r[2], "outcome": r[3], "path": r[4], "serial": r[5],
                 "detail": json.loads(r[6]) if r[6] else {}} for r in rows]

    def seen_drive(self, d):
        if not d.get("serial"):
            return
        now = int(time.time())
        with self._lock:
            # No UPSERT: Ubuntu 18.04 ships SQLite 3.22 (UPSERT needs 3.24).
            self.db.execute(
                "INSERT OR IGNORE INTO drives (serial, vendor, model, size_bytes, first_seen, last_seen, last_kind) "
                "VALUES (?,?,?,?,?,?,?)",
                (d["serial"], d.get("vendor"), d.get("model"), d.get("size_bytes"), now, now, d.get("kind")))
            self.db.execute("UPDATE drives SET last_seen=?, last_kind=? WHERE serial=?",
                            (now, d.get("kind"), d["serial"]))

    def mark_encrypted(self, serial, layout):
        if not serial:
            return
        with self._lock:
            self.db.execute("UPDATE drives SET encrypted_at=?, layout=? WHERE serial=?",
                            (int(time.time()), layout, serial))

    def mark_erased(self, serial):
        if not serial:
            return
        with self._lock:
            self.db.execute("UPDATE drives SET encrypted_at=NULL, layout=NULL WHERE serial=?", (serial,))

    def known_drive(self, serial):
        with self._lock:
            r = self.db.execute("SELECT serial, encrypted_at, layout, first_seen FROM drives WHERE serial=?",
                                (serial,)).fetchone()
        return {"serial": r[0], "encrypted_at": r[1], "layout": r[2], "first_seen": r[3]} if r else None

    def get_meta(self, k, default=None):
        with self._lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_meta(self, k, v):
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?,?)", (k, str(v)))
