"""Serve the real Station UI + API with a demo drive service, for documentation
screenshots. Nothing here touches drives. Usage: demo_station.py <port>"""

import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STATION = os.path.join(HERE, "..", "..", "..", "jetson", "station")
sys.path.insert(0, os.path.abspath(STATION))

import uvicorn                                          # noqa: E402
from evactis_station.api.app import create_app           # noqa: E402

SANDISK = {"path": "/dev/sdb", "kname": "sdb", "vendor": "SanDisk", "model": "Ultra", "serial": "4C531001470915",
           "size_bytes": 32008830976, "transport": "usb", "eligible": True, "blocked_reason": None,
           "busy": False, "unlocked": None, "staging": None, "kind": "evactis_b", "by_id": []}
KINGSTON = {"path": "/dev/sdc", "kname": "sdc", "vendor": "Kingston", "model": "DataTraveler 3.0",
            "serial": "E0D55EA574B9F4C1", "size_bytes": 64023257088, "transport": "usb", "eligible": True,
            "blocked_reason": None, "busy": False, "unlocked": None, "staging": None, "kind": "blank", "by_id": []}


class DemoHelper(object):
    def __init__(self):
        self.polls = 0
        self.kind = "encrypt"

    def call(self, cmd, **a):
        if cmd == "ping":
            return {"veracrypt": "1.26.31", "test_mode": False}
        if cmd == "list_drives":
            return [dict(SANDISK), dict(KINGSTON)]
        if cmd in ("events", "decrypt_pending", "op_list"):
            return []
        if cmd == "staging_locations":
            return [{"path": "/var/lib/evactis/staging", "free_bytes": 41_000_000_000, "local": True}]
        if cmd == "encrypt":
            self.polls, self.kind = 0, "encrypt"
            return {"op_id": "aaaaaaaaaaaaaaaa"}
        if cmd == "header_backups":
            return [{"file": "4C531001470915-20261214T101500Z.vchdr", "created": "20261214T101500Z"}] \
                if a["path"] == SANDISK["path"] else []
        if cmd == "erase":
            self.kind = "erase_" + a["method"]
            return {"op_id": "bbbbbbbbbbbbbbbb"}
        if cmd == "op_status" and self.kind.startswith("erase_"):
            return {"op_id": a["op_id"], "kind": self.kind, "state": "succeeded", "stage": "verifying",
                    "progress": 100.0, "error": None, "recovery_key_available": False,
                    "result": {"method": self.kind[6:], "verified": True, "keys_destroyed": True,
                               "header_backups_deleted": 1, "header_backups_kept_ambiguous": 0}}
        if cmd == "op_status":
            self.polls += 1
            if self.polls < int(os.environ.get("DEMO_RUNNING_POLLS", "4")):
                return {"op_id": a["op_id"], "kind": "encrypt", "state": "running", "stage": "encrypting",
                        "progress": 37.4, "result": None, "error": None, "recovery_key_available": False}
            return {"op_id": a["op_id"], "kind": "encrypt", "state": "succeeded", "stage": "verifying",
                    "progress": 100.0, "result": {"verified": True}, "error": None, "recovery_key_available": True}
        if cmd == "take_recovery_key":
            return {"recovery_key": "7KQ2-M9XD-4HNV-TB3R-WC8P-6YJF-2GSA-QZ5E"}
        return {"op_id": "aaaaaaaaaaaaaaaa"}


DEMO_LAUNCH = "demo-launch-token-not-secret"


if __name__ == "__main__":
    port = int(sys.argv[1])
    db = os.path.join(tempfile.mkdtemp(), "demo.db")
    app = create_app(DemoHelper(), db, os.path.join(os.path.abspath(STATION), "evactis_station", "web"),
                     port=port, start_event_pump=False, launch_token=DEMO_LAUNCH)
    print("open http://127.0.0.1:%d/#launch=%s" % (port, DEMO_LAUNCH), flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
