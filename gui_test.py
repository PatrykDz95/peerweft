"""Exercise actual Qt windows and mTLS with a throwaway isolated profile."""

import os

os.environ["PW_LOOP"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import base64
import hashlib
import tempfile
import threading
import time
from pathlib import Path

from unittest.mock import patch

from desktop import (
    STYLE,
    DirectDialog,
    QApplication,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    Qt,
    Window,
    key_status,
    locked_out,
    pace,
    progress,
)
from dialogs import Settings
from direct import unavailable
import keystore
import node
from node import Node
from profiles import locate, selected


def wait(predicate):
    for _ in range(500):
        app.processEvents()
        if predicate():
            return
        time.sleep(0.025)
    raise RuntimeError("Timeout")


def direct_trial(w, peer, folder):
    """Click through both sides of the exchange in two real windows."""
    w.select(peer.uid)
    with patch("desktop.choose_action",
                      return_value=("Połączenie bezpośrednie (eksperyment)", True)):
        w.options_dialog()
    a = w.dialogs[peer.uid]
    assert a.isVisible() and "Brak próby" in a.state.text()
    if unavailable():
        assert not a.create.isEnabled() and "NETWORK.md" in a.note.text()
        a.close()
        print("Direct trial skipped: optional transport unavailable")
        return

    class Other:
        n = peer
        message = w.message

    b = DirectDialog(w, peer.uid)
    b.ui, b.k = Other, w.n.uid
    b.show()

    def save(dialog, name):
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(folder / name), "")):
            dialog.save.click()

    def open_file(dialog, name):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(folder / name), "")):
            dialog.open.click()

    def status(dialog, code):
        def check():
            dialog.refresh()
            return not dialog.working and dialog.STATES[code] in dialog.state.text()
        wait(check)

    with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
        # Cancel, then both sides make an offer.
        a.create.click()
        assert not a.create.isEnabled()
        status(a, "waiting")
        assert "przez STUN" not in a.note.text()
        with patch.object(w.n.direct, "unmapped", return_value=True):
            a.refresh()
            assert "Nie uzyskano użytecznego adresu przez STUN" in a.note.text()
        a.end.click()
        assert not a.text and a.create.isVisible()
        for dialog in (a, b):
            dialog.create.click()
            status(dialog, "waiting")
            assert dialog.save.isVisible() and "Zostało" in dialog.state.text()
        low, high = sorted((a, b), key=lambda x: x.ui.n.uid)
        save(low, "oferta")
        save(low, "oferta.pwinvite")
        assert "już istnieje" in low.error
        high.copy.click()
        low.paste.click()
        wait(lambda: not low.working)
        assert "Oba urządzenia" in low.note.text()
        # The first window can be closed and opened again without losing the offer.
        low.close()
        low.show()
        assert low.text and low.save.isVisible()
        (folder / "zepsuta.pwinvite").write_text("nie zaproszenie")
        open_file(high, "zepsuta.pwinvite")
        wait(lambda: not high.working)
        assert "nie jest prawidłowe" in high.note.text() and high.text
        open_file(high, "oferta.pwinvite")
        status(high, "answered")
        assert high.save.text() == "Zapisz odpowiedź"
        save(high, "odpowiedz")
        assert low.open.text() == "Wczytaj odpowiedź"
        open_file(low, "odpowiedz.pwinvite")
        for dialog in (low, high):
            status(dialog, "authenticated")
            assert not dialog.text and not dialog.save.isVisible()
            assert "adres lokalny" in dialog.note.text()
        assert w.grab() and a.grab().save(str(Path(tempfile.gettempdir()) / "direct.png"))
        w.refresh()
        assert "(ICE)" in w.details.text() and "ICE" in w.status(peer.uid)
        w.chat.setText("Bezpośrednio")
        w.saybtn.click()
        wait(lambda: any("Bezpośrednio" in row[2] for row in peer.history()))
        assert w.n.mesh.routes[peer.uid].kind == "ice"
        payload = folder / "direct-test.bin"
        payload.write_bytes(os.urandom(600001))
        w.files(peer.uid, [payload])
        received = peer.inbox / payload.name
        wait(lambda: received.is_file() and not w.n.jobs)
        assert received.read_bytes() == payload.read_bytes()
        assert w.n.mesh.routes[peer.uid].kind == "ice"
        assert a.report.isVisible()
        with patch("desktop.QMessageBox") as box:
            box.return_value.clickedButton.return_value = None
            previous = QApplication.clipboard().text()
            a.report.click()
            preview = box.return_value.setText.call_args.args[0]
            assert "600001 B" in preview and "host / host" in preview
            assert payload.name not in preview and peer.uid not in preview
            assert QApplication.clipboard().text() == previous
        # Loss is visible and never hidden by the working LAN path.
        b.end.click()
        status(a, "disconnected")
        assert a.end.text() == "Przywróć zwykłe połączenie" and a.end.isVisible()
        w.refresh()
        assert a.STATES["disconnected"] in w.details.text()
        a.end.click()
        status(a, "")
        assert not a.end.isVisible() and not a.report.isVisible()
    w.n.ping(peer.uid)
    assert w.n.mesh.routes[peer.uid].kind == "tcp"
    # A STUN operator is used only after the user names one and agrees.
    for value, agree, expected in (("stun.example.org", False, None),
                                   ("stun.example.org", True, ("stun.example.org", 3478)),
                                   ("zła nazwa", True, ("stun.example.org", 3478)),
                                   ("", False, None)):
        with patch.object(QInputDialog, "getText", return_value=(value, True)), \
                patch.object(w, "ask_local", return_value=agree):
            w.stun_settings()
        assert w.n.direct.stun == expected
        a.refresh()
        assert ("stun.example.org:3478" in a.note.text()) == bool(expected)
    w.toggle()
    a.refresh()
    assert not a.create.isEnabled()
    w.toggle()
    b.timer.stop()
    a.close()
    b.close()


class Browser:
    """A phone on its own thread. The tests of the guest link explain the parts."""

    def __init__(self, url):
        from test_web_guest import Phone
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.phone = self.do(self.create(Phone, url.partition("#")[2]))

    async def create(self, kind, code):
        phone = kind(code)
        with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]):
            await phone.connect()
        return phone

    def do(self, work):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(10)

    def send(self, data, kind=3):
        self.loop.call_soon_threadsafe(self.phone.channel.send, self.phone.frame(data, kind))

    def close(self):
        self.do(self.phone.close())
        self.loop.call_soon_threadsafe(self.loop.stop)


def inside(panel, buttons):
    """No text is long enough to push a button out of its window."""
    app.processEvents()
    for b in buttons:
        right = b.mapTo(panel, b.rect().topRight()).x()
        assert b.isVisible() and 0 < right < panel.width(), (b.accessibleName() or b.text(), right)


def transfer_trial(app, w, peer, folder):
    """The transfers window: a waiting file, a stopped one in each direction, a folder."""
    release = threading.Event()
    peer.ask = lambda _: release.wait(20)
    first = folder / "duży & film.mp4"
    first.write_bytes(os.urandom(3000000))
    w.files(peer.uid, [first])
    w.transfers()
    wait(lambda: any(w.outbox.sending))
    w.refresh()
    (kind, _), = w.panel.rows
    row, = w.panel.rows.values()
    assert kind == "out" and row.name.textFormat() == Qt.PlainText and first.name in row.name.text()
    assert "Czeka na drugą stronę" in row.state.text() and "(1)" in w.transfers_button.text()
    row.show_state("↑ " + "bardzo_długa_nazwa" * 12 + ".mp4", "Od " + "x" * 45, 1, 2, "Przerwij")
    inside(w.panel, [row.button])
    row.button.click()
    wait(lambda: not w.outbox.sending)
    w.refresh()
    assert not w.panel.rows and w.panel.empty.isVisible()
    release.set()
    wait(lambda: not peer.busy)
    peer.ask = lambda _: True

    # An incoming file that this person stops.
    reached, going = threading.Event(), threading.Event()
    real = node.send

    def slow(s, kind, data):
        real(s, kind, data)
        if kind == 4 and isinstance(data, bytes) and len(data) > 5000:
            reached.set()
            going.wait(10)

    with patch.object(node, "send", slow):
        worker = threading.Thread(target=lambda: refused(peer.push, w.n.uid, first))
        worker.start()
        wait(reached.is_set)
        wait(lambda: w.n.incoming and w.n.jobs)
        w.refresh()
        app.processEvents()
        assert w.panel.grab().save(str(Path(tempfile.gettempdir()) / "transfers.png"))
        ((kind, _), row), = w.panel.rows.items()
        assert kind == "in" and row.bar.isVisible()
        row.button.click()
        wait(lambda: not w.n.incoming)
        going.set()
        worker.join(10)
    assert not (w.n.inbox / first.name).exists() and not list(w.n.path.glob("*.part"))
    w.n.stopped.clear()

    # A dropped folder asks once and arrives as one ZIP.
    place = tempfile.TemporaryDirectory()
    album = Path(place.name) / "Album"
    album.mkdir()
    (album / "a.txt").write_text("a")
    (album / ".ukryty").write_text("b")
    asked = []
    with patch.object(w, "ask", lambda text: asked.append(text) or True):
        w.files(peer.uid, [str(album)])
        wait(lambda: (peer.inbox / "Album.zip").exists())
    assert len(asked) == 1 and "Pliki: 1, razem 1 B" in asked[0] and "ukryte pozycje: 1" in asked[0]
    with patch.object(w, "ask", lambda text: False):
        w.send_folder(peer.uid, album)
        wait(lambda: "Nie wysłano folderu" in w.footer.text())
    # The profile itself is never packed.
    with patch.object(w, "ask", side_effect=AssertionError("Asked")):
        w.send_folder(peer.uid, folder)
        wait(lambda: "zawiera profil" in w.footer.text())
    place.cleanup()
    w.panel.close()
    wait(lambda: not w.outbox.items())


def refused(call, *args):
    try:
        call(*args)
    except (OSError, EOFError, ValueError):
        return
    raise AssertionError("Finished a stopped transfer")


def guest_trial(w, folder):
    from urllib.request import urlopen

    from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent, QKeyEvent

    if unavailable():
        w.phone_dialog()
        assert "NETWORK.md" in w.footer.text() and not w.guest
        return
    import guest_dialog
    from guest_dialog import GuestDialog

    assert [guest_dialog.amount(n) for n in (0, 999, 1500, 3_249_000, 250_000_000, 4 << 30)] == [
        "0 B", "999 B", "1,5 kB", "3,2 MB", "250 MB", "4,3 GB"]
    for url in ("http://example.org/", "https://example.org/shared/", "https://a@b.test/"):
        try:
            GuestDialog(w, url)
        except ValueError:
            continue
        raise AssertionError("Unexpected web origin")
    before = w.web_origin
    with patch.object(QInputDialog, "getText", return_value=("https://web.example.org/", True)):
        with patch.object(w, "ask_local", return_value=False):
            w.phone_origin()
            assert w.web_origin == before
        with patch.object(w, "ask_local", return_value=True):
            w.phone_origin()
            assert w.web_origin == "https://web.example.org/"
    w.web_origin = before
    from PySide6.QtGui import QImage
    photo = folder / "test.png"
    sample = QImage(800, 400, QImage.Format_RGB32)
    sample.fill(Qt.green)
    assert sample.save(str(photo))
    assert guest_dialog.thumbnail(folder, photo.name).width() == 520
    dated = folder / "Telefon" / "2026" / "12" / "copy.jpg"
    dated.parent.mkdir(parents=True)
    assert sample.save(str(dated))
    assert guest_dialog.thumbnail(folder, str(dated.relative_to(folder))).width() == 520
    invalid = folder / "fake.jpg"
    invalid.write_bytes(b"<svg></svg>")
    for name in (invalid.name, "../test.png", "fake.svg", "Telefon/2026/../test.png"):
        try:
            guest_dialog.thumbnail(folder, name)
        except ValueError:
            continue
        raise AssertionError("Invalid photo accepted")
    hosted = GuestDialog(w, "https://web.example.org/")
    assert hosted.consent.isHidden() and hosted.start_button.isEnabled()
    old = w.n.direct.stun
    w.n.direct.stun = ("stun.example.org", 3478)
    hosted.offer()
    assert hosted.remote.isEnabled() and not hosted.remote.isChecked()
    assert not hosted.full.isEnabled()
    hosted.remote.click()
    assert hosted.full.isEnabled() and not hosted.full.isChecked()
    hosted.full.click()
    hosted.remote.click()
    assert not hosted.full.isEnabled() and not hosted.full.isChecked()
    hosted.remote.click()
    w.n.direct.stun = None
    hosted.begin()
    assert not hosted.link and not hosted.start_button.isEnabled()
    hosted.offer()
    assert not hosted.remote.isChecked() and not hosted.remote.isEnabled()
    w.n.direct.stun = old
    assert hosted.allowed.count() == 1 and not hosted.remove_pin.isEnabled()
    hosted.phones.remember("A" * 64, "Test phone")
    hosted.offer()
    assert hosted.allowed.count() == 2 and hosted.allowed.currentData() is None
    hosted.allowed.setCurrentIndex(1)
    assert hosted.allowed.currentData() == "A" * 64
    hosted.remove_pin.click()
    assert hosted.allowed.count() == 1 and not hosted.phones.entries()
    for _ in range(21):
        hosted.route = "LAN"
        hosted.record("secret.example/123456")
    hosted.stop()
    assert len(w.n.phone_history) == 20
    assert all(row.endswith("Przerwano.") for row in w.n.phone_history)
    hosted.route = "STUN"
    hosted.conclude("secret", "mapping")
    assert w.n.phone_history[0].endswith(guest_dialog.FAILURES["mapping"])
    from PySide6.QtCore import QTimer as HistoryTimer
    def clear_history():
        box = hosted.findChild(guest_dialog.QMessageBox)
        next(b for b in box.buttons() if b.text() == "Wyczyść").click()
    HistoryTimer.singleShot(0, clear_history)
    hosted.history()
    assert not w.n.phone_history
    from types import SimpleNamespace
    import queue
    import tempfile as test_temp
    hosted.link = SimpleNamespace(phone_pin="A" * 64, grants=guest_dialog.DOWNLOAD, outbox=queue.Queue())
    hosted.live = True
    hosted.controls(True)
    assert hosted.organize.isHidden()
    hosted.link.grants |= guest_dialog.UPLOAD
    hosted.link.store = guest_dialog.Store(w.n)
    hosted.controls(True)
    hosted.organize.click()
    assert hosted.link.store.organize
    hosted.controls(True)
    assert not hosted.link.store.organize
    hosted.update_session(hosted.turn, "progress", ("↓ test.png", 33, 100))
    assert hosted.progress.value() == 33 and not hosted.progress.isHidden()
    hosted.update_session(hosted.turn, "saved", "test.png")
    assert not hosted.preview.isHidden() and hosted.progress.isHidden()
    with test_temp.TemporaryDirectory() as shared:
        (Path(shared) / "photo.jpg").write_bytes(b"test")
        with patch.object(QFileDialog, "getExistingDirectory", return_value=shared):
            with patch.object(w, "ask_local", return_value=False):
                hosted.share_button.click()
                wait(hosted.share_button.isEnabled)
                assert hosted.link.outbox.empty()
            with patch.object(w, "ask_local", return_value=True):
                hosted.share_button.click()
                wait(lambda: not hosted.link.outbox.empty())
                cmd, manifest = hosted.link.outbox.get()
                assert cmd == "share" and len(manifest.items) == 1
                hosted.update_session(hosted.turn, "sharing", manifest.label)
                hosted.share_button.click()
                assert hosted.link.outbox.get_nowait() == ("share", None)
    hosted.live = False
    hosted.link = None
    hosted.deleteLater()
    codes, draw = [], guest_dialog.qr

    def shown():
        """Start and return the address inside the QR code on the screen."""
        codes.clear()
        assert not d.consent.isChecked() and not d.start_button.isEnabled()
        d.begin()
        assert not d.page and not d.link
        d.consent.click()
        assert d.start_button.isEnabled()
        d.start_button.click()
        assert not d.consent.isChecked()
        wait(lambda: codes and d.pages.currentIndex() == 1)
        assert not d.image.pixmap().isNull() and codes[0].partition("#")[0] in d.status.text()
        assert codes[0].partition("#")[2] not in d.status.text() + d.scanning.text()
        return codes[0]

    def reachable(url):
        try:
            with urlopen(url.partition("#")[0], timeout=2) as page:
                return b"Peerweft" in page.read()
        except OSError:
            return False

    with patch.object(guest_dialog, "qr", lambda url: codes.append(url) or draw(url)):
        w.phone_dialog()
        d = w.guest
        # Nothing listens before the person agrees.
        assert d.isVisible() and d.pages.currentIndex() == 0 and not d.page and not d.link
        assert "bez szyfrowania" in d.intro.text()
        url = shown()
        assert "Zostało" in d.scanning.text() and reachable(url)
        d.close()
        wait(lambda: not d.worker.is_alive() and not reachable(url))
        assert d.image.pixmap().isNull()

        # The person sees another code than the phone shows.
        w.phone_dialog()
        assert w.guest is d and d.pages.currentIndex() == 0
        phone = Browser(shown())
        wait(lambda: d.pages.currentIndex() == 2)
        d.differ.click()
        assert phone.do(phone.phone.text()) == "declined"
        wait(lambda: d.pages.currentIndex() == 0)
        assert d.status.text() == "Odrzucono połączenie."
        phone.close()

        url = shown()
        phone = Browser(url)
        wait(lambda: d.pages.currentIndex() == 2)
        assert d.code.text().replace(" ", "") == phone.phone.own.replace(":", "")[:16]
        wait(lambda: not reachable(url))
        d.match.click()
        assert phone.do(phone.phone.text()) == "ready"
        wait(lambda: d.live and d.pages.currentIndex() == 3)
        assert d.share_button.isHidden()
        phone.send("Zdjęcia z wakacji".encode())
        wait(lambda: "Telefon · Zdjęcia z wakacji" in d.transcript.toPlainText())
        d.entry.setText("Dzięki <b>")
        d.entry.returnPressed.emit()
        assert phone.do(phone.phone.text()) == "Dzięki <b>" and not d.entry.text()
        phone.send(b'O\x01["IMG_1.HEIC",5]', 4)
        wait(d.request.isVisible)
        assert d.question.text() == "Telefon wysyła IMG_1.HEIC (5 B)"
        d.decide(True)
        assert phone.do(phone.phone.got.get())[8:] == b"Y\x01"
        phone.send(b"D\x01photo", 4)
        phone.send(b"E\x01" + hashlib.sha256(b"photo").digest(), 4)
        wait(lambda: "↓ IMG_1.HEIC · odebrano" in d.transcript.toPlainText())
        assert (w.n.inbox / "IMG_1.HEIC").read_bytes() == b"photo" and not d.request.isVisible()
        assert phone.do(phone.phone.got.get())[8:] == b"V\x01"

        # Files dropped on the window.
        (folder / "dla telefonu.txt").write_text("x")
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(folder / "dla telefonu.txt"))])
        d.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        assert phone.do(phone.phone.got.get())[8:] == b'O\x01["dla telefonu.txt", 1]'
        phone.send(b"N\x01", 4)
        wait(lambda: "↑ dla telefonu.txt · telefon odrzucił" in d.transcript.toPlainText())

        # Escape must not end a session by accident.
        QApplication.sendEvent(d, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        assert d.isVisible() and d.live

        # Pausing ends the session but keeps the transcript on the screen.
        w.toggle()
        wait(lambda: not d.live and not d.worker.is_alive())
        assert "wstrzymana" in d.status.text() and "Dzięki <b>" in d.transcript.toPlainText()
        assert not d.entry.isEnabled() and d.again.isVisibleTo(d)
        d.again.click()
        assert not d.start_button.isEnabled() and not d.transcript.toPlainText()
        w.toggle()
        phone.close()
        d.close()
        w.phone_dialog()
        assert not d.start_button.isEnabled()

        # An expired code.
        clock = time.monotonic
        shown()
        with patch.object(guest_dialog.time, "monotonic", lambda: clock() + 121), \
                patch("web_guest.time.monotonic_ns", lambda: int((clock() + 121) * 1e9)):
            wait(lambda: d.pages.currentIndex() == 0)
        assert d.status.text() == "Kod wygasł."
        assert not d.consent.isChecked() and not d.start_button.isEnabled()
        d.close()
        wait(lambda: not d.worker.is_alive())


def readout():
    first = pace(None, 10.0, 0)
    assert first == (10.0, 0, 0.0)
    assert pace(first, 10.1, 999) is first
    second = pace(first, 11.0, 8_250_000)
    assert second[2] == 8_250_000
    # A resumed transfer starts over instead of showing a negative speed.
    assert pace(second, 12.0, 0) == (12.0, 0, 0.0)
    assert progress("↑ a.bin", 0, 0, 0) == "↑ a.bin   0%"
    assert progress("↑ a.bin", 10, 10, 5) == "↑ a.bin   100%"
    assert progress("↑ a.b", 10**6, 9 * 10**6, 8.25e6) == "↑ a.b   11%   8,2 MB/s   ok. 1 s"
    assert progress("x", 0, 10**7, 5e4) == "x   0%   50 kB/s   ok. 4 min"
    assert progress("x", 0, 10**10, 10**6) == "x   0%   1,0 MB/s   ok. 2,8 h"


readout()
with tempfile.TemporaryDirectory() as d:
    app = QApplication([])
    app.setStyleSheet(STYLE)
    path = Path(d)
    (path / "name").write_text("Mac mini")
    w = Window(path)
    with tempfile.TemporaryDirectory() as tmp:
        exe, shortcut = Path(tmp) / "sample.exe", Path(tmp) / "test.lnk"
        exe.touch()
        with patch.object(w, "ask_local", return_value=False):
            w.startup(exe, shortcut)
            assert not shortcut.exists()
        with patch.object(w, "ask_local", return_value=True):
            if os.name == "nt":
                w.startup(exe, shortcut)
                assert shortcut.exists()
                w.startup(exe, shortcut)
                assert not shortcut.exists()
            shortcut.write_bytes(b"other")
            w.startup(exe, shortcut)
            assert shortcut.read_bytes() == b"other"
    w.show()
    w.n.ask = lambda _: True
    peers = [
        Node(path / str(i), name, lambda q: True, "127.0.0.1")
        for i, name in enumerate(["Mini PC", "Raspberry Pi", "Laptop"])
    ]
    try:
        wait(lambda: all(p.uid in w.n.near for p in peers))
        for p in peers:
            p.toggle_invitation()
            w.n.pair("127.0.0.1", w.n.invites[p.uid])
            wait(lambda: w.n.uid in p.peers)
            w.n.ping(p.uid)
        w.refresh()
        w.select(peers[0].uid)
        w.chat.setText("Test połączenia")
        w.saybtn.click()
        wait(lambda: any("Test połączenia" in row[2] for row in peers[0].history()))
        wait(lambda: w.n.conversation(peers[0].uid))
        w.refresh()
        assert "Test połączenia" in w.thread.item(0).text()
        w.chat.setText("Szkic")
        w.select(peers[1].uid)
        assert not w.chat.text() and "Test połączenia" not in w.thread.item(0).text()
        w.restore(peers[2].uid, "Inna rozmowa")
        assert not w.chat.text()
        w.select(peers[2].uid)
        assert w.chat.text() == "Inna rozmowa"
        w.chat.clear()
        w.select(peers[0].uid)
        assert w.chat.text() == "Szkic"
        w.log_mode.click()
        assert w.chat.isHidden() and w.activity.isVisible()
        w.chat_mode.click()
        assert w.chat.text() == "Szkic"
        w.chat.clear()

        from folder_sync import SyncPrompt
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPlainTextEdit
        with tempfile.TemporaryDirectory() as shared, patch(
            "desktop.QFileDialog.getExistingDirectory", return_value=shared
        ), patch("desktop.choose_action", side_effect=[
            ("Synchronizacja dwukierunkowa…", True),
            ("Synchronizacja dwukierunkowa…", True),
            ("Synchronizacja · aktywna", True), ("Cofnij dostęp", True)
        ]), patch.object(w, "ask_local", side_effect=[False, True]):
            w.options_dialog()
            assert w.key() not in w.n.sync.grants
            w.options_dialog()
            assert w.n.sync.grants[w.key()].root == Path(shared).resolve()
            w.options_dialog()
            assert w.key() not in w.n.sync.grants
        request = [SyncPrompt("Zaakceptować?\n" + "test.txt\n" * 128), threading.Event(), True]
        def inspect_sync():
            dialog = app.activeModalWidget()
            text = dialog.findChild(QPlainTextEdit)
            assert text.isReadOnly() and text.toPlainText().count("test.txt") == 128
            dialog.reject()
        QTimer.singleShot(60, inspect_sync)
        w.confirm(request)
        assert not request[2] and request[1].is_set()
        menu = w.tray_menu()
        actions = {a.text(): a for a in menu.actions()}
        assert w.transfer.shortcut().toString() == "Ctrl+O"
        assert w.transfers_button.shortcut().toString() == "Ctrl+J"
        actions["Wstrzymaj"].trigger()
        menu.aboutToShow.emit()
        assert w.n.paused and actions["Wstrzymaj"].text() == "Wznów"
        actions["Wstrzymaj"].trigger()
        assert not w.n.paused
        with patch("desktop.QFileDialog.getOpenFileNames", return_value=(["test"], "")), patch.object(w, "files") as send:
            actions["Wyślij pliki…"].trigger()
            send.assert_called_once_with(w.key(), ["test"])
        menu.deleteLater()
        start = ("Kopiuj folder co 15 s…", True)
        with tempfile.TemporaryDirectory() as folder, patch(
            "desktop.QFileDialog.getExistingDirectory", return_value=folder
        ), patch(
            "desktop.choose_action", side_effect=[start, (None, False), start,
                ("Z podfolderami · kopie ZIP", True), ("Zatrzymaj kopie", True)]
        ):
            w.options_dialog()
            assert w.key() not in w.backup.rules
            w.options_dialog()
            assert w.backup.rules[w.key()]["recursive"]
            w.options_dialog()
            assert w.key() not in w.backup.rules

        def replaced(*args):
            w.n.mesh._reset_path(peers[0].uid)
            return "Przyjmuj pliki bez pytania", True

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        def select_action():
            modal = app.activeModalWidget()
            next(b for b in modal.findChildren(QPushButton) if b.text() == "Anuluj").click()
        QTimer.singleShot(50, select_action)
        w.options_dialog()
        assert not w.n.peers[peers[0].uid]["auto"]
        with patch("desktop.choose_action", replaced):
            w.options_dialog()
        assert w.n.peers[peers[0].uid]["auto"]
        with patch.object(w.n, "call", side_effect=OSError("offline")):
            w.chat.setText("Niedoręczona")
            w.saybtn.click()
            wait(lambda: w.chat.text() == "Niedoręczona")
        w.chat.clear()
        f = path / "ORION-R4.stl"
        f.write_bytes(os.urandom(600000))
        w.files(w.key(), [f])
        wait(lambda: (peers[0].inbox / f.name).exists())
        assert (peers[0].inbox / f.name).read_bytes() == f.read_bytes()
        with patch("desktop.choose_action", return_value=("Zmień nazwę DNS", True)), \
                patch.object(QInputDialog, "getText", return_value=("studio", True)):
            w.peer_network(peers[0].uid)
        assert "studio.peerweft.home.arpa" in w.details.text()
        w.select(peers[1].uid)
        from web_guest import Phones
        a = Phones(w.n, "https://a.example/")
        b = Phones(w.n, "https://b.example/")
        pin = "B" * 64
        a.remember(pin, "Test", 1)
        b.remember(pin, "Test", 2)
        settings = Settings(w)
        settings.tabs["trust"].click()
        first = ("phone", a.origin, pin)
        with patch.object(w, "ask_local", return_value=False):
            settings.buttons[first].click()
            settings.buttons[("pc", peers[0].uid)].click()
        assert a.entries() and peers[0].uid in w.n.peers
        with patch.object(w, "ask_local", return_value=True):
            a.change(pin, 3)
            settings.buttons[first].click()
            assert a.entries()
            settings.buttons[first].click()
            assert not a.entries() and b.entries()
            settings.buttons[("phone", b.origin, pin)].click()
        assert "Usunięto telefon" in w.n.security_events[0]
        settings.buttons["events"].click()
        assert not w.n.security_events
        settings.tabs["general"].click()
        assert not {"dns", "stun", "origin", "fresh"} & set(settings.buttons)
        settings.tabs["security"].click()
        archive = path / "sample.zip"
        archive.write_bytes(b"test")
        for checksum, result in [(hashlib.sha256(b"test").hexdigest(), "Suma zgodna"),
                                 ("0" * 64, "Suma niezgodna"), ("bad", "Nie sprawdzono")]:
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(archive), "")), \
                    patch.object(QInputDialog, "getText", return_value=(checksum, True)):
                settings.buttons["package"].click()
                wait(lambda: not settings.checking)
                assert settings.result.startswith(result)
        settings.tabs["network"].click()
        with patch.object(QInputDialog, "getText", return_value=("studio.peerweft.home.arpa", True)):
            settings.buttons["find"].click()
        assert w.key() == peers[0].uid
        settings.tabs["general"].click()
        with patch.object(w, "ask_local", return_value=True):
            settings.buttons["visible"].click()
            assert w.n.hidden and settings.buttons["visible"].text() == "Pokaż"
            settings.buttons["visible"].click()
        assert not w.n.hidden
        settings.tabs["general"].click()
        assert "dns" not in settings.buttons
        settings.show()
        app.processEvents()
        for key in ("network", "trust", "security", "general"):
            settings.tabs[key].click()
            inside(settings, settings.buttons.values())
            assert settings.tabs[key].isChecked()
            assert sum(b.isChecked() for b in settings.tabs.values()) == 1
        assert settings.grab().save(str(Path(tempfile.gettempdir()) / "settings.png"))
        settings.close()
        transfer_trial(app, w, peers[0], path)
        direct_trial(w, peers[2], path)
        guest_trial(w, path)
        # The file above appears in the inbox a moment before its job ends.
        wait(lambda: not w.n.jobs)
        w.map.snapshot()
        assert w.map.timer.interval() == 100
        w.n.jobs["test"] = ("↑ a", 1, 2, peers[0].uid)
        w.map.snapshot()
        assert w.map.timer.interval() == 40
        del w.n.jobs["test"]
        with patch.object(w.n.renewal, "notice", lambda: (1, "Certyfikat wygasa")):
            w.refresh()
        assert w.certificate_warning.isVisible()
        w.refresh()
        assert not w.certificate_warning.isVisible()
        w.n.feeds["BLE"] = 0
        w.refresh()
        assert "0%" in w.ble.text()
        w.ble.click()
        w.refresh()
        assert "BLE" not in w.n.feeds and w.ble.text() == "Bluetooth"
        w.reveal.click()
        assert w.n.invitation_seconds() > 0
        w.pause.click()
        assert w.n.paused and not w.n.invitation_seconds()
        assert not w.reveal.isEnabled() and not w.pair_button.isEnabled()
        w.pause.click()
        assert not w.n.paused and not w.n.invitation_seconds()
        assert w.reveal.isEnabled() and w.pair_button.isEnabled()
        w.refresh()
        app.processEvents()
        assert w.grab().save(str(Path(tempfile.gettempdir()) / "gui.png"))
        seen = []

        def look(box):
            seen.append((box.text(), box.textFormat()))
            return QMessageBox.No

        with patch.object(QMessageBox, "exec", look):
            assert not w.ask_local("<img src='//host/x'>")
        assert seen == [("<img src='//host/x'>", Qt.PlainText)]
        assert w.n.history()
        w.ask_local = lambda _: True
        Settings(w).buttons["history"].click()
        assert not w.n.history()
        w.ask_local = lambda _: False
        w.fresh_profile()
        assert selected(path) == path and not w.n.paused
        w.ask_local = lambda _: True
        assert "niezaszyfrowany" in key_status(path)
        passwords = {}

        class Memory:
            def put(self, ident, secret):
                passwords[ident] = secret
                return ""

            def get(self, ident, _):
                if ident not in passwords:
                    raise keystore.Unavailable("test")
                return passwords[ident]

        with patch.dict(keystore.STORES, dpapi=Memory), \
                patch.object(keystore, "system", lambda: "dpapi"):
            w.fresh_profile()
            fresh = selected(path)
            assert fresh != path and w.n.paused
            assert "DPAPI" in key_status(fresh)
            # The password is gone. Closing keeps everything as it was.
            passwords.clear()
            keystore._open.clear()
            answers = [QMessageBox.No, QMessageBox.Yes]
            with patch.object(QMessageBox, "exec", lambda _: answers.pop(0)):
                assert locked_out(path, "test") is None and locate(path) == fresh
                assert locked_out(path, "test") == selected(path) != fresh
            assert (fresh / "private.pem").read_bytes().startswith(keystore.ENCRYPTED)
        print("GUI OK")
    finally:
        w.n.close()
        for p in peers:
            p.close()
if os.getenv("PW_SHOTS"):
    for name in ("gui", "settings", "transfers", "guest"):
        shot = Path(tempfile.gettempdir()) / f"{name}.png"
        if shot.exists():
            print("BEGIN", shot.name)
            print(base64.encodebytes(shot.read_bytes()).decode(), end="")
            print("END", shot.name)
