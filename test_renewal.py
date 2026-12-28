"""A device stays paired after its certificate changes. Nobody extends it alone."""

import datetime as dt
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import authorship
import keystore
import node
import pairing
import renewal
from node import Node
from wire import certify, context, fingerprint, identity, recv, send


def when(**delta):
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(**delta)


class Renewal(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        for target, name, value in ((node, "RENEWAL", .1), (renewal, "RETRY", .3)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.asked = []
        self.answer = True

    def start(self, name):
        def ask(text):
            if "prosi o dostęp" not in text:
                return True
            self.asked.append((name, text))
            return self.answer

        n = Node(self.path / name, name, ask, "127.0.0.1", False)
        self.addCleanup(n.close)
        return n

    def aged(self, name, **left):
        """A device whose first certificate ends soon."""
        folder = self.path / name
        folder.mkdir()
        identity(folder)
        pem = certify(keystore.load(folder), when(days=-335), when(**left))
        (folder / keystore.CERTIFICATE).write_text(pem)
        return self.start(name)

    def pair(self, x, y):
        y.toggle_invitation()
        x.pair("127.0.0.1", y.pairport)
        self.wait(lambda: x.uid in y.peers)

    def wait(self, predicate, limit=8):
        end = time.monotonic() + limit
        while not predicate() and time.monotonic() < end:
            time.sleep(.02)
        self.assertTrue(predicate())

    def renewed(self, a, b):
        self.wait(lambda: a.peers[b.uid].get("told") == a.renewal.all[-1].id
                  and len(a.renewal.all) == 2)


class Devices(Renewal):
    def test_renewal_keeps_the_device_and_its_id(self):
        a, b = self.aged("a", days=10), self.start("b")
        uid, old = a.uid, a.pem
        self.pair(a, b)
        self.renewed(a, b)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0][0], "b")
        self.assertIn(uid[:16], self.asked[0][1])
        self.assertNotEqual(a.pem, old)
        self.assertEqual((a.uid, list(b.peers)), (uid, [uid]))
        self.assertIsNone(a.renewal.notice())
        a.ping(b.uid)
        b.ping(a.uid)
        # It survives a restart, and a new device learns the same ID.
        a.close()
        a = self.start("a")
        self.assertEqual(a.uid, uid)
        self.assertNotEqual(a.pem, old)
        a.ping(b.uid)
        c = self.start("c")
        self.pair(c, a)
        self.assertEqual(list(c.peers), [uid])
        c.ping(uid)
        a.ping(c.uid)
        time.sleep(.4)
        self.assertEqual(len(self.asked), 1)

    def test_old_certificate_ends_and_the_new_one_takes_over(self):
        a, b = self.aged("a", seconds=5), self.start("b")
        self.pair(a, b)
        self.renewed(a, b)
        event = dict(topic="t", text="x", eid="0" * 32, author=a.uid, sent=1)
        event["sig"] = authorship.sign(a.path, *event.values())
        self.assertIn("next", b.peers[a.uid])
        time.sleep(5)
        # The expired one is refused, even before the list is cleaned.
        with self.assertRaises(OSError):
            with context(a.path, False, b.pem).wrap_socket(
                    socket.create_connection(("127.0.0.1", b.port), 5)) as s:
                s.settimeout(5)
                send(s, 2, dict(op="ping"))
                if not s.recv(1):
                    raise ConnectionError
        self.wait(lambda: "next" not in b.peers[a.uid])
        self.assertEqual(b.peers[a.uid]["pem"], a.pem)
        self.assertTrue(renewal.genuine(a.uid, b.peers[a.uid]))
        self.assertFalse(renewal.genuine(a.uid, dict(b.peers[a.uid], pem=b.pem)))
        self.assertFalse(renewal.genuine(b.uid, b.peers[a.uid]))
        self.assertTrue(authorship.valid(event, a.uid, b.peers[a.uid]))
        a.ping(b.uid)
        b.ping(a.uid)

    def test_refusal_ends_access(self):
        self.answer = False
        a, b = self.aged("a", seconds=7), self.start("b")
        with patch.object(renewal, "OVERLAP", 0), patch.object(renewal, "DECLINED", .2):
            self.pair(a, b)
            self.wait(lambda: self.asked)
            time.sleep(1)
            # Asking again gets no second question on the same day.
            self.assertEqual(len(self.asked), 1)
            self.assertNotIn("next", b.peers[a.uid])
            self.assertIn("0 z 1", a.renewal.notice()[1])
            a.ping(b.uid)
            time.sleep(6)
            for x, y in ((a, b), (b, a)):
                with self.assertRaises((OSError, EOFError)):
                    x.ping(y.uid)

    def test_a_device_that_never_answers_does_not_block_the_others(self):
        a, b, gone = self.aged("a", days=10), self.start("b"), self.start("gone")
        self.pair(a, b)
        self.pair(a, gone)
        self.answer = None
        old = a.renewal.first
        gone.close()
        self.answer = True
        self.wait(lambda: a.peers[b.uid].get("told") == a.renewal.all[-1].id)
        if a.peers[gone.uid].get("told") != a.renewal.all[-1].id:
            self.assertEqual(a.pem, old.pem)
        with patch.object(renewal, "OVERLAP", 11 * renewal.DAY):
            self.assertEqual(a.pem, a.renewal.all[-1].pem)
            a.ping(b.uid)
            b.ping(a.uid)

    def test_wrong_clock(self):
        a, b = self.start("a"), self.start("b")
        self.pair(a, b)
        first = a.pem
        future = time.time() + 400 * renewal.DAY
        r = a.renewal
        made = renewal.parse(certify(keystore.load(a.path), when(days=400), when(days=765)))
        name = f"certificate-{made.id[:16]}.pem"
        (a.path / name).write_text(made.pem)
        with a.lock:
            r.load()
        self.assertEqual(a.pem, first)
        with patch.object(renewal.time, "time", lambda: future):
            self.assertEqual(r.active().id, made.id)
        # Nobody has accepted it, so it goes. The device works as before.
        self.wait(lambda: not (a.path / name).exists())
        a.ping(b.uid)
        # An accepted one stays, because this clock may be the wrong one.
        (a.path / name).write_text(made.pem)
        with a.lock:
            a.peers[b.uid]["told"] = made.id
            r.load()
        time.sleep(.4)
        self.assertTrue((a.path / name).exists())
        self.assertEqual(a.pem, first)

    def test_foreign_certificate_file_is_refused(self):
        a = self.start("a")
        a.close()
        other = self.path / "other"
        other.mkdir()
        (a.path / ("certificate-" + "0" * 16 + ".pem")).write_text(identity(other))
        with self.assertRaises(ValueError):
            self.start("a")

    def test_closed_device_does_not_use_its_key(self):
        a, b = self.aged("a", days=20), self.start("b")
        self.pair(a, b)
        entered, release = threading.Event(), threading.Event()
        real = node.context

        def slow(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return real(*args)

        with patch.object(node, "context", slow):
            reader = threading.Thread(target=a.context_for, args=(a.peers[b.uid],))
            reader.start()
            self.assertTrue(entered.wait(5))
            closing = threading.Thread(target=a.close)
            closing.start()
            closing.join(.3)
            # Closing waits for the reader that already has the key open.
            self.assertTrue(closing.is_alive())
            release.set()
            for t in (reader, closing):
                t.join(5)
                self.assertFalse(t.is_alive())
        before = sorted(p.name for p in a.path.iterdir())
        with patch.object(node, "context") as opened, patch.object(keystore, "load") as loaded:
            for use in (lambda: a.context(False), lambda: a.context_for(a.peers[b.uid])):
                with self.assertRaises(OSError):
                    use()
            self.assertEqual(a.renewal.tick()[1], [])
            opened.assert_not_called()
            loaded.assert_not_called()
        self.assertEqual(sorted(p.name for p in a.path.iterdir()), before)


class Attacks(Renewal):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.aged("a", days=10), self.start("b")
        with patch.object(node, "RENEWAL", 1000):
            self.pair(self.a, self.b)
        self.key = keystore.load(self.a.path)
        # Only the requests below count.
        self.a.renewal.tell = lambda *_: None
        self.wait(lambda: "next" not in self.b.peers[self.a.uid] or True)
        self.b.peers[self.a.uid].pop("next", None)
        self.b.renewal.asked.clear()
        self.asked.clear()

    def ask(self, pem):
        return self.a.call(self.b.uid, "renew", pem=pem)

    def refused(self, pem, reason=""):
        with self.assertRaisesRegex(ValueError, reason):
            self.ask(pem)
        self.assertNotIn("next", self.b.peers[self.a.uid])
        self.assertFalse(self.asked)

    def test_only_the_same_device_and_honest_dates(self):
        year = when(days=365)
        good = certify(self.key, when(minutes=-5), year)
        self.refused(self.start("c").pem, "innego")
        self.refused(self.b.pem, "innego")
        self.refused(certify(self.key, when(minutes=-5), when(days=36500)), "daty")
        self.refused(certify(self.key, when(days=1), year), "daty")
        self.refused(certify(self.key, when(minutes=-5), when(days=5)), "daty")
        self.refused("x", "Nieprawidłowy")
        self.refused(good[:200] + good[210:], "Nieprawidłowy")
        # A longer period without the signature of the key.
        import ssl
        der = bytearray(ssl.PEM_cert_to_DER_cert(good))
        end = year.strftime("%y%m%d%H%M%SZ").encode()
        self.assertEqual(der.count(end), 1)
        place = der.index(end)
        der[place:place + 2] = b"%02d" % (int(end[:2]) + 1)
        forged = ssl.DER_cert_to_PEM_cert(bytes(der))
        self.assertGreater(renewal.x509.load_pem_x509_certificate(forged.encode()).not_valid_after_utc, year)
        self.refused(forged, "Nieprawidłowy")
        self.assertEqual(self.ask(good), {"ok": True})
        self.assertEqual(len(self.asked), 1)

    def test_no_extension_in_advance(self):
        first = certify(self.key, when(minutes=-5), when(days=365))
        self.ask(first)
        self.assertEqual(self.ask(first), {"ok": True})
        with self.assertRaisesRegex(ValueError, "Za wcześnie"):
            self.ask(certify(self.key, when(minutes=-5), when(days=390)))
        self.assertEqual(renewal.fingerprint(renewal.ssl.PEM_cert_to_DER_cert(first)),
                         renewal.parse(self.b.peers[self.a.uid]["next"]).id)
        self.assertEqual(len(self.asked), 1)

    def test_removed_while_the_question_was_open(self):
        def ask(_):
            self.b.forget(self.a.uid)
            return True

        self.b.ask = ask
        with self.assertRaises((ValueError, OSError, EOFError)):
            self.ask(certify(self.key, when(minutes=-5), when(days=365)))
        self.assertFalse(self.b.peers)

    def test_nobody_can_pair_under_a_foreign_id(self):
        """M shows its own certificate and claims the first one of A."""
        m, c = self.start("m"), self.start("c")
        c.toggle_invitation()
        with socket.create_connection(("127.0.0.1", c.pairport), 5) as raw:
            with context(m.path, False).wrap_socket(raw) as s:
                s.settimeout(5)
                side = pairing.Side(False, self.a.uid, "a", m.port, m.uid)
                send(s, 1, dict(name="a", pem=m.pem, first=self.a.pem, port=m.port,
                                commit=pairing.commitment(side, pairing.nonce())))
                recv(s, 0)
                with self.assertRaises((OSError, EOFError)):
                    recv(s, 0)
        self.assertFalse(c.peers)

    def test_pairing_refuses_a_certificate_without_end(self):
        m, c = self.path / "m", self.start("c")
        m.mkdir()
        identity(m)
        (m / keystore.CERTIFICATE).write_text(
            certify(keystore.load(m), when(minutes=-5), when(days=36500)))
        m = self.start("m")
        c.toggle_invitation()
        with self.assertRaises((ValueError, OSError, EOFError)):
            m.pair("127.0.0.1", c.pairport)
        self.assertFalse(c.peers or m.peers)
        self.assertEqual(m.uid, fingerprint(renewal.ssl.PEM_cert_to_DER_cert(m.renewal.first.pem)))


if __name__ == "__main__":
    unittest.main()
