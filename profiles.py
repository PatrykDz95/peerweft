"""Local profile selection. Call only while holding the root profile lock."""

import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

import keystore
from wire import context, identity

MARKER = "active-profile"


def claim(root):
    """Take the lock that the native Blood desktop uses for the same folder.

    Returns None while another process holds it. Keep the result: the system
    releases the lock when the file closes, also after a crash.
    """
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    file = os.fdopen(os.open(Path(root) / "native.lock", flags, 0o600), "r+b")
    try:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            class Overlapped(ctypes.Structure):
                _fields_ = [("internal", ctypes.c_void_p * 2), ("low", wintypes.DWORD),
                            ("high", wintypes.DWORD), ("event", wintypes.HANDLE)]

            lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
            lock.argtypes = [wintypes.HANDLE, *[wintypes.DWORD] * 4, ctypes.POINTER(Overlapped)]
            # Blood locks one byte at this offset for "the whole file".
            place = Overlapped(low=0, high=0x7FFFFFFF)
            # Exclusive, and fail at once.
            if not lock(msvcrt.get_osfhandle(file.fileno()), 3, 0, 1, 0, ctypes.byref(place)):
                raise BlockingIOError
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        return None
    except BaseException:
        file.close()
        raise
    return file


def private_folder(path):
    """Create the profile folder or take it back from other accounts."""
    path.mkdir(0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        # On Windows the folder inherits the permissions of the user's own data.
        if path.stat().st_uid != os.getuid():
            raise PermissionError(f"Folder profilu należy do innego użytkownika: {path}")
        if path.stat().st_mode & 0o077:
            path.chmod(0o700)
        os.umask(0o077)


def open_identity(path, find=keystore.system):
    """Create, encrypt or unlock the key. Return why it stays unprotected.

    A new key falls back to file permissions when the system has no key store.
    An encrypted key never does and raises keystore.Locked instead.
    """
    store = reason = None
    try:
        store = find()
    except keystore.Unavailable as exc:
        reason = str(exc)
    if not (path / keystore.CERTIFICATE).exists():
        try:
            identity(path, store)
        except keystore.Unavailable as exc:
            reason = str(exc)
            identity(path)
    elif store:
        try:
            keystore.protect(path, store)
        except OSError as exc:
            reason = str(exc)
    if keystore.password(path):
        return None
    keystore.restrict(path)
    return reason or "nieznany powód"


def locate(root):
    """The active profile folder. Checks its structure without using the key."""
    root = Path(root)
    marker = root / MARKER
    if marker.is_symlink():
        raise ValueError("Invalid profile selector")
    if not marker.exists():
        return root
    name = marker.read_text(encoding="ascii")
    if not re.fullmatch(r"profile-[0-9a-f]{32}", name):
        raise ValueError("Invalid profile selector")
    path = root / name
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError("Invalid profile directory")
    for item in ("private.pem", "public.pem", "name"):
        file = path / item
        if file.is_symlink() or not file.is_file():
            raise ValueError("Incomplete profile")
    return path


def selected(root):
    path = locate(root)
    if path != Path(root):
        context(path, True)
    return path


def prepare_fresh(root, current, name, find=None):
    """Select a newly generated identity for next start, retaining all old data.

    The current key may be unreadable. This is the way out when its password
    is lost. With `find` the new key is encrypted from the beginning.
    """
    root = Path(root)
    if locate(root) != current:
        raise ValueError("Active profile changed")
    path = root / ("profile-" + secrets.token_hex(16))
    path.mkdir(mode=0o700)
    # Never copy keys, trust, file jobs, subscriptions or automatic approvals.
    (path / "name").write_text(name, encoding="utf-8")
    if find:
        open_identity(path, find)
    else:
        identity(path)
    context(path, True)
    with NamedTemporaryFile(dir=root, delete=False, prefix=".selector-") as f:
        temp = Path(f.name)
        try:
            f.write(path.name.encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        except OSError:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(root / MARKER)
    finally:
        temp.unlink(missing_ok=True)
    return path
