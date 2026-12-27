import hashlib
import json
import unittest
from collections import deque

from guest_files import Files, LIMIT


class GuestFiles(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.pending = deque()
        self.active = True
        self.a, self.b = [
            Files(self.pending.append, lambda *e: self.events.append(e), lambda: self.active)
            for _ in range(2)
        ]

    def deliver(self, receiver):
        receiver.receive(self.pending.popleft())

    def test_explicit_approval_and_receipt(self):
        for size in (0, 1, 600001, LIMIT):
            data = b"x"*size
            self.a.offer("demo.jpg", data)
            self.deliver(self.b)
            self.assertFalse(self.pending)
            self.b.accept(True)
            while self.pending:
                self.deliver(self.a)
                self.deliver(self.b)
            self.assertEqual(self.events[-1], ("download", data))
            self.b.saved()
            self.deliver(self.a)
            self.assertEqual(self.events[-1], ("sent", ""))

    def test_declined(self):
        self.a.offer("demo", b"private")
        self.deliver(self.b)
        self.b.accept(False)
        self.deliver(self.a)
        self.assertFalse(self.pending)
        self.assertEqual(self.a.state, "idle")

    def test_declines_still_count_toward_session_limit(self):
        for i in range(20):
            self.a.offer("empty", b"")
            self.deliver(self.b)
            self.b.accept(False)
            self.deliver(self.a)
        with self.assertRaises(ValueError):
            self.a.offer("empty", b"")

    def test_total_size_limit(self):
        offer = b"O"+json.dumps(["demo", LIMIT, "a"*64]).encode()
        for i in range(5):
            self.b.receive(offer)
            self.b.accept(False)
        with self.assertRaises(ValueError):
            self.b.receive(offer)

    def test_bad_digest(self):
        self.a.offer("demo", b"hello")
        self.deliver(self.b)
        self.b.accept(True)
        self.b.receive(b"Dother")
        with self.assertRaises(ValueError):
            self.b.receive(b"E")
        self.assertFalse(any(k == "download" for k, _ in self.events))

    def test_invalid_or_interrupted(self):
        for name, size in (("../x", 1), ("x", LIMIT+1), ("x", -1)):
            with self.assertRaises(ValueError):
                self.b.receive(b"O"+json.dumps([name,size,hashlib.sha256().hexdigest()]).encode())
        self.a.offer("file", b"hello")
        self.deliver(self.b)
        self.b.accept(True)
        self.active = False
        with self.assertRaises(ValueError):
            self.b.receive(b"Dhello")
        self.assertFalse(any(k == "download" for k, _ in self.events))
