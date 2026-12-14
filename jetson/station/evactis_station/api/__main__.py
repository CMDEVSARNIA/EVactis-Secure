import argparse
import os
import sys

import uvicorn

from ..helperclient import HelperClient
from .app import create_app


def main(argv=None):
    p = argparse.ArgumentParser(prog="evactis-api")
    p.add_argument("--port", type=int, default=8730)
    p.add_argument("--helper-socket", default="/run/evactis/helper.sock")
    p.add_argument("--db", default="/var/lib/evactis-api/station.db")
    p.add_argument("--token-file", default="/run/evactis-api/launch-token",
                   help="where the per-start launch token is written (0640, group evactis-users)")
    p.add_argument("--web", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web"))
    args = p.parse_args(argv)
    if os.geteuid() == 0:
        print("evactis-api must not run as root", file=sys.stderr)
        return 2
    app = create_app(HelperClient(args.helper_socket), args.db, args.web, port=args.port,
                     token_file=args.token_file)
    # Loopback only (Decision D7). No proxy headers, no access log of bodies.
    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False, server_header=False,
                access_log=True, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
