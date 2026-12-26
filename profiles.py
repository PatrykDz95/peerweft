"""Local profile selection. Call only while holding the root profile lock."""

import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

from wire import context, identity

MARKER = "active-profile"


def selected(root):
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
    context(path, True)
    return path


def prepare_fresh(root, current, name):
    """Select a newly generated identity for next start, retaining all old data."""
    root = Path(root)
    if selected(root) != current:
        raise ValueError("Active profile changed")
    path = root / ("profile-" + secrets.token_hex(16))
    path.mkdir(mode=0o700)
    # Never copy keys, trust, file jobs, subscriptions or automatic approvals.
    (path / "name").write_text(name, encoding="utf-8")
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
