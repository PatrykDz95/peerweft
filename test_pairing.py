"""An attacker between two computers must not get equal codes on both screens."""

import json
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import pairing
from node import Node
from wire import context, recv, send


class Codes(unittest.TestCase):
    def setUp(self):
        self.a = pairing.Side(False, "a" * 64, "A", 1000, "a" * 64)
        self.b = pairing.Side(True, "b" * 64, "B", 2000, "b" * 64)

    def test_both_sides_agree(self):
        x, y = pairing.nonce(), pairing.nonce()
        code = pairing.code(self.a, x, self.b, y)
        self.assertEqual(code, pairing.code(self.b, y, self.a, x))
        self.assertRegex(code, r"^[0-9A-F]{4}( [0-9A-F]{4}){3}$")

    def test_every_field_changes_the_code(self):
        x, y = pairing.nonce(), pairing.nonce()
        code = pairing.code(self.a, x, self.b, y)
        for side in (self.b._replace(uid="c" * 64), self.b._replace(name="C"),
                     self.b._replace(port=2001), self.b._replace(name="B2", port=0),
                     self.b._replace(certificate="d" * 64)):
            self.assertNotEqual(code, pairing.code(self.a, x, side, y))
        self.assertNotEqual(code, pairing.code(self.a, y, self.b, x))
        self.assertNotEqual(code, pairing.code(self.a, x, self.b, pairing.nonce()))
        with self.assertRaises(ValueError):
            pairing.code(self.a, x, self.a, y)

    def test_commitment_belongs_to_one_side(self):
        x = pairing.nonce()
        commit = pairing.commitment(self.a, x)
        self.assertTrue(pairing.opens(self.a, commit, x))
        self.assertFalse(pairing.opens(self.a, commit, pairing.nonce()))
        self.assertFalse(pairing.opens(self.b, commit, x))
        self.assertFalse(pairing.opens(self.a._replace(server=True), commit, x))
        self.assertFalse(pairing.opens(self.a._replace(uid="c" * 64), commit, x))


class Exchange(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.codes = {}
        self.a, self.b, self.m = (self.node(name) for name in "abm")

    def node(self, name):
        def ask(text):
            self.codes[name] = re.search(r"[0-9A-F]{4}(?: [0-9A-F]{4}){3}", text)[0]
            return True

        node = Node(self.root / name, name, ask, "127.0.0.1", False)
        self.addCleanup(node.close)
        return node

    def attack(self, script):
        """Connect to B like an unpaired computer and run a scripted exchange."""
        self.b.toggle_invitation()
        with socket.create_connection(("127.0.0.1", self.b.pairport), 5) as raw:
            with context(self.m.path, False).wrap_socket(raw) as s:
                s.settimeout(5)
                try:
                    script(s)
                    while True:
                        recv(s, 0)
                except (OSError, EOFError, ValueError):
                    pass
        self.assertNotIn("b", self.codes)
        self.assertFalse(self.b.peers)

    def hello(self, **changes):
        side = pairing.Side(False, self.m.uid, self.m.name, self.m.port, self.m.uid)
        self.secret = pairing.nonce()
        fields = dict(name=self.m.name, pem=self.m.pem, port=self.m.port,
                      commit=pairing.commitment(side, self.secret))
        return {**fields, **changes}

    def test_codes_match_and_are_fresh(self):
        seen = set()
        for _ in range(2):
            self.b.toggle_invitation()
            self.assertEqual(self.a.pair("127.0.0.1", self.b.pairport), self.b.uid)
            self.assertEqual(self.codes["a"], self.codes["b"])
            seen.add(self.codes["a"])
        self.assertEqual(len(seen), 2)

    def test_positive_server_reply_follows_trust_commit(self):
        from unittest.mock import patch
        observations = []
        def observed(sock, kind, value):
            if kind == 1 and value.get("ok") and sock.server_side:
                observations.append((self.a.uid in self.b.peers,
                                     self.a.uid in json.loads(self.b.config.read_text())))
            send(sock, kind, value)
        self.b.toggle_invitation()
        with patch("node.send", observed):
            self.a.pair("127.0.0.1", self.b.pairport)
        self.assertEqual(observations, [(True, True)])
        self.assertIn("Czat", self.a.ping(self.b.uid)["services"])

    def test_failed_trust_write_cannot_approve(self):
        from unittest.mock import patch
        from keystore import replace
        def fail(path, data):
            if path == self.b.config:
                raise OSError("no space")
            replace(path, data)
        self.b.toggle_invitation()
        with patch("node.replace", fail), self.assertRaises((OSError, EOFError, ValueError)):
            self.a.pair("127.0.0.1", self.b.pairport)
        self.assertFalse(self.a.peers or self.b.peers)

    def test_changed_nonce_is_refused(self):
        def script(s):
            send(s, 1, self.hello())
            recv(s, 0)
            send(s, 1, dict(nonce=pairing.nonce()))
        self.attack(script)

    def test_commitment_cannot_be_reflected(self):
        def script(s):
            theirs = recv(s, 0)
            send(s, 1, self.hello(commit=theirs["commit"]))
            send(s, 1, recv(s, 0))
        self.attack(script)

    def test_nonce_stays_secret_until_the_other_commitment(self):
        received = []

        def script(s):
            received.append(recv(s, 0))
            s.settimeout(1)
            try:
                received.append(recv(s, 0))
            except OSError:
                pass
        self.attack(script)
        self.assertEqual([set(m) for m in received], [{"name", "pem", "port", "commit"}])

    def test_no_step_can_be_skipped(self):
        def early_answer(s):
            send(s, 1, self.hello())
            send(s, 1, dict(ok=True))

        def early_nonce(s):
            send(s, 1, dict(nonce=pairing.nonce()))

        def twice(s):
            send(s, 1, self.hello())
            send(s, 1, self.hello())

        for script in (early_answer, early_nonce, twice):
            with self.subTest(script=script.__name__):
                self.attack(script)

    def test_old_version_is_refused_with_a_reason(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def old():
            raw, _ = listener.accept()
            with raw, context(self.m.path, True).wrap_socket(raw, server_side=True) as s:
                data = json.dumps(dict(name="old", pem=self.m.pem, port=1)).encode()
                s.sendall(b"PW\x01\x01\0" + len(data).to_bytes(3, "big") + data)
                try:
                    while s.recv(4096):
                        pass
                except OSError:
                    pass

        thread = threading.Thread(target=old)
        thread.start()
        with self.assertRaisesRegex(ValueError, "Zaktualizuj"):
            self.a.pair("127.0.0.1", listener.getsockname()[1])
        thread.join(5)
        self.assertFalse(self.a.peers or self.codes)

    def test_machine_in_the_middle_sees_different_codes(self):
        """M talks to A and B with its own identity and plays both sides fairly."""
        self.m.ask = lambda _: True
        self.m.toggle_invitation()
        self.b.toggle_invitation()
        self.a.pair("127.0.0.1", self.m.pairport)
        self.m.pair("127.0.0.1", self.b.pairport)
        self.assertNotEqual(self.codes["a"], self.codes["b"])


if __name__ == "__main__":
    unittest.main()
