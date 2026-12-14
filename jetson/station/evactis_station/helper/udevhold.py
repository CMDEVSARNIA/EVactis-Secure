"""Keep the desktop's automounter away from a drive while the helper works on it.

On a shared desktop (program mode) udisks may mount USB partitions the moment
they appear. During encryption and permanent decryption the helper creates
partitions and filesystems; if the desktop mounted the half-restored exFAT
partition as well, two writers would corrupt it. While an operation runs, the
helper writes a runtime udev rule that marks the drive and its partitions
UDISKS_IGNORE, and removes it when the operation ends.

Rules live in /run/udev/rules.d, a tmpfs, so a reboot clears any leftover.
"""

import glob
import logging
import os
import re
import subprocess

log = logging.getLogger("evactis.udevhold")

PREFIX = "90-evactis-hold-"
KNAME = re.compile(r"^[a-z][a-z0-9]{1,30}$")


def _udevadm(*args):
    try:
        subprocess.call(["udevadm"] + list(args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=30)
    except (OSError, subprocess.SubprocessError) as e:     # never fail the operation for this
        log.warning("udevadm %s failed: %s", args[0], e)


def rule_text(kname):
    if not KNAME.match(kname):
        raise ValueError("unexpected device name %r" % kname)
    keep_away = 'ENV{UDISKS_IGNORE}="1", ENV{UDISKS_AUTO}="0"'
    return ("# Written by evactis-helper while it works on /dev/%s; removed when it finishes.\n"
            'SUBSYSTEM=="block", KERNEL=="%s", %s\n'
            'SUBSYSTEM=="block", KERNEL=="%s[0-9]*", %s\n' % (kname, kname, keep_away, kname, keep_away))


class UdevHold(object):
    def __init__(self, rules_dir):
        self.rules_dir = rules_dir          # None disables holds (tests, kiosk mode needs none)

    def _path(self, kname):
        return os.path.join(self.rules_dir, PREFIX + kname + ".rules")

    def _apply(self, kname):
        _udevadm("control", "--reload")
        _udevadm("trigger", "--action=change", "--subsystem-match=block", "--sysname-match=%s*" % kname)
        _udevadm("settle", "--timeout=10")

    def hold(self, device_path):
        if not self.rules_dir:
            return None
        kname = os.path.basename(os.path.realpath(device_path))
        text = rule_text(kname)
        os.makedirs(self.rules_dir, 0o755, exist_ok=True)
        tmp = self._path(kname) + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, self._path(kname))
        self._apply(kname)
        return kname

    def release(self, kname):
        if not self.rules_dir or not kname:
            return
        try:
            os.unlink(self._path(kname))
        except FileNotFoundError:
            return
        self._apply(kname)

    def release_all(self):
        """Startup: drop holds a crashed helper left behind."""
        if not self.rules_dir:
            return
        for p in glob.glob(os.path.join(self.rules_dir, PREFIX + "*.rules")):
            self.release(os.path.basename(p)[len(PREFIX):-len(".rules")])
