"""Offline check of a nine-file download and per-file HTTP header captures."""
import argparse
import hashlib
from pathlib import Path

if __package__:
    from .build import HERE, ROOT, FILES
else:
    from build import HERE, ROOT, FILES

TYPES = {".html": {"text/html"}, ".css": {"text/css"},
         ".js": {"text/javascript", "application/javascript"},
         ".webmanifest": {"application/manifest+json"}, ".svg": {"image/svg+xml"},
         ".wasm": {"application/wasm"}}


def headers(text):
    result = {}
    for line in text.splitlines():
        if not line:
            continue
        name, sep, value = line.partition(":")
        name = name.strip().lower()
        if not sep or name in result:
            raise ValueError("Malformed or duplicate response header")
        result[name] = value.strip()
    return result


def check(directory):
    expected = headers((HERE / "_headers").read_text().split("\n", 1)[1])
    for name in FILES:
        if name == "_headers":
            continue
        asset = directory / name
        capture = directory / (name + ".headers")
        source = (ROOT if name == "peerweft.wasm" else HERE) / name
        if any(f.is_symlink() or not f.is_file() for f in (asset, capture, source)):
            raise ValueError(f"{name}: missing or non-regular input")
        if asset.stat().st_size != source.stat().st_size or capture.stat().st_size > 65536:
            raise ValueError(f"{name}: unexpected size")
        if hashlib.sha256(asset.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
            raise ValueError(f"{name}: bytes differ")
        lines = capture.read_text(encoding="latin-1").splitlines()
        if not lines or lines[0].split()[1:2] != ["200"] or not lines[0].startswith("HTTP/"):
            raise ValueError(f"{name}: expected final HTTP 200 response")
        actual = headers("\n".join(lines[1:]))
        if actual.get("content-type", "").split(";")[0].strip().lower() not in TYPES[asset.suffix]:
            raise ValueError(f"{name}: incorrect media type")
        for key, value in expected.items():
            if actual.get(key) != value:
                raise ValueError(f"{name}: missing or different {key}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    check(parser.parse_args().directory)
    print("All nine static assets and policy headers match this checkout.")
