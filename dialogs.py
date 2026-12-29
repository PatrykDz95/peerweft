"""Transfers and settings windows of the desktop."""

import re
import sqlite3
import time
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


def soft(text):
    """Let a long name or path break. It would push the buttons out of the window."""
    return re.sub(r"\S{29,}", lambda m: "\u200b".join(re.findall(".{1,14}", m[0])), text)


def words(text, kind="muted"):
    # Names and texts of other devices are never markup.
    w = QLabel(soft(text))
    w.setObjectName(kind)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(True)
    return w


def choose_action(parent, title, about, options):
    """Show every action before the user chooses. Escape always cancels."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Peerweft")
    dialog.setMinimumWidth(460)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(24, 20, 24, 20)
    box.setSpacing(10)
    box.addWidget(words(title, "brand"))
    box.addWidget(words(about))
    box.addSpacing(6)
    selected = None

    def choose(value):
        nonlocal selected
        selected = value
        dialog.accept()

    for value in options:
        item = QPushButton(value)
        item.setAutoDefault(False)
        item.setObjectName("danger" if value in ("Usuń zaufanie", "Opuść kanał") else "action")
        item.clicked.connect(lambda checked=False, name=value: choose(name))
        box.addWidget(item)
    cancel = QPushButton("Anuluj")
    cancel.setDefault(True)
    cancel.clicked.connect(dialog.reject)
    box.addSpacing(6)
    box.addWidget(cancel, 0, Qt.AlignRight)
    dialog.exec()
    dialog.deleteLater()
    return selected, selected is not None


class Panel(QDialog):
    """A titled window with a scrolling column."""

    def __init__(self, owner, title, width, height):
        super().__init__(owner)
        self.ui = owner
        self.setWindowTitle("Peerweft · " + title)
        self.resize(width, height)
        base = QVBoxLayout(self)
        base.setContentsMargins(24, 20, 24, 20)
        base.setSpacing(14)
        base.addWidget(words(title, "title"))
        self.area = area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        base.addWidget(area, 1)
        inside = QWidget()
        area.setWidget(inside)
        self.column = QVBoxLayout(inside)
        self.column.setContentsMargins(0, 0, 8, 0)
        self.column.setSpacing(12)
        self.base = base


class Entry(QFrame):
    """One transfer. The button always belongs to this transfer."""

    def __init__(self, stop):
        super().__init__()
        self.setObjectName("card")
        line = QHBoxLayout(self)
        line.setContentsMargins(16, 12, 12, 12)
        text = QVBoxLayout()
        text.setSpacing(6)
        line.addLayout(text, 1)
        self.name, self.state = words("", "name"), words("")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 1000)
        for w in (self.name, self.state, self.bar):
            text.addWidget(w)
        self.button = QPushButton()
        self.button.clicked.connect(lambda: stop())
        line.addWidget(self.button)

    def show_state(self, name, state, done, size, action):
        self.name.setText(soft(name))
        self.state.setText(soft(state))
        self.bar.setVisible(done is not None)
        if done is not None:
            self.bar.setValue(done * 1000 // max(size, 1))
        self.button.setText(action)


class Transfers(Panel):
    def __init__(self, owner):
        super().__init__(owner, "Transfery", 640, 460)
        self.rows = {}
        self.empty = words("Nic nie jest wysyłane ani odbierane.")
        self.column.addWidget(self.empty)
        self.column.addStretch()
        self.base.addWidget(words("Przerwanie nie cofa danych, które druga strona już odebrała."))

    def refresh(self, paces, describe):
        ui, wanted = self.ui, {}
        jobs = ui.n.jobs.copy()
        for token in list(ui.n.incoming):
            job = jobs.get(token)
            if job:
                name, done, size, key = job
                wanted["in", token] = (
                    name, f"Od {ui.peer_name(key)} · " + describe(done, size, paces.get(token)),
                    done, size, "Przerwij")
        for i, key, path, size, *_ in ui.outbox.items():
            stop = ui.outbox.sending.get(i)
            job = jobs.get(getattr(stop, "job", None))
            to = f"Do {ui.peer_name(key)} · "
            if job:
                state = to + describe(job[1], job[2], paces.get(stop.job))
                wanted["out", i] = "↑ " + Path(path).name, state, job[1], job[2], "Przerwij"
            else:
                wanted["out", i] = (
                    "↑ " + Path(path).name, to + ui.queue_status(i), None, size,
                    "Przerwij" if stop else "Usuń")
        for key in [k for k in self.rows if k not in wanted]:
            row = self.rows.pop(key)
            self.column.removeWidget(row)
            row.hide()
            row.deleteLater()
        for key, values in wanted.items():
            if key not in self.rows:
                self.rows[key] = Entry(lambda key=key: self.stop(*key))
                self.column.insertWidget(self.column.count() - 1, self.rows[key])
            self.rows[key].show_state(*values)
        self.empty.setVisible(not wanted)

    def stop(self, direction, ident):
        if direction == "in":
            self.ui.n.stop_receiving(ident)
        else:
            self.ui.outbox.remove(ident)
        self.ui.refresh()


class Settings(Panel):
    """Persistent section navigation above a scrollable settings page."""

    checked = Signal(str)

    def __init__(self, owner):
        self.checking = False
        self.result = "Porównaj ZIP z sumą SHA-256 z zaufanego źródła."
        super().__init__(owner, "Ustawienia", 730, 640)
        self.checked.connect(self.package_result)
        self.section = "general"
        self.tabs = {}
        nav = QHBoxLayout()
        for key, title in (("general", "Ogólne"), ("trust", "Urządzenia"),
                           ("network", "Sieć i telefon"), ("security", "Bezpieczeństwo")):
            tab = QPushButton(title)
            tab.setCheckable(True)
            tab.setAutoDefault(False)
            tab.clicked.connect(lambda checked=False, name=key: self.select_section(name))
            nav.addWidget(tab, 1)
            self.tabs[key] = tab
        self.base.insertLayout(1, nav)
        self.body = None
        self.build()

    def select_section(self, name):
        self.section = name
        self.build()
        self.area.verticalScrollBar().setValue(0)

    def build(self):
        ui, node = self.ui, self.ui.n
        if self.body:
            self.column.removeWidget(self.body)
            # It lives until the event loop runs. Do not show it behind the new one.
            self.body.hide()
            self.body.deleteLater()
        self.buttons = {}
        self.body = QWidget()
        box = QVBoxLayout(self.body)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self.column.addWidget(self.body)

        for name, tab in self.tabs.items():
            tab.setChecked(name == self.section)
        if self.section == "general":
            self.head(box, "Ten komputer")
            self.line(box, "name", "Nazwa", node.name + ". Zmiana działa po ponownym otwarciu.",
                      "Zmień", ui.rename)
            self.line(box, "inbox", "Odebrane pliki", str(node.inbox), "Otwórz", ui.open_inbox)
            autostart = ui.autostart()
            if autostart:
                on = autostart[1].is_symlink() or autostart[1].exists()
                self.line(box, "startup", "Start razem z Windows", "Włączony" if on else "Wyłączony",
                          "Wyłącz" if on else "Włącz", lambda: ui.startup(*autostart))
            self.head(box, "Prywatność")
            self.line(box, "visible", "Widoczność w sieci lokalnej",
                      "Ukryty. Nowe urządzenie trzeba połączyć przez adres." if node.hidden else
                      "Inne urządzenia w sieci widzą ten komputer.",
                      "Pokaż" if node.hidden else "Ukryj", ui.toggle_visible)
            self.line(box, "history", "Historia", "Wiadomości i transfery zapisane na tym komputerze.",
                      "Wyczyść", ui.clear_history)
        elif self.section == "trust":
            self.head(box, "Zaufane urządzenia")
            self.trust(box)
        elif self.section == "network":
            self.head(box, "Prywatny DNS")
            dns = node.dns
            self.line(box, "dns", "Prywatny DNS",
                      f"Działa na 127.0.0.1:{dns.port}" if dns.port else (dns.error or "Wyłączony"),
                      "Wyłącz" if dns.port else "Włącz", ui.toggle_dns)
            self.line(box, "find", "Szukaj po nazwie DNS", "Zaznacza sparowane urządzenie.",
                      "Szukaj", ui.find_by_dns)
            self.head(box, "Połączenia zdalne")
            stun = node.direct.stun
            self.line(box, "stun", "Serwer STUN", "Połączenia bezpośrednie między sieciami. "
                      + (f"Wybrany: {stun[0]}:{stun[1]}" if stun else "Nie wybrano."),
                      "Ustaw", ui.stun_settings)
            self.line(box, "origin", "Strona HTTPS telefonu · do zamknięcia programu",
                      ui.web_origin or "Telefon otwiera stronę z tego komputera.",
                      "Ustaw", ui.phone_origin)
        elif self.section == "security":
            self.head(box, "Ochrona profilu")
            box.addWidget(words(ui.key_text()))
            self.line(box, "package", "Integralność paczki", self.result, "Sprawdź", self.package)
            self.buttons["package"].setEnabled(not self.checking)
            self.line(box, "fresh", "Nowy profil", "Nowy klucz. Wszystkie urządzenia trzeba "
                      "sparować od nowa.", "Utwórz", ui.fresh_profile)
            box.addWidget(words(f"Profil {node.uid[:16]} · port danych {node.port}"))
        box.addStretch()

    def head(self, box, text):
        box.addWidget(words(text, "status"))

    def line(self, box, ident, title, about, action, slot):
        card = QFrame()
        card.setObjectName("card")
        line = QHBoxLayout(card)
        line.setContentsMargins(16, 10, 12, 10)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(words(title, "name"))
        text.addWidget(words(about))
        line.addLayout(text, 1)
        button = QPushButton(action)
        button.setAccessibleName(f"{title}: {action}")

        def run():
            slot()
            # The slot may have closed the application or this window.
            if not self.ui.n.closed.is_set():
                self.build()

        button.clicked.connect(run)
        line.addWidget(button)
        box.addWidget(card)
        self.buttons[ident] = button

    def package(self):
        from wire import check_package
        path, _ = QFileDialog.getOpenFileName(self, "Wybierz paczkę Peerweft", "", "ZIP (*.zip)")
        if not path:
            return
        expected, ok = QInputDialog.getText(self, "Sprawdź pobraną paczkę",
            "Wklej SHA-256 z niezależnego, zaufanego źródła. Suma nie potwierdza wydawcy.")
        if not ok:
            return
        expected = expected.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            self.result = "Nie sprawdzono. SHA-256 wymaga 64 znaków szesnastkowych."
            return
        self.result = "Sprawdzam…"
        self.checking = True

        def worker():
            try:
                match = check_package(path, expected)
                result = ("Suma zgodna. Podpis wydawcy nie został sprawdzony." if match else
                          "Suma niezgodna. Nie uruchamiaj tej paczki.")
            except (OSError, ValueError):
                result = "Nie można potwierdzić integralności. Nie otwieraj paczki."
            try:
                self.checked.emit(result)
            except RuntimeError:
                pass  # The settings window was destroyed.

        threading.Thread(target=worker, daemon=True).start()

    def package_result(self, result):
        self.checking = False
        self.result = result
        if not self.ui.n.closed.is_set():
            self.build()

    def trust(self, box):
        from web_guest import Phones, CHAT, UPLOAD, DOWNLOAD
        node = self.ui.n
        with node.lock:
            peers = list(node.peers.items())
            events = list(node.security_events)
        for key, peer in peers:
            self.line(box, ("pc", key), peer["name"], "Komputer · " + key, "Usuń",
                      lambda k=key, p=peer: self.remove_pc(k, p))
        try:
            rows = Phones.review(node)
        except (sqlite3.Error, ValueError):
            box.addWidget(words("Nie można odczytać listy telefonów."))
            rows = None
        if not peers and rows == []:
            box.addWidget(words("Brak zapisanych urządzeń."))
        for row in rows or ():
            origin, pin, alias, created, grants = row
            rights = ", ".join(label for bit, label in (
                (CHAT, "czat"), (UPLOAD, "telefon → komputer"), (DOWNLOAD, "komputer → telefon"))
                if grants & bit) or "brak uprawnień"
            if not 0 <= time.time() - created < Phones.LIFETIME:
                rights = "wpis nieaktywny"
            self.line(box, ("phone", origin, pin), alias, origin + " · " + rights, "Zapomnij",
                      lambda r=row: self.remove_phone(r))
        self.line(box, "events", "Bezpieczeństwo · bieżąca sesja",
                  "\n".join(events) or "Brak zdarzeń.", "Wyczyść", self.clear_events)

    def clear_events(self):
        with self.ui.n.lock:
            self.ui.n.security_events.clear()

    def remove_pc(self, key, peer):
        if not self.ui.ask_local(f"Usunąć komputer {peer['name']} i jego kolejkę transferów?\n{key}"):
            return
        with self.ui.n.lock:
            if self.ui.n.peers.get(key) is not peer:
                return
            self.ui.backup.toggle(key)
            self.ui.n.forget(key)

    def remove_phone(self, row):
        from web_guest import Phones
        origin, pin, alias, _, _ = row
        if not self.ui.ask_local(f"Zapomnieć telefon {alias} na tym komputerze?\n{origin}"):
            return
        node = self.ui.n
        try:
            with node.lock:
                if row in Phones.review(node):
                    Phones(node, origin).forget(pin)
                    node.security_event("Usunięto telefon")
        except (sqlite3.Error, ValueError):
            self.ui.message("Nie udało się usunąć telefonu.")
