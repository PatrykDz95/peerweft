"""Private Windows x64 trial. Never upload an unsigned build from CI."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from importlib.metadata import distributions
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from stage_desktop import FILES, ROOT, VERSION, WEB, WIN, run, smoke

TARGET = "cpython-" + VERSION + "-windows-x86_64-none"
SITE = "runtime/Lib/site-packages"
REQUIRED = {
    "Peerweft.exe", "inventory.json", "runtime/pythonw.exe", "runtime/python.exe",
    "runtime/python312.dll", "runtime/WINDOWS_TRIAL", "runtime/python312._pth",
    "runtime/BUILD_ID", SITE + "/PySide6/plugins/platforms/qwindows.dll",
    SITE + "/wasmtime/win32-x86_64/_wasmtime.dll", SITE + "/aiortc/__init__.py",
    SITE + "/aioice/__init__.py", SITE + "/qrcode/__init__.py",
    *("runtime/" + name for name in FILES), *("runtime/web/" + name for name in WEB),
}
RUNTIME_FILES = {"BUILD", "LICENSE.txt", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"}
PRIVATE = {"private.pem", "public.pem", "key-store.json", "active-profile", "active.lock",
           "native.lock", "peers.json", "topics.json", "backup.json", "dns.json", "odebrane",
           "devices.json", ".env", "activity.db", "peerweft-startup.log"}


def validate(root):
    seen = set()
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if path.is_symlink() or path.is_junction() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Unexpected link or special file: {rel}")
        if any(c.casefold() in PRIVATE or c.startswith("profile-") or ":" in c or "\\" in c
               or c.endswith((" ", ".")) for c in rel.parts):
            raise ValueError(f"Private or invalid path: {rel}")
        if path.is_file():
            key = rel.as_posix().casefold()
            if key in seen or key.endswith((".pwinvite", ".key", ".part", ".pfx", ".p12")):
                raise ValueError(f"Duplicate or private file: {rel}")
            if rel.parts[:2] == ("runtime", "web") and rel.as_posix() not in REQUIRED:
                raise ValueError(f"Unexpected web asset: {rel}")
            seen.add(key)
            if len(rel.parts) <= 2 and rel.as_posix() not in REQUIRED:
                if len(rel.parts) == 1 or rel.parts[0] != "runtime" or path.name not in RUNTIME_FILES:
                    raise ValueError(f"Unexpected application file: {rel}")
    for name in REQUIRED:
        if not (root / name).is_file():
            raise ValueError(f"Missing component: {name}")
    for name in [*FILES, *("web/" + item for item in WEB)]:
        if (root / "runtime" / name).read_bytes() != (ROOT / name).read_bytes():
            raise ValueError(f"Application file changed: {name}")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def assemble(root, work, revision):
    if subprocess.check_output(["uv", "--version"], text=True).split()[1] != "0.13.15":
        raise RuntimeError("Use the uv version in requirements-ci.txt")
    managed = work / "managed"
    run("uv", "python", "install", "--no-bin", "--no-registry", "--install-dir", managed, TARGET)
    runtime = root / "runtime"
    root.mkdir()
    # uv creates a POSIX compatibility link on a Linux build host.
    alias = managed / TARGET / "python"
    if alias.is_symlink():
        alias.unlink()
    shutil.move(managed / TARGET, runtime)
    packages = work / "packages"
    run("uv", "pip", "install", "--target", packages, "--python-version", VERSION,
        "--python-platform", "x86_64-pc-windows-msvc", "--only-binary=:all:", "--no-deps",
        "--require-hashes", "-r", ROOT / "requirements.txt", "-r", ROOT / "requirements-ice-small.txt")
    # Console wrappers embed build-machine paths. The app imports wheels directly.
    for path in packages.iterdir():
        if path.name.casefold() not in {"bin", "scripts", ".lock"}:
            shutil.move(path, root / SITE / path.name)
    for name in [*FILES, *("web/" + item for item in WEB)]:
        dest = runtime / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    (runtime / "BUILD_ID").write_text(revision, encoding="ascii")
    (runtime / "WINDOWS_TRIAL").write_text("0.4", encoding="ascii")
    (runtime / "python312._pth").write_text(".\nLib\nDLLs\nLib/site-packages\n", encoding="ascii")
    for name in ("build-launcher.sh", "win.c"):
        shutil.copyfile(ROOT / name, work / name)
    bash = Path(shutil.which("git.exe")).resolve().parents[1] / "bin/bash.exe" if WIN else "sh"
    run(bash, "build-launcher.sh", cwd=work, env={**os.environ, "MSYS2_ARG_CONV_EXCL": "*"})
    shutil.copyfile(work / "build/Peerweft.exe", root / "Peerweft.exe")
    versions = {d.name: d.version for d in distributions(path=[str(root / SITE)])}
    (root / "inventory.json").write_text(json.dumps(dict(commit=revision, python=VERSION,
        os="win32", cpu="AMD64", packages=versions), indent=2, sort_keys=True), encoding="utf-8")
    validate(root)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", help="Verified source commit for a synchronized checkout")
    args = parser.parse_args()
    revision = args.revision or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if len(revision) != 40 or not all(c in "0123456789abcdef" for c in revision):
        parser.error("Expected a commit SHA")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = work / "Peerweft"
        assemble(root, work, revision)
        archive = work / "Peerweft-0.4-Windows-x64.zip"
        files = sorted(p for p in root.rglob("*") if p.is_file())
        with ZipFile(archive, "w", ZIP_DEFLATED) as z:
            for path in files:
                z.write(path, path.relative_to(work).as_posix())
        extracted = work / "clean install"
        with ZipFile(archive) as z:
            z.extractall(extracted)
        check = extracted / root.name
        validate(check)
        for path in files:
            if digest(path) != digest(check / path.relative_to(root)):
                raise RuntimeError("ZIP round trip failed")
        if WIN:
            smoke(check, work, False)
        else:
            print("Cross-build only. Windows execution must be checked separately.")
        out = ROOT / "build"
        out.mkdir(exist_ok=True)
        checksum = digest(archive)
        shutil.copyfile(archive, out / archive.name)
        (out / (archive.name + ".sha256")).write_text(f"{checksum}  {archive.name}\n")
        print(revision, checksum, len(files))


if __name__ == "__main__":
    main()
