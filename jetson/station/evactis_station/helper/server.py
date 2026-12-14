"""Unix-socket server for evactis-helper.

Access control: the socket file is 0660 root:<group>, AND every connection's
peer credentials (SO_PEERCRED) must belong to an allowed uid. Only the
evactis-api service user (and root, for administration) can issue commands.
"""

import argparse
import grp
import logging
import os
import pwd
import socket
import socketserver
import struct
import sys
import threading

from . import protocol
from .protocol import ProtocolError
from .service import Config, HelperService

log = logging.getLogger("evactis.helper")


def peer_uid(sock):
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server
        uid = peer_uid(self.request)
        if uid not in srv.allowed_uids:
            log.warning("rejected connection from uid %d", uid)
            self.wfile.write(protocol.err(0, "forbidden", "not allowed"))
            return
        while True:
            line = self.rfile.readline(protocol.MAX_LINE + 1)
            if not line:
                return
            rid = 0
            try:
                rid, cmd, args = protocol.parse_request(line)
                result = srv.service.handle(cmd, args)
                self.wfile.write(protocol.ok(rid, result))
            except ProtocolError as e:
                self.wfile.write(protocol.err(rid, e.code, str(e)))
            except Exception as e:   # engine errors: message only, no secrets in them
                log.exception("command failed")
                self.wfile.write(protocol.err(rid, "failed", str(e) or e.__class__.__name__))


class HelperServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, service, allowed_uids, group=None):
        if os.path.exists(path):
            os.unlink(path)
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            os.makedirs(parent, 0o750)
        old = os.umask(0o117)
        try:
            socketserver.UnixStreamServer.__init__(self, path, _Handler)
        finally:
            os.umask(old)
        if group is not None:
            gid = grp.getgrnam(group).gr_gid
            os.chown(path, 0, gid)
            os.chown(parent, 0, gid)
            # Explicit: makedirs() is subject to the daemon's 0077 umask, which
            # would leave the directory 0700 and lock the API group out.
            os.chmod(parent, 0o750)
        os.chmod(path, 0o660)
        self.service = service
        self.allowed_uids = set(allowed_uids)


def main(argv=None):
    p = argparse.ArgumentParser(prog="evactis-helper")
    p.add_argument("--socket", default="/run/evactis/helper.sock")
    p.add_argument("--group", default="evactis")
    p.add_argument("--api-user", default="evactis-api")
    # The desktop account whose unlocked drives these are. The installer writes
    # EVACTIS_OWNER_USER to /etc/evactis/station.env (read by the unit).
    p.add_argument("--owner-user", "--kiosk-user", dest="owner_user",
                   default=os.environ.get("EVACTIS_OWNER_USER") or "evactis-kiosk")
    p.add_argument("--udev-hold-dir", default=os.environ.get("EVACTIS_UDEV_HOLD_DIR", "/run/udev/rules.d"),
                   help="runtime udev rules that keep the desktop away from drives in use ('' disables)")
    p.add_argument("--state-dir", default="/var/lib/evactis")
    p.add_argument("--allow-loop", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if os.geteuid() != 0:
        print("evactis-helper must run as root", file=sys.stderr)
        return 2
    os.umask(0o077)
    allowed = {0}
    try:
        allowed.add(pwd.getpwnam(args.api_user).pw_uid)
    except KeyError:
        log.warning("API user %s does not exist; only root can connect", args.api_user)
    owner = None
    try:
        k = pwd.getpwnam(args.owner_user)
        if k.pw_uid == 0:
            raise KeyError(args.owner_user)
        owner = (k.pw_uid, k.pw_gid)
    except KeyError:
        log.warning("owner user %s does not exist or is root; unlocked drives are root-only", args.owner_user)
    service = HelperService(Config(state_dir=args.state_dir, owner=owner, allow_loop=args.allow_loop,
                                   udev_hold_dir=args.udev_hold_dir or None))
    try:
        grp.getgrnam(args.group)
        group = args.group
    except KeyError:
        group = None
    server = HelperServer(args.socket, service, allowed, group)
    threading.Thread(target=service.run_monitor, name="monitor", daemon=True).start()
    log.info("evactis-helper listening on %s (VeraCrypt %s)", args.socket, service.vc.version)
    try:
        server.serve_forever()
    finally:
        service.stop()
    return 0
