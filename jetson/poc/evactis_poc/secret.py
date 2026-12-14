"""Minimal secret container.

Holds a password in a mutable bytearray so it can be overwritten after use.
Known limitation (documented in SECURITY.md): Python may keep other copies
(e.g. the str returned by getpass) that we cannot wipe. We keep the lifetime
short and never put the value in argv, environment, logs or exceptions.
"""

import getpass
import os


class Secret(object):
    __slots__ = ("_buf",)

    def __init__(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("Secret requires str/bytes")
        if b"\n" in data or b"\r" in data or b"\x00" in data:
            # VeraCrypt reads one line from stdin; a newline would truncate
            # the password silently and change what protects the drive.
            raise ValueError("password must not contain newline or NUL characters")
        self._buf = bytearray(data)

    def __len__(self):
        return len(self._buf)

    def line(self):
        """Return the secret followed by a newline, as a NEW bytearray.

        The caller must wipe() the returned buffer (use Secret.wipe_buffer).
        """
        out = bytearray(self._buf)
        out += b"\n"
        return out

    def equals(self, other):
        if not isinstance(other, Secret):
            return False
        # constant-time-ish compare; not security critical here
        a, b = self._buf, other._buf
        if len(a) != len(b):
            return False
        diff = 0
        for x, y in zip(a, b):
            diff |= x ^ y
        return diff == 0

    def wipe(self):
        wipe_buffer(self._buf)

    def __repr__(self):
        return "Secret(<redacted, %d bytes>)" % len(self._buf)

    __str__ = __repr__

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.wipe()
        return False


def wipe_buffer(buf):
    for i in range(len(buf)):
        buf[i] = 0


def read_secret_from_fd(fd):
    """Read one password line from an inherited file descriptor (tests/automation)."""
    data = bytearray()
    while True:
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        data += chunk
        if b"\n" in data:
            break
    os.close(fd)
    nl = data.find(b"\n")
    if nl >= 0:
        line = bytearray(data[:nl])
    else:
        line = bytearray(data)
    wipe_buffer(data)
    s = Secret(bytes(line))
    wipe_buffer(line)
    return s


def prompt_secret(prompt, confirm=False):
    first = getpass.getpass(prompt)
    if confirm:
        second = getpass.getpass("Repeat: ")
        if first != second:
            raise ValueError("passwords do not match")
    return Secret(first)
