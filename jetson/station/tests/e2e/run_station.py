"""E2E harness: the real helper server + service, with an image-backed test
drive (offset loop devices stand in for USB partitions). Run as root."""

import argparse
import logging
import os
import signal
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
STATION = os.path.dirname(os.path.dirname(HERE))
ENGINE = os.path.join(os.path.dirname(STATION), "engine")
sys.path[:0] = [STATION, ENGINE, os.path.join(ENGINE, "tests", "integration")]

from imagedisk import LoopDisk                                  # noqa: E402
from evactis_station.helper.server import HelperServer           # noqa: E402
from evactis_station.helper.service import Config, HelperService  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--socket", required=True)
p.add_argument("--state", required=True)
p.add_argument("--api-uid", type=int, required=True)
p.add_argument("--group", required=True)
p.add_argument("--image", required=True)
a = p.parse_args()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # run the cleanup below on kill

with open(a.image, "wb") as f:
    f.truncate(96 << 20)
loop = subprocess.check_output(["losetup", "-f", "--show", a.image]).decode().strip()
print("LOOP=" + loop, flush=True)
cfg = Config(state_dir=os.path.join(a.state, "lib"), media_root=os.path.join(a.state, "media"),
             staging_mount_root=os.path.join(a.state, "staging-mounts"), mount_base=os.path.join(a.state, "ops"),
             allow_loop=True, disk_factory=lambda path: LoopDisk(path))
svc = HelperService(cfg)
srv = HelperServer(a.socket, svc, {0, a.api_uid}, a.group)
threading.Thread(target=svc.run_monitor, daemon=True).start()
try:
    srv.serve_forever()
finally:
    # Only this harness's volumes: never "veracrypt -u" (that would dismount everyone's).
    for line in subprocess.check_output(["losetup", "-j", os.path.realpath(a.image)]).decode().splitlines():
        dev = line.split(":")[0]
        subprocess.call(["veracrypt", "--text", "--non-interactive", "-u", dev],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for info in list(svc.unlocked.values()):
        subprocess.call(["umount", "-l", info["mountpoint"]])
    for line in subprocess.check_output(["losetup", "-j", os.path.realpath(a.image)]).decode().splitlines():
        subprocess.call(["losetup", "-d", line.split(":")[0]])
