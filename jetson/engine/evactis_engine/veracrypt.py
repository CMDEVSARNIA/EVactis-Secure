"""Thin wrapper around the VeraCrypt Linux console binary.

Rules enforced here:
  * Passwords are written to VeraCrypt's stdin only - never argv/env.
  * Only the pinned VeraCrypt version is accepted (some operations have no
    non-interactive mode and are driven by answering prompts on stdin, in the
    exact order observed for that version).
  * Full format only (never --quick): unused space is filled with ciphertext.
  * Volumes are opened with --filesystem=none; Evactis mounts the inner
    filesystem itself so it controls mount options and can verify the mount.
"""

import os
import re
import subprocess

from . import SUPPORTED_VERACRYPT_VERSIONS
from .secret import Secret, wipe_buffer

KDF_ARGON2ID = "Argon2id"
KDF_PBKDF2_SHA512 = "SHA-512"
ALLOWED_KDFS = (KDF_ARGON2ID, KDF_PBKDF2_SHA512)


class VeraCryptError(Exception):
    pass


_PROGRESS_RE = re.compile(rb"Done:\s*([0-9]+(?:\.[0-9]+)?)%")


def _split_lines(buf):
    """Split on CR/LF: [complete lines..., incomplete remainder]."""
    return re.split(rb"[\r\n]", buf)


class VeraCrypt(object):
    def __init__(self, binary="veracrypt", allow_unsupported_version=False):
        self.binary = binary
        self.version = self._read_version()
        if self.version not in SUPPORTED_VERACRYPT_VERSIONS and not allow_unsupported_version:
            raise VeraCryptError(
                "VeraCrypt %s is not a validated version (supported: %s)"
                % (self.version, ", ".join(SUPPORTED_VERACRYPT_VERSIONS)))
        # Without device-mapper (e.g. some containers) VeraCrypt must use FUSE.
        self.kernel_crypto = os.path.exists("/dev/mapper/control")

    # ------------------------------------------------------------ plumbing

    def _base(self):
        return [self.binary, "--text"]

    def _exec(self, args, stdin_buf=None, passthrough=False, timeout=None, progress=None):
        """Run VeraCrypt; stdin_buf (bytearray) is written then wiped.

        progress(percent) is called as VeraCrypt reports "Done: NN.NNN%".
        """
        stdout = None if passthrough else subprocess.PIPE
        p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=stdout,
                             stderr=subprocess.STDOUT if not passthrough else None)
        try:
            if stdin_buf is not None:
                try:
                    p.stdin.write(stdin_buf)
                finally:
                    wipe_buffer(stdin_buf)
            p.stdin.close()
            if stdout is None:
                out = b""
            elif progress is None:
                out = p.stdout.read()
            else:
                out = self._read_with_progress(p.stdout, progress)
            p.wait(timeout=timeout)
        except Exception:
            p.kill()
            p.wait()
            raise
        text = out.decode("utf-8", "replace").replace("\r", "\n")
        return p.returncode, text

    @staticmethod
    def _read_with_progress(stream, progress):
        chunks, pending, last = [], b"", -1.0
        fd = stream.fileno()
        while True:
            data = os.read(fd, 4096)
            if not data:
                break
            chunks.append(data)
            pending += data
            parts = _split_lines(pending)
            done, pending = parts[:-1], parts[-1]
            for line in done:
                m = _PROGRESS_RE.search(line)
                if m:
                    pct = float(m.group(1))
                    if pct != last:
                        last = pct
                        try:
                            progress(pct)
                        except Exception:
                            pass
        return b"".join(chunks)

    @staticmethod
    def _answers(*parts):
        """Concatenate prompt answers (Secrets or plain str) into one bytearray."""
        buf = bytearray()
        for part in parts:
            if isinstance(part, Secret):
                line = part.line()
                buf += line
                wipe_buffer(line)
            else:
                buf += part.encode("utf-8") + b"\n"
        return buf

    def _read_version(self):
        try:
            p = subprocess.Popen([self.binary, "--text", "--version"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            out, _ = p.communicate()
        except OSError:
            raise VeraCryptError("VeraCrypt binary not found: %s" % self.binary)
        m = re.search(r"VeraCrypt\s+(\d+\.\d+(?:\.\d+)?)", out.decode("utf-8", "replace"))
        if not m:
            raise VeraCryptError("cannot determine VeraCrypt version")
        return m.group(1)

    @staticmethod
    def _last_error(text):
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        errs = [l for l in lines if l.startswith("Error")]
        return (errs or lines or ["(no output)"])[-1]

    # ------------------------------------------------------------ operations

    def create(self, target, password, kdf=KDF_ARGON2ID, show_progress=False, size=None, quick=False,
               progress=None):
        """Create a volume on a device, or (size given) a new container FILE.

        quick=True is only allowed for new container files (staging), where
        "unused space" is the staging disk's own free space, never user data
        of the drive being protected.
        """
        if kdf not in ALLOWED_KDFS:
            raise VeraCryptError("KDF not allowed: %s" % kdf)
        if size is not None:
            if os.path.exists(target):
                raise VeraCryptError("refusing to overwrite existing file %s" % target)
        elif quick:
            raise VeraCryptError("quick format is never allowed on drives")
        args = self._base() + [
            "--non-interactive", "--stdin", "--create", target,
            "--volume-type=normal", "--encryption=AES", "--hash=" + kdf,
            "--filesystem=none", "--pim=0", "--keyfiles=",
            "--random-source=/dev/urandom",
        ]
        if size is not None:
            args.append("--size=%d" % int(size))
        if quick:
            args.append("--quick")
        rc, out = self._exec(args, password.line(), passthrough=show_progress and progress is None,
                             progress=progress)
        if rc != 0:
            raise VeraCryptError("volume creation failed: " + self._last_error(out))

    def _mount_opts(self, readonly=False, use_backup_header=False):
        opts = []
        if not self.kernel_crypto:
            opts.append("nokernelcrypto")
        if readonly:
            opts.append("ro")
        if use_backup_header:
            opts.append("headerbak")
        return opts

    def open(self, target, password, readonly=False, use_backup_header=False):
        """Decrypt-map the volume (no filesystem mount). Returns virtual device path."""
        if self.is_open(target):
            raise VeraCryptError("%s is already open" % target)
        args = self._base() + [
            "--non-interactive", "--stdin", "--mount", target,
            "--filesystem=none", "--pim=0", "--keyfiles=", "--protect-hidden=no",
        ]
        opts = self._mount_opts(readonly, use_backup_header)
        if opts:
            args.append("--mount-options=" + ",".join(opts))
        rc, out = self._exec(args, password.line())
        if rc != 0:
            # VeraCrypt cannot distinguish wrong password from "not a volume".
            raise VeraCryptError("could not open volume (wrong password, or not an Evactis/VeraCrypt volume)")
        dev = self.virtual_device(target)
        if not dev:
            raise VeraCryptError("volume opened but no virtual device was reported")
        return dev

    def virtual_device(self, target):
        rc, out = self._exec(self._base() + ["--non-interactive", "--list", target])
        if rc != 0:
            return None
        # "1: /dev/sdb /dev/mapper/veracrypt1 -"
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0].rstrip(":").isdigit() and parts[1] == target:
                return parts[2]
        return None

    def is_open(self, target):
        return self.virtual_device(target) is not None

    def close(self, target):
        if not self.is_open(target):
            return
        rc, out = self._exec(self._base() + ["--non-interactive", "--unmount", target])
        if rc != 0 or self.is_open(target):
            raise VeraCryptError("could not close volume: " + self._last_error(out))

    # Interactive-only operations. Prompt order validated for 1.26.31:

    def change_password(self, target, old, new):
        # current pw, current PIM, new pw, repeat new pw, new PIM, new keyfile
        buf = self._answers(old, "", new, new, "", "")
        rc, out = self._exec(self._base() + ["--change", "--random-source=/dev/urandom", target], buf)
        if rc != 0 or "password" not in out.lower():
            raise VeraCryptError("password change failed: " + self._last_error(out))

    def backup_headers(self, target, password, out_path):
        if os.path.exists(out_path):
            raise VeraCryptError("refusing to overwrite existing file %s" % out_path)
        # password, PIM, keyfile, "contains hidden volume?" n, confirm y, path
        buf = self._answers(password, "", "", "n", "y", out_path)
        rc, out = self._exec(self._base() + ["--backup-headers", "--random-source=/dev/urandom", target], buf)
        if rc != 0 or not os.path.isfile(out_path) or os.path.getsize(out_path) != 131072:
            raise VeraCryptError("header backup failed: " + self._last_error(out))
        os.chmod(out_path, 0o600)

    def restore_headers_embedded(self, target, password):
        # select 1 (embedded), password, PIM, keyfile, confirm y
        buf = self._answers("1", password, "", "", "y")
        rc, out = self._exec(self._base() + ["--restore-headers", "--random-source=/dev/urandom", target], buf)
        if rc != 0 or "successfully restored" not in out:
            raise VeraCryptError("header restore failed: " + self._last_error(out))

    def restore_headers_external(self, target, backup_path, password):
        # select 2 (external), confirm y, path, password, PIM, keyfile
        buf = self._answers("2", "y", backup_path, password, "", "")
        rc, out = self._exec(self._base() + ["--restore-headers", "--random-source=/dev/urandom", target], buf)
        if rc != 0 or "successfully restored" not in out:
            raise VeraCryptError("header restore failed: " + self._last_error(out))
