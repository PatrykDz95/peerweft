import ctypes
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import node
from extras import Backup, Outbox, pack_folder, survey
from node import Node
from wire import digest, filename, hang_up, recv, send


class Pair(unittest.TestCase):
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

    def wait(self, predicate, seconds=8):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not predicate():
            time.sleep(0.02)
        self.assertTrue(predicate())


class Local(Pair):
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

    def test_conversations_never_guess_by_name(self):
        same = self.start("same")
        self.addCleanup(same.close)
        same.toggle_invitation()
        self.a.pair("127.0.0.1", same.pairport)
        for peer in (self.b, same):
            self.a.peers[peer.uid]["name"] = "Laptop"
        self.a.log("Laptop", "↓ older entry")
        self.a.log("Laptop", "↑ first", chat_peer=self.key)
        self.a.log("Laptop", "↑ second", chat_peer=same.uid)
        self.a.chat_index.clear()
        self.assertEqual([x[1] for x in self.a.conversation(self.key)], ["↑ first"])
        self.assertEqual([x[1] for x in self.a.conversation(same.uid)], ["↑ second"])
        self.assertEqual(self.a.history()[0][1:], ("Laptop", "↑ second"))
        self.a.clear_history()
        self.assertFalse(self.a.conversation(self.key))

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

    def test_pair_cooldown(self):
        ip = "127.0.0.1"
        with patch("node.time", wraps=time) as clock:
            clock.monotonic.return_value = 100
            for _ in range(4):
                self.assertFalse(self.b.pair_failed(ip))
            self.assertFalse(self.b.pair_blocked(ip))
            clock.monotonic.return_value = 150
            self.assertTrue(self.b.pair_failed(ip))
            self.assertFalse(self.b.pair_blocked("127.0.0.2"))
            clock.monotonic.return_value = 209
            self.assertTrue(self.b.pair_blocked(ip))
            clock.monotonic.return_value = 210
            self.assertFalse(self.b.pair_blocked(ip))
            self.assertFalse(self.b.pair_failed(ip))
            for i in range(300):
                self.b.pair_failed(str(i))
            self.assertEqual(len(self.b.pair_failures), 256)

    def test_post_commit_failures_survive_successful_handler_exit(self):
        peer = self.start("postcommit")
        self.addCleanup(peer.close)
        done = threading.Event()
        ip = "127.0.0.1"
        peer.pair_failed(ip)
        original = peer.settle
        def settle(addr):
            original(addr)
            done.set()
        observed = []
        def after_commit(label):
            if label == "Sparowano komputer":
                observed.append(ip in peer.pair_failures)
                for _ in range(5):
                    peer.pair_failed(ip)
        with patch.object(peer, "security_event", after_commit), patch.object(peer, "settle", settle):
            peer.toggle_invitation()
            self.a.pair(ip, peer.pairport)
            self.assertTrue(done.wait(5))
        self.assertEqual(observed, [False])
        self.assertTrue(peer.pair_blocked(ip))

    def test_pair_cooldown_only_blocks_new_pairing(self):
        for _ in range(5):
            self.b.pair_failed("127.0.0.1")
        self.b.toggle_invitation()
        self.assertTrue(self.b.invitation_seconds())
        with self.assertRaises((OSError, EOFError)):
            self.a.pair("127.0.0.1", self.b.pairport)
        self.assertTrue(self.b.invitation_seconds())
        values = []
        self.b.clip = values.append
        self.a.call(self.key, "clip", value="ok")
        self.assertEqual(values, ["ok"])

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

    def test_cancel_active_send_preserves_next_file(self):
        with patch("extras.bg"):
            q = Outbox(self.a)
        first, second = self.path / "cancel.bin", self.path / "next.txt"
        first.write_bytes(os.urandom(900000))
        second.write_bytes(b"next")
        q.add(self.key, [first, second])
        entry = q.items()[0][0]
        reached, release = threading.Event(), threading.Event()

        def intercept(sock, kind, data):
            send(sock, kind, data)
            if kind == 4 and isinstance(data, bytes) and not reached.is_set():
                reached.set()
                release.wait(5)

        with patch("node.send", intercept):
            worker = threading.Thread(target=q.once)
            worker.start()
            try:
                self.assertTrue(reached.wait(5))
                self.assertTrue(q.in_progress(entry))
                q.remove(entry)
            finally:
                release.set()
                worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertFalse(q.items() or q.retries or q.sending)
        self.assertFalse((self.b.inbox / first.name).exists())
        self.assertEqual((self.b.inbox / second.name).read_bytes(), b"next")
        self.wait(lambda: not self.b.busy)

    def test_cancel_ends_a_pending_question(self):
        with patch("extras.bg"):
            q = Outbox(self.a)
        asked, release = threading.Event(), threading.Event()

        def ask(_):
            asked.set()
            release.wait(20)
            return True

        self.b.ask = ask
        path = self.path / "pytanie.bin"
        path.write_bytes(b"x" * 5000)
        q.add(self.key, [path])
        worker = threading.Thread(target=q.once)
        worker.start()
        try:
            self.assertTrue(asked.wait(5))
            q.remove(q.items()[0][0])
            # The sender does not wait for the other person any more.
            worker.join(3)
            self.assertFalse(worker.is_alive())
        finally:
            release.set()
        # A late "yes" finds nobody to receive from.
        self.wait(lambda: not self.b.busy)
        self.assertFalse((self.b.inbox / path.name).exists())
        self.assertFalse(q.items() or q.sending)

    def test_cancel_works_where_a_shutdown_wakes_nobody(self):
        # Windows leaves a blocked reader waiting. Every system can check that.
        with patch("wire.hang_up"):
            self.test_cancel_ends_a_pending_question()

    def test_receiver_stops_a_file(self):
        with patch("extras.bg"):
            q = Outbox(self.a)
        first, second = self.path / "niechciany.bin", self.path / "chciany.txt"
        first.write_bytes(os.urandom(900000))
        second.write_bytes(b"next")
        q.add(self.key, [first, second])
        reached, release = threading.Event(), threading.Event()

        def intercept(sock, kind, data):
            send(sock, kind, data)
            if kind == 4 and isinstance(data, bytes) and len(data) > 5000 and not reached.is_set():
                reached.set()
                release.wait(5)

        with patch("node.send", intercept):
            worker = threading.Thread(target=q.once)
            worker.start()
            try:
                self.assertTrue(reached.wait(5))
                self.wait(lambda: self.b.incoming and self.b.jobs)
                token, = self.b.incoming
                self.assertFalse(self.b.stop_receiving("0" * 64))
                self.assertTrue(self.b.stop_receiving(token))
                self.wait(lambda: not self.b.busy)
            finally:
                release.set()
                worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertFalse(list(self.b.path.glob("*.part")), "Kept an unwanted file")
        self.assertEqual((self.b.inbox / second.name).read_bytes(), b"next")
        self.assertEqual([Path(row[2]).name for row in q.items()], [first.name])
        # The automatic retry gets a final answer without a new question.
        with patch.object(self.b, "ask", side_effect=AssertionError("Asked again")):
            q.once()
        self.assertFalse(q.items() or self.b.stopped or self.b.incoming)
        self.assertFalse((self.b.inbox / first.name).exists())
        # Sent again on purpose it is an ordinary file.
        self.a.push(self.key, first)
        self.assertEqual((self.b.inbox / first.name).read_bytes(), first.read_bytes())

    def test_hang_up_never_drops_encryption(self):
        ready, server = threading.Event(), []
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def accept():
            raw, _ = listener.accept()
            server.append(self.b.context(True, self.a.pem).wrap_socket(raw, server_side=True))
            ready.set()

        threading.Thread(target=accept, daemon=True).start()
        s = self.a.context_for(self.a.peers[self.key]).wrap_socket(
            socket.create_connection(listener.getsockname()))
        self.assertTrue(ready.wait(5))
        self.addCleanup(server[0].close)
        self.addCleanup(s.close)
        hang_up(s)
        # SSLSocket.shutdown would leave an unencrypted socket object here.
        self.assertIsNotNone(s.version())
        with self.assertRaises(OSError):
            for _ in range(3):
                s.sendall(b"secret" * 1000)
        hang_up(s)

    def test_upgrade_legacy_queue(self):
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

    def test_hashing_an_existing_file_does_not_block_the_node(self):
        f = self.path / "same.bin"
        f.write_bytes(b"1" * 10)
        self.a.push(self.key, f)
        started, release = threading.Event(), threading.Event()

        def slow(path):
            if Path(path).parent == self.b.inbox:
                started.set()
                release.wait(5)
            return digest(path)

        with patch("node.digest", slow):
            worker = threading.Thread(target=self.a.push, args=(self.key, f))
            worker.start()
            self.assertTrue(started.wait(5))
            probe = threading.Thread(target=self.b.history)
            probe.start()
            probe.join(1)
            blocked = probe.is_alive()
            release.set()
            worker.join()
        self.assertFalse(blocked)
        self.assertEqual(len(list(self.b.inbox.iterdir())), 1)

    def test_listener_survives_a_failed_accept(self):
        real, calls = self.b.listeners[0].accept, []

        class Listener:
            def accept(self):
                calls.append(1)
                if len(calls) == 1:
                    raise OSError(24, "Too many open files")
                return real()

        worker = threading.Thread(target=self.b.listen, args=(Listener(), False))
        worker.start()
        self.wait(lambda: len(calls) > 1)
        self.b.close()
        worker.join(5)
        self.assertFalse(worker.is_alive())

    @unittest.skipUnless(sys.platform == "linux", "needs a second loopback address")
    def test_silent_strangers_do_not_lock_out_paired_devices(self):
        idle = []
        try:
            for _ in range(40):
                idle.append(socket.create_connection(
                    ("127.0.0.1", self.b.port), source_address=("127.0.0.2", 0)))
            self.wait(lambda: self.b.strangers.get("127.0.0.2") == 8)
            for _ in range(20):
                self.a.ping(self.key)
        finally:
            for s in idle:
                s.close()
        self.wait(lambda: not self.b.strangers)

    def test_queue_survives_a_connection_that_broke_silently(self):
        f = self.path / "queued.bin"
        f.write_bytes(os.urandom(400000))
        q = Outbox(self.a)
        with self.a.connect(self.key) as s:
            send(s, 3, dict(op="file", name=f.name, size=400000, hash=digest(f)))
            recv(s, 4)
            # The receiver still waits here while the sender tries again.
            q.add(self.key, [f])
            q.once()
            self.assertEqual(len(q.items()), 1)
        self.wait(lambda: not q.items(), 12)
        self.assertEqual(digest(self.b.inbox / f.name), digest(f))

    def test_one_device_does_not_hold_back_the_queue(self):
        c = self.start("c")
        try:
            c.toggle_invitation()
            other = self.a.pair("127.0.0.1", c.pairport)
            answer = threading.Event()
            self.b.ask = lambda _: answer.wait(10)
            first, second = self.path / "first", self.path / "second"
            first.write_text("1")
            second.write_text("2")
            q = Outbox(self.a)
            q.add(self.key, [first])
            q.add(other, [second])
            self.wait((c.inbox / "second").exists)
            self.assertFalse((self.b.inbox / "first").exists())
            answer.set()
            self.wait(lambda: not q.items())
            self.assertTrue((self.b.inbox / "first").exists())
        finally:
            c.close()

    def test_file_is_hashed_once_per_version(self):
        f = self.path / "large.bin"
        f.write_bytes(b"one")
        self.b.close()
        with patch("node.digest", wraps=digest) as count:
            for _ in range(3):
                with self.assertRaises(OSError):
                    self.a.push(self.key, f)
            self.assertEqual(count.call_count, 1)
            f.write_bytes(b"changed")
            with self.assertRaises(OSError):
                self.a.push(self.key, f)
            self.assertEqual(count.call_count, 2)

    def test_backup_reports_a_problem_once_and_continues(self):
        source = self.path / "out"
        source.mkdir()
        names = ["a:b.txt", "good.txt", "z:z.txt"] if os.name != "nt" else [".x", "good.txt"]
        for name in names:
            (source / name).write_text(name)
            os.utime(source / name, (100, 100))
        backup = Backup(self.a)
        backup.toggle(self.key, source)
        rule = backup.rules[self.key]
        with patch.object(Path, "iterdir", lambda p: iter(sorted(map(p.joinpath, os.listdir(p))))):
            for _ in range(3):
                backup.once(self.key, rule)
        self.assertTrue((self.b.inbox / "good.txt").exists())
        reports = [what for _, who, what in self.a.history() if who == "Kopie"]
        self.assertEqual(len(reports), len([n for n in names if ":" in n]))
        # A refusal by the other user is not asked again for the same version.
        questions = []
        self.b.ask = lambda text: questions.append(text)
        (source / "new.txt").write_text("new")
        os.utime(source / "new.txt", (100, 100))
        for _ in range(3):
            backup.once(self.key, rule)
        self.assertEqual(len(questions), 1)
        # Losing the connection is silent and does not count as a refusal.
        (source / "later.txt").write_text("later")
        os.utime(source / "later.txt", (100, 100))
        before = len(self.a.history())
        self.b.close()
        backup.once(self.key, rule)
        self.assertEqual(len(self.a.history()), before)
        self.b = self.start("b")
        backup.once(self.key, rule)
        self.assertTrue((self.b.inbox / "later.txt").exists())

    def test_unfinished_downloads_are_removed(self):
        def leave_part():
            f = self.path / "part.bin"
            f.write_bytes(os.urandom(400000))
            with self.a.connect(self.key) as s:
                send(s, 3, dict(op="file", name=f.name, size=400000, hash=digest(f)))
                recv(s, 4)
                send(s, 4, f.read_bytes()[:262144])
            self.wait(lambda: list(self.b.path.glob("*.part")) and not self.b.busy)

        leave_part()
        self.b.close()
        self.b = self.start("b")
        part, = self.b.path.glob("*.part")
        self.b.close()
        os.utime(part, (100, 100))
        self.b = self.start("b")
        self.assertFalse(part.exists())
        leave_part()
        self.b.forget(self.a.uid)
        self.assertFalse(list(self.b.path.glob("*.part")))

    def test_discovered_address_is_remembered_after_authentication(self):
        self.b.close()
        (self.b.path / "port").unlink()
        with socket.create_server(("127.0.0.1", 0)) as busy:
            old = self.a.peers[self.key]["port"]
            # The system may hand out the old port again.
            with socket.create_server(("127.0.0.1", old)):
                self.b = self.start("b")
            self.assertNotEqual(self.b.port, old)
            # A wrong announcement is never stored.
            self.a.near[self.key] = ("b", "127.0.0.1", busy.getsockname()[1])
            busy.close()
            with self.assertRaises(OSError):
                self.a.ping(self.key)
            self.assertEqual(self.a.peers[self.key]["port"], old)
        self.a.near[self.key] = ("b", "127.0.0.1", self.b.port)
        self.a.ping(self.key)
        self.a.near.clear()
        self.a.ping(self.key)
        self.assertIn(str(self.b.port), self.a.config.read_text())

    def test_discovery_follows_address_changes(self):
        made = []

        class Network:
            def __init__(self, interfaces, ip_version):
                made.append(self)
                self.interfaces, self.info, self.open = interfaces, None, True
                if interfaces == ["192.0.2.9"]:
                    raise OSError("not ready")

            def register_service(self, info):
                self.info = info

            def unregister_service(self, info):
                self.info = None

            def close(self):
                self.open = False

        local = [("127.0.0.1", 8)]
        with patch("node.Zeroconf", Network), patch("node.ServiceBrowser"), \
                patch("node.interfaces", lambda: list(local)), \
                patch.object(node, "ANNOUNCE", 0.05):
            n = Node(self.path / "d", "d", host="127.0.0.1")
            try:
                self.wait(lambda: made and made[0].info)
                n.near["x"] = ("old", "198.51.100.1", 1)
                local[:] = [("192.0.2.9", 24)]
                self.wait(lambda: len(made) > 3)
                self.assertFalse(made[0].open)
                self.assertFalse(n.near)
                problems = [what for _, who, what in n.history() if who == "mDNS"]
                self.assertEqual(problems, ["not ready"])
                local[:] = [("192.0.2.8", 24), ("192.0.2.7", 24)]
                self.wait(lambda: made[-1].info)
                count = len(made)
                self.assertEqual(made[-1].info.parsed_addresses(), ["192.0.2.7", "192.0.2.8"])
                local.reverse()
                time.sleep(0.3)
                self.assertEqual(len(made), count)
            finally:
                n.close()
            self.assertFalse(made[-1].open)

    def test_announces_no_more_than_needed(self):
        class Network:
            sent, open = [], True

            def __init__(self, **_):
                self.info = None

            def register_service(self, info):
                self.info = info
                self.sent.append(info.properties[b"name"])

            update_service = register_service

            def unregister_service(self, info):
                self.info = None

            def close(self):
                self.open = False

        with patch("node.Zeroconf", Network), patch("node.ServiceBrowser"), \
                patch("node.interfaces", lambda: [("127.0.0.1", 8)]):
            n = Node(self.path / "d", "Laptop Anny", host="127.0.0.1")
            try:
                self.wait(lambda: n.z and n.z.info)
                self.assertEqual(Network.sent, [b""])
                n.toggle_invitation()
                self.wait(lambda: Network.sent[-1] == b"Laptop Anny")
                n.toggle_invitation()
                self.wait(lambda: Network.sent[-1] == b"")
                before = n.z
                n.paused = True
                self.wait(lambda: n.z is None)
                self.assertFalse(before.open)
                n.show(False)
                n.paused = False
                self.wait(lambda: n.z)
                time.sleep(.1)
                self.assertIsNone(n.z.info)
            finally:
                n.close()
            again = Node(self.path / "d", "Laptop Anny", host="127.0.0.1", discover=False)
            self.assertTrue(again.hidden)
            again.show(True)
            self.assertFalse(again.hidden or again.hidden_file.exists())
            again.close()


class Folders(Pair):
    def setUp(self):
        super().setUp()
        with patch("extras.bg"):
            self.q = Outbox(self.a)
        self.source = self.path / "Zdjęcia & plany"
        (self.source / "puste").mkdir(parents=True)
        (self.source / "abc.txt").write_bytes(b"abc")
        (self.source / "głębiej").mkdir()
        (self.source / "głębiej" / "b.bin").write_bytes(os.urandom(300000))

    def survey(self):
        return survey(self.source, self.a.path)

    def test_incremental_tree_restart(self):
        nested = self.source / "głębiej" / "abc.txt"
        nested.write_bytes(b"nested")
        (self.source / ".hidden").write_bytes(b"secret")
        for path in self.source.rglob("*"):
            os.utime(path, (100, 100))
        with patch("extras.bg"):
            b = Backup(self.a)
            b.toggle(self.key, self.source, recursive=True)
            b.once(self.key, b.rules[self.key])
            b = Backup(self.a)
        rule = b.rules[self.key]
        b.once(self.key, rule)
        first, = self.b.inbox.iterdir()
        with zipfile.ZipFile(first) as z:
            self.assertEqual(len(z.namelist()), 3)
            self.assertEqual(z.read(self.source.name + "/abc.txt"), b"abc")
            self.assertEqual(z.read(self.source.name + "/głębiej/abc.txt"), b"nested")
        nested.write_bytes(b"new")
        os.utime(nested, (200, 200))
        (self.source / "abc.txt").unlink()
        b.once(self.key, rule)
        second, = set(self.b.inbox.iterdir()) - {first}
        with zipfile.ZipFile(second) as z:
            self.assertEqual(z.namelist(), [self.source.name + "/głębiej/abc.txt"])
            self.assertEqual(z.read(z.namelist()[0]), b"new")
        self.assertTrue(first.exists())

    def test_tree_permissions_and_stop(self):
        with patch("extras.bg"):
            b = Backup(self.a)
        for path in (self.a.path, self.a.path.parent, self.a.inbox):
            with self.assertRaises(ValueError):
                b.toggle(self.key, path, recursive=True)
        for path in self.source.rglob("*"):
            os.utime(path, (100, 100))
        b.toggle(self.key, self.source)
        legacy = b.rules[self.key]
        legacy.pop("recursive")
        b.once(self.key, legacy)
        self.assertEqual(list(legacy["sent"]), ["abc.txt"])
        b.toggle(self.key, self.source, recursive=True)
        rule = b.rules[self.key]
        with patch.object(self.a, "push", side_effect=ValueError("declined")) as push:
            with self.assertRaises(ValueError):
                b.once(self.key, rule)
            b.once(self.key, rule)
            self.assertEqual(push.call_count, 1)
        self.assertFalse(rule["sent"])
        b.toggle(self.key, self.source, recursive=True)
        def cancel(peer, path, stop):
            b.toggle(peer)
            self.assertTrue(stop.is_set())
        with patch.object(self.a, "push", side_effect=cancel) as push:
            b.once(self.key, b.rules[self.key])
            self.assertEqual(push.call_count, 1)
        self.assertNotIn(self.key, b.rules)
        self.assertFalse(list(b.cache.iterdir()))
        b.toggle(self.key, self.source, recursive=True)
        self.source.rename(self.path / "old")
        self.source.mkdir()
        with self.assertRaisesRegex(ValueError, "zastąpiony"):
            b.once(self.key, b.rules[self.key])

    def test_folder_arrives_as_one_zip(self):
        (self.source / ".ukryty").write_bytes(b"secret")
        (self.source / ".git").mkdir()
        (self.source / ".git" / "config").write_bytes(b"secret")
        entries, total, skipped = self.survey()
        self.assertEqual((total, skipped), (300003, 2))
        self.q.add_folder(self.key, entries, total)
        packed, = self.q.packed.glob("*/*.zip")
        self.q.clean()
        self.assertTrue(packed.exists(), "Deleted a waiting file")
        self.q.once()
        self.q.clean()
        self.assertFalse(list(self.q.packed.iterdir()), "Left a copy")
        with zipfile.ZipFile(self.b.inbox / "Zdjęcia & plany.zip") as z:
            self.assertEqual(sorted(z.namelist()), [
                "Zdjęcia & plany/", "Zdjęcia & plany/abc.txt", "Zdjęcia & plany/głębiej/",
                "Zdjęcia & plany/głębiej/b.bin", "Zdjęcia & plany/puste/"])
            self.assertEqual(z.read("Zdjęcia & plany/abc.txt"), b"abc")
            self.assertIsNone(z.testzip())
        # The receiver keeps one ZIP. Nothing is unpacked.
        self.assertEqual([p.name for p in self.b.inbox.iterdir()], ["Zdjęcia & plany.zip"])

    def test_removed_entry_and_crash_leave_nothing(self):
        entries, total, _ = self.survey()
        self.q.add_folder(self.key, entries, total)
        self.q.remove(self.q.items()[0][0])
        (self.q.packed / "po-awarii").mkdir()
        self.q.clean()
        self.assertFalse(list(self.q.packed.iterdir()))
        with self.assertRaises(ValueError):
            self.q.add_folder("0" * 64, entries, total)
        self.assertFalse(list(self.q.packed.iterdir()))
        with patch("extras.shutil.disk_usage", return_value=SimpleNamespace(free=total)), \
                self.assertRaisesRegex(ValueError, "miejsca"):
            self.q.add_folder(self.key, entries, total)

    def test_profile_is_never_packed(self):
        for source in (self.a.path, self.a.path.parent, self.a.inbox):
            with self.assertRaises(ValueError):
                survey(source, self.a.path)

    def test_links_and_changes(self):
        entries, _, _ = self.survey()
        target = self.path / "x.zip"
        (self.source / "abc.txt").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "abc.txt"):
            pack_folder(entries, target)
        self.assertFalse(target.exists())
        # A name that existed before is never replaced or deleted.
        target.write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            pack_folder(self.survey()[0], target)
        self.assertEqual(target.read_bytes(), b"mine")
        with patch("extras.FOLDER_ENTRIES", 2), self.assertRaisesRegex(ValueError, "za duży"):
            self.survey()
        with patch("extras.FOLDER_BYTES", 10), self.assertRaisesRegex(ValueError, "4 GB"):
            self.survey()
        try:
            (self.source / "link").symlink_to(self.path)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaisesRegex(ValueError, "link"):
            self.survey()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_hidden_windows_files_are_skipped(self):
        for name in ("desktop.ini", "Thumbs.db"):
            path = self.source / name
            path.write_bytes(b"x")
            self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(str(path), 6))
        entries, _, skipped = self.survey()
        self.assertEqual(skipped, 2)
        self.assertFalse([e for e in entries if e[0].name in ("desktop.ini", "Thumbs.db")])
