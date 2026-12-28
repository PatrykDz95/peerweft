"""Stage an explicit set of static files. No credentials or deployment."""
import hashlib
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FILES = ("app.js", "files.js", "engine.js", "guest.js", "index.html", "style.css",
         "_headers", "peerweft.wasm", "peerweft.webmanifest", "peerweft.svg")


def verify(target):
    if target.is_symlink() or set(p.name for p in target.iterdir()) != set(FILES):
        raise ValueError("Unexpected web assets")
    for name in FILES:
        source = (ROOT if name == "peerweft.wasm" else HERE) / name
        path = target / name
        if path.is_symlink() or not path.is_file() or source.is_symlink():
            raise ValueError("Expected a regular asset")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Staged file differs from source: {name}")
        yield f"{digest}  {name}"


def build(target):
    target.parent.mkdir(exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError("Move the existing build/web before staging again")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        for name in FILES:
            source = (ROOT if name == "peerweft.wasm" else HERE) / name
            if source.is_symlink() or not source.is_file():
                raise ValueError("Expected a regular source")
            shutil.copyfile(source, Path(tmp) / name)
        hashes = list(verify(Path(tmp)))
        Path(tmp).rename(target)
    return hashes


if __name__ == "__main__":
    print(*build(ROOT / "build/web"), sep="\n")
