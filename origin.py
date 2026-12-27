"""Tell the system that a file came from another device.

Windows then warns before it starts a received program and Office opens a
document in Protected View. macOS lets Gatekeeper check it. Linux needs no mark,
because received files are never executable. A file system without attributes,
such as FAT, cannot keep the mark. The file is delivered anyway.
"""

import contextlib
import ctypes as C
import os
import sys
import time


def mark(path):
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            # Zone 3 is the internet zone.
            with open(f"{path}:Zone.Identifier", "w", encoding="ascii") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
        elif sys.platform == "darwin":
            value = f"0081;{int(time.time()):08x};Peerweft;".encode("ascii")
            libc = C.CDLL(None, use_errno=True)
            libc.setxattr.argtypes = [
                C.c_char_p, C.c_char_p, C.c_char_p, C.c_size_t, C.c_uint32, C.c_int]
            libc.setxattr(os.fsencode(path), b"com.apple.quarantine", value, len(value), 0, 0)
