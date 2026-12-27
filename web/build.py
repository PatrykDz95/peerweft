"""Stage only the static browser client. No hosting or network configuration."""
import shutil
import tempfile
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parent
target = root / "build/web"
target.parent.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
    for name in ("app.js", "files.js", "engine.js", "guest.js", "index.html", "style.css"):
        shutil.copy2(here / name, tmp)
    shutil.copy2(root / "peerweft.wasm", tmp)
    if target.exists():
        raise SystemExit("Move the existing build/web before staging again")
    Path(tmp).rename(target)
