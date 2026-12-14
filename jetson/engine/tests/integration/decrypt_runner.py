"""Child process for crash tests: runs a decryption and SIGKILLs itself at a
chosen fault point, like a power cut. Usage:
    decrypt_runner.py <params.json>   (password on stdin)
"""

import json
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from evactis_engine.decrypt import DecryptJob          # noqa: E402
from evactis_engine.secret import Secret               # noqa: E402
from evactis_engine.veracrypt import VeraCrypt         # noqa: E402
from imagedisk import ImageDisk                     # noqa: E402


def main():
    params = json.load(open(sys.argv[1]))
    password = Secret(sys.stdin.readline().rstrip("\n"))
    kill_point, kill_n, kill_state = params.get("kill_point"), params.get("kill_n", 1), params.get("kill_state")

    def die():
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGKILL)

    def fault(point, n):
        if point == kill_point and n >= kill_n:
            die()

    def hook(state):
        if state == kill_state:
            die()

    disk = ImageDisk(params["image"])
    vc = VeraCrypt()
    if params.get("journal"):
        job = DecryptJob.resume(vc, disk, params["journal"], password,
                                confirm=lambda s: True, hook=hook, fault=fault)
    else:
        job = DecryptJob.start(vc, disk, params["journal_dir"], params["staging_dir"], password,
                               mount_base=params["mount_base"], confirm=lambda s: True,
                               hook=hook, fault=fault)
    print(job.j.path)
    sys.stdout.flush()
    job.run()
    disk.close()
    print("COMPLETE")


if __name__ == "__main__":
    main()
