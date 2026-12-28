import asyncio
import ctypes
import json
import math
import os
import socket
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import (
    QFile,
    QFileInfo,
    QLockFile,
    QPointF,
    QRectF,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import keystore
from direct import unavailable
from extras import Backup, Outbox, battery, nearby, pack_folder
from invitation import Refused, export, load
from node import Node, addresses, bg, label
from wire import core
from profiles import (
    claim,
    locate,
    open_identity,
    prepare_fresh,
    private_folder,
    selected,
)

STYLE = """
QWidget{background:#10141d;color:#eef3fc;font:14px 'Inter','Segoe UI','DejaVu Sans'}
QLabel#brand{font-size:23px;font-weight:700}
QLabel#title{font-size:26px;font-weight:700}
QLabel#muted{color:#a7b6cc;font-size:13px}
QLabel#status{color:#70e1c4;font-weight:600}
QPushButton,QLineEdit{border:1px solid #343e51;border-radius:9px;padding:10px 14px;background:#1a2130}
QPushButton:hover{background:#293446;border-color:#63768d}
QPushButton#primary{background:#82ebce;color:#0a2521;font-weight:700}
QPushButton#primary:hover{background:#acffe0}
QPushButton:disabled,QPushButton#primary:disabled{color:#758196;background:#1b2230}
QPlainTextEdit{background:#161c28;border-radius:13px;border:1px solid #283142;padding:8px}
QComboBox{border:1px solid #343e51;border-radius:9px;padding:8px 14px;background:#1a2130}
QListWidget{outline:0;background:#161c28;border-radius:13px;border:1px solid #283142;padding:6px}
QListWidget::item{border-radius:8px;padding:12px}
QListWidget::item:selected{background:#23413f;color:#90f7d8}
QMenu::item{padding:10px}
QMenu::item:selected{background:#25413f}
"""


def txt(t, kind="muted"):
    w = QLabel(t)
    w.setObjectName(kind)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    return w


def button(text, slot, primary=False):
    b = QPushButton(text)
    b.clicked.connect(lambda: slot())
    if primary:
        b.setObjectName("primary")
    return b


def row(parent, *items):
    layout = QHBoxLayout()
    layout.setSpacing(9)
    for x in items:
        if x is None:
            layout.addStretch()
        else:
            layout.addWidget(x)
    parent.addLayout(layout)
    return layout


def pace(previous, now, pos):
    """Smoothed bytes per second from two or more readings of one transfer."""
    if previous is None or pos < previous[1]:
        return now, pos, 0.0
    before, start, rate = previous
    if now - before < 0.5:
        return previous
    latest = (pos - start) / (now - before)
    return now, pos, latest if not rate else rate * 0.7 + latest * 0.3


def progress(name, pos, size, rate):
    text = f"{name}   {pos * 100 / max(size, 1):.0f}%"
    if rate < 1 or pos >= size:
        return text
    speed = f"{rate / 1e6:.1f} MB/s" if rate >= 1e5 else f"{rate / 1e3:.0f} kB/s"
    left = math.ceil((size - pos) / rate)
    remaining = (f"{left} s" if left < 60 else f"{math.ceil(left / 60)} min" if left < 3600
                 else f"{left / 3600:.1f} h")
    # Polish decimal comma. The file name keeps its dots.
    return f"{text}   " + speed.replace(".", ",") + "   ok. " + remaining.replace(".", ",")


class Map(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.ui = owner
        self.setMinimumSize(450, 335)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.points = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(40)
        self.setToolTip("Wybierz urządzenie lub przeciągnij na nie plik")

    def hit(self, point):
        scale = min(self.width() / 650, self.height() / 355, 1.56)
        return next(
            (
                k
                for k, p in self.points.items()
                if abs(p.x() - point.x()) <= 68 * scale
                and abs(p.y() - point.y()) <= 50 * scale
            ),
            None,
        )

    def mousePressEvent(self, e):
        k = self.hit(e.position())
        if k:
            self.ui.select(k)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        k = self.hit(e.position())
        if k:
            self.ui.files(
                k, [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            )
            e.acceptProposedAction()

    def expand(self):
        if not hasattr(self, "big"):
            self.big = Map(self.ui)
            self.big.setWindowTitle("Peerweft  •  Mapa połączeń")
            self.big.resize(1060, 640)
        self.big.show()
        self.big.raise_()

    def mouseMoveEvent(self, e):
        self.setCursor(
            Qt.PointingHandCursor if self.hit(e.position()) else Qt.ArrowCursor
        )

    def snapshot(self):
        scale = min(self.width() / 650, self.height() / 355, 1.56)
        width, height = round(self.width() / scale), round(self.height() / scale)
        n = self.ui.n
        peers = n.peers.copy()
        keys = list(peers)
        selected = self.ui.key()
        page = keys.index(selected) // 6 if selected in keys else 0
        visible = keys[page * 6 : page * 6 + 6]
        self.points = {}
        jobs = {
            key: (name, pos, total) for name, pos, total, key in n.jobs.copy().values()
        }
        # Smooth motion matters during a transfer. The idle pulse can take less power.
        interval = 40 if jobs else 100
        if self.timer.interval() != interval:
            self.timer.setInterval(interval)
        font = QFont("sans-serif")
        font.setPixelSize(13)
        font.setBold(True)
        metrics = QFontMetrics(font)

        def shorten(name):
            return metrics.elidedText(name, Qt.ElideRight, 118)

        devices = []
        for i, k in enumerate(visible):
            coord = core.pw_layout(len(visible), i)
            self.points[k] = QPointF(
                coord // 1000 * self.width() / 1000, coord % 1000 * self.height() / 1000
            )
            title, done, total = jobs.get(k, ("", 0, 0))
            devices.append(
                dict(
                    name=shorten(peers[k]["name"]),
                    status=self.ui.status(k),
                    online=self.ui.state(k) == 1,
                    selected=selected == k,
                    direction=2 if title.startswith("↓") else int(bool(title)),
                    done=done,
                    total=total,
                )
            )
        data = json.dumps(
            dict(
                width=width,
                height=height,
                tick=int(time.monotonic() * 1000),
                local_name=shorten(n.name),
                devices=devices,
                page=page + 1,
                pages=math.ceil(len(keys) / 6),
            ),
            ensure_ascii=False,
        ).encode()
        out = ctypes.create_string_buffer(65536)
        length = core.pw_scene(data, len(data), out, len(out))
        return out[:length]

    def paintEvent(self, e):
        svg = QSvgRenderer(self.snapshot())
        p = QPainter(self)
        if svg.isValid():
            svg.render(p, QRectF(self.rect()))
        else:
            p.drawText(self.rect(), Qt.AlignCenter, "Brak podglądu mapy")
        p.end()


class DirectDialog(QDialog):
    """Guide two people through one manual offer and answer exchange."""

    ready = Signal(int, str, str)
    failed = Signal(int, str)
    STATES = {
        "": "Brak próby. Zwykłe połączenie działa bez zmian.",
        "gathering": "Przygotowuję opis połączenia…",
        "waiting": "Oferta gotowa. Wyślij ją na drugi komputer i wczytaj jego odpowiedź.",
        "answered": "Odpowiedź gotowa. Odeślij ją i poczekaj, aż drugi komputer ją wczyta.",
        "checking": "Sprawdzam bezpośrednią drogę…",
        "authenticated": "Połączono bezpośrednio.",
        "no_answer": "Odpowiedź nie dotarła na czas. Utwórz nową ofertę.",
        "no_route": "Nie znaleziono bezpośredniej drogi między komputerami.",
        "identity": "Drugi komputer przedstawił inny certyfikat. Połączenie odrzucono.",
        "disconnected": "Połączenie bezpośrednie zostało przerwane.",
        "paused": "Próbę przerwało wstrzymanie sieci.",
        "ended": "Próba bezpośrednia jest zakończona.",
    }
    ADDRESSES = {"host": "adres lokalny", "srflx": "adres za NAT", "prflx": "adres za NAT"}
    FILTER = "Zaproszenie Peerweft (*.pwinvite)"
    WARNING = (
        "Przekaż ją prywatnym kanałem i usuń na obu komputerach, gdy się połączycie. "
        "Zawiera adresy tego komputera."
    )

    def __init__(self, window, key):
        super().__init__(window)
        self.ui, self.k = window, key
        # The text stays in memory until the attempt ends. Closing only hides
        # the window, so that a finished offer is not lost.
        self.text, self.kind, self.error, self.working = "", "", "", False
        self.turn = 0
        self.setWindowTitle("Połączenie bezpośrednie")
        self.setMinimumWidth(560)
        self.ready.connect(self.created)
        self.failed.connect(self.refused)
        base = QVBoxLayout(self)
        base.setContentsMargins(24, 22, 24, 20)
        base.setSpacing(14)
        base.addWidget(txt(window.n.peers[key]["name"], "title"))
        self.state = txt("", "status")
        base.addWidget(self.state)
        self.note = txt("")
        base.addWidget(self.note)
        self.create = button("Utwórz ofertę", self.offer, True)
        self.open = button("Wczytaj ofertę", self.import_file)
        self.paste = button("Wklej ofertę", self.import_text)
        row(base, self.create, self.open, self.paste)
        self.save = button("Zapisz ofertę", self.export_file, True)
        self.copy = button("Kopiuj jako tekst", self.export_text)
        row(base, self.save, self.copy)
        self.end = button("Anuluj próbę", self.stop)
        self.report = button("Podgląd raportu", self.preview_report)
        row(base, self.end, self.report, None, button("Zamknij", self.close))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(300)
        self.refresh()

    def refresh(self):
        n = self.ui.n
        if self.k not in n.peers:
            self.text = ""
            return self.hide()
        code = n.direct.status(self.k)
        if self.working and code in ("", "gathering"):
            code = "gathering"
        if code not in ("waiting", "answered"):
            self.text = ""
        self.report.setVisible(self.k in n.direct.reports)
        blocked = self.k in n.mesh.trials
        live = code == "authenticated"
        idle = code not in ("gathering", "waiting", "answered", "checking", "authenticated")
        left = n.invitations.seconds(self.k)
        broken = idle and code not in ("", "ended")
        self.state.setStyleSheet("color: #ffce80" if broken else "")
        self.state.setText(self.STATES[code] + (f" Zostało {left // 60}:{left % 60:02}." if left else ""))
        problem = unavailable() or ("Wznów sieć, aby zacząć." if n.paused else "")
        if self.error:
            note = self.error
        elif live:
            local, remote = [self.ADDRESSES.get(x, x) for x in n.direct.paths.get(self.k) or ("?", "?")]
            note = (f"Ten komputer: {local}. Drugi: {remote}. Wiadomości i pliki idą tylko tą drogą.")
        elif idle and blocked:
            note = ("Zwykłe połączenie z tym komputerem jest wyłączone, żeby awaria nie "
                    "przeszła niezauważona. Możesz je przywrócić albo spróbować ponownie.")
        elif idle:
            note = problem or (
                "Oba komputery muszą być sparowane i włączone. Jeden tworzy ofertę, drugi "
                "ją wczytuje i odsyła odpowiedź. Macie na to 10 minut.\n" + (
                    "Serwer STUN: %s:%d." % n.direct.stun if n.direct.stun else
                    "Między dwoma domowymi routerami zwykle potrzebny jest serwer STUN na "
                    "obu komputerach. Wskażesz go w: Ustawienia → Sieć i prywatny DNS."))
        elif self.text:
            note = self.WARNING
            if n.direct.unmapped(self.k):
                note = ("Nie uzyskano użytecznego adresu przez STUN. Połączenie przez dwa routery "
                        "może się nie udać. ") + note
        else:
            note = ""
        self.note.setText(note)
        self.note.setStyleSheet("color: #ffce80" if self.error else "")
        for b in (self.create, self.open, self.paste):
            b.setEnabled(not problem and not self.working)
        self.create.setVisible(idle)
        for b, verb in ((self.open, "Wczytaj"), (self.paste, "Wklej")):
            b.setText(verb + (" odpowiedź" if code == "waiting" else " ofertę"))
            b.setVisible(idle or code == "waiting")
        for b in (self.save, self.copy):
            b.setVisible(bool(self.text))
        self.save.setText("Zapisz ofertę" if self.kind == "offer" else "Zapisz odpowiedź")
        self.end.setText("Zakończ połączenie" if live else
                         "Przywróć zwykłe połączenie" if idle else "Anuluj próbę")
        self.end.setVisible(not idle or blocked)

    def work(self, fn, kind=""):
        self.error, self.working = "", True
        self.turn += 1
        turn = self.turn

        def run():
            try:
                self.ready.emit(turn, kind, fn() or "")
            except Exception as error:
                self.failed.emit(turn, str(error) or type(error).__name__)

        bg(run)
        self.refresh()

    # A result that arrives after the user cancelled belongs to no attempt.
    def created(self, turn, kind, text):
        if turn != self.turn:
            return
        self.working = False
        if text:
            self.kind, self.text = kind, text
        self.refresh()

    def refused(self, turn, message):
        if turn != self.turn:
            return
        self.working = False
        self.error = message
        self.refresh()

    def offer(self):
        self.work(lambda: self.ui.n.direct.offer(self.k), "offer")

    def receive(self, read):
        direct = self.ui.n.direct

        def work():
            text = read()
            if direct.status(self.k) == "waiting":
                try:
                    return direct.accept(self.k, text)
                except Refused as error:
                    # Both sides made an offer. Blood decides which one stays.
                    if error.reason != "role":
                        raise
            return direct.answer(self.k, text)

        self.work(work, "answer")

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, self.open.text(), "", self.FILTER)
        if path:
            self.receive(lambda: load(path))

    def import_text(self):
        text = QApplication.clipboard().text()
        self.receive(lambda: text)

    def export_file(self):
        name = ("oferta" if self.kind == "offer" else "odpowiedz") + ".pwinvite"
        text = self.text
        path, _ = QFileDialog.getSaveFileName(self, self.save.text(), name, self.FILTER,
                                              options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        try:
            export(path if path.endswith(".pwinvite") else path + ".pwinvite", text)
            self.error = ""
            self.ui.message("Zapisano zaproszenie. Usuń plik, gdy się połączycie.")
        except FileExistsError:
            self.error = "Taki plik już istnieje. Wybierz nową nazwę."
        except OSError as error:
            self.error = "Nie udało się zapisać pliku: " + (error.strerror or "błąd")
        self.refresh()

    def preview_report(self):
        report = self.ui.n.direct.summary(self.k)
        if not report:
            return

        def size(value):
            return "—" if value is None else f"{value} B"

        elapsed = report["elapsed_ms"]
        duration = "w toku" if elapsed is None else f"{elapsed} ms"
        text = "\n".join((
            f"Peerweft {report['build']} · {report['os']}",
            self.STATES[report["outcome"]],
            "STUN " + ("włączony" if report["stun"] else "wyłączony"),
            f"Trasa lokalna / zdalna   {report['local']} / {report['remote']}",
            f"Czas próby z wymianą zaproszeń   {duration}",
            "Ping mTLS   " + ("potwierdzony" if report["ping"] else "brak potwierdzenia"),
            f"Ostatni wysłany plik   {size(report['sent_bytes'])}",
            f"Ostatni odebrany plik   {size(report['received_bytes'])}",
        ))
        box = QMessageBox(self)
        box.setWindowTitle("Raport lokalny")
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setInformativeText("Raport pozostaje na tym komputerze.")
        copy = box.addButton("Kopiuj raport", QMessageBox.ActionRole)
        box.addButton("Zamknij", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is copy:
            QApplication.clipboard().setText(text)

    def export_text(self):
        QApplication.clipboard().setText(self.text)
        self.ui.message("Skopiowano zaproszenie do schowka")

    def stop(self):
        self.error, self.text, self.working = "", "", False
        self.turn += 1
        self.ui.n.direct.stop(self.k)
        self.refresh()


class Window(QWidget):
    question = Signal(object)
    notice = Signal(str)
    copy = Signal(str)
    scanned = Signal(object)
    unsent = Signal(str)

    def __init__(self, path, root=None):
        super().__init__()
        self.profile_root = root or path
        self.setWindowTitle("Peerweft")
        self.resize(1200, 855)
        self.question.connect(self.confirm)
        self.copy.connect(self.set_clip)
        self.notice.connect(self.message)
        self.scanned.connect(self.choose_ble)
        self.unsent.connect(self.restore)
        try:
            name = (path / "name").read_text(encoding="utf-8")
        except UnicodeDecodeError:
            name = (path / "name").read_text()
        self.n = Node(path, name, self.ask)
        self.n.clip = self.copy.emit
        self.backup = Backup(self.n)
        self.outbox = Outbox(self.n)
        self.dialogs = {}
        self.paces = {}
        self.prev = None
        self.until = 0
        base = QVBoxLayout(self)
        base.setContentsMargins(26, 22, 26, 20)
        base.setSpacing(15)
        self.count = txt("", "status")
        self.pair_button = button("＋  Połącz urządzenie", self.pair, True)
        self.phone = button("Połącz telefon", self.phone_dialog)
        self.guest = None
        self.web_origin = os.getenv("PEERWEFT_WEB_URL", "")
        self.pause = button("Wstrzymaj", self.toggle)
        row(
            base,
            txt("◈  Peerweft", "brand"),
            None,
            self.count,
            self.pause,
            button("Ustawienia", self.settings),
            self.phone,
            self.pair_button,
        )
        self.certificate_warning = txt("")
        self.certificate_warning.setStyleSheet("color: #ffce80")
        base.addWidget(self.certificate_warning)
        self.info = txt("")
        self.info.setWordWrap(False)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.reveal = button("Zezwól na parowanie", self.unlock)
        row(base, self.info, None, self.reveal)
        body = QHBoxLayout()
        body.setSpacing(18)
        base.addLayout(body, 5)
        left = QVBoxLayout()
        body.addLayout(left, 5)
        row(
            left,
            txt("Moja sieć", "title"),
            None,
            button("Powiększ ↗", lambda: self.map.expand()),
            button("Kolejka", self.queue),
            button(
                "Odebrane ↗",
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.n.inbox))),
            ),
        )
        self.map = Map(self)
        left.addWidget(self.map, 5)
        self.hint = txt("")
        left.addWidget(self.hint)
        right = QVBoxLayout()
        body.addLayout(right, 3)
        right.addWidget(txt("Urządzenia", "brand"))
        self.list = QListWidget()
        self.list.setMinimumHeight(90)
        self.list.setMinimumWidth(365)
        self.list.currentRowChanged.connect(self.detail)
        right.addWidget(self.list, 1)
        self.details = txt("")
        right.addWidget(self.details)
        self.transfer = button("Wyślij pliki", self.pick, True)
        self.clip = button("Wyślij schowek", self.clipboard)
        self.folder = button("Wyślij folder", self.pick_folder)
        row(right, self.transfer, self.folder, self.clip)
        self.options = button("Dostęp i kopie", self.options_dialog)
        self.ble = button("Bluetooth", self.bluetooth)
        row(right, self.options, self.ble)
        self.chat = QLineEdit()
        self.chat.setPlaceholderText("Wiadomość do wybranego urządzenia")
        self.chat.setMaxLength(4000)
        self.chat.returnPressed.connect(self.say)
        self.saybtn = button("Wyślij", self.say)
        row(base, button("Kanały", self.channels), self.chat, self.saybtn)
        self.activity = QListWidget()
        self.activity.setWordWrap(True)
        self.activity.setSelectionMode(QAbstractItemView.NoSelection)
        self.activity.setMinimumHeight(98)
        row(base, txt("Aktywność", "status"), None, txt("Historia zapisana lokalnie"))
        base.addWidget(self.activity, 2)
        self.footer = txt("")
        base.addWidget(self.footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(700)
        self.tray = None
        self.refresh()
        pix = QPixmap(48, 48)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#14283a"))
        p.setPen(QPen(QColor("#82ebce"), 5))
        p.drawEllipse(4, 4, 40, 40)
        p.drawLine(13, 24, 35, 24)
        p.end()
        self.setWindowIcon(QIcon(pix))
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            m = QMenu(self)
            for title, fn in [
                ("Otwórz Peerweft", self.front),
                ("Wyślij pliki", self.pick),
                ("Wstrzymaj / wznów", self.toggle),
                ("Zakończ", QApplication.quit),
            ]:
                m.addAction(title, fn)
            self.tray.setContextMenu(m)
            self.tray.activated.connect(lambda *_: self.front())
            self.tray.show()

    def set_clip(self, text):
        QApplication.clipboard().setText(text)

    def front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        if hasattr(self.map, "big"):
            self.map.big.close()
        if self.tray:
            self.hide()
            e.ignore()
        else:
            super().closeEvent(e)

    def toggle(self):
        self.n.paused = not self.n.paused
        self.pause.setText("Wznów" if self.n.paused else "Wstrzymaj")
        self.refresh()

    def message(self, msg):
        self.footer.setText(msg)
        self.until = time.monotonic() + 7

    def ask(self, text):
        event = threading.Event()
        req = [text, event, False]
        self.question.emit(req)
        return event.wait(80) and req[2]

    def confirm(self, r):
        self.front()
        box = QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setText(r[0])
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.button(QMessageBox.Yes).setText("Tak")
        box.button(QMessageBox.No).setText("Nie")
        box.setDefaultButton(QMessageBox.No)
        QTimer.singleShot(75000, box.reject)
        r[2] = box.exec() == QMessageBox.Yes
        r[1].set()

    def task(self, fn, msg="Gotowe"):
        def work():
            try:
                result = fn()
                self.notice.emit(msg if msg else str(result))
            except Exception as e:
                self.notice.emit("Błąd • " + str(e))

        bg(work)

    def key(self):
        return (
            self.list.currentItem().data(Qt.UserRole)
            if self.list.currentItem()
            else None
        )

    def select(self, k):
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == k:
                self.list.setCurrentRow(i)

    def state(self, k):
        return (
            core.pw_state(int(time.monotonic() - self.n.up[k][0]))
            if k in self.n.up and not self.n.paused
            else 0
        )

    def status(self, k):
        route = self.n.mesh.routes.get(k)
        prefix = {"relay": "mesh · ", "ice": "ICE · "}.get(route.kind, "") if route else ""
        return ("offline", prefix + str(self.n.up.get(k, (0, 0))[1]) + " ms", "brak odpowiedzi")[
            self.state(k)
        ]

    def detail(self, *args):
        k = self.key()
        p = self.n.peers.get(k)
        for b in (self.transfer, self.folder, self.clip, self.options, self.saybtn, self.chat):
            b.setEnabled(bool(p))
        if not p:
            self.details.setText(
                "Na drugim komputerze zezwól na parowanie, a tutaj wybierz „Połącz urządzenie”."
            )
            return
        services = self.n.up.get(k, (0, 0, {}))[2].get("services", [])
        route = self.n.mesh.routes.get(k)
        via = ""
        if route and self.state(k):
            hop = route.hop
            via = " · bezpośrednio" if not hop else " · mesh przez " + self.n.peers.get(hop, {}).get("name", "?")
            if route.kind == "ice":
                via = " · bezpośrednio (ICE)"
        trial = self.n.direct.status(k)
        if trial and trial != "authenticated":
            services = [DirectDialog.STATES[trial]]
        self.details.setText("ID  " + k[:16] + "   •   mTLS" + via + "\n"
                             + self.n.dns.name(k) + "\n" + ", ".join(services))

    def refresh(self):
        n = self.n
        now = time.monotonic()
        left = n.invitation_seconds()
        notice = n.renewal.notice()
        if notice:
            self.certificate_warning.setText(notice[1])
        self.certificate_warning.setVisible(bool(notice))
        level = n.feeds.get("BLE")
        self.ble.setText("Bluetooth" if level is None else f"BLE {level}% · Wyłącz")
        self.reveal.setEnabled(not n.paused)
        self.phone.setEnabled(not n.paused)
        self.pair_button.setEnabled(not n.paused)
        self.reveal.setText(
            f"Zamknij parowanie  ·  {left} s" if left else "Zezwól na parowanie"
        )
        self.info.setText(
            f"{n.name}   /   "
            + (
                "   ".join(f"{ip}:{n.pairport}" for ip in addresses())
                if left
                else "Parowanie zamknięte"
            )
        )
        self.count.setText(
            "Wstrzymano"
            if n.paused
            else f"●  {sum(self.state(k) == 1 for k in n.peers.copy())} online"
        )
        entries = [
            (k, p["name"] + "    ·    " + self.status(k))
            for k, p in n.peers.copy().items()
        ]
        if entries != self.prev:
            self.prev = entries
            old = self.key()
            self.list.clear()
            for k, text in entries:
                item = QListWidgetItem(text)
                item.setData(Qt.UserRole, k)
                self.list.addItem(item)
            if entries:
                self.list.setCurrentRow(0)
                self.select(old)
        self.detail()
        self.hint.setText(
            "Przeciągnij plik na urządzenie na mapie."
            if entries
            else "Połącz pierwszy komputer, żeby przesłać pliki przez sieć lokalną."
        )
        history = n.history()
        if history != getattr(self, "history", None):
            if (
                self.tray
                and history
                and hasattr(self, "history")
                and not self.isVisible()
            ):
                self.tray.showMessage(
                    "Peerweft", str(history[0][1]) + " · Nowa aktywność"
                )
            self.history = history
            self.activity.clear()
            for t, who, what in history:
                self.activity.addItem(
                    time.strftime("%d.%m  %H:%M", time.localtime(t))
                    + "     "
                    + who
                    + "     "
                    + what
                )
            if not history:
                self.activity.addItem("Tutaj pojawią się wiadomości i transfery.")
        jobs = n.jobs.copy()
        self.paces = {job: pace(self.paces.get(job), now, item[1]) for job, item in jobs.items()}
        if now > self.until:
            self.footer.setText(
                "      ".join(
                    progress(name, pos, size, self.paces[job][2])
                    for job, (name, pos, size, _) in jobs.items()
                )
                or f"Peerweft   /   W kolejce: {len(self.outbox.items())}   /   Wykryto: {len(n.near)}   /   Port mTLS: {n.port}"
            )

    def unlock(self):
        self.n.toggle_invitation()
        self.refresh()

    def pair(self):
        nodes = [
            f"{name}  •  {ip}:{self.n.invites[k]}"
            for k, (name, ip, _) in self.n.near.copy().items()
            if k in self.n.invites and name
        ]
        value, ok = QInputDialog.getItem(
            self,
            "Połącz urządzenie",
            "Wybierz węzeł lub wpisz adres IPv4:port z drugiego ekranu",
            nodes,
            0,
            True,
        )
        if ok:
            try:
                host, port = value.split("•")[-1].strip().rsplit(":", 1)
                port = int(port)
            except ValueError:
                return self.message("Wpisz adres i port z drugiego urządzenia")
            self.task(lambda: self.n.pair(host, port), "Połączono")

    def files(self, k, paths):
        if k and paths:
            try:
                self.outbox.add(k, paths)
                self.message("Dodano do kolejki")
            except Exception as e:
                self.message(str(e))

    def queue_status(self, i):
        if self.outbox.in_progress(i):
            return "Wysyłanie"
        if self.n.paused:
            return "Wstrzymano"
        delay = self.outbox.retry_seconds(i)
        return f"Ponowna próba za ok. {delay} s" if delay else "W kolejce"

    def queue(self):
        items = self.outbox.items()
        if not items:
            return self.message("Kolejka jest pusta")
        names = [
            str(i)
            + "  ·  "
            + Path(path).name
            + "  →  "
            + self.n.peers.get(k, {}).get("name", "?")
            + "  ·  " + self.queue_status(i)
            for i, k, path, *_ in items
        ]
        x, ok = QInputDialog.getItem(
            self,
            "Kolejka",
            "Anuluj wysyłanie lub usuń z kolejki. Wysłanych danych nie można cofnąć.",
            names,
            0,
            False,
        )
        if ok:
            self.outbox.remove(items[names.index(x)][0])

    def pick_folder(self):
        key = self.key()
        if not key:
            return
        peer = self.n.peers[key]
        source = QFileDialog.getExistingDirectory(self, "Wybierz folder do wysłania")
        if not source:
            return
        target, _ = QFileDialog.getSaveFileName(
            self, "Zapisz nowy ZIP poza folderem", source + ".zip", "Archiwum (*.zip)")
        if not target or not self.ask_local(
                f"Wysłać cały folder {source} wraz z podfolderami do {peer['name']}?"
                f"\nKopia ZIP pozostanie na dysku: {target}"):
            return

        def work():
            pack_folder(source, target, self.profile_root)
            with self.n.lock:
                if self.n.closed.is_set() or self.n.peers.get(key) is not peer:
                    raise ValueError("Urządzenie nie jest już dostępne.")
                self.outbox.add(key, [target])

        self.message("Pakuję folder…")
        self.task(work, "Dodano ZIP do kolejki")

    def pick(self):
        if self.key():
            self.files(
                self.key(), QFileDialog.getOpenFileNames(self, "Wyślij pliki")[0]
            )

    def say(self):
        k = self.key()
        s = self.chat.text().strip()
        if s and k:

            def work():
                try:
                    self.n.call(k, "text", value=s)
                except Exception:
                    self.unsent.emit(s)
                    raise
                self.n.log(self.n.peers[k]["name"], "↑ " + s)

            self.chat.clear()
            self.task(work)

    def restore(self, text):
        """Give an undelivered message back, unless the user typed another."""
        if not self.chat.text():
            self.chat.setText(text)

    def channels(self):
        name, ok = QInputDialog.getText(
            self,
            "Kanały lokalne",
            "Nazwa kanału (np. dom). Subskrypcje: " + ", ".join(self.n.topics),
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.n.topics:
            action, ok = QInputDialog.getItem(
                self,
                name,
                "Wiadomości mogą przechodzić przez innych subskrybentów.",
                ["Opublikuj", "Opuść kanał"],
                0,
                False,
            )
            if not ok:
                return
            if action == "Opublikuj":
                text, ok = QInputDialog.getText(
                    self, name, "Wiadomość dla uczestników kanału"
                )
                if ok and text:
                    try:
                        self.n.publish(name, text)
                    except ValueError:
                        self.message("Nieprawidłowa wiadomość (1–4000 znaków)")
                return
        try:
            self.n.subscribe(name)
        except ValueError as exc:
            return self.message(str(exc))
        self.message("Subskrypcje: " + ", ".join(self.n.topics))

    def clipboard(self):
        k = self.key()
        data = QApplication.clipboard().text()
        if data and self.ask_local(
            "Wysłać obecny tekst ze schowka do " + self.n.peers[k]["name"] + "?"
        ):
            self.task(lambda: self.n.call(k, "clip", value=data))

    def ask_local(self, s):
        # Never QMessageBox.question(): it reads HTML in the name of a device.
        box = QMessageBox(self)
        box.setWindowTitle("Peerweft")
        box.setIcon(QMessageBox.Question)
        box.setTextFormat(Qt.PlainText)
        box.setText(s)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.button(QMessageBox.Yes).setText("Tak")
        box.button(QMessageBox.No).setText("Nie")
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def phone_origin(self):
        from guest_dialog import hosted
        if self.guest and self.guest.isVisible():
            return self.message("Najpierw zamknij okno połączenia z telefonem.")
        value, ok = QInputDialog.getText(
            self, "Strona telefonu", "Zaufana strona HTTPS z Peerweft Web, np. https://web.example.org/"
            "\nPuste pole przywraca stronę lokalną. Ustawienie działa do zamknięcia aplikacji.",
            text=self.web_origin)
        if not ok:
            return
        try:
            url = hosted(value.strip())
        except ValueError as exc:
            return self.message(str(exc))
        if url and not self.ask_local(
                f"Ufasz stronie {url}? Jej operator może odczytać kod i przejąć sesję. "
                "Użyj tylko sprawdzonej strony Peerweft."):
            return
        if self.guest:
            self.guest.deleteLater()
            self.guest = None
        self.web_origin = url
        self.message("Zmieniono stronę telefonu do końca tego uruchomienia.")

    def network_settings(self):
        dns = self.n.dns
        status = f"127.0.0.1:{dns.port}" if dns.port else (dns.error or "wyłączony")
        actions = ["Wyłącz DNS" if dns.port else "Włącz DNS", "Znajdź po nazwie DNS",
                   "Serwer STUN do połączeń bezpośrednich",
                   "Pokaż ten komputer w sieci lokalnej" if self.n.hidden else
                   "Ukryj ten komputer w sieci lokalnej", "Strona HTTPS do połączeń z telefonem"]
        choice, ok = QInputDialog.getItem(
            self, "Sieć Peerweft",
            f"Telefon poza domem: wybierz stronę HTTPS i serwer STUN.\n"
            f"DNS: {status} · tylko na tym komputerze · port danych: {self.n.port}",
            actions, 0, False,
        )
        if not ok:
            return
        if choice == actions[4]:
            return self.phone_origin()
        if choice == actions[2]:
            return self.stun_settings()
        if choice == actions[3]:
            if self.n.hidden:
                self.n.show(True)
                return self.message("Sparowane komputery znów wykryją zmianę adresu")
            if self.ask_local(
                "Nie ogłaszać tego komputera w sieci lokalnej? Ten komputer nadal wykryje "
                "inne. Nowe urządzenie trzeba będzie połączyć przez wpisanie adresu, a po "
                "zmianie adresu połączenie musi zacząć ten komputer."
            ):
                self.n.show(False)
                self.message("Ten komputer nie ogłasza się w sieci lokalnej")
            return
        if choice == actions[1]:
            name, ok = QInputDialog.getText(self, "Prywatny DNS", "Pełna nazwa urządzenia")
            if ok:
                key = dns.lookup(name)
                if key:
                    self.select(key)
                else:
                    self.message("Nie znaleziono sparowanego urządzenia")
            return
        try:
            if dns.port:
                dns.close(disable=True)
                self.message("Lokalny DNS wyłączony")
            else:
                port, ok = QInputDialog.getInt(
                    self, "Prywatny DNS", "Port UDP i TCP na 127.0.0.1", 53535, 1024, 65535
                )
                if ok:
                    dns.start(port)
                    self.message(f"DNS działa na 127.0.0.1:{dns.port}")
        except (OSError, ValueError) as exc:
            self.message("DNS: " + str(exc))

    def stun_settings(self):
        current = self.n.direct.stun
        value, ok = QInputDialog.getText(
            self, "Serwer STUN",
            "Serwer STUN podaje temu komputerowi jego publiczny adres.\n"
            "Peerweft nie ma domyślnego serwera. Wpisz host:port albo zostaw puste pole.",
            text="%s:%d" % current if current else "",
        )
        if not ok:
            return
        try:
            if value.strip() and not self.ask_local(
                f"Przy każdej próbie połączenia bezpośredniego operator {value.strip()} "
                "zobaczy publiczny adres tego komputera i czas próby. Nie zobaczy "
                "zaproszeń, wiadomości ani plików.\n\nUżywać tego serwera?"
            ):
                return
            self.n.direct.use_stun(value)
            self.message("Zapisano serwer STUN" if value.strip() else "Serwer STUN wyłączony")
        except (OSError, ValueError) as exc:
            active = "%s:%d" % current if current else "wyłączony"
            self.message(f"Nie zapisano zmian. STUN nadal {active}. {exc}")

    def peer_network(self, key):
        p = self.n.peers[key]
        endpoint = p.get("endpoint")
        value = f"{endpoint[0]}:{endpoint[1]}" if endpoint else ""
        options = [
            "Adres internetowy i port danych",
            "Zmień nazwę DNS",
            ("Wyłącz" if p.get("mesh") else "Włącz") + " mesh z tym urządzeniem",
            ("Wyłącz" if p.get("reverse") else "Włącz") + " połączenie zwrotne",
            ("Zabroń" if p.get("relay") else "Zezwól na") + " przekazywanie przez ten komputer",
        ]
        choice, ok = QInputDialog.getItem(
            self, "Internet i mesh",
            f"{self.n.dns.name(key)}\nAdres: {value or 'automatyczny'}",
            options, 0, False,
        )
        if not ok:
            return
        flags = {k: bool(p.get(k)) for k in ("mesh", "reverse", "relay")}
        try:
            if choice == options[0]:
                value, ok = QInputDialog.getText(
                    self, "Adres internetowy",
                    "Nazwa hosta lub IPv4:port danych mTLS. Puste pole usuwa adres.",
                    text=value,
                )
                if not ok:
                    return
            elif choice == options[1]:
                label, ok = QInputDialog.getText(
                    self, "Nazwa DNS", "Nazwa przed .peerweft.home.arpa (puste = automatyczna)",
                    text=p.get("alias", ""),
                )
                if ok:
                    self.n.dns.rename(key, label)
                    self.detail()
                return
            elif choice == options[2]:
                flags["mesh"] = not flags["mesh"]
                if not flags["mesh"]:
                    flags["reverse"] = flags["relay"] = False
            elif choice == options[3]:
                flags["reverse"] = not flags["reverse"]
            elif choice == options[4]:
                if not flags["relay"] and not self.ask_local(
                    "Pozwolić temu urządzeniu korzystać z łącza tego komputera "
                    "do przesyłania zaszyfrowanych danych do innych węzłów mesh?"
                ):
                    return
                flags["relay"] = not flags["relay"]
            self.n.mesh.configure(key, address=value, **flags)
            self.message("Zapisano ustawienia sieci")
        except (OSError, ValueError, KeyError) as exc:
            self.message(str(exc))

    def startup(self, exe, shortcut):
        if os.path.lexists(shortcut):
            info = QFileInfo(str(shortcut))
            # The shell may expand an 8.3 path or change drive-letter case.
            target = info.symLinkTarget() if info.isShortcut() else ""
            try:
                ours = bool(target) and Path(target).samefile(exe)
            except OSError:
                ours = False
            if not ours:
                return self.message("W autostarcie istnieje inny skrót. Pozostawiono go bez zmian.")
            if self.ask_local("Wyłączyć uruchamianie Peerweft po zalogowaniu do Windows?"):
                try:
                    shortcut.unlink()
                except OSError:
                    return self.message("Nie udało się usunąć skrótu.")
                self.message("Wyłączono autostart.")
        elif self.ask_local(f"Uruchamiać {exe} po zalogowaniu do Windows? "
                            "Wyłącz autostart przed przeniesieniem lub usunięciem aplikacji."):
            if not QFile.link(str(exe), str(shortcut)):
                return self.message("Nie udało się utworzyć skrótu.")
            self.message("Dodano skrót do autostartu.")

    def settings(self):
        actions = ["Zmień nazwę", "Otwórz folder odebranych plików", "Utwórz nowy profil", "Sieć i prywatny DNS",
                   "Wyczyść historię"]
        exe = Path(__file__).resolve().parent.parent / "Peerweft.exe"
        startup = Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
        if (sys.platform == "win32" and startup.is_absolute() and startup.is_dir()
                and exe.is_file() and Path(sys.executable).resolve().parent == Path(__file__).resolve().parent):
            shortcut = startup / (QApplication.applicationName() + ".lnk")
            actions.append("Autostart Windows · " + ("wyłącz" if os.path.lexists(shortcut) else "włącz"))
        choice, ok = QInputDialog.getItem(
            self, "Ustawienia", "Profil · " + self.n.uid[:16] + "\n" + key_status(self.n.path),
            actions, 0, False
        )
        if not ok:
            return
        if len(actions) == 6 and choice == actions[5]:
            return self.startup(exe, shortcut)
        if choice == actions[1]:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.n.inbox)))
            return
        if choice == actions[3]:
            return self.network_settings()
        if choice == actions[2]:
            return self.fresh_profile()
        if choice == actions[4]:
            if self.ask_local("Usunąć wszystkie wiadomości i wpisy o transferach z tego "
                              "komputera? Odebrane pliki pozostaną."):
                self.n.clear_history()
                self.message("Wyczyszczono historię")
            return
        name, ok = QInputDialog.getText(
            self,
            "Ustawienia",
            "Nazwa urządzenia po ponownym otwarciu",
            text=self.n.name,
        )
        if ok and name.strip():
            (self.n.path / "name").write_text(label(name), encoding="utf-8")

    def fresh_profile(self):
        if not self.ask_local(
            "Utworzyć nowy profil i zamknąć aplikację? Po ponownym uruchomieniu "
            "trzeba sparować urządzenia od nowa. Usuń stary wpis na pozostałych "
            "urządzeniach. Historia, kolejka i kopie pozostaną w starym profilu. "
            "Dotychczasowe pliki znajdziesz tutaj:\n" + str(self.n.inbox)
        ):
            return
        was_paused = self.n.paused
        self.n.paused = True
        try:
            prepare_fresh(self.profile_root, self.n.path, self.n.name, keystore.system)
        except (OSError, ValueError) as exc:
            self.n.paused = was_paused
            self.message("Nie udało się utworzyć profilu: " + str(exc))
            return
        QApplication.quit()

    def phone_dialog(self):
        reason = unavailable()
        if reason:
            return self.message(reason)
        if not self.guest:
            from guest_dialog import GuestDialog
            try:
                self.guest = GuestDialog(self, self.web_origin)
            except ValueError as exc:
                return self.message(str(exc))
        elif not self.guest.isVisible():
            self.guest.offer()
        self.guest.show()
        self.guest.raise_()

    def direct_dialog(self, key):
        if key not in self.dialogs:
            self.dialogs[key] = DirectDialog(self, key)
        self.dialogs[key].show()
        self.dialogs[key].raise_()
        return self.dialogs[key]

    def options_dialog(self):
        k = self.key()
        p = self.n.peers[k]
        opts = [
            "Wyłącz automatyczny odbiór" if p["auto"] else "Przyjmuj pliki bez pytania",
            "Zatrzymaj kopie"
            if k in self.backup.rules
            else "Kopiuj folder co 15 s (bez podfolderów)",
            "Odczytaj udostępniony poziom baterii BLE",
            "Usuń zaufanie",
            "Internet, mesh i DNS",
            "Połączenie bezpośrednie (eksperyment)",
        ]
        v, ok = QInputDialog.getItem(self, p["name"], k, opts, 0, False)
        if not ok:
            return
        i = opts.index(v)
        # The record may have been replaced or removed while the dialog was open.
        p = self.n.peers.get(k)
        if not p:
            return
        if i == 0:
            p["auto"] = not p["auto"]
            self.n.save()
        if i == 1:
            if k in self.backup.rules:
                self.backup.toggle(k)
            else:
                d = QFileDialog.getExistingDirectory(
                    self, "Wysyłaj nowe i zmienione pliki"
                )
                if d:
                    self.backup.toggle(k, d)
        if i == 2:
            self.task(
                lambda: str(self.n.call(k, "feed", name="BLE")["value"]) + "%", None
            )
        if i == 4:
            return self.peer_network(k)
        if i == 5:
            return self.direct_dialog(k)
        if i == 3 and self.ask_local("Usunąć to urządzenie?"):
            self.backup.toggle(k)
            self.n.forget(k)

    def bluetooth(self):
        if "BLE" in self.n.feeds:
            self.n.feeds.pop("BLE")
            self.message("Zakończono udostępnianie")
            return
        if self.ask_local(
            "Odczytać poziom baterii wybranego czujnika BLE i udostępnić wynik sparowanym urządzeniom?"
        ):
            self.message("Szukam czujników…")
            self.task(
                lambda: self.scanned.emit(asyncio.run(nearby())),
                "Wyszukiwanie zakończone",
            )

    def choose_ble(self, devices):
        if not devices:
            return self.message("Nie znaleziono czujników")
        names = [str(d) for d in devices]
        s, ok = QInputDialog.getItem(
            self, "Bluetooth", "Czujnik z usługą Battery Service", names, 0, False
        )
        if ok:

            def work():
                value = asyncio.run(battery(devices[names.index(s)]))
                self.n.feeds["BLE"] = value
                return (
                    f"Udostępniono pomiar {value}%. Kliknij Bluetooth, aby zakończyć."
                )

            self.task(work, None)


def key_status(path):
    store = {
        "dpapi": "Windows (DPAPI)",
        "keychain": "pęk kluczy macOS",
        "secret-service": "pęk kluczy systemu",
    }.get(keystore.protection(path))
    if store:
        return "Klucz prywatny: zaszyfrowany, hasło przechowuje " + store
    return "Klucz prywatny: niezaszyfrowany, chronią go tylko uprawnienia pliku"


def locked_out(root, reason):
    """Offer a new identity. Never replace or weaken the one that is locked."""
    path = locate(root)
    box = QMessageBox()
    box.setWindowTitle("Peerweft")
    box.setIcon(QMessageBox.Warning)
    box.setTextFormat(Qt.PlainText)
    box.setText(
        f"{reason}\n\nOdblokuj pęk kluczy systemu i uruchom Peerweft ponownie. "
        "Jeśli hasło przepadło, na przykład po przeniesieniu folderu z innego "
        "komputera, utwórz nowy profil. Urządzenia trzeba będzie sparować od "
        "nowa. Stary profil i odebrane pliki pozostaną na dysku:\n"
        f"{path}\n\nUtworzyć teraz nowy profil?"
    )
    box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    box.button(QMessageBox.Yes).setText("Utwórz nowy profil")
    box.button(QMessageBox.No).setText("Zamknij")
    box.setDefaultButton(QMessageBox.No)
    if box.exec() != QMessageBox.Yes:
        return None
    name = (path / "name").read_text(encoding="utf-8", errors="replace")
    return prepare_fresh(root, path, label(name), keystore.system)


def main():
    app = QApplication(sys.argv)
    trial = Path(__file__).with_name("WINDOWS_TRIAL").is_file()
    app.setApplicationName("Peerweft Trial" if trial else "Peerweft")
    app.setStyleSheet(STYLE)
    path = Path(
        os.environ.get(
            "PEERWEFT_HOME",
            QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation),
        )
    )
    private_folder(path)
    lock = QLockFile(str(path / "active.lock"))
    # The lock belongs to a running process, however old it is.
    lock.setStaleLockTime(0)
    # The second lock is shared with the native desktop.
    native = claim(path) if lock.tryLock(0) else None
    if not native:
        QMessageBox.information(None, "Peerweft", "Ten profil jest już otwarty.")
        return
    root = path
    try:
        path = selected(root)
    except keystore.Locked as exc:
        path = locked_out(root, exc)
        if not path:
            return
    if not (path / "name").exists():
        name, ok = QInputDialog.getText(
            None,
            "Witaj w Peerweft",
            "Jak nazwać ten komputer?",
            text=socket.gethostname(),
        )
        if not ok:
            return
        (path / "name").write_text(label(name), encoding="utf-8")
    try:
        exposed = open_identity(path)
    except keystore.Locked as exc:
        path = locked_out(root, exc)
        if not path:
            return
        exposed = open_identity(path)
    win = Window(path, root)
    if exposed:
        win.message(f"Klucz prywatny nie jest zaszyfrowany: {exposed}")
    win.show()
    app.exec()
    win.n.close()
    native.close()


if __name__ == "__main__":
    main()
