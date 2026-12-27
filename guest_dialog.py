"""Experimental, foreground browser session for a trusted HTTPS client."""
import asyncio
import queue
import threading
import time
from urllib.parse import urlsplit

import qrcode
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

from direct import library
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
    event = Signal(str, str)

    def __init__(self, parent, url):
        super().__init__(parent)
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.fragment or parts.query or len(url) > 400):
            raise ValueError("Wymagany jest zaufany adres HTTPS bez parametrów")
        self.setWindowTitle("Połącz telefon · eksperyment")
        self.setMinimumWidth(420)
        self.node = parent.n
        self.generation = self.node._transition(0)
        self.cancel = threading.Event()
        self.guest = Guest()
        self.link = BrowserLink(self.guest, core, self.event.emit)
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
        end = QPushButton("Zakończ")
        end.clicked.connect(self.reject)
        for widget in (self.status, self.image, self.action, self.copy, self.transcript,
                       self.entry, self.send_button, end):
            layout.addWidget(widget)
        for widget in (self.copy, self.transcript, self.entry, self.send_button):
            widget.hide()
        self.status.setText("Zeskanuj kod telefonem. Nie udostępniaj go innym. "
                            "Skopiuj ofertę z telefonu na komputer. Masz 2 minuty.")
        self.finished.connect(self.stop)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)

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

    def accept_offer(self):
        try:
            sdp = self.guest.approve(QApplication.clipboard().text().strip(), confirmed=True)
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
                self.event.emit("failed", "")
            else:
                self.event.emit("ended", "")

        threading.Thread(target=worker, daemon=True).start()

    def update_session(self, kind, value):
        if self.cancel.is_set():
            return
        if kind == "answer":
            self.reply = value
            self.copy.show()
            self.status.setText("Przekaż odpowiedź prywatnym kanałem i wklej ją na telefonie.")
        elif kind == "connected":
            self.reply = ""
            self.copy.hide()
            self.status.setText("Połączono · Sesja gościnna")
            for widget in (self.transcript, self.entry, self.send_button):
                widget.show()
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
