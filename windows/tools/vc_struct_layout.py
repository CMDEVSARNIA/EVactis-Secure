#!/usr/bin/env python3
"""Golden layout of VeraCrypt's Windows driver structures, from its own headers.

Extracts MOUNT_STRUCT, UNMOUNT_STRUCT and VOLUME_PROPERTIES_STRUCT (plus
Password) VERBATIM from a VeraCrypt source tree, compiles them with the
mingw-w64 x86_64 compiler (Windows LLP64 ABI, 2-byte wchar_t), and reads every
sizeof/offsetof back from the generated assembly. Nothing is transcribed by
hand, so the C# serializer is checked against the real definitions.

Usage: vc_struct_layout.py <VeraCrypt src dir> <out.json>
"""

import json
import re
import subprocess
import sys
import tempfile

STRUCTS = ["MOUNT_STRUCT", "UNMOUNT_STRUCT", "VOLUME_PROPERTIES_STRUCT"]


def extract_typedef(text, name):
    end = text.index("} %s;" % name)
    start = text.rindex("typedef struct", 0, end)
    return text[start:end + len("} %s;" % name)]


def fields(block):
    body = block[block.index("{") + 1:block.rindex("}")]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    out = []
    for decl in body.split(";"):
        decl = decl.strip()
        if not decl:
            continue
        m = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*(\[[^\]]*\])*\s*$", decl)
        out.append(m.group(1))
    return out


def main(src, out):
    apidrvr = open(src + "/Common/Apidrvr.h").read()
    password_h = open(src + "/Common/Password.h").read()
    # The non-boot Password (MAX_PASSWORD 128) is the second definition block.
    pw_block = extract_typedef(password_h, "Password")
    blocks = {n: extract_typedef(apidrvr, n) for n in STRUCTS}

    prelude = """
#include <stddef.h>
#include <wchar.h>
typedef int BOOL;
typedef unsigned int uint32;
typedef unsigned long ULONG;
#define TC_MAX_PATH 260
#define VOLUME_ID_SIZE 32
#define MAX_PASSWORD 128
#pragma pack(push)
#pragma pack(1)
"""
    c = [prelude, pw_block]
    c += [blocks[n] for n in STRUCTS]
    c.append("#pragma pack(pop)")
    probes = []
    for n in ["Password"] + STRUCTS:
        block = pw_block if n == "Password" else blocks[n]
        probes.append((n, "__size", "sizeof(%s)" % n))
        for f in fields(block):
            probes.append((n, f, "offsetof(%s, %s)" % (n, f)))
    c.append("const long long evactis_layout[] = {%s};" % ", ".join(p[2] for p in probes))

    with tempfile.TemporaryDirectory() as d:
        open(d + "/probe.c", "w").write("\n".join(c))
        subprocess.check_call(["x86_64-w64-mingw32-gcc", "-S", "-O0", "-o", d + "/probe.s", d + "/probe.c"])
        asm = open(d + "/probe.s").read()
    values = [int(v) for v in re.findall(r"^\s*\.quad\s+(\d+)\s*$", asm, flags=re.M)]
    if len(values) != len(probes):
        raise SystemExit("probe mismatch: %d values for %d probes" % (len(values), len(probes)))
    result = {}
    for (n, f, _), v in zip(probes, values):
        result.setdefault(n, {})[f] = v
    json.dump(result, open(out, "w"), indent=2, sort_keys=True)
    for n in result:
        print("%-26s size=%d fields=%d" % (n, result[n]["__size"], len(result[n]) - 1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
