"""A computer that forwards a channel message cannot change or invent its author."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import authorship
import invitation
import node
from node import Node


class Authorship(unittest.TestCase):
    """A and C are paired with B. In some tests A and C also know each other."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.a, self.b, self.c = (self.start(name) for name in "abc")
        self.pair(self.a, self.b)
        self.pair(self.b, self.c)
        for n in (self.a, self.b, self.c):
            n.subscribe("dom")

    def start(self, name):
        n = Node(self.path / name, name, lambda _: True, "127.0.0.1", False)
        self.addCleanup(n.close)
        return n

    def pair(self, x, y):
        y.toggle_invitation()
        x.pair("127.0.0.1", y.pairport)
        self.wait(lambda: x.uid in y.peers)

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            time.sleep(.02)
        self.assertTrue(predicate())

    def messages(self, n):
        return [(who, what) for _, who, what in n.history() if who.startswith("#dom")]

    def event(self, n, text, **changes):
        eid, sent = "ab" * 16, int(time.time())
        sig = authorship.sign(n.path, "dom", text, eid, n.uid, sent)
        return dict(topic="dom", text=text, eid=eid, hops=3, author=n.uid, sent=sent, sig=sig) | changes

    def test_author_is_confirmed_only_by_paired_devices(self):
        self.a.publish("dom", "Zażółć 👋")
        self.wait(lambda: self.messages(self.c))
        self.assertEqual(self.messages(self.a), [("#dom · Ty", "Zażółć 👋")])
        self.assertEqual(self.messages(self.b), [("#dom · a", "Zażółć 👋")])
        self.assertEqual(self.messages(self.c), [("#dom · autor niepotwierdzony, przez b", "Zażółć 👋")])
        self.pair(self.a, self.c)
        with patch.object(self.a, "call", side_effect=OSError):
            self.a.publish("dom", "bezpośrednio nie dojdzie")
        event = self.event(self.a, "druga")
        self.b.call(self.c.uid, "event", **event)
        self.assertEqual(self.messages(self.c)[0], ("#dom · a, przez b", "druga"))

    def test_changed_message_is_dropped_and_does_not_block_the_original(self):
        self.pair(self.a, self.c)
        event = self.event(self.a, "spotkanie o 8")
        other = self.event(self.b, "x")
        for change in (dict(text="spotkanie o 9"), dict(sent=event["sent"] - 1), dict(sig=other["sig"]),
                       dict(topic="dom", eid="cd" * 16)):
            with self.subTest(change=change):
                self.b.call(self.c.uid, "event", **(event | change))
                self.assertFalse(self.messages(self.c))
        self.b.call(self.c.uid, "event", **event)
        self.b.call(self.c.uid, "event", **event)
        self.assertEqual(self.messages(self.c), [("#dom · a, przez b", "spotkanie o 8")])

    def test_invented_or_missing_author_is_not_confirmed(self):
        self.b.call(self.c.uid, "event", **self.event(self.b, "x", author="1" * 64))
        old = self.event(self.b, "y", eid="ef" * 16)
        for name in ("author", "sent", "sig"):
            del old[name]
        self.b.call(self.c.uid, "event", **old)
        self.assertEqual([who for who, _ in self.messages(self.c)],
                         ["#dom · autor niepotwierdzony, przez b"] * 2)
        # Nobody can send C a message in its own name.
        self.b.call(self.c.uid, "event", **self.event(self.c, "ode mnie", eid="aa" * 16))
        self.assertEqual(len(self.messages(self.c)), 2)

    def test_late_message_is_labelled(self):
        with patch.object(node.time, "time", lambda now=time.time: now() - 3600):
            event = self.event(self.b, "wczorajsza")
        self.b.call(self.c.uid, "event", **event)
        self.assertIn("stara wiadomość", self.messages(self.c)[0][0])

    def test_signatures_have_one_use(self):
        body = authorship._body("dom", "x", "ab" * 16, self.a.uid, 5)
        with self.assertRaises(invitation.Refused):
            invitation.verify(invitation.sign(self.a.path, body), self.a.uid, self.a.pem,
                              authorship.HEADER)
        with self.assertRaises(invitation.Refused):
            invitation.verify(invitation.sign(self.a.path, body, authorship.HEADER),
                              self.a.uid, self.a.pem)

    def test_longest_text(self):
        for text in ("\0" * 4000, "👋" * 4000, '"' * 4000):
            event = self.event(self.a, text)
            self.assertTrue(authorship.valid(event, self.a.pem))


if __name__ == "__main__":
    unittest.main()
