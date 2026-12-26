import os
import socket
import ssl
import tempfile
import time
import unittest
from pathlib import Path

from extras import Backup
from node import Node
from wire import digest, filename, recv, send


class Local(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.codes = []
        self.a = self.start("a")
        self.b = self.start("b")
        self.b.toggle_invitation()
        self.key = self.a.pair("127.0.0.1", self.b.pairport)
        for _ in range(100):
            if self.a.uid in self.b.peers:
                break
            time.sleep(0.01)
        self.assertEqual(self.codes[0].splitlines()[2], self.codes[1].splitlines()[2])

    def start(self, name):
        return Node(
            self.path / name,
            name,
            lambda s: self.codes.append(s) or True,
            "127.0.0.1",
            False,
        )

    def tearDown(self):
        self.a.close()
        self.b.close()
        time.sleep(0.03)
        self.temp.cleanup()

    def test_reload(self):
        port = self.b.port
        self.b.close()
        self.b = self.start("b")
        self.assertEqual(self.b.port, port)
        self.assertIn("Czat", self.a.ping(self.key)["services"])
        self.b.call(self.a.uid, "text", value="Zażółć")
        self.assertIn("Zażółć", self.a.history()[0][2])

    def test_untrusted(self):
        self.b.forget(self.a.uid)
        with self.assertRaises((EOFError, ssl.SSLError, OSError)):
            self.a.ping(self.key)
        self.assertNotIn(self.a.uid, self.b.peers)

    def test_refusal(self):
        self.b.ask = lambda _: False
        f = self.path / "secret"
        f.write_text("data")
        with self.assertRaises(ValueError):
            self.a.push(self.key, f)
        self.assertFalse(list(self.b.inbox.iterdir()))

    def test_names(self):
        for name in [
            "../bad",
            "NUL",
            "a/b",
            "a:b",
            "a\\b",
            ".profile",
            "x.",
            "COM5.txt",
            "CON",
            "",
        ]:
            with self.assertRaises(ValueError):
                filename(name)

    def test_resume(self):
        f = self.path / "duży.bin"
        f.write_bytes(os.urandom(690000))
        h = digest(f)
        with self.a.connect(self.key) as s:
            send(s, 3, dict(op="file", name=f.name, size=f.stat().st_size, hash=h))
            self.assertEqual(recv(s, 4)["offset"], 0)
            send(s, 4, f.read_bytes()[:262144])
        part = self.b.path / (self.a.uid + h + ".part")
        for _ in range(200):
            if part.exists() and h not in self.b.busy:
                break
            time.sleep(0.01)
        self.assertEqual(part.stat().st_size, 262144)
        self.a.push(self.key, f)
        self.assertEqual(digest(self.b.inbox / f.name), h)
        self.assertFalse(part.exists())

    def test_backup(self):
        source = self.path / "out"
        source.mkdir()
        f = source / "a.txt"
        f.write_text("origin")
        os.utime(f, (100, 100))
        backup = Backup(self.a)
        backup.toggle(self.key, source)
        backup.once(self.key, backup.rules[self.key])
        f.write_text("second")
        os.utime(f, (200, 200))
        backup.once(self.key, backup.rules[self.key])
        self.assertEqual(
            {i.read_text() for i in self.b.inbox.iterdir()}, {"origin", "second"}
        )

    def test_tamper(self):
        with self.a.connect(self.key) as s:
            send(s, 3, dict(op="file", name="x", size=1, hash="0" * 64))
            recv(s, 4)
            send(s, 4, b"a")
            self.assertIn("error", recv(s, 4))
        self.assertFalse((self.b.inbox / "x").exists())

    def test_clip(self):
        values = []
        self.b.clip = values.append
        self.a.call(self.key, "clip", value="Test")
        self.assertEqual(values, ["Test"])
        self.b.feeds["BLE"] = 83
        self.assertEqual(self.a.call(self.key, "feed", name="BLE")["value"], 83)
        self.b.feeds.pop("BLE")
        with self.assertRaises(ValueError):
            self.a.call(self.key, "feed", name="BLE")

    def test_reject_pair(self):
        c = self.start("c")
        try:
            c.ask = lambda _: False
            c.toggle_invitation()
            with self.assertRaises(ValueError):
                self.a.pair("127.0.0.1", c.pairport)
            self.assertNotIn(c.uid, self.a.peers)
            self.assertFalse(c.peers)
        finally:
            c.close()

    def test_invalid_frame(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(b"PW\x01\x04\xff\xff\xff\xff")
            with self.assertRaises(ValueError):
                recv(b, 2)

    def test_three(self):
        c = self.start("c")
        try:
            c.toggle_invitation()
            self.b.pair("127.0.0.1", c.pairport)
            for _ in range(200):
                if self.b.uid in c.peers:
                    break
                time.sleep(0.01)
            self.assertIn(self.b.uid, c.peers)
            for n in (self.a, self.b, c):
                n.subscribe("dom")
            self.a.publish("dom", "test")
            for _ in range(100):
                if any(msg == "test" for _, _, msg in c.history()):
                    break
                time.sleep(0.025)
            self.assertIn("test", [msg for _, _, msg in c.history()])
            self.assertNotIn(c.uid, self.a.peers)
        finally:
            c.close()

    def test_offline(self):
        from extras import Outbox

        q = Outbox(self.a)
        f = self.path / "hello.txt"
        f.write_text("queued")
        self.b.close()
        q.add(self.key, [f])
        q.once()
        self.assertEqual(len(q.items()), 1)
        self.b = self.start("b")
        q.once()
        self.assertFalse(q.items())
        self.assertEqual((self.b.inbox / f.name).read_text(), "queued")

    def test_queue_rejects_modified_file(self):
        from extras import Outbox

        q = Outbox(self.a)
        f = self.path / "changed.bin"
        f.write_bytes(b"old")
        q.add(self.key, [f])
        f.write_bytes(b"new bytes")
        q.once()
        self.assertFalse(q.items())
        self.assertFalse((self.b.inbox / f.name).exists())

    def test_empty(self):
        f = self.path / "zero.txt"
        f.touch()
        self.a.push(self.key, f)
        self.assertEqual((self.b.inbox / f.name).read_bytes(), b"")

    def test_removal_during_send_preserves_next_file(self):
        from extras import Outbox

        q = Outbox(self.a)
        first, second = self.path / "first", self.path / "second"
        first.touch()
        second.touch()
        q.add(self.key, [first])
        old_id = q.items()[0][0]

        def replace_entry(*args):
            q.remove(old_id)
            q.add(self.key, [second])

        self.a.push = replace_entry
        q.once()
        self.assertEqual([row[2] for row in q.items()], [str(second)])
        self.assertNotEqual(q.items()[0][0], old_id)

    def test_upgrade_legacy_queue(self):
        from extras import Outbox

        path = self.path / "legacy"
        path.write_bytes(b"old")
        with self.a.db as db:
            db.execute("create table queue(id integer primary key, peer, path, size, stamp, state)")
            db.execute("insert into queue values(7,?,?,?,?,?)",
                       (self.key, str(path), 3, path.stat().st_mtime_ns, "ready"))
        q = Outbox(self.a)
        self.assertEqual(q.items()[0][0], 7)
        q.once()
        self.assertEqual((self.b.inbox / path.name).read_bytes(), b"old")
        q.add(self.key, [path])
        self.assertGreater(q.items()[0][0], 7)

    def test_queue_restart_and_retry(self):
        from extras import Outbox

        path = self.path / "pending"
        path.write_bytes(b"pending")
        q = Outbox(self.a)
        self.b.close()
        q.add(self.key, [path])
        q.once()
        entry = q.items()[0][0]
        self.assertGreater(q.retry_seconds(entry), 0)
        self.a.close()
        self.a = self.start("a")
        q = Outbox(self.a)
        self.assertEqual(q.items()[0][0], entry)
        self.assertEqual(q.retry_seconds(entry), 0)
        self.b = self.start("b")
        q.once(scheduled=True)
        self.assertFalse(q.items())
        self.assertEqual((self.b.inbox / path.name).read_bytes(), b"pending")

    def test_pause_closes_invitation_and_blocks_outgoing_pairing(self):
        self.a.toggle_invitation()
        self.a.paused = True
        self.assertEqual(self.a.invitation_seconds(), 0)
        self.b.toggle_invitation()
        with self.assertRaises(ConnectionAbortedError):
            self.a.pair("127.0.0.1", self.b.pairport)
        self.a.paused = False
        self.assertEqual(self.a.invitation_seconds(), 0)
        self.assertGreater(self.b.invitation_seconds(), 0)

    def test_pause_invalidates_pairing_approval(self):
        c = self.start("c")
        try:
            def interrupt(_):
                c.paused = True
                c.paused = False
                return True

            c.ask = interrupt
            c.toggle_invitation()
            with self.assertRaises((ValueError, EOFError, OSError)):
                self.a.pair("127.0.0.1", c.pairport)
            self.assertNotIn(c.uid, self.a.peers)
            self.assertNotIn(self.a.uid, c.peers)
        finally:
            c.close()

    def test_pause_invalidates_clipboard_and_file_approvals(self):
        def interrupt(_):
            self.b.paused = True
            self.b.paused = False
            return True

        values = []
        self.b.ask = interrupt
        self.b.clip = values.append
        with self.assertRaises((ValueError, EOFError, OSError)):
            self.a.call(self.key, "clip", value="old request")
        self.assertFalse(values)
        path = self.path / "pending.txt"
        path.write_bytes(b"test")
        with self.assertRaises((ValueError, EOFError, OSError)):
            self.a.push(self.key, path)
        self.assertFalse(list(self.b.inbox.iterdir()))
        self.b.ask = lambda _: True
        self.a.push(self.key, path)
        self.assertEqual((self.b.inbox / path.name).read_bytes(), b"test")

    def test_close_releases_database_and_ignores_late_events(self):
        import sqlite3
        from extras import Outbox

        q = Outbox(self.a)
        self.a.close()
        self.a.close()
        self.a.log("worker", "late event")
        q.once()
        with self.assertRaises(sqlite3.ProgrammingError):
            self.a.db.execute("select 1")

    def test_invalid_channel_does_not_change_state(self):
        self.a.subscribe("room")
        before = self.a.topic_file.read_bytes()
        with self.assertRaises(ValueError):
            self.a.subscribe("x" * 49)
        self.assertEqual(self.a.topic_file.read_bytes(), before)
        history = self.a.history()
        with self.assertRaises(ValueError):
            self.a.publish("room", "x" * 4001)
        self.assertEqual(history, self.a.history())
