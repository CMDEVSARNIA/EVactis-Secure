"""Password policy for new drive passwords.

The drive is portable and can be stolen, so the password must resist offline
guessing even with Argon2id. Accept either:
  * a passphrase of >= 5 words (separated by spaces or dashes) and >= 20 characters, or
  * >= 14 characters using at least 3 of: lower, upper, digit, symbol.
Reject obvious patterns. Messages never include the password.
"""

import re

COMMON = {
    "password", "passw0rd", "letmein", "welcome", "qwerty", "iloveyou", "admin", "evactis",
    "secret", "dragon", "monkey", "football", "baseball", "sunshine", "princess", "master",
}


def problems(password, confirm=None):
    out = []
    if confirm is not None and password != confirm:
        out.append("The two passwords do not match.")
    if len(password) > 128:
        out.append("Use at most 128 characters.")
    words = [w for w in re.split(r"[\s\-_.]+", password) if w]
    is_passphrase = len(words) >= 5 and len(password) >= 20
    classes = sum(bool(re.search(rx, password)) for rx in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if not is_passphrase:
        if len(password) < 14:
            out.append("Use at least 14 characters, or a passphrase of 5 or more words.")
        elif classes < 3:
            out.append("Mix at least 3 of: lowercase, uppercase, digits, symbols - or use a 5-word passphrase.")
    lowered = re.sub(r"[^a-z0-9]", "", password.lower())
    if any(c in lowered for c in COMMON) and not is_passphrase:
        out.append("Avoid common words such as 'password'.")
    if re.search(r"(.)\1{4,}", password):
        out.append("Avoid long runs of the same character.")
    if re.search(r"(0123|1234|2345|3456|4567|5678|6789|abcd|qwer|asdf)", password.lower()) and not is_passphrase:
        out.append("Avoid keyboard or number sequences.")
    if any(ord(c) < 32 for c in password):
        out.append("Control characters are not allowed.")
    return out
