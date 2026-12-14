"""Evactis Secure - drive engine (VeraCrypt volumes, layouts, permanent decryption).

Python 3.6 compatible on purpose: the original Jetson Nano ships Python 3.6
(Ubuntu 18.04). Do not use dataclasses, walrus, or subprocess capture_output.
"""

__version__ = "0.4.0"

# The VeraCrypt release whose CLI behaviour (including interactive prompt
# order, which some operations must be driven through) this code was
# validated against. Other versions are refused unless explicitly overridden.
SUPPORTED_VERACRYPT_VERSIONS = ("1.26.31",)
