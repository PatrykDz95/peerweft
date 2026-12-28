"""Drive the real window of the native application from outside.

The program has no test mode. This script presses the same buttons as a person
and uses the current desktop as the second device. Windows only.
"""

import ctypes as C
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as W
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import Desk, background, ok, until

user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
user.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, C.c_void_p, W.UINT, W.UINT, C.c_void_p]
user.GetDlgItem.argtypes, user.GetDlgItem.restype = [W.HWND, C.c_int], W.HWND
user.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user.IsWindowEnabled.argtypes = [W.HWND]
user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
kernel.GlobalAlloc.argtypes, kernel.GlobalAlloc.restype = [W.UINT, C.c_size_t], C.c_void_p
kernel.GlobalLock.argtypes, kernel.GlobalLock.restype = [C.c_void_p], C.c_void_p
kernel.GlobalUnlock.argtypes = [C.c_void_p]
VISITOR = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

INVITE, PAUSE, STOP, EDIT, CALL, LIST, CHOOSE, SEND, FOLDER, FORGET, YES, NO = range(21, 33)
INFO, STATUS, FILE, ASK, CODE, WORK = 101, 102, 104, 105, 106, 107


def ask(hwnd, message, w=0, buffer=None):
    result = C.c_size_t()
    if not user.SendMessageTimeoutW(hwnd, message, w, buffer, 2, 8000, C.byref(result)):
        raise OSError(f"The window {hwnd} does not answer: {C.get_last_error()}")
    return result.value


def text(hwnd):
    buffer = C.create_unicode_buffer(2048)
    ask(hwnd, 0x0D, 2048, buffer)
    return buffer.value


def windows(pid):
    found = []

    def visit(hwnd, _):
        owner = W.DWORD()
        user.GetWindowThreadProcessId(hwnd, C.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    user.EnumWindows(VISITOR(visit), 0)
    return found


def kind(hwnd):
    buffer = C.create_unicode_buffer(64)
    user.GetClassNameW(hwnd, buffer, 64)
    return buffer.value


class Window:
    def __init__(self, binary, home):
        self.home, self.hwnd = home / "PeerweftBlood", None
        self.proc = subprocess.Popen([binary], env=dict(os.environ, LOCALAPPDATA=str(home)))
        self.hwnd = until(lambda: self.find("#32770"), 20)
        until(lambda: text(self.item(STATUS)) == "Gotowe", 20)

    def find(self, cls):
        if self.proc.poll() is not None:
            raise AssertionError(f"Ended with {self.proc.returncode}")
        return next((h for h in windows(self.proc.pid) if kind(h) == cls and h != self.hwnd), None)

    def item(self, number):
        return until(lambda: user.GetDlgItem(self.hwnd, number) or self.alive())

    def alive(self):
        if self.proc.poll() is not None:
            raise AssertionError(f"Ended with {self.proc.returncode}")

    def read(self, number):
        return text(self.item(number))

    def click(self, number, wait=True):
        button = self.item(number)
        until(lambda: user.IsWindowEnabled(button))
        if wait:
            ask(button, 0xF5)
        else:
            user.PostMessageW(button, 0xF5, 0, 0)

    def write(self, number, value):
        ask(self.item(number), 0x0C, 0, C.create_unicode_buffer(value))

    def dialog(self, button, value=None):
        """Answer a dialog of Windows: 1 OK or Open, 6 yes, 7 no."""
        box = until(lambda: self.find("#32770"))
        if value is not None:
            # The combined edit box for the file name.
            until(lambda: user.GetDlgItem(box, 0x47C))
            time.sleep(1)
            ask(user.GetDlgItem(box, 0x47C), 0x0C, 0, C.create_unicode_buffer(value))
        user.PostMessageW(user.GetDlgItem(box, button), 0xF5, 0, 0)
        until(lambda: box not in windows(self.proc.pid))

    def drop(self, path):
        data = (20).to_bytes(4, "little") + bytes(12) + (1).to_bytes(4, "little")
        data += (str(path) + "\0\0").encode("utf-16-le")
        memory = kernel.GlobalAlloc(0x2042, len(data))
        C.memmove(kernel.GlobalLock(memory), data, len(data))
        kernel.GlobalUnlock(memory)
        user.PostMessageW(self.hwnd, 0x233, memory, 0)

    def close(self):
        user.PostMessageW(self.hwnd, 0x10, 0, 0)
        assert self.proc.wait(15) == 0


def picture(window, name):
    """Print a small screenshot of the test window into the log."""
    import base64

    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])
    user.SetForegroundWindow(window.hwnd)
    time.sleep(.5)
    image = app.primaryScreen().grabWindow(int(window.hwnd))
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = base64.b64encode(bytes(buffer.data())).decode()
    print("BEGIN", name)
    for i in range(0, len(data), 160):
        print(data[i:i + 160])
    print("END", name, flush=True)


def workers(binary):
    listing = subprocess.run(["tasklist", "/fo", "csv", "/nh", "/fi", f"imagename eq {binary.name}"],
                             capture_output=True, text=True).stdout
    return listing.count(binary.name)


def main(binary):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        desk = Desk(root / "biurko", "Biurko 🖥")
        window = Window(binary, root)
        try:
            assert (window.home / "private.pem").read_text().startswith("-----BEGIN ENCRYPTED")
            assert json.loads((window.home / "key-store.json").read_text())["store"] == "dpapi"
            until(lambda: "(Blood)   |   " in window.read(INFO))
            picture(window, "start.png")
            ok("Window and identity in DPAPI")

            second = subprocess.Popen([binary], env=dict(os.environ, LOCALAPPDATA=str(root)))
            box = until(lambda: next((h for h in windows(second.pid) if kind(h) == "#32770"), None))
            user.PostMessageW(box, 0x10, 0, 0)
            assert second.wait(10) == 20
            ok("One window per profile")

            # Refuse first, then accept. The desktop calls the address on the screen.
            for accept in (False, True):
                desk.asked.clear()
                desk.reply = lambda text: True
                window.click(INVITE)
                shown = until(lambda: "wpisz" in window.read(STATUS) and window.read(STATUS))
                port = int(shown.split("  lub  ")[0].rpartition(":")[2])
                job = background(desk.node.pair, "127.0.0.1", port)
                code = until(lambda: window.read(CODE), 20)
                until(desk.code)
                assert code == desk.code() and "Biurko 🖥" in window.read(ASK)
                if accept:
                    picture(window, "pair.png")
                window.click(YES if accept else NO)
                job["thread"].join(15)
                assert ("error" in job) != accept, job
                until(lambda: ("Sparowano" if accept else "Nie sparowano") in window.read(STATUS))
                until(lambda: ask(window.item(LIST), 0x18B) == int(accept))
            ok("Pairing: refuse and accept in the window")
            peer = job["value"]

            # A file for this computer.
            path = root / "raport & plan.txt"
            path.write_bytes(b"tekst" * 90000)
            for number, answer in ((NO, "Odmowa"), (YES, None)):
                job = background(desk.node.push, peer, path)
                until(lambda: "raport & plan.txt" in window.read(ASK), 20)
                window.click(number)
                job["thread"].join(20)
                assert (answer in str(job["error"])) if answer else "error" not in job, job
            # The next question may arrive before the window sees the last one end.
            decision, question = window.home / "decision-file", window.home / "question-file"
            for _ in range(15):
                # Accepting the second one keeps the limit for refusals away.
                for name, button in (("pierwszy.txt", NO), ("drugi.txt", YES)):
                    temp = window.home / "next"
                    temp.write_text(json.dumps(dict(device="Biurko", name=name, size=1, id="1")))
                    until(lambda: _replace(temp, question))
                    until(lambda: name in window.read(ASK))
                    window.click(button)
                    until(decision.exists)
                    decision.unlink()
                until(lambda: _replace(question, window.home / "old"))
                until(lambda: not window.read(ASK))
            ok("Questions in quick succession")
            got = window.home / "Odebrane" / path.name
            assert got.read_bytes() == path.read_bytes()
            assert "ZoneId=3" in Path(f"{got}:Zone.Identifier").read_text()
            until(lambda: "Odebrano" in window.read(WORK))
            ok("Receiving: refuse and accept in the window")

            # A file for the desktop, once from the dialog and once dropped.
            for number, name in enumerate(("z okna dialogowego ł.bin", "upuszczony & plik.bin")):
                path = root / name
                path.write_bytes(os.urandom(600000 + number))
                if number:
                    window.drop(path)
                else:
                    window.click(CHOOSE, wait=False)
                    window.dialog(1, str(path))
                until(lambda: name in window.read(FILE))
                assert not (desk.node.inbox / name).exists(), "Sent without a click"
                window.click(SEND)
                got_file = desk.node.inbox / name
                until(lambda: got_file.exists() and "potwierdziła" in window.read(WORK), 20)
                assert got_file.read_bytes() == path.read_bytes()
            picture(window, "sent.png")
            ok("Sending: dialog and drop")

            # Pause closes the door and answers "no".
            job = background(desk.node.push, peer, root / "raport & plan.txt")
            until(lambda: "raport" in window.read(ASK), 20)
            window.click(PAUSE)
            job["thread"].join(20)
            assert "error" in job, job
            assert not user.IsWindowEnabled(window.item(YES)) and not user.IsWindowEnabled(window.item(SEND))
            try:
                desk.node.ping(peer)
                raise AssertionError("Answered while paused")
            except (OSError, EOFError, ValueError):
                pass
            window.click(PAUSE)
            until(lambda: _ping(desk, peer), 20)
            ok("Pause")

            # Closing refuses an open question. A restart keeps the pairing.
            job = background(desk.node.push, peer, root / "raport & plan.txt")
            until(lambda: "raport" in window.read(ASK), 20)
            window.close()
            job["thread"].join(20)
            assert "error" in job and len(list(got.parent.iterdir())) == 1
            assert not workers(binary)
            window = Window(binary, root)
            until(lambda: _ping(desk, peer), 20)
            ok("Close and restart")

            # A crash of the window must not leave a listening process.
            window.proc.kill()
            window.proc.wait()
            until(lambda: not workers(binary))
            window = Window(binary, root)

            # The other direction: this program calls the desktop.
            window.click(FORGET, wait=False)
            window.dialog(6)
            until(lambda: ask(window.item(LIST), 0x18B) == 0)
            try:
                desk.node.ping(peer)
                raise AssertionError("Answered a removed device")
            except (OSError, EOFError, ValueError):
                pass
            window.write(EDIT, "przykład.pl:80")
            window.click(CALL)
            until(lambda: "Wpisz adres" in window.read(STATUS))
            desk.asked.clear()
            desk.node.toggle_invitation()
            window.write(EDIT, f"127.0.0.1:{desk.node.pairport}")
            window.click(CALL)
            code = until(lambda: window.read(CODE), 20)
            until(desk.code)
            assert code == desk.code()
            window.click(YES)
            until(lambda: "Sparowano" in window.read(STATUS))
            until(lambda: _ping(desk, peer), 20)
            window.close()
            ok("Crash, removal and pairing by address")
        finally:
            if window.proc.poll() is None:
                window.proc.kill()
            desk.node.close()


def _replace(source, target):
    try:
        source.replace(target)
        return True
    except PermissionError:
        return False


def _ping(desk, peer):
    try:
        return desk.node.ping(peer)
    except (OSError, EOFError, ValueError):
        return None


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
