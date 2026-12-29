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
    QKeySequence,
    QShortcut,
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
    QPlainTextEdit,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import keystore
from folder_sync import SyncPrompt
from dialogs import Settings, Transfers, choose_action
from direct import unavailable
from extras import Backup, Outbox, battery, nearby, survey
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
QPushButton#action{text-align:left;padding:12px 16px}
QPushButton#danger{color:#ffb7af;background:#302128;border-color:#603741}
QPushButton:checked{background:#193e3b;border-color:#408a80;color:#95f5db;font-weight:600}
QPushButton:focus,QLineEdit:focus,QComboBox:focus{border-color:#6cccb7}
QMessageBox,QInputDialog{background:#10141d}
QMessageBox QLabel,QInputDialog QLabel{padding:6px}
QDialogButtonBox QPushButton{min-width:72px}
QCheckBox{spacing:9px;padding:4px 0}
QCheckBox::indicator{height:17px;width:17px}
QPushButton:hover{background:#293446;border-color:#63768d}
QPushButton#primary{background:#82ebce;color:#0a2521;font-weight:700}
QPushButton#primary:hover{background:#acffe0}
QPushButton:disabled,QPushButton#primary:disabled{color:#758196;background:#1b2230}
QPlainTextEdit{background:#161c28;border-radius:13px;border:1px solid #283142;padding:8px}
QComboBox{border:1px solid #343e51;border-radius:9px;padding:8px 14px;background:#1a2130}
QListWidget{outline:0;background:#161c28;border-radius:13px;border:1px solid #283142;padding:6px}
QListWidget::item{border-radius:8px;padding:12px}
QListWidget#thread::item{padding:7px 12px}
QListWidget::item:selected{background:#23413f;color:#90f7d8}
QFrame#card{background:#161c28;border-radius:13px;border:1px solid #283142}
QFrame#card QLabel{background:transparent}
QLabel#name{font-weight:600}
QProgressBar{border:0;border-radius:3px;background:#283142}
QProgressBar::chunk{border-radius:3px;background:#82ebce}
QScrollArea{border:0}
QScrollBar:vertical{width:10px;margin:2px;background:transparent}
QScrollBar::handle:vertical{min-height:28px;border-radius:3px;background:#3a475c}
QScrollBar::handle:vertical:hover{background:#63768d}
QScrollBar::add-line,QScrollBar::sub-line,QScrollBar::add-page,QScrollBar::sub-page{height:0;background:transparent}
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


def rate_label(rate):
    if rate < 1:
        return ""
    return (f"{rate / 1e6:.1f} MB/s" if rate >= 1e5 else f"{rate / 1e3:.0f} kB/s").replace(".", ",")


def measured(pos, size, rate):
    text = f"{pos * 100 / max(size, 1):.0f}%"
    if rate < 1 or pos >= size:
        return text
    speed = rate_label(rate)
    left = math.ceil((size - pos) / rate)
    remaining = (f"{left} s" if left < 60 else f"{math.ceil(left / 60)} min" if left < 3600
                 else f"{left / 3600:.1f} h")
    # Polish decimal comma. The file name keeps its dots.
    return f"{text}   " + speed.replace(".", ",") + "   ok. " + remaining.replace(".", ",")


def progress(name, pos, size, rate):
    return f"{name}   {measured(pos, size, rate)}"


def amount(size):
    """A size for people, with a Polish decimal comma."""
    for unit, limit in (("B", 1000), ("kB", 1e6), ("MB", 1e9), ("GB", float("inf"))):
        if size < limit:
            value = size / (limit / 1000 if unit != "GB" else 1e9)
            return (f"{value:.0f} {unit}" if unit in ("B", "kB") else f"{value:.1f} {unit}").replace(".", ",")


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
                    status=(rate_label(getattr(self.ui, "rates", {}).get(k, 0)) if total else "") or self.ui.status(k),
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
    unsent = Signal(str, str)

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
        self.panel = None
        self.paces = {}
        self.drafts = {}
        self.recipient = None
        self.chat_stamp = None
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
        self.transfers_button = button("Transfery", self.transfers)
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
            self.transfers_button,
            button("Odebrane ↗", self.open_inbox),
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
        self.chat_mode = button("Rozmowa", lambda: self.show_thread(True))
        self.log_mode = button("Aktywność", lambda: self.show_thread(False))
        for tab in (self.chat_mode, self.log_mode):
            tab.setCheckable(True)
        self.chat_mode.setChecked(True)
        self.chat_title = txt("", "status")
        self.chat_title.setWordWrap(False)
        self.thread_key = None
        row(base, self.chat_mode, self.log_mode, self.chat_title, None, button("Kanały", self.channels))
        self.activity = QListWidget()
        self.activity.setWordWrap(True)
        self.activity.setSelectionMode(QAbstractItemView.NoSelection)
        self.activity.setMinimumHeight(98)
        self.thread = QListWidget()
        self.thread.setObjectName("thread")
        self.thread.setWordWrap(True)
        self.thread.setSpacing(2)
        self.thread.setMinimumHeight(98)
        self.thread.setSelectionMode(QAbstractItemView.NoSelection)
        self.thread.setAccessibleName("Rozmowa z wybranym urządzeniem")
        self.activity.hide()
        base.addWidget(self.thread, 2)
        base.addWidget(self.activity, 2)
        row(base, self.chat, self.saybtn)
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
        # Window-scoped shortcuts never capture another application's keys.
        self.transfer.setShortcut(QKeySequence("Ctrl+O"))
        self.transfer.setToolTip("Wyślij pliki (Ctrl+O)")
        self.folder.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.folder.setToolTip("Wyślij folder (Ctrl+Shift+O)")
        self.transfers_button.setShortcut(QKeySequence("Ctrl+J"))
        self.transfers_button.setToolTip("Transfery (Ctrl+J)")
        QShortcut(QKeySequence("Ctrl+Shift+I"), self, activated=self.open_inbox)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self.settings)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setContextMenu(self.tray_menu())
            self.tray.activated.connect(self.tray_click)
            self.tray.messageClicked.connect(self.front)
            self.tray.show()

    def tray_click(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.front()

    def tray_menu(self):
        menu = QMenu(self)
        menu.addAction("Otwórz Peerweft", self.front)
        menu.addAction("Odebrane", self.open_inbox)
        menu.addAction("Transfery", self.transfers)
        menu.addSeparator()
        menu.addAction("Wyślij pliki…", self.tray_send)
        menu.addAction("Połącz telefon", self.phone_dialog)
        menu.addAction("Ustawienia", self.settings)
        pause = menu.addAction("Wstrzymaj", self.toggle)
        menu.aboutToShow.connect(lambda: pause.setText("Wznów" if self.n.paused else "Wstrzymaj"))
        menu.addSeparator()
        menu.addAction("Zakończ", QApplication.quit)
        return menu

    def tray_send(self):
        self.front()
        key = self.key()
        peer = self.n.peers.get(key)
        if not peer:
            self.message("Najpierw wybierz urządzenie")
            return
        paths = QFileDialog.getOpenFileNames(
            self, f"Wyślij do: {peer['name']} · {key[:12]}")[0]
        if paths and self.n.peers.get(key) is peer:
            self.files(key, paths)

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
        if isinstance(r[0], SyncPrompt):
            dialog = QDialog(self)
            dialog.setWindowTitle("Peerweft · Plan synchronizacji")
            dialog.resize(700, 500)
            layout = QVBoxLayout(dialog)
            layout.addWidget(txt("Plan synchronizacji", "title"))
            preview = QPlainTextEdit(dialog)
            preview.setReadOnly(True)
            preview.setPlainText(str(r[0]))
            layout.addWidget(preview)
            cancel = button("Anuluj", dialog.reject)
            cancel.setDefault(True)
            apply_plan = button("Zatwierdź plan", dialog.accept, True)
            apply_plan.setAutoDefault(False)
            row(layout, cancel, apply_plan)
            QTimer.singleShot(75000, dialog.reject)
            r[2] = dialog.exec() == QDialog.Accepted
            dialog.deleteLater()
            r[1].set()
            return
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

    def show_thread(self, enabled):
        self.chat_mode.setChecked(enabled)
        self.log_mode.setChecked(not enabled)
        self.thread.setVisible(enabled)
        self.activity.setVisible(not enabled)
        self.chat.setVisible(enabled)
        self.saybtn.setVisible(enabled)
        self.detail()

    def update_thread(self, key):
        if key != self.recipient:
            if self.recipient and self.recipient in self.n.peers and self.chat.text():
                self.drafts[self.recipient] = self.chat.text()
            self.recipient = key
            self.chat.setText(self.drafts.pop(key, ""))
        name = self.peer_name(key) if key else ""
        self.chat.setPlaceholderText("Wiadomość do " + name if key else "Wybierz urządzenie")
        short = self.chat_title.fontMetrics().elidedText(name, Qt.ElideRight, 240)
        self.chat_title.setText((short + "  ·  " + key[:8] if key else "Wybierz urządzenie")
                                if self.chat_mode.isChecked() else "Historia lokalna")
        stamp = key, getattr(self, "history", None)
        if self.chat_stamp == stamp or not self.chat_mode.isChecked():
            return
        self.chat_stamp = stamp
        bar = self.thread.verticalScrollBar()
        follow = self.thread_key != key or bar.value() >= bar.maximum() - 1
        self.thread_key = key
        previous = bar.value()
        self.thread.clear()
        for when, message in self.n.conversation(key):
            mine = message.startswith("↑ ")
            author = "Ty" if mine else name
            item = QListWidgetItem(time.strftime("%H:%M", time.localtime(when)) +
                                   "    " + author + "    " + message[2:])
            item.setTextAlignment((Qt.AlignRight if mine else Qt.AlignLeft) | Qt.AlignVCenter)
            item.setForeground(QColor("#89edd3" if mine else "#eef3fc"))
            self.thread.addItem(item)
        if not self.thread.count():
            self.thread.addItem("Napisz pierwszą wiadomość. Starsze wpisy znajdziesz w Aktywności."
                                if key else "Po sparowaniu komputera możesz zacząć rozmowę.")
        if follow:
            self.thread.scrollToBottom()
        else:
            bar.setValue(previous)

    def detail(self, *args):
        k = self.key()
        p = self.n.peers.get(k)
        self.update_thread(k if p else None)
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
            self.drafts = {key: value for key, value in self.drafts.items() if key in n.peers}
            old = self.key()
            self.list.blockSignals(True)
            self.list.clear()
            for k, text in entries:
                item = QListWidgetItem(text)
                item.setData(Qt.UserRole, k)
                self.list.addItem(item)
            if entries:
                self.list.setCurrentRow(0)
                self.select(old)
            self.list.blockSignals(False)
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
                    "Peerweft", "Nowa aktywność · kliknij, aby otworzyć"
                )
            self.history = history
            self.update_thread(self.key())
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
        self.rates = {}
        for token, (title, pos, total, peer) in jobs.items():
            rate = self.paces[token][2]
            if 0 < rate and pos < total:
                self.rates[peer] = self.rates.get(peer, 0) + rate
        selected = self.key()
        if selected and self.state(selected) == 1:
            route = n.mesh.routes.get(selected)
            via = "mTLS"
            if route and route.kind == "ice":
                via += " · ICE"
            elif route and route.hop:
                via += " · mesh przez " + self.peer_name(route.hop)
            elif route:
                via += " · bezpośrednio"
            speed = rate_label(self.rates.get(selected, 0))
            self.hint.setText("   ·   ".join(filter(None, (self.peer_name(selected), via,
                              str(n.up.get(selected, (0, 0))[1]) + " ms", speed))))
        waiting = len(self.outbox.items()) + len(self.n.incoming)
        self.transfers_button.setText(f"Transfery ({waiting})" if waiting else "Transfery")
        if self.panel and self.panel.isVisible():
            self.panel.refresh(self.paces, lambda pos, size, rate: measured(
                pos, size, rate[2] if rate else 0))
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
        folders = [p for p in paths if Path(p).is_dir()]
        paths = [p for p in paths if p not in folders]
        for folder in folders[:1] if k else []:
            self.send_folder(k, folder)
        if len(folders) > 1:
            self.message("Wyślij foldery pojedynczo")
        if k and paths:
            try:
                self.outbox.add(k, paths)
                self.message("Dodano do kolejki")
            except Exception as e:
                self.message(str(e))

    def peer_name(self, k):
        return self.n.peers.get(k, {}).get("name", "?")

    def queue_status(self, i):
        if self.outbox.in_progress(i):
            return "Czeka na drugą stronę"
        if self.n.paused:
            return "Wstrzymano"
        delay = self.outbox.retry_seconds(i)
        return f"Ponowna próba za ok. {delay} s" if delay else "W kolejce"

    def transfers(self):
        self.panel = self.panel or Transfers(self)
        self.panel.show()
        self.panel.raise_()
        self.refresh()

    def pick_folder(self):
        key = self.key()
        source = key and QFileDialog.getExistingDirectory(self, "Wybierz folder do wysłania")
        if source:
            self.send_folder(key, source)

    def send_folder(self, key, source):
        peer = self.n.peers.get(key)
        if not peer:
            return

        def work():
            entries, total, skipped = survey(source, self.profile_root)
            count = sum(not folder for _, _, folder, _ in entries)
            note = f"\nPominięto ukryte pozycje: {skipped}." if skipped else ""
            if not self.ask(f"Wysłać folder „{entries[0][1]}” do {peer['name']}?\n"
                            f"Pliki: {count}, razem {amount(total)}.{note}\n"
                            "Druga strona dostanie jeden plik ZIP."):
                return "Nie wysłano folderu"
            if self.n.peers.get(key) is not peer:
                raise ValueError("Urządzenie nie jest już dostępne")
            self.notice.emit("Pakuję folder…")
            self.outbox.add_folder(key, entries, total)
            return "Dodano folder do kolejki"

        self.message("Sprawdzam folder…")
        self.task(work, None)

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
                    self.unsent.emit(k, s)
                    raise
                self.n.log(self.n.peers[k]["name"], "↑ " + s, chat_peer=k)

            self.chat.clear()
            self.task(work)

    def restore(self, key, text):
        """Give an undelivered message back, unless the user typed another."""
        if key != self.key():
            if key in self.n.peers:
                self.drafts.setdefault(key, text)
        elif not self.chat.text():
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
            action, ok = choose_action(
                self,
                name,
                "Wiadomości mogą przechodzić przez innych subskrybentów.",
                ["Opublikuj", "Opuść kanał"],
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

    def toggle_visible(self):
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

    def find_by_dns(self):
        name, ok = QInputDialog.getText(self, "Prywatny DNS", "Pełna nazwa urządzenia")
        if ok:
            key = self.n.dns.lookup(name)
            if key:
                self.select(key)
            else:
                self.message("Nie znaleziono sparowanego urządzenia")

    def toggle_dns(self):
        dns = self.n.dns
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
        choice, ok = choose_action(
            self, "Internet i mesh",
            f"{self.n.dns.name(key)}\nAdres: {value or 'automatyczny'}",
            options,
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

    def autostart(self):
        """The packaged launcher and its shortcut, or None outside a Windows package."""
        exe = Path(__file__).resolve().parent.parent / "Peerweft.exe"
        folder = Path(os.getenv("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
        if (sys.platform == "win32" and folder.is_absolute() and folder.is_dir() and exe.is_file()
                and Path(sys.executable).resolve().parent == Path(__file__).resolve().parent):
            return exe, folder / (QApplication.applicationName() + ".lnk")
        return None

    def settings(self):
        Settings(self).exec()

    def key_text(self):
        return key_status(self.n.path)

    def open_inbox(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.n.inbox)))

    def clear_history(self):
        if self.ask_local("Usunąć wszystkie wiadomości i wpisy o transferach z tego "
                          "komputera? Odebrane pliki pozostaną."):
            self.n.clear_history()
            self.refresh()
            self.message("Wyczyszczono historię")

    def rename(self):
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

    def sync_folder(self, key, peer):
        sync = self.n.sync
        grant = sync.grants.get(key)
        if grant:
            actions = ["Porównaj i synchronizuj", "Otwórz folder", "Poprzednie wersje", "Cofnij dostęp"]
            choice, ok = choose_action(self, "Synchronizacja folderu",
                                       f"{peer['name']} · {key[:12]}\n{grant.root}", actions)
            if not ok or sync.grants.get(key) is not grant:
                return
            if choice == actions[0]:
                self.message("Porównuję foldery…")
                self.task(lambda: sync.start(key), None)
            elif choice == actions[3]:
                sync.allow(key, None)
                self.message("Cofnięto dostęp do synchronizacji")
            else:
                path = grant.root if choice == actions[1] else grant.root / ".peerweft-versions"
                if path.is_dir() and path.resolve() == path:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
                else:
                    self.message("Folder jest niedostępny lub nie ma jeszcze wersji")
            return
        folder = QFileDialog.getExistingDirectory(self, "Wybierz folder do synchronizacji")
        if not folder or not self.ask_local(
            f"Zezwolić na porównywanie z {peer['name']} · {key[:12]}?\n{folder}\n\n"
            "Druga strona pozna nazwy, rozmiary i skróty widocznych plików w tym folderze i podfolderach. "
            "Wybierz osobny folder z danymi, bez programów i plików startowych. "
            "Obie strony zatwierdzają zmiany. Limit: 128 plików, 128 MiB. "
            "Zgoda obowiązuje do cofnięcia lub zamknięcia programu."
        ):
            return
        try:
            with self.n.lock:
                if self.n.peers.get(key) is not peer:
                    return
                sync.allow(key, folder)
            self.message("Wybierz folder również na drugim komputerze, potem kliknij „Porównaj i synchronizuj”")
        except (ValueError, OSError) as exc:
            self.message(str(exc))

    def options_dialog(self):
        k = self.key()
        p = self.n.peers[k]
        opts = [
            "Wyłącz automatyczny odbiór" if p["auto"] else "Przyjmuj pliki bez pytania",
            "Zatrzymaj kopie"
            if k in self.backup.rules
            else "Kopiuj folder co 15 s…",
            "Odczytaj udostępniony poziom baterii BLE",
            "Usuń zaufanie",
            "Internet, mesh i DNS",
            "Połączenie bezpośrednie (eksperyment)",
            "Synchronizacja · aktywna" if k in self.n.sync.grants else "Synchronizacja dwukierunkowa…",
        ]
        v, ok = choose_action(self, "Dostęp i kopie", p["name"] + "  ·  ID " + k[:16],
                              opts[:3] + opts[4:] + [opts[3]])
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
                    modes = ["Tylko pliki z tego folderu", "Z podfolderami · kopie ZIP"]
                    mode, agreed = choose_action(
                        self, "Automatyczne kopie", p["name"] + " · " + d +
                        "\nCo 15 s wysyłaj nowe i zmienione pliki. Bez ukrytych plików. "
                        "Usunięcia nie są przenoszone.", modes)
                    if agreed and self.n.peers.get(k) is p:
                        try:
                            self.backup.toggle(k, d, recursive=mode == modes[1])
                            self.message("Włączono kopie · " + mode)
                        except (OSError, ValueError) as error:
                            self.message(str(error))
        if i == 2:
            self.task(
                lambda: str(self.n.call(k, "feed", name="BLE")["value"]) + "%", None
            )
        if i == 4:
            return self.peer_network(k)
        if i == 5:
            return self.direct_dialog(k)
        if i == 6:
            return self.sync_folder(k, p)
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
