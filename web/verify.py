"""Verify captured assets offline or explicitly check an owned Pages deployment."""
import argparse
import hashlib
import http.client
import re
import tempfile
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


def check_pages(project):
    """Fetch only the published root and its fixed assets. Never follow redirects."""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", project):
        raise ValueError("Expected a single production project label")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name in FILES:
            if name == "_headers":
                continue
            source = (ROOT if name == "peerweft.wasm" else HERE) / name
            limit = source.stat().st_size
            conn = http.client.HTTPSConnection(project + ".pages.dev", timeout=8)
            try:
                conn.request("GET", "/" if name == "index.html" else "/" + name,
                             headers={"Accept-Encoding": "identity"})
                with conn.getresponse() as response:
                    if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
                        raise ValueError(f"{name}: require HTTP 200 without encoding")
                    lines = ["HTTP/1.1 200"]
                    for key, value in response.getheaders():
                        if any(c in key + value for c in "\r\n"):
                            raise ValueError(f"{name}: folded header")
                        lines.append(f"{key}: {value}")
                    capture = "\n".join(lines).encode("latin-1")
                    if len(capture) > 65536:
                        raise ValueError(f"{name}: oversized headers")
                    data = response.read(limit + 1)
                    if len(data) != limit:
                        raise ValueError(f"{name}: unexpected size")
                    (folder / name).write_bytes(data)
                    (folder / (name + ".headers")).write_bytes(capture)
            finally:
                conn.close()
        check(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("directory", nargs="?", type=Path)
    mode.add_argument("--pages", metavar="OWNED_PROJECT", help="contact this project on pages.dev over HTTPS")
    args = parser.parse_args()
    if args.pages is not None:
        check_pages(args.pages)
    else:
        check(args.directory)
    print("All nine static assets and policy headers match this checkout.")
