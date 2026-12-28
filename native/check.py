"""The native workers against the current desktop, with disposable profiles.

The test takes the place of the window: it answers questions in files. Every
attack must fail while the paired device keeps working.
"""

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keystore
import node
import pairing
import wire
from node import Node


def until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(.02)
    raise AssertionError("Timed out")


class App:
    """One native profile and its workers."""

    def __init__(self, binary, path, name):
        self.binary, self.path = binary, path
        path.mkdir()
        (path / "name").write_text(name, encoding="utf-8")
        (path / "Odebrane").mkdir()
        self.workers = []
        assert self.run("--create") == 0
        self.uid = wire.fingerprint(ssl.PEM_cert_to_DER_cert((path / "public.pem").read_text()))

    def start(self, verb):
        worker = subprocess.Popen([self.binary, verb], cwd=self.path)
        self.workers.append(worker)
        return worker

    def run(self, verb, limit=30):
        return self.start(verb).wait(limit)

    def serve(self):
        (self.path / "quit").unlink(missing_ok=True)
        worker = self.start("--serve")
        until(lambda: (self.path / "port").exists() and self.open(self.port))
        return worker

    @staticmethod
    def open(port):
        with contextlib.suppress(OSError):
            socket.create_connection(("127.0.0.1", port), 1).close()
            return True
        return False

    @property
    def port(self):
        return int((self.path / "port").read_text())

    def devices(self):
        file = self.path / "devices.json"
        return json.loads(file.read_text(encoding="utf-8"))["devices"] if file.exists() else []

    def question(self, slot):
        file = self.path / f"question-{slot}"
        return until(lambda: file.exists() and file.read_bytes())

    def answer(self, slot, yes, text=None):
        text = text if text is not None else self.question(slot)
        temp = self.path / "answer"
        temp.write_text(("yes " if yes else "no ") + hashlib.sha256(text).hexdigest())
        temp.replace(self.path / f"decision-{slot}")
        return json.loads(text)

    def invite(self):
        worker = self.start("--invite")
        until(lambda: (self.path / "inviting").exists())
        return worker, int((self.path / "invite-port").read_text())

    def close(self):
        (self.path / "quit").touch()
        (self.path / "cancel").touch()
        for worker in self.workers:
            try:
                worker.wait(4)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


class Desk:
    """The current desktop without its window."""

    def __init__(self, path, name):
        self.asked, self.reply = [], lambda text: True
        self.node = Node(path, name, self.ask, "127.0.0.1", False)

    def ask(self, text):
        self.asked.append(text)
        return self.reply(text)

    def code(self):
        return next((m[0] for text in reversed(self.asked)
                     if (m := re.search(r"([0-9A-F]{4} ){3}[0-9A-F]{4}", text))), None)


def background(call, *args):
    box = {}

    def run():
        try:
            box["value"] = call(*args)
        except Exception as error:  # noqa: BLE001 - the test inspects it
            box["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    box["thread"] = thread
    return box


def pair_from_desk(app, desk, yes=(True, True)):
    """The person types the address of the native application into the desktop."""
    worker, port = app.invite()
    desk.asked.clear()
    desk.reply = lambda text: yes[1]
    job = background(desk.node.pair, "127.0.0.1", port)
    shown = app.question("pair")
    question = json.loads(shown)
    until(desk.code)
    assert question["code"] == desk.code(), "Different codes"
    app.answer("pair", yes[0], shown)
    code = worker.wait(10)
    job["thread"].join(10)
    return code, job, question


def pair_from_app(app, desk):
    """The person types the address of the desktop into the native application."""
    desk.asked.clear()
    desk.node.toggle_invitation()
    (app.path / "address").write_text(f"127.0.0.1:{desk.node.pairport}")
    worker = app.start("--pair")
    shown = app.question("pair")
    until(desk.code)
    assert json.loads(shown)["code"] == desk.code()
    app.answer("pair", True, shown)
    assert worker.wait(10) == 0


def ok(text):
    print(text, "OK", flush=True)


def identity(app):
    key = (app.path / "private.pem").read_text()
    assert key.startswith("-----BEGIN ENCRYPTED PRIVATE KEY-----")
    record = json.loads((app.path / "key-store.json").read_text())
    assert app.run("--create") == 21, "Replaced an identity"
    assert (app.path / "private.pem").read_text() == key
    for name, change in (("private.pem", lambda t: t.replace("ENCRYPTED ", "")),
                         ("private.pem", lambda t: t[:200] + t[260:]),
                         ("key-store.json", lambda t: json.dumps(dict(record, blob=record["blob"][:-2] + "zz"))),
                         ("key-store.json", lambda t: json.dumps(dict(record, id="0" * 32))),
                         ("key-store.json", lambda t: json.dumps(dict(record, store="other"))),
                         ("public.pem", lambda t: t * 2), ("public.pem", lambda t: "")):
        file = app.path / name
        good = file.read_text()
        file.write_text(change(good))
        assert app.run("--serve", 5) == 21, name
        file.write_text(good)
    ok("Encrypted identity, damage refused")


def attacks_on_pairing(app, desk):
    code, job, _ = pair_from_desk(app, desk, (False, True))
    assert code == 8 and "error" in job and not app.devices() and not desk.node.peers
    code, job, _ = pair_from_desk(app, desk, (True, False))
    assert code == 8 and "error" in job and not app.devices() and not desk.node.peers
    ok("Refusal on either side")

    # An answer that fits another question.
    worker, port = app.invite()
    desk.reply = lambda text: True
    job = background(desk.node.pair, "127.0.0.1", port)
    app.question("pair")
    app.answer("pair", True, b"{}")
    assert worker.wait(10) == 8 and not app.devices()
    job["thread"].join(10)
    ok("Answer to another question")

    # The nonce does not open the commitment, or it is missing.
    real = pairing.commitment
    for forge in (lambda s, v: "0" * 64, lambda s, v: real(s._replace(server=not s.server), v),
                  lambda s, v: real(s._replace(uid="0" * 64), v)):
        worker, port = app.invite()
        node.pairing.commitment = forge
        try:
            job = background(desk.node.pair, "127.0.0.1", port)
            assert worker.wait(10) == 8
            job["thread"].join(10)
        finally:
            node.pairing.commitment = real
        assert not app.devices() and not (app.path / "question-pair").exists()
    ok("Forged commitments")

    # A port scan does not use the invitation. Closing it does.
    took = []
    for scans in (3, 0, 1, 3, 3):
        worker, port = app.invite()
        for _ in range(scans):
            with socket.create_connection(("127.0.0.1", port), 2) as raw:
                raw.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert worker.poll() is None and (app.path / "inviting").exists()
        (app.path / "cancel").touch()
        started = time.monotonic()
        assert worker.wait(30) == 22 and not App.open(port)
        took.append(round(time.monotonic() - started, 1))
        (app.path / "cancel").unlink()
    print("Seconds until a cancelled invitation ended", took, flush=True)
    assert max(took) < 5
    ok("Scan and cancelled invitation")


def raw_session(app, folder, trust=None):
    raw = socket.create_connection(("127.0.0.1", app.port), 8)
    context = wire.context(folder, False, trust)
    return context.wrap_socket(raw)


def refused(call):
    try:
        call()
    except (OSError, EOFError, ValueError):
        return
    raise AssertionError("Accepted")


def files(app, desk, folder):
    n = desk.node
    status = n.ping(app.uid)
    assert status["services"] == ["Pliki"], status

    # Desktop to native.
    path = folder / "zdjęcie & plan.jpg"
    data = os.urandom(700001)
    path.write_bytes(data)
    job = background(n.push, app.uid, path)
    question = app.answer("file", True)
    assert question["name"] == path.name and question["size"] == len(data)
    job["thread"].join(20)
    assert "error" not in job, job
    assert (app.path / "Odebrane" / path.name).read_bytes() == data
    # The same name again never replaces the first file.
    path.write_bytes(data[::-1])
    job = background(n.push, app.uid, path)
    app.answer("file", True)
    job["thread"].join(20)
    assert "error" not in job, job
    names = sorted(p.name for p in (app.path / "Odebrane").iterdir())
    assert len(names) == 2 and (app.path / "Odebrane" / path.name).read_bytes() == data, names
    ok("File from the desktop, taken name kept")
    job = background(n.push, app.uid, path)
    app.answer("file", False)
    job["thread"].join(20)
    assert "Odmowa" in str(job["error"]), job
    job = background(n.push, app.uid, path)
    app.question("file")
    (app.path / "cancel").touch()
    job["thread"].join(20)
    assert "error" in job
    (app.path / "cancel").unlink()
    assert len(list((app.path / "Odebrane").iterdir())) == 2
    ok("Refused and cancelled file")

    # Native to desktop.
    big = folder / "duży plik.bin"
    data = os.urandom(20 << 20)
    big.write_bytes(data)
    (app.path / "source").write_text(str(big), encoding="utf-8")
    (app.path / "target").write_text(n.uid)
    desk.asked.clear()
    desk.reply = lambda text: True
    assert app.run("--send") == 0
    assert (n.inbox / big.name).read_bytes() == data and "duży plik.bin" in desk.asked[0]
    assert app.run("--send") == 0
    desk.reply = lambda text: False
    big.write_bytes(data[:100])
    assert app.run("--send") == 8
    (app.path / "target").write_text("0" * 64)
    assert app.run("--send") == 9
    (app.path / "target").write_text(n.uid)
    ok("File to the desktop, refusal, unknown device")


def attacks_on_service(app, desk, folder):
    other = folder / "obcy"
    other.mkdir()
    wire.identity(other)
    before = sorted(p.name for p in (app.path / "Odebrane").iterdir())

    def stranger():
        with raw_session(app, other) as s:
            wire.send(s, 2, dict(op="ping"))
            wire.recv(s, 4, "ping")

    refused(stranger)
    ok("Unknown certificate")

    def paired(kind, body, answer=None):
        with raw_session(app, desk.node.path) as s:
            s.settimeout(10)
            if isinstance(body, bytes):
                s.sendall(body)
            else:
                wire.send(s, kind, body)
            return wire.recv(s, 4)

    for op in ("topics", "standby"):
        assert "error" in paired(2, dict(op=op))
    assert "error" in paired(2, dict(op="clip", value="x"))
    for data in (b"PW\x01\x02\xff\xff\xff\xff", b"PW\x01\x04\x00\x00\x00\x01x", b"XX\x01\x02\x00\x00\x00\x01x",
                 b"PW\x01\x03\x00\x00\x00\x02{}", b"PW\x01\x02\x00\x00\x00\x02[]"):
        refused(lambda data=data: paired(0, data))
    for name in ("../x", "a/b", "C:x", "a\\b", "\u202egpj.exe", ""):
        body = json.dumps(dict(op="file", name=name, size=1, hash="0" * 64)).encode()
        frame = b"PW\x01\x03\x00" + len(body).to_bytes(3, "big") + body
        refused(lambda frame=frame: paired(0, frame))
    assert "error" in paired(3, dict(op="file", name="a", size=1 << 40, hash="0" * 64))
    ok("Malformed and forbidden requests")

    # A digest that does not match.
    with raw_session(app, desk.node.path) as s:
        s.settimeout(10)
        wire.send(s, 3, dict(op="file", name="zly.bin", size=5, hash="0" * 64))
        app.answer("file", True)
        assert wire.recv(s, 4, "file") == {"offset": 0}
        wire.send(s, 4, b"12345")
        refused(lambda: wire.recv(s, 4, "receipt"))
    # Trust that ends in the middle of a file.
    keep = (app.path / "devices.json").read_bytes()
    with raw_session(app, desk.node.path) as s:
        s.settimeout(10)
        wire.send(s, 3, dict(op="file", name="urwany.bin", size=600000, hash="0" * 64))
        app.answer("file", True)
        wire.recv(s, 4, "file")
        wire.send(s, 4, bytes(262144))
        time.sleep(.3)
        (app.path / "devices.json").write_text('{"version":1,"devices":[]}')
        with contextlib.suppress(OSError):
            wire.send(s, 4, bytes(262144))
        refused(lambda: wire.recv(s, 4, "receipt"))
    refused(lambda: desk.node.ping(app.uid))
    # A damaged list admits nobody and is not replaced.
    for text in ("{}", "[", '{"version":2,"devices":[]}'):
        (app.path / "devices.json").write_text(text)
        refused(lambda: desk.node.ping(app.uid))
        assert (app.path / "devices.json").read_text() == text
    (app.path / "devices.json").write_bytes(keep)
    assert desk.node.ping(app.uid)
    assert sorted(p.name for p in (app.path / "Odebrane").iterdir()) == before
    ok("Wrong digest, trust that ends, damaged list")

    # Silent connections end. The paired device gets through afterwards.
    idle = [socket.create_connection(("127.0.0.1", app.port), 2) for _ in range(2)]
    started = time.monotonic()
    until(lambda: not contextlib.suppress(OSError) or _reached(desk, app), 25)
    assert time.monotonic() - started < 20
    for s in idle:
        s.close()
    ok("Silent connections")

    (app.path / "paused").touch()
    refused(lambda: desk.node.ping(app.uid))
    (app.path / "paused").unlink()
    assert until(lambda: _reached(desk, app))
    ok("Pause")


def _reached(desk, app):
    with contextlib.suppress(OSError, EOFError, ValueError):
        return desk.node.ping(app.uid)
    return None


def wrong_server(app, desk, folder):
    """Another program on the address of the paired desktop gets nothing."""
    fake = folder / "falszywy"
    fake.mkdir()
    wire.identity(fake)
    keep = (app.path / "devices.json").read_bytes()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(10)
        changed = json.loads(keep)
        changed["devices"][0]["port"] = listener.getsockname()[1]
        (app.path / "devices.json").write_text(json.dumps(changed), encoding="utf-8")
        worker = app.start("--send")
        raw, _ = listener.accept()
        got = b""
        with raw, contextlib.suppress(OSError, EOFError):
            raw.settimeout(5)
            with wire.context(fake, True).wrap_socket(raw, server_side=True) as s:
                got = s.recv(100)
        assert not got and worker.wait(10) in (5, 6, 7)
    (app.path / "devices.json").write_bytes(keep)
    ok("False server")


def both_native(a, b, folder):
    """Two native applications without the desktop."""
    worker, port = a.invite()
    (b.path / "address").write_text(f"127.0.0.1:{port}")
    caller = b.start("--pair")
    questions = [app.answer("pair", True) for app in (a, b)]
    assert questions[0]["code"] == questions[1]["code"]
    assert worker.wait(10) == caller.wait(10) == 0
    assert a.uid in [d["uid"] for d in b.devices()] and b.uid in [d["uid"] for d in a.devices()]
    path = folder / "miedzy natywnymi.bin"
    path.write_bytes(os.urandom(3 << 20))
    (b.path / "source").write_text(str(path), encoding="utf-8")
    (b.path / "target").write_text(a.uid)
    sender = b.start("--send")
    a.answer("file", True)
    assert sender.wait(20) == 0
    assert (a.path / "Odebrane" / path.name).read_bytes() == path.read_bytes()
    ok("Two native applications")


def renewed_desk(app, folder):
    """A desktop with a renewed certificate keeps its first ID."""
    path = folder / "odnowione"
    path.mkdir()
    wire.identity(path)
    now = dt.datetime.now(dt.timezone.utc)
    old = wire.certify(keystore.load(path), now - dt.timedelta(days=355), now + dt.timedelta(days=10))
    (path / keystore.CERTIFICATE).write_text(old)
    interval, node.RENEWAL = node.RENEWAL, .1
    desk = None
    try:
        desk = Desk(path, "Odnowione")
        until(lambda: len(desk.node.renewal.all) == 2)
        code, job, _ = pair_from_desk(app, desk)
        assert code == 0, job
        device = next(d for d in app.devices() if d["uid"] == desk.node.uid)
        assert device["certificate"] == desk.node.renewal.active().id
        assert device["certificate"] != device["uid"], "Not renewed"
        assert desk.node.ping(app.uid)
    finally:
        node.RENEWAL = interval
        if desk:
            desk.node.close()
    ok("Desktop with a renewed certificate")


def main(binary):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app = App(binary, root / "natywny", "Komputer Łucji")
        desk = Desk(root / "biurko", "Biurko 🖥")
        try:
            identity(app)
            app.serve()
            attacks_on_pairing(app, desk)
            code, job, question = pair_from_desk(app, desk)
            assert code == 0 and job["value"] == app.uid and question["device"] == "Biurko 🖥"
            assert [d["uid"] for d in app.devices()] == [desk.node.uid]
            assert desk.node.peers[app.uid]["name"] == "Komputer Łucji"
            ok("Pairing started on the desktop")
            files(app, desk, root)
            wrong_server(app, desk, root)
            attacks_on_service(app, desk, root)
            port = app.port
            # The idle receiver ends by itself, nobody has to stop the process.
            (app.path / "quit").touch()
            until(lambda: all(w.poll() is not None for w in app.workers), 3)
            assert not App.open(port)
            app.serve()
            assert app.port == port and desk.node.ping(app.uid)
            ok("Restart keeps the port and the pairing")
            second = App(binary, root / "drugi", "Drugi")
            try:
                second.serve()
                desk.reply = lambda text: True
                pair_from_app(second, desk)
                assert desk.node.ping(second.uid) and len(second.devices()) == 1
                ok("Pairing started on the native side")
                both_native(app, second, root)
                renewed_desk(second, root)
            finally:
                second.close()
        finally:
            app.close()
            desk.node.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
