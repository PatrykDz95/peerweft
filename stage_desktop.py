"""Build and smoke-test private desktop previews on the target OS."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "3.12.16"
FILES = """authorship.py desktop.py dialogs.py direct.py web_guest.py guest_dialog.py guest_files.py guest_page.py extras.py folder_sync.py invitation.py keystore.py launch.py mesh.py node.py
origin.py pairing.py private_dns.py profiles.py renewal.py wasmcore.py wire.py peerweft.wasm LICENSE NETWORK.md START.txt""".split()
WEB = "_headers peerweft.webmanifest peerweft.svg app.js engine.js files.js guest.js index.html style.css".split()
WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"


def layout(root):
    if MAC:
        app = root / "Peerweft.app/Contents"
        resources = app / "Resources"
        return resources, resources / "python", app / "MacOS/Peerweft"
    return root / "runtime", root / "runtime", root / ("Peerweft.exe" if WIN else "Peerweft")


def interpreter(runtime):
    return runtime / ("python.exe" if WIN else "bin/python3")


def run(*args, **kw):
    subprocess.run(args, check=True, **kw)


def stage(root, scratch, base):
    resources, runtime, launcher = layout(root)
    managed = scratch / "managed"
    run("uv", "python", "install", "--no-bin", "--no-registry", "--install-dir", managed, VERSION)
    source, = managed.glob(f"cpython-{VERSION}-*")
    runtime.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, runtime)
    python = interpreter(runtime)
    pip = [python, "-Is", "-m", "pip"]
    run(*pip, "install", "--prefix", runtime, "--only-binary=:all:", "-r", ROOT / "requirements.txt")
    run(*pip, "check")
    if not base:
        run(*pip, "install", "--prefix", runtime, "--no-deps", "--only-binary=:all:", "-r",
            ROOT / "requirements-ice-small.txt")
        result = subprocess.run([*pip, "check"], text=True, capture_output=True)
        if result.returncode != 1 or result.stdout.strip() != (
                "aiortc 1.18.0 requires av, which is not installed."):
            raise RuntimeError(result.stdout + result.stderr)
    for name in FILES:
        shutil.copy2(ROOT / name, resources)
    (resources / "web").mkdir()
    for name in WEB:
        shutil.copy2(ROOT / "web" / name, resources / "web")
    if WIN:
        if not (runtime / "pythonw.exe").is_file():
            raise RuntimeError("Missing windowed runtime")
        for name in ("build-launcher.sh", "win.c"):
            shutil.copy2(ROOT / name, scratch)
        # A bare bash.exe can select the WSL launcher on Windows.
        git = shutil.which("git.exe")
        bash = Path(git).resolve().parents[1] / "bin/bash.exe" if git else None
        if not bash or not bash.is_file():
            raise RuntimeError("Install Git for Windows and add its cmd directory to PATH")
        run(bash, "build-launcher.sh", cwd=scratch,
            env={**os.environ, "MSYS2_ARG_CONV_EXCL": "*"})
        shutil.copy2(scratch / "build/Peerweft.exe", launcher)
    elif MAC:
        launcher.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "Info.plist", launcher.parent.parent)
        shutil.copy2(ROOT / "mac-launcher", launcher)
    else:
        launcher.write_text('#!/bin/sh\ncd "$(dirname "$0")/runtime" || exit 1\nexec ./bin/python3 -EsB launch.py\n')
        launcher.chmod(0o755)
    inventory = json.loads(subprocess.check_output([*pip, "list", "--format=json"]))
    build = dict(commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                                text=True).strip(),
                 python=VERSION, os=sys.platform, cpu=platform.machine(), packages=inventory)
    (resources / "BUILD_ID").write_text(build["commit"])
    (root / "inventory.json").write_text(json.dumps(build, indent=2))


def smoke(root, scratch, base):
    resources, runtime, launcher = layout(root)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTHON", "PW_", "VIRTUAL_ENV", "QT_", "PEERWEFT_"))}
    profile = scratch / "profile"
    profile.mkdir()
    (profile / "name").write_text("Preview")
    env.update(PW_LOOP="1", QT_QPA_PLATFORM="offscreen", PEERWEFT_HOME=str(profile))
    python = interpreter(runtime)
    # Exercise the actual launcher. Only this disposable extracted copy gets
    # a timer that quits Qt after the real main window has opened.
    desktop = resources / "desktop.py"
    original = desktop.read_bytes()
    with desktop.open("a", encoding="utf-8") as f:
        f.write('''
_preview_show = Window.show
def _show(self):
    _preview_show(self)
    QTimer.singleShot(500, QApplication.instance().quit)
Window.show = _show
_preview_main = main
def main():
    _preview_main()
    Path(os.environ["PEERWEFT_HOME"], "finished").touch()
''')
    run(launcher, env=env, cwd=scratch, timeout=60)
    for _ in range(300):
        if (profile / "finished").exists():
            break
        time.sleep(.1)
    else:
        raise RuntimeError("Desktop did not finish")
    desktop.write_bytes(original)
    for name in ("gui_test.py", "test_web_guest.py"):
        shutil.copy2(ROOT / name, resources)
    run(python, "-EsB", "-c",
        f"import direct; assert bool(direct.unavailable()) == {base!r}", cwd=resources, env=env)
    run(python, "-EsB", "gui_test.py", cwd=resources, env=env, timeout=150)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", action="store_true", help="omit direct connections")
    args = parser.parse_args()
    if WIN and platform.machine().lower() not in ("amd64", "x86_64"):
        parser.error("Windows previews require x64")
    if MAC and platform.machine() != "arm64":
        parser.error("macOS previews require Apple Silicon")
    target = ROOT / "build"
    target.mkdir(exist_ok=True)
    name = f"Peerweft-{sys.platform}-{platform.machine()}-{'base' if args.base else 'direct'}"
    with tempfile.TemporaryDirectory() as d:
        scratch = Path(d)
        root = scratch / "Peerweft"
        stage(root, scratch, args.base)
        kind = "zip" if WIN else "gztar"
        archive = Path(shutil.make_archive(str(scratch / name), kind, scratch, root.name))
        with archive.open("rb") as f:
            checksum = hashlib.file_digest(f, "sha256").hexdigest()
        extracted = scratch / "clean install"
        shutil.unpack_archive(archive, extracted)
        smoke(extracted / root.name, scratch, args.base)
        shutil.copy2(archive, target)
        (target / (archive.name + ".sha256")).write_text(f"{checksum}  {archive.name}\n")
        print(name, checksum)


if __name__ == "__main__":
    main()
