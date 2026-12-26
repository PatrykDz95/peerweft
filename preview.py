from desktop import *
import tempfile

with tempfile.TemporaryDirectory() as d:
    a = QApplication([])
    a.setStyleSheet(STYLE)
    path = Path(d)
    (path / "name").write_text("Mac mini")
    w = Window(path)
    w.show()

    def end():
        w.grab().save("/tmp/w.png")
        a.quit()

    QTimer.singleShot(1300, end)
    a.exec()
    w.n.close()
