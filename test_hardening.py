"""Hostile neighbours and hostile paired devices. Each attack here must fail."""

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import node
from node import BUSY, Node
from profiles import private_folder
from wire import check_package, digest, filename, read, recv, send

Usage = type("Usage", (), {})


def disk(free):
    usage = Usage()
    usage.free = free
    return patch.object(node.shutil, "disk_usage", lambda _: usage)


class Slow:
    """Sends one byte at a time and never stops."""

    def __init__(self, timeout):
        self.timeout = timeout

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.timeout = value

    def recv(self, _):
        time.sleep(.01)
        return b"x"


class Limits(unittest.TestCase):
    def test_timeout_covers_the_whole_message(self):
        slow = Slow(.2)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            read(slow, 8192)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(slow.timeout, .2)
        self.assertEqual(read(Slow(None), 5), b"xxxxx")

    def test_local_package_comparison(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trial.zip"
            path.write_bytes(b"fixture")
            expected = digest(path)
            self.assertTrue(check_package(path, expected.upper()))
            for bad in (None, expected[:63], "x" * 64, expected + "\n"):
                with self.assertRaises(ValueError):
                    check_package(path, bad)
            path.write_bytes(b"changed")
            self.assertFalse(check_package(path, expected))
            with patch("wire.hashlib.file_digest") as hashing:
                hashing.side_effect = lambda *_: path.write_bytes(b"changed again") and hashing.return_value
                with self.assertRaises(ValueError):
                    check_package(path, expected)
            path.write_bytes(b"")
            with self.assertRaises(ValueError):
                check_package(path, expected)

    def test_deceptive_names(self):
        for name in ("zdjęcie\u202egpj.exe", "a\u2066b", "a\u200bb", "a\x85b", "a\u2028b"):
            with self.subTest(name=ascii(name)), self.assertRaises(ValueError):
                filename(name)
        for name in ("zdjęcie.jpg", "日本語.txt", "👩\u200d🚀.png"):
            self.assertEqual(filename(name), name)

    @unittest.skipIf(os.name == "nt", "Windows inherits the permissions")
    def test_profile_folder_is_taken_back(self):
        mask = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "profile"
                path.mkdir(0o755)
                path.chmod(0o755)
                private_folder(path)
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)
                (path / "file").touch()
                self.assertEqual((path / "file").stat().st_mode & 0o777, 0o600)
                with patch.object(os, "getuid", lambda: path.stat().st_uid + 1):
                    with self.assertRaises(PermissionError):
                        private_folder(path)
        finally:
            os.umask(mask)


class Paired(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.a, self.b = self.start("a"), self.start("b")
        self.b.toggle_invitation()
        self.a.pair("127.0.0.1", self.b.pairport)
        self.wait(lambda: self.a.uid in self.b.peers)

    def start(self, name):
        n = Node(self.path / name, name, lambda _: True, "127.0.0.1", False)
        self.addCleanup(n.close)
        return n

    def wait(self, predicate, limit=6):
        end = time.monotonic() + limit
        while not predicate() and time.monotonic() < end:
            time.sleep(.02)
        self.assertTrue(predicate())

    def file(self, name, size=1000):
        path = self.path / name
        path.write_bytes(os.urandom(size))
        return path

    def test_message_flood(self):
        with patch.object(node, "BURST", 5):
            for i in range(5):
                self.a.call(self.b.uid, "text", value=str(i))
            for request in (dict(op="text", value="x"), dict(op="clip", value="x"),
                            dict(op="event", topic="t", text="x", hops=1, eid="0" * 32)):
                with self.assertRaisesRegex(ValueError, "Zbyt wiele"):
                    self.a.call(self.b.uid, request.pop("op"), **request)
            # Other operations and other devices are not affected.
            self.a.ping(self.b.uid)
            self.b.call(self.a.uid, "text", value="odpowiedź")

    def test_history_is_bounded_and_can_be_erased(self):
        with patch.object(node, "HISTORY", 150):
            for i in range(420):
                self.b.log("test", f"tajne-{i}")
            count, = self.b.db.execute("select count(*) from log").fetchone()
            self.assertLessEqual(count, 250)
            self.assertIn("tajne-419", self.b.history()[0][2])
        self.b.clear_history()
        self.assertFalse(self.b.history())
        self.assertNotIn(b"tajne-", (self.b.path / "activity.db").read_bytes())

    def test_one_question_at_a_time(self):
        release, asked = threading.Event(), []

        def ask(text):
            asked.append(text)
            release.wait(10)
            return True

        self.b.ask = ask
        first, second = self.file("first"), self.file("second")
        worker = threading.Thread(target=self.a.push, args=(self.b.uid, first))
        worker.start()
        self.wait(lambda: asked)
        # The sender keeps a busy file in its queue and tries again later.
        with self.assertRaises(ConnectionRefusedError):
            self.a.push(self.b.uid, second)
        release.set()
        worker.join(10)
        self.a.push(self.b.uid, second)
        self.assertEqual(len(asked), 2)
        self.assertEqual(digest(self.b.inbox / "second"), digest(second))

    def test_repeated_questions_get_a_pause(self):
        asked = []
        self.b.ask = lambda text: bool(asked.append(text))
        for _ in range(3):
            with self.assertRaisesRegex(ValueError, "Odmowa"):
                self.a.push(self.b.uid, self.file("x"))
        with self.assertRaises(ConnectionRefusedError):
            self.a.push(self.b.uid, self.file("x"))
        self.assertEqual(len(asked), 3)
        self.b.questions[self.a.uid]["quiet"] = 0
        self.b.ask = lambda _: True
        self.a.push(self.b.uid, self.file("x"))
        self.assertEqual(self.b.questions[self.a.uid]["refused"], 0)

    def test_automatic_acceptance_leaves_room(self):
        self.b.peers[self.a.uid]["auto"] = True
        asked = []
        self.b.ask = lambda text: bool(asked.append(text))
        with disk(node.RESERVE_AUTO + 5000):
            self.a.push(self.b.uid, self.file("small", 5000))
            self.assertFalse(asked)
            with self.assertRaisesRegex(ValueError, "Odmowa"):
                self.a.push(self.b.uid, self.file("large", 5001))
        self.assertIn("mało miejsca", asked[0])
        self.b.ask = lambda _: True
        with disk(node.RESERVE + 4999), self.assertRaisesRegex(ValueError, "Brak miejsca"):
            self.a.push(self.b.uid, self.file("large", 5000))
        self.assertFalse(self.b.expected or self.b.busy)

    def test_parallel_transfers_share_the_free_space(self):
        size = 400000
        with disk(node.RESERVE + size + 1000), self.a.connect(self.b.uid) as s:
            f = self.file("first", size)
            send(s, 3, dict(op="file", name=f.name, size=size, hash=digest(f)))
            self.assertEqual(recv(s, 4, "file"), {"offset": 0})
            with self.assertRaisesRegex(ValueError, "Brak miejsca"):
                self.a.push(self.b.uid, self.file("second", 2000))
            self.a.push(self.b.uid, self.file("third", 900))
        self.wait(lambda: not self.b.expected)

    def test_one_device_cannot_hold_every_session(self):
        held = []
        try:
            for _ in range(node.PER_PEER):
                context = self.a.connect(self.b.uid)
                held.append((context, context.__enter__()))
            self.wait(lambda: self.b.sessions.get(self.a.uid) == node.PER_PEER)
            with self.assertRaises((OSError, EOFError)):
                self.a.ping(self.b.uid)
            c = self.start("c")
            self.b.toggle_invitation()
            c.pair("127.0.0.1", self.b.pairport)
            self.wait(lambda: c.uid in self.b.peers)
            c.ping(self.b.uid)
        finally:
            for context, _ in held:
                context.__exit__(None, None, None)
        self.wait(lambda: not self.b.sessions)
        self.a.ping(self.b.uid)

    @unittest.skipUnless(sys.platform == "linux", "needs more loopback addresses")
    def test_many_strange_addresses(self):
        idle = []
        try:
            for last in range(2, 8):
                for _ in range(10):
                    idle.append(socket.create_connection(
                        ("127.0.0.1", self.b.port), source_address=(f"127.0.0.{last}", 0)))
            self.wait(lambda: sum(self.b.strangers.values()) == node.UNKNOWN)
            for _ in range(20):
                self.a.ping(self.b.uid)
        finally:
            for s in idle:
                s.close()
        self.wait(lambda: not self.b.strangers)

    def test_clipboard_question_shows_the_text(self):
        asked, copied = [], []
        self.b.ask = lambda text: not asked.append(text)
        self.b.clip = copied.append
        value = "ls\nrm -rf ~\u202e" + "x" * 400
        self.a.call(self.b.uid, "clip", value=value)
        self.assertIn("ls␤rm -rf ~·x", asked[0])
        self.assertIn("wierszy: 2. Nie pokazano 112 znaków", asked[0])
        self.assertEqual(copied, [value])

    def test_answers_are_cut_before_they_are_shown(self):
        with patch.object(self.b, "dispatch", lambda *_: dict(
                system="x" * 9000, services=["<b>\u202e" + "y" * 1000] * 40)):
            answer = self.a.ping(self.b.uid)
        self.assertEqual((len(answer["system"]), len(answer["services"])), (45, 8))
        self.assertTrue(answer["services"][0].startswith("<b>yyy"))
        with patch.object(self.b, "dispatch", lambda *_: dict(error="a\nb" + "x" * 9000)):
            with self.assertRaises(ValueError) as caught:
                self.a.call(self.b.uid, "text", value="x")
        self.assertEqual(len(str(caught.exception)), 200)
        self.assertTrue(str(caught.exception).startswith("a bx"))

    def test_received_file_is_marked(self):
        f = self.file("program.exe")
        self.a.push(self.b.uid, f)
        received = self.b.inbox / f.name
        self.assertEqual(digest(received), digest(f))
        if sys.platform == "win32":
            self.assertIn("ZoneId=3", Path(f"{received}:Zone.Identifier").read_text())
        elif sys.platform == "darwin":
            value = subprocess.run(["xattr", "-p", "com.apple.quarantine", received],
                                   capture_output=True, text=True, check=True).stdout
            self.assertIn("Peerweft", value)
        else:
            self.assertFalse(received.stat().st_mode & 0o111)


if __name__ == "__main__":
    unittest.main()
