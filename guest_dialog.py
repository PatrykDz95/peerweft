"""One phone, one foreground session. The network part runs on its own thread."""

from collections import deque
from pathlib import Path
import asyncio
import contextlib
import queue
import re
import sqlite3
import threading
import time

import qrcode
from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QDesktopServices, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QMessageBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QStyle,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from direct import library
from guest_files import FolderShare, Store
from guest_page import Page
from web_guest import CHAT, DOWNLOAD, UPLOAD, Phones, GuestLink, local_addresses
from wire import core

LOCAL = (
    "Telefon otworzy stronę wprost z tego komputera. Nie trzeba niczego instalować.\n\n"
    "Sama strona przychodzi bez szyfrowania, więc ktoś obcy w tej samej sieci mógłby ją "
    "podmienić i przejąć tę sesję. Używaj tego w domowej lub innej zaufanej sieci Wi-Fi. "
    "Wiadomości i pliki są szyfrowane między telefonem a komputerem."
)
HOSTED = "Telefon otworzy stronę {}. Domyślnie używaj wspólnej sieci Wi-Fi."
SCANNING = (
    "Zeskanuj kod aparatem telefonu i dotknij „Połącz z komputerem”. "
    "Kto widzi ten kod, może spróbować się połączyć. Zostało {}:{:02}."
)
COMPARE = "Czy telefon pokazuje te same cztery grupy? Jeśli nie, ktoś inny użył kodu."
FAILURES = {
    "revoked": "Zapis telefonu wygasł, zmienił się lub jest niedostępny. Rozłączono.",
    "permission": "Telefon próbował wykonać niedozwoloną operację. Rozłączono.",
    "pin": "Zaproszenie i certyfikat nie pasują. Sprawdź wybrany telefon oraz tryb połączenia.",
    "save": "Nie zapisano telefonu. Sprawdź nazwę i miejsce na liście (maks. 16).",
    "response": "Odpowiedź nie pasuje do tego kodu. Utwórz nowy kod.",
    "ice": "Nie udało się połączyć bezpośrednio. Sprawdź dostęp UDP lub użyj wspólnego Wi-Fi.",
    "identity": "Nie potwierdzono tożsamości telefonu. Sesja zamknięta.",
    "mapping": "Brak publicznego adresu UDP. Sprawdź STUN lub wybierz wspólną sieć.",
    "declined": "Odrzucono połączenie.",
    "protocol": "Telefon przysłał nieprawidłowe dane. Sesja zamknięta.",
    "silent": "Telefon przestał odpowiadać. Sesja zamknięta.",
    "idle": "Sesja zakończona po 15 minutach bezczynności.",
    "expired": "Kod wygasł.",
    "paused": "Sieć została wstrzymana.",
    "network": "Nie udało się uruchomić połączenia. Sprawdź sieć i zaporę.",
}
NOTES = {
    "duplicate": "Kopia już istnieje · {}",
    "saved": "↓ {} · odebrano",
    "sent": "↑ {} · wysłano",
    "declined": "↑ {} · telefon odrzucił",
    "refused": "↓ {} · odrzucono",
    "stopped": "{} · przerwano",
    "failed": "{} · nie udało się przesłać",
    "full": "↓ {} · za mało miejsca na dysku",
    "unsuitable": "{} · na telefon można wysłać plik do 200 MB",
}


def qr(url):
    code = qrcode.QRCode(border=4, box_size=1, error_correction=qrcode.ERROR_CORRECT_L)
    code.add_data(url)
    code.make()
    matrix = code.get_matrix()
    size = len(matrix)
    raw = bytes(0 if cell else 255 for line in matrix for cell in line)
    image = QImage(raw, size, size, size, QImage.Format_Grayscale8)
    return QPixmap.fromImage(image).scaledToWidth(size * max(2, 330 // size))


def amount(n):
    for unit in ("B", "kB", "MB"):
        if n < 1000:
            break
        n /= 1000
    else:
        unit = "GB"
    return (f"{n:.0f}" if unit == "B" or n >= 100 else f"{n:.1f}".replace(".", ",")) + " " + unit


def hosted(url):
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if url and (len(url) > 262 or not re.fullmatch(rf"https://(?:{label}\.)+[a-z]{{2,63}}/", url)):
        raise ValueError("Użyj osobnej domeny HTTPS bez ścieżki, np. https://web.example.org/")
    return url


def text(value="", kind="muted"):
    w = QLabel(value)
    w.setObjectName(kind)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    return w


def button(value, slot, primary=False):
    b = QPushButton(value)
    b.setAutoDefault(False)
    b.clicked.connect(lambda: slot())
    if primary:
        b.setObjectName("primary")
    return b


def thumbnail(inbox, name):
    """Only decode selected inbox photos. No SVG, URLs or content sniffing."""
    relative = Path(name)
    if relative.name != name:
        if (len(relative.parts) != 4 or relative.parts[0] != "Telefon"
                or not re.fullmatch(r"[0-9]{4}", relative.parts[1])
                or not re.fullmatch(r"(0[1-9]|1[0-2])", relative.parts[2])
                or relative.name in ("", ".", "..")):
            raise ValueError("Invalid media path")
        for part in relative.parts[:-1]:
            inbox /= part
            if inbox.is_symlink() or inbox.is_junction():
                raise ValueError("Redirected media path")
        name = relative.name
    path = inbox / name
    kind = {".png": b"png", ".jpg": b"jpeg", ".jpeg": b"jpeg"}.get(path.suffix.lower())
    if not kind or path.name != name or path.is_symlink() or not path.is_file():
        raise ValueError("Invalid image path")
    limit = 12 << 20
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("Invalid image size")
    buffer = QBuffer()
    buffer.setData(raw)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, kind)
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(True)
    size = reader.size()
    if (size.isEmpty() or max(size.width(), size.height()) > 8192
            or size.width() * size.height() > 16000000):
        raise ValueError("Invalid image dimensions")
    if max(size.width(), size.height()) > 520:
        reader.setScaledSize(size.scaled(520, 520, Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError("Invalid photo")
    return QPixmap.fromImage(image)


class GuestDialog(QDialog):
    event = Signal(int, str, object)

    def __init__(self, window, url=""):
        super().__init__(window)
        self.url = hosted(url)
        self.node = window.n
        if not hasattr(self.node, "phone_history"):
            self.node.phone_history = deque(maxlen=20)
        self.route = None
        try:
            self.phones = Phones(self.node, self.url) if self.url else None
        except sqlite3.Error as exc:
            raise ValueError("Nie można otworzyć listy telefonów.") from exc
        self.turn, self.link, self.page = 0, None, None
        self.generation, self.live = 0, False
        self.setWindowTitle("Połącz telefon")
        self.setMinimumWidth(510)
        self.resize(610, 680)
        self.setAcceptDrops(True)
        self.event.connect(self.update_session)
        base = QVBoxLayout(self)
        base.setContentsMargins(24, 22, 24, 20)
        base.setSpacing(14)
        self.title = text("Połącz telefon", "title")
        self.status = text("", "status")
        base.addWidget(self.title)
        base.addWidget(self.status)
        self.pages = QStackedWidget()
        base.addWidget(self.pages, 1)

        intro = self.section()
        self.intro = text(HOSTED.format(url) if url else LOCAL)
        intro.addWidget(self.intro)
        self.allowed = QComboBox()
        self.allowed.setAccessibleName("Kto może użyć zaproszenia")
        self.allowed.setVisible(bool(self.phones))
        self.remove_pin = button("Zapomnij", self.forget_phone)
        self.remove_pin.setVisible(bool(self.phones))
        self.allowed.currentIndexChanged.connect(lambda i: self.remove_pin.setEnabled(i > 0))
        self.line(intro, self.allowed, self.remove_pin)
        self.address = QComboBox()
        self.address_note = text("Wybierz adres w sieci, w której jest telefon.")
        intro.addWidget(self.address_note)
        intro.addWidget(self.address)
        self.remote = QCheckBox()
        self.remote.setVisible(bool(self.url))
        self.remote.toggled.connect(self.update_start)
        intro.addWidget(self.remote)
        self.full = QCheckBox("Pełne ICE · kod zwrotny z telefonu, STUN na obu urządzeniach")
        self.full.setVisible(bool(self.url))
        self.remote.toggled.connect(self.full.setEnabled)
        self.remote.toggled.connect(lambda _: self.full.setChecked(False))
        intro.addWidget(self.full)
        intro.addWidget(button("Historia połączeń", self.history))
        intro.addStretch()
        self.consent = QCheckBox("Ufam tej sieci i zgadzam się na stronę bez szyfrowania.")
        self.consent.setVisible(not self.url)
        self.consent.toggled.connect(self.update_start)
        self.address.currentIndexChanged.connect(lambda _: self.consent.setChecked(False))
        intro.addWidget(self.consent)
        self.start_button = button("Pokaż kod QR", self.begin, True)
        self.line(intro, self.start_button, button("Anuluj", self.close))

        scan = self.section()
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        scan.addWidget(self.image)
        self.scanning = text()
        scan.addWidget(self.scanning)
        self.invitation = ""
        self.copy_code = button("Kopiuj kod zamiast QR", self.copy_invitation)
        self.copy_code.setVisible(bool(self.url))
        scan.addWidget(self.copy_code)
        self.privacy = text("Przekaż kod prywatnie. Wklej go tylko na podanej stronie HTTPS. "
                            "Kod może pozostać w historii schowka.")
        self.privacy.setVisible(bool(self.url))
        scan.addWidget(self.privacy)
        self.reply = QLineEdit()
        self.reply.setMaxLength(701)
        self.reply.setPlaceholderText("Wklej prywatną odpowiedź z telefonu")
        self.reply.setEchoMode(QLineEdit.Password)
        self.apply = button("Sprawdź odpowiedź", self.apply_response, True)
        scan.addWidget(self.reply)
        scan.addWidget(self.apply)
        scan.addStretch()
        self.line(scan, button("Anuluj", self.close))

        check = self.section()
        self.code = QLabel()
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setStyleSheet("font:700 27px 'Consolas','Menlo','DejaVu Sans Mono';color:#70e1c4;padding:22px")
        check.addWidget(self.code)
        check.addWidget(text(COMPARE))
        self.alias = QLineEdit()
        self.alias.setMaxLength(32)
        self.alias.setPlaceholderText("Nazwa telefonu na tym komputerze")
        self.enrollment = text("Telefon prosi o zapamiętanie na maks. 30 dni. "
                               "Zatwierdzenie zapisze certyfikat. Kolejne sesje nadal wymagają zgody.")
        check.addWidget(self.enrollment)
        check.addWidget(self.alias)
        self.permissions = {CHAT: QCheckBox("Wiadomości"), UPLOAD: QCheckBox("Pliki z telefonu"),
                            DOWNLOAD: QCheckBox("Pliki na telefon")}
        for option in self.permissions.values():
            check.addWidget(option)
        check.addStretch()
        self.match = button("Kody są zgodne", lambda: self.approve(True), True)
        self.differ = button("Kody są różne", lambda: self.approve(False))
        self.line(check, self.match, self.differ)

        talk = self.section()
        self.request = QWidget()
        asking = QVBoxLayout(self.request)
        asking.setContentsMargins(0, 0, 0, 0)
        self.question = text("", "status")
        asking.addWidget(self.question)
        self.accept_all = button("Odbieraj wszystkie", lambda: self.decide("all"))
        self.line(asking, button("Odbierz", lambda: self.decide(True), True),
                  self.accept_all,
                  button("Odrzuć", lambda: self.decide(False)))
        self.request.hide()
        talk.addWidget(self.request)
        self.session_info = text("", "status")
        talk.addWidget(self.session_info)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setMaximumBlockCount(300)
        self.transcript.setMinimumHeight(110)
        self.transcript.setPlaceholderText("Tu pojawią się wiadomości i pliki. Możesz też upuścić pliki na to okno.")
        talk.addWidget(self.transcript, 1)
        self.last_image = None
        self.preview = button("Podgląd ostatniego zdjęcia", self.preview_photo)
        self.preview.setIcon(self.style().standardIcon(QStyle.SP_FileDialogContentsView))
        self.preview.hide()
        talk.addWidget(self.preview)
        self.moving = text("", "name")
        talk.addWidget(self.moving)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Postęp transferu")
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.hide()
        talk.addWidget(self.progress)
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Napisz wiadomość…")
        self.entry.setMaxLength(1024)
        self.entry.returnPressed.connect(self.send)
        self.send_button = button("Wyślij", self.send)
        self.line(talk, self.entry, self.send_button)
        self.file = button("Wyślij pliki", self.choose, True)
        self.interrupt = button("Przerwij pliki", lambda: self.tell("stop"))
        inbox = button("Odebrane", self.folder)
        for widget, icon in ((self.file, QStyle.SP_ArrowUp), (inbox, QStyle.SP_DirOpenIcon),
                             (self.interrupt, QStyle.SP_MediaStop)):
            widget.setIcon(self.style().standardIcon(icon))
        self.line(talk, self.file, self.interrupt, inbox)
        self.organize = QCheckBox("Zdjęcia i filmy → Telefon / rok / miesiąc odbioru")
        self.organize.setToolTip("Pomiń identyczne kopie w tej sesji. Dotyczy też zwykłych wysyłek multimediów.")
        self.organize.toggled.connect(self.media_mode)
        talk.addWidget(self.organize)
        self.share_button = button("Udostępnij folder", self.toggle_share)
        self.share_button.hide()
        self.shared = False
        talk.addWidget(self.share_button)
        self.again = button("Nowy kod", self.offer)
        self.revoke = button("Zapomnij telefon i rozłącz", self.revoke_live)
        self.revoke.hide()
        self.leave = button("Zakończ sesję", self.close)
        self.revoke.setObjectName("danger")
        self.line(talk, self.revoke, self.again, self.leave)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.stop)
        self.offer()

    def section(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.pages.addWidget(page)
        return layout

    @staticmethod
    def line(parent, *widgets):
        layout = QHBoxLayout()
        layout.setSpacing(9)
        for w in widgets:
            layout.addWidget(w)
        parent.addLayout(layout)

    def forget_phone(self):
        pin = self.allowed.currentData()
        if self.phones and pin and not self.link:
            try:
                self.phones.forget(pin)
                self.node.security_event("Usunięto telefon")
            except sqlite3.Error:
                self.status.setText("Nie udało się usunąć wpisu.")
                return
            self.offer()
            self.status.setText("Usunięto wpis. Tryb gościa nadal wymaga nowego zaproszenia.")

    def revoke_live(self):
        if self.phones and self.live and self.link and self.link.phone_pin:
            pin = self.link.phone_pin
            self.stop()
            try:
                self.phones.forget(pin)
                self.node.security_event("Usunięto telefon")
            except sqlite3.Error:
                self.offer()
                self.status.setText("Rozłączono, ale nie udało się usunąć wpisu.")
                return
            self.offer()
            self.status.setText("Rozłączono i usunięto wpis telefonu.")

    def offer(self):
        """The first page. Nothing listens yet."""
        self.stop()
        self.title.setText("Połącz telefon")
        self.transcript.clear()
        self.alias.clear()
        self.revoke.hide()
        self.allowed.clear()
        self.allowed.addItem("Gość lub nowy telefon")
        if self.phones:
            try:
                for pin, alias in self.phones.entries():
                    self.allowed.addItem("Tylko: " + alias, pin)
            except sqlite3.Error:
                self.status.setText("Nie można odczytać listy telefonów.")
                self.start_button.setEnabled(False)
                self.pages.setCurrentIndex(0)
                return
        self.address.clear()
        self.address.addItems(local_addresses())
        self.operator = self.node.direct.stun if self.url else None
        self.full.setChecked(False)
        self.full.setEnabled(False)
        self.remote.setChecked(False)
        self.remote.setEnabled(bool(self.operator))
        self.remote.setText(
            "Próba przez Internet · STUN %s:%d zobaczy mój adres IP" % self.operator
            if self.operator else "Poza Wi-Fi: najpierw skonfiguruj STUN")
        several = self.address.count() > 1 and not self.url
        self.address.setVisible(several)
        self.address_note.setVisible(several)
        self.pages.setCurrentIndex(0)
        ready = self.address.count() and not self.node.paused
        self.consent.setChecked(False)
        self.update_start()
        self.status.setText("" if ready else "Wznów sieć, aby połączyć telefon." if self.node.paused
                            else "Ten komputer nie ma połączenia z siecią lokalną.")

    def update_start(self):
        allowed = bool(self.url) or self.consent.isChecked()
        if self.remote.isChecked():
            allowed = bool(self.url and self.operator and self.node.direct.stun == self.operator)
        self.start_button.setEnabled(allowed and self.address.currentIndex() >= 0
                                     and not self.node.paused and not self.link)

    def begin(self):
        self.update_start()
        if not self.start_button.isEnabled() or self.pages.currentIndex() != 0:
            return
        self.consent.setChecked(False)
        self.stop()
        host = self.address.currentText()
        # A page from elsewhere may try every address. This computer's own page
        # already proves that the phone can reach the one that it came from.
        operator = self.operator if self.remote.isChecked() else None
        hosts = local_addresses() if self.url and not operator else [host]
        self.deadline = float("inf")
        self.generation = self.node._transition(0)
        if not self.generation:
            return self.offer()
        self.route = (("Pełne ICE" if self.full.isChecked() else "STUN")
                      if operator else "HTTPS · LAN" if self.url else "LAN")
        try:
            self.page = None if self.url else Page(host)
        except OSError:
            self.record("network")
            self.status.setText(FAILURES["network"])
            return
        turn, active = self.turn, threading.Event()
        active.set()
        link = GuestLink(
            core, lambda kind, value: self.post(turn, kind, value),
            lambda: active.is_set() and self.node.active(self.generation), Store(self.node), hosts,
            operator=operator, full=bool(operator and self.full.isChecked()),
            phones=self.phones, expected_pin=self.allowed.currentData())
        self.link, self.running = link, active
        self.address_used = self.page.url if self.page else self.url
        self.status.setText("Przygotowuję kod…")
        self.start_button.setEnabled(False)

        def worker():
            try:
                asyncio.run(link.run(library()))
            except Exception:
                link.failure = link.failure or "network"
            self.post(turn, "ended", link.failure)

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()
        self.timer.start(250)

    def post(self, turn, kind, value):
        # The window may have been destroyed in the meantime.
        with contextlib.suppress(RuntimeError):
            self.event.emit(turn, kind, value)

    def history(self):
        box = QMessageBox(self)
        box.setWindowTitle("Ostatnie próby połączenia telefonu")
        box.setTextFormat(Qt.PlainText)
        box.setText("Do 20 prób w pamięci programu · wybrany tryb i wynik")
        box.setInformativeText("\n".join(self.node.phone_history) or "Brak prób.")
        clear = box.addButton("Wyczyść", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is clear:
            self.node.phone_history.clear()

    def record(self, outcome):
        if self.route is None:
            return
        phase = "połączono" if self.live else "bez połączenia"
        message = FAILURES.get(outcome, "Zakończono." if self.live else "Przerwano.")
        self.node.phone_history.appendleft(
            f"{time.strftime('%H:%M')} · {self.route} · {phase} · {message}")
        self.route = None

    def stop(self):
        """End the session, forget its code and ignore everything it still reports."""
        self.record(None)
        self.turn += 1
        self.timer.stop()
        if self.link:
            self.running.clear()
            self.link = None
        self.close_page()
        self.live = False
        self.image.clear()
        self.reply.clear()
        self.invitation = ""
        self.code.clear()
        self.moving.clear()
        self.progress.hide()
        self.last_image = None
        self.preview.hide()
        self.session_info.clear()
        self.entry.clear()
        self.request.hide()

    def close_page(self):
        if self.page:
            # Shutting down waits for the server loop, up to a tenth of a second.
            threading.Thread(target=self.page.close, daemon=True).start()
            self.page = None

    def apply_response(self):
        if (self.link and self.link.full and self.apply.isEnabled() and self.reply.text()
                and self.pages.currentIndex() == 1 and self.node.active(self.generation)
                and time.monotonic() < self.deadline):
            self.link.response.put_nowait(self.reply.text().strip())
            self.reply.clear()
            self.apply.setEnabled(False)
            self.copy_code.setEnabled(False)
            self.image.clear()
            self.invitation = ""

    def copy_invitation(self):
        if (self.url and self.link and self.pages.currentIndex() == 1
                and self.node.active(self.generation) and time.monotonic() < self.deadline):
            QGuiApplication.clipboard().setText(self.invitation)
            self.copy_code.setText("Skopiowano · kopiuj ponownie")

    def tick(self):
        if self.link and not self.node.active(self.generation):
            return self.conclude(FAILURES["paused"], "paused")
        left = max(0, int(self.deadline - time.monotonic())) if self.pages.currentIndex() == 1 else 0
        if self.link and self.link.full and not self.apply.isEnabled():
            self.scanning.setText("Na telefonie wybierz teraz „Kontynuuj”.")
        else:
            self.scanning.setText(SCANNING.format(left // 60, left % 60))

    def tell(self, *command):
        if self.link:
            try:
                self.link.outbox.put_nowait(command)
                return True
            except queue.Full:
                self.status.setText("Poczekaj chwilę, telefon nie nadąża.")
        return False

    def approve(self, answer):
        if answer and self.link and self.link.phone_pin and not self.link.expected_pin:
            answer = self.alias.text().strip()
            if not re.fullmatch(r"[\w .-]{1,32}", answer):
                self.status.setText("Nadaj nazwę. Użyj liter, cyfr, spacji lub znaków . - _")
                return
        if answer and self.link and self.link.phone_pin:
            grants = sum(bit for bit, box in self.permissions.items() if box.isChecked())
            if not grants:
                self.status.setText("Wybierz przynajmniej jedno uprawnienie lub odrzuć sesję.")
                return
            answer = (self.alias.text().strip(), grants)
        self.match.setEnabled(False)
        self.differ.setEnabled(False)
        self.tell("approve", answer)

    def decide(self, answer):
        self.request.hide()
        self.tell("decide", answer)

    def note(self, value):
        self.transcript.appendPlainText(value)

    def send(self):
        value = self.entry.text()
        if self.live and value.strip() and self.tell("chat", value):
            self.note("Ty · " + value)
            self.entry.clear()

    def preview_photo(self):
        if not self.last_image:
            return
        try:
            pixmap = thumbnail(self.node.inbox, self.last_image)
        except (OSError, ValueError):
            self.status.setText("Brak podglądu. Wybierz dostępny plik JPEG lub PNG do 12 MiB i 16 MP.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Podgląd zdjęcia")
        layout = QVBoxLayout(dialog)
        layout.addWidget(text(self.last_image, "name"))
        picture = QLabel()
        picture.setPixmap(pixmap)
        layout.addWidget(picture)
        layout.addWidget(button("Zamknij", dialog.accept))
        dialog.exec()
        dialog.deleteLater()

    def media_mode(self, enabled):
        if self.live and self.link and self.link.grants & UPLOAD:
            self.link.store.organize = enabled

    def toggle_share(self):
        if not (self.live and self.link and self.link.phone_pin and self.link.grants & DOWNLOAD):
            return
        if self.shared:
            if self.tell("share", None):
                self.share_button.setEnabled(False)
            return
        turn = self.turn
        folder = QFileDialog.getExistingDirectory(self, "Wybierz folder tylko do odczytu")
        if not folder or self.turn != turn or not self.live:
            return
        self.share_button.setEnabled(False)
        self.status.setText("Sprawdzam zawartość folderu…")

        def scan():
            try:
                result = FolderShare(folder, self.node.path)
            except (OSError, ValueError, RuntimeError) as error:
                result = str(error)
            self.post(turn, "inventory", result)

        threading.Thread(target=scan, daemon=True).start()

    def confirm_share(self, value):
        self.share_button.setEnabled(True)
        self.status.setText("Połączono z telefonem")
        if isinstance(value, str):
            self.status.setText(value)
            return
        turn = self.turn
        question = (f"Udostępnić folder {value.label} do końca sesji?\n"
                    f"Pliki: {len(value.items)} · pominięto: {value.skipped}.\n"
                    "Telefon zobaczy nazwy i będzie mógł pobierać pliki z podfolderów "
                    "bez dodatkowej zgody na komputerze. Nie może ich zmieniać.")
        if (self.parent().ask_local(question) and self.turn == turn and self.live
                and self.tell("share", value)):
            self.share_button.setEnabled(False)

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Wyślij na telefon")
        self.files(paths)

    def files(self, paths):
        if self.live and self.link.grants & DOWNLOAD and paths:
            self.tell("files", paths)

    def folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.node.inbox)))

    def keyPressEvent(self, e):
        # Escape closes a dialog. That would end a session by accident.
        if not self.live or e.key() != Qt.Key_Escape:
            super().keyPressEvent(e)

    def dragEnterEvent(self, e):
        if self.live and self.link.grants & DOWNLOAD and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.files([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()

    def conclude(self, reason, outcome=None):
        if outcome in ("pin", "permission", "revoked", "identity", "protocol"):
            self.node.security_event(FAILURES[outcome])
        self.record(outcome)
        live = self.live
        self.stop()
        if live:
            # Keep what was said and received on the screen.
            self.controls(False)
            self.note(reason)
        else:
            self.offer()
        self.status.setText(reason)

    def controls(self, live):
        for w in (self.entry, self.send_button, self.file, self.interrupt):
            w.setEnabled(live)
        self.shared = False
        self.share_button.setText("Udostępnij folder")
        self.share_button.setEnabled(live)
        self.organize.setChecked(False)
        self.organize.setVisible(bool(live and self.link and self.link.grants & UPLOAD))
        self.share_button.setVisible(bool(live and self.link and self.link.phone_pin and self.link.grants & DOWNLOAD))
        self.again.setVisible(not live)
        self.leave.setText("Zakończ sesję" if live else "Zamknij")

    def update_session(self, turn, kind, value):
        if turn != self.turn or not self.link:
            return
        if kind == "code":
            if self.link.expected_pin:
                value = "p." + value
            self.deadline = self.link.deadline
            self.reply.setVisible(self.link.full)
            self.apply.setVisible(self.link.full)
            self.apply.setEnabled(True)
            self.copy_code.setEnabled(True)
            if self.url:
                self.copy_code.setText("Kopiuj kod zamiast QR")
                self.invitation = value
            self.image.setPixmap(qr(self.address_used + "#" + value))
            self.pages.setCurrentIndex(1)
            self.status.setText(self.address_used)
            self.tick()
        elif kind == "checking":
            self.status.setText("Sprawdzam połączenie bezpośrednie…")
            self.tick()
        elif kind == "compare":
            # The code is used up. The phone already has the page.
            self.image.clear()
            self.invitation = ""
            self.close_page()
            enrolling = bool(self.link.phone_pin and not self.link.expected_pin)
            try:
                grants = self.phones.grants(self.link.expected_pin) if self.link.expected_pin else 0
            except sqlite3.Error:
                self.conclude("Nie można odczytać uprawnień.")
                return
            for bit, option in self.permissions.items():
                option.setVisible(bool(self.link.phone_pin))
                option.setChecked(bool(grants & bit))
            self.alias.setVisible(enrolling)
            self.enrollment.setVisible(enrolling)
            self.code.setText(value)
            self.match.setEnabled(True)
            self.differ.setEnabled(True)
            self.pages.setCurrentIndex(2)
            self.status.setText(("Rozpoznano: " + self.allowed.currentText().removeprefix("Tylko: ") + " · "
                                 if self.link.expected_pin else "") + "Porównaj kod z telefonem")
            self.activateWindow()
        elif kind == "connected":
            rights = [label for bit, label in ((CHAT, "Czat"), (UPLOAD, "Odbiór plików"),
                      (DOWNLOAD, "Wysyłanie plików")) if self.link.grants & bit]
            self.session_info.setText("   ·   ".join(rights))
            self.title.setText((self.alias.text().strip() or self.allowed.currentText().removeprefix("Tylko: "))
                               if self.link.phone_pin else "Telefon gościa")
            self.revoke.setVisible(bool(self.link.phone_pin))
            self.live = True
            self.controls(True)
            for widget in (self.entry, self.send_button):
                widget.setEnabled(bool(self.link.grants & CHAT))
            self.file.setEnabled(bool(self.link.grants & DOWNLOAD))
            self.interrupt.setEnabled(bool(self.link.grants & (UPLOAD | DOWNLOAD)))
            self.pages.setCurrentIndex(3)
            self.status.setText("Połączono z telefonem")
            self.entry.setFocus()
        elif kind == "inventory" and self.live:
            self.confirm_share(value)
        elif kind == "sharing" and self.live:
            self.shared = bool(value)
            self.share_button.setText("Przestań udostępniać" if value else "Udostępnij folder")
            self.share_button.setEnabled(True)
            self.note("Udostępniono tylko do odczytu: " + value if value else "Zakończono udostępnianie.")
        elif kind == "quiet":
            self.status.setText("Telefon nie odpowiada. Odblokuj ekran i wróć do karty Peerweft."
                                if value else "Połączono z telefonem")
        elif kind == "chat":
            self.note("Telefon · " + value)
        elif kind in ("file", "resumable"):
            self.accept_all.setVisible(kind == "file")
            hint = " · wznowienie, fragment do 10 min na dysku" if kind == "resumable" else ""
            self.question.setText(f"Telefon wysyła {value[0]} ({amount(value[1])})" + hint)
            self.request.show()
        elif kind == "progress":
            name, pos, size = value
            done = pos >= size
            percent = min(100, pos * 100 // max(1, size))
            self.progress.setValue(percent)
            self.progress.setVisible(not done)
            self.moving.setText("" if done else f"{name}  ·  {percent}%  ·  {amount(pos)} z {amount(size)}")
        elif kind in NOTES:
            self.progress.hide()
            if kind == "saved" and value.lower().endswith((".jpg", ".jpeg", ".png")):
                self.last_image = value
                self.preview.setText("Podgląd zdjęcia  ·  " + self.fontMetrics().elidedText(value, Qt.ElideMiddle, 220))
                self.preview.show()
            self.request.hide()
            self.moving.clear()
            self.note(NOTES[kind].format(value))
        elif kind == "ended":
            if not self.node.active(self.generation):
                value = "paused"
            elif not value and not self.live and time.monotonic() >= self.deadline:
                value = "expired"
            self.conclude(FAILURES.get(value, "Telefon zakończył sesję." if self.live
                                       else "Nie połączono. Pokaż nowy kod."), value)
