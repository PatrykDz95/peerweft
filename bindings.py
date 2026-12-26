"""Load Blood's generated C interface without a second list of signatures."""

import ctypes as C
from pathlib import Path
import re

TYPES = {
    "uint8_t": C.c_uint8,
    "uint64_t": C.c_uint64,
    "size_t": C.c_size_t,
    "uint8_t *": C.c_void_p,
    "const uint8_t *": C.c_void_p,
}


def signatures():
    header = Path(__file__).with_name("out.h").read_text(encoding="utf-8")
    for line in header.splitlines():
        if not line.startswith("extern ") or " pw_" not in line:
            continue
        decl = re.fullmatch(r"extern (\w+) (pw_\w+)\((.*)\);", line)
        if not decl:
            raise ValueError(f"Unknown Blood export declaration: {line}")
        result, name, args = decl.groups()
        params = [re.sub(r"\w+$", "", arg).strip() for arg in args.split(",")]
        yield name, params, result


def native(path):
    lib = C.CDLL(str(path))
    for name, params, result in signatures():
        fn = getattr(lib, name)
        fn.argtypes = [TYPES[t] for t in params]
        fn.restype = TYPES[result]
    return lib
