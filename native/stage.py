"""Put the sources of the native application for one system into a new folder."""

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ("experiments/tls/tls.blood", "experiments/tls/sink.blood", "experiments/tls/source.blood",
          "experiments/windows/storage.blood", "experiments/windows/question.blood")
WINDOWS = tuple(f"experiments/windows/{name}.blood" for name in ("text", "drop", "worker"))
RULES = ("engine", "main", "map", "policy", "protocol", "hash")


def stage(target, system):
    target.mkdir(parents=True)
    windows = system == "windows"
    for file in [*(ROOT / "native").glob("*.blood"), *(ROOT / name for name in SHARED + WINDOWS * windows)]:
        shutil.copy(file, target)
    shutil.copy(ROOT / f"experiments/tls/publish.{system}.blood.in", target / "publish.blood")
    for name in ("platform", "entry"):
        shutil.copy(ROOT / f"native/{name}.{system}.blood.in", target / f"{name}.blood")
    if windows:
        shutil.copy(ROOT / "native/window.blood.in", target / "window.blood")
    for name in RULES:
        # Only the shared library needs C exports, see experiments/windows/build.ps1.
        text = (ROOT / f"{name}.blood").read_text(encoding="utf-8")
        (target / f"{name}.blood").write_text(
            re.sub(r'(?m)^@export\("\w+"\)\n', "", text), encoding="utf-8", newline="\n")
    if windows:
        libraries(target)


def symbols(target):
    """The C functions that each extern service of the staged sources names."""
    found = {}
    for file in target.glob("*.blood"):
        for body in re.findall(r"(?ms)^extern service \w+ \{\n(.*?)^\}", file.read_text(encoding="utf-8")):
            for name in re.findall(r'= "(\w+)"$', body, re.M):
                found[name] = None
    return sorted(found)


SYSTEM = {
    "user32": "CreateWindowExW DestroyWindow IsWindow PeekMessageW IsDialogMessageW TranslateMessage "
              "DispatchMessageW SendMessageW EnableWindow SetProcessDPIAware GetDpiForSystem MessageBoxW "
              "FlashWindow SetWindowTextW GetWindowTextW PostMessageA",
    "gdi32": "CreateFontW",
    "comdlg32": "GetOpenFileNameW",
    "crypt32": "CryptProtectData CryptUnprotectData",
    "shell32": "ShellExecuteW DragAcceptFiles DragQueryFileW DragFinish",
}


def libraries(target):
    """The manifest allows exactly these functions, each from a known library."""
    names, ssl, crypto = symbols(target), [], []
    system = {name: library for library, text in SYSTEM.items() for name in text.split()}
    for name in names:
        if re.match("SSL_|TLS_", name):
            ssl.append(name)
        elif re.match("(BIO|X509|X509V3|EVP|PEM|ASN1|RAND|ERR)_", name):
            crypto.append(name)
    quoted = ",".join(f'"{name}"' for name in names)
    used = sorted({system.get(name, "kernel32") for name in names} - {"kernel32"})
    libs = ",".join(f'"{name}"' for name in ["kernel32", *used, "libssl", "libcrypto"]
                    if name.startswith("lib") or name in ("kernel32", *used)
                    )
    (target / "package.blood").write_text(f'''Package {{
    name: "peerweft"
    version: "0.1.0"
    entry: "peerweft.main"
    ffi: Ffi {{
        symbols: [{quoted}]
        windows: Link {{ libs: [{libs}], lib_dirs: ["imports"], ld_flags: ["-Wl,/SUBSYSTEM:WINDOWS"] }}
    }}
}}
''', encoding="utf-8")
    (target / "imports").mkdir()
    for library, functions in (("libssl", ssl), ("libcrypto", crypto)):
        (target / f"{library}.def").write_text(
            "\n".join([f"LIBRARY {library}-3.dll", "EXPORTS", *functions]) + "\n")


if __name__ == "__main__":
    stage(Path(sys.argv[2]), sys.argv[1])
