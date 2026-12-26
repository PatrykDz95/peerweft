"""Exercise actual Qt windows and mTLS with a throwaway isolated profile."""

import os

os.environ["PW_LOOP"] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import tempfile
import time
from pathlib import Path

from desktop import STYLE, QApplication, Window
from node import Node
from profiles import selected


def wait(predicate):
    for _ in range(500):
        app.processEvents()
        if predicate():
            return
        time.sleep(0.025)
    raise RuntimeError("Timeout")


with tempfile.TemporaryDirectory() as d:
    app = QApplication([])
    app.setStyleSheet(STYLE)
    path = Path(d)
    (path / "name").write_text("Mac mini")
    w = Window(path)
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
        f = path / "ORION-R4.stl"
        f.write_bytes(os.urandom(600000))
        w.files(w.key(), [f])
        wait(lambda: (peers[0].inbox / f.name).exists())
        assert (peers[0].inbox / f.name).read_bytes() == f.read_bytes()
        from unittest.mock import patch
        from desktop import QInputDialog
        with patch.object(QInputDialog, "getItem", return_value=("Zmień nazwę DNS", True)), \
                patch.object(QInputDialog, "getText", return_value=("studio", True)):
            w.peer_network(peers[0].uid)
        assert "studio.peerweft.home.arpa" in w.details.text()
        w.select(peers[1].uid)
        with patch.object(QInputDialog, "getItem", return_value=("Znajdź po nazwie DNS", True)), \
                patch.object(QInputDialog, "getText", return_value=("studio.peerweft.home.arpa", True)):
            w.network_settings()
        assert w.key() == peers[0].uid
        original = w.n.validity
        w.n.validity = (0, int(time.time()) + 3600)
        w.refresh()
        assert w.certificate_warning.isVisible()
        w.n.validity = original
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
        w.ask_local = lambda _: False
        w.fresh_profile()
        assert selected(path) == path and not w.n.paused
        w.ask_local = lambda _: True
        w.fresh_profile()
        assert selected(path) != path and w.n.paused
        print("GUI OK")
    finally:
        w.n.close()
        for p in peers:
            p.close()
