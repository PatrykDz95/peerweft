"""Experimental, foreground browser session for a trusted HTTPS client."""
import asyncio
import queue
import re
from pathlib import Path
import threading
import time


import qrcode
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QMessageBox, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

from direct import library
from guest_files import LIMIT
from web_guest import BrowserLink, Guest
from wire import core


def qr(url):
    code = qrcode.QRCode(border=4, box_size=1)
    code.add_data(url)
    code.make()
    matrix = code.get_matrix()
    size = len(matrix)
    raw = bytes(0 if cell else 255 for row in matrix for cell in row)
    image = QImage(raw, size, size, size, QImage.Format_Grayscale8)
    return QPixmap.fromImage(image).scaledToWidth(size * max(2, 280 // size))


class GuestDialog(QDialog):
    event = Signal(str, object)

    def __init__(self, parent, url):
        super().__init__(parent)

        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        if len(url) > 262 or not re.fullmatch(rf"https://(?:{label}\.)+[a-z]{{2,63}}/", url):
            raise ValueError("Użyj osobnej domeny HTTPS bez ścieżki, np. https://web.example.org/")
        self.setWindowTitle("Połącz telefon · eksperyment")
        self.setMinimumWidth(420)
        self.node = parent.n
        self.generation = self.node._transition(0)
        self.cancel = threading.Event()
        self.guest = Guest()
        self.link = BrowserLink(self.guest, core, self.post)
        self.event.connect(self.update_session)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setPixmap(qr(url + "#" + self.guest.fragment()))
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setMaximumBlockCount(50)
        self.entry = QLineEdit()
        self.entry.setMaxLength(1024)
        self.entry.returnPressed.connect(self.send)
        self.action = QPushButton("Zatwierdź ofertę ze schowka")
        self.action.clicked.connect(self.accept_offer)
        self.copy = QPushButton("Kopiuj odpowiedź")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.reply))
        self.send_button = QPushButton("Wyślij")
        self.send_button.clicked.connect(self.send)
        self.file = QPushButton("Wyślij plik do 10 MiB")
        self.file.clicked.connect(self.send_file)
        self.destination = None
        end = QPushButton("Zakończ sesję i przerwij transfer")
        end.clicked.connect(self.reject)
        for widget in (self.status, self.image, self.action, self.copy, self.transcript,
                       self.entry, self.send_button, self.file, end):
            layout.addWidget(widget)
        for widget in (self.copy, self.transcript, self.entry, self.send_button, self.file):
            widget.hide()
        self.status.setText(f"{url}\nZeskanuj kod telefonem. Nie udostępniaj go innym. "
                            "Skopiuj ofertę z telefonu na komputer. Masz 2 minuty.")
        self.finished.connect(self.stop)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)

    def post(self, kind, value):
        if not self.cancel.is_set():
            try:
                self.event.emit(kind, value)
            except RuntimeError:
                # The window may have been destroyed during ICE gathering.
                self.cancel.set()

    def control(self, command):
        try:
            self.link.outbox.put_nowait(command)
        except queue.Full:
            self.reject()

    def active(self):
        return not self.cancel.is_set() and self.node.active(self.generation)

    def tick(self):
        if not self.active() or (not self.link.live and time.monotonic() >= self.guest.deadline):
            self.reject()

    def stop(self):
        self.cancel.set()
        self.timer.stop()
        self.image.clear()
        self.guest.close()
        self.reply = ""
        self.transcript.clear()
        self.entry.clear()
        self.file.hide()
        self.destination = None

    def send_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Wyślij plik")
        if not path or not self.active():
            return
        try:
            from wire import filename
            name = filename(Path(path).name)
            with open(path, "rb") as stream:
                data = stream.read(LIMIT+1)
            if len(data) > LIMIT:
                raise ValueError
            self.link.outbox.put_nowait(("offer", name, data))
            self.file.setEnabled(False)
            self.status.setText("Oczekiwanie na zgodę telefonu…")
        except (ValueError, OSError, queue.Full):
            self.status.setText("Sprawdź plik, jego nazwę i rozmiar (maks. 10 MiB).")

    def confirm_code(self, code):
        prompt = QMessageBox(self)
        prompt.setWindowTitle("Sprawdź kod na telefonie")
        prompt.setTextFormat(Qt.PlainText)
        prompt.setText(f"{code}\n\nCzy wszystkie cztery grupy są takie same na telefonie?")
        match = prompt.addButton("Kody są zgodne", QMessageBox.AcceptRole)
        reject = prompt.addButton("Anuluj", QMessageBox.RejectRole)
        prompt.setDefaultButton(reject)
        self.finished.connect(prompt.reject)
        prompt.exec()
        result = prompt.clickedButton() is match and self.active()
        prompt.deleteLater()
        if not result:
            self.reject()
        return result

    def accept_offer(self):
        try:
            sdp = self.guest.approve(QApplication.clipboard().text().strip(), confirmed=self.confirm_code)
        except ValueError:
            self.status.setText("Oferta jest nieprawidłowa lub wygasła. Sprawdź schowek.")
            return
        self.image.clear()
        self.action.hide()
        self.status.setText("Przygotowuję odpowiedź…")

        def worker():
            try:
                asyncio.run(self.link.run(library(), sdp, self.active))
            except Exception:
                self.post("failed", "")
            else:
                self.post("ended", "")

        threading.Thread(target=worker, daemon=True).start()

    def update_session(self, kind, value):
        if not self.active():
            return
        if kind == "answer":
            self.reply = value
            self.copy.show()
            self.status.setText("Przekaż odpowiedź prywatnym kanałem i wklej ją na telefonie.")
        elif kind == "connected":
            self.reply = ""
            self.copy.hide()
            self.status.setText("Połączono · Sesja gościnna")
            for widget in (self.transcript, self.entry, self.send_button, self.file):
                widget.show()
        elif kind == "file":
            self.file.setEnabled(False)
            name, size = value
            path, _ = QFileDialog.getSaveFileName(
                self, f"Odbierz {name} ({size} B) · wybierz nową nazwę", name)
            if not self.active():
                return
            self.destination = Path(path) if path and not Path(path).exists() else None
            self.control(("accept", self.destination is not None))
        elif kind == "download":
            if not self.active() or not self.destination:
                return
            try:
                # Create exclusively. Never overwrite an existing destination.
                with self.destination.open("xb") as out:
                    try:
                        out.write(value)
                        out.close()
                    except OSError:
                        self.destination.unlink(missing_ok=True)
                        raise
                self.destination = None
                self.control(("saved",))
            except OSError:
                self.stop()
                self.status.setText("Nie udało się zapisać pliku. Zakończono sesję.")
        elif kind == "progress":
            self.status.setText(f"Transfer · {value}%")
        elif kind in ("sent", "saved", "refused"):
            self.file.setEnabled(True)
            self.status.setText({"sent": "Telefon potwierdził odbiór. Zapisz plik na telefonie.",
                                 "saved": "Zapisano plik.", "refused": "Odrzucono plik."}[kind])
        elif kind == "chat":
            self.transcript.appendPlainText("Telefon · " + value)
        else:
            self.stop()
            self.copy.hide()
            self.send_button.hide()
            self.status.setText("Sesja zakończona." if kind == "ended" else "Nie udało się połączyć.")

    def send(self):
        text = self.entry.text()
        if self.active() and self.link.live and text.strip():
            try:
                self.link.outbox.put_nowait(text)
            except queue.Full:
                return
            self.transcript.appendPlainText("Ty · " + text)
            self.entry.clear()
