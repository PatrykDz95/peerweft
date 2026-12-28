"""Mutated input from the network must be refused, never crash, never be read twice.

PW_FUZZ sets the number of cases per group. A failure prints the seed. Run it
again with PW_FUZZ_SEED to repeat the same cases.
"""

import ctypes as C
import json
import os
import random
import ssl
import socket
import tempfile
import time
import unittest
from pathlib import Path

import invitation
from node import Node
from wire import canonical, context, core, filename

CASES = int(os.getenv("PW_FUZZ", "300"))
SEED = int(os.getenv("PW_FUZZ_SEED", "0")) or random.SystemRandom().randrange(1, 2**32)
ID = "0123456789abcdef" * 4

MESSAGES = {
    1: [dict(name="Łódź", pem="-----BEGIN", port=443, commit=ID), dict(nonce=ID), dict(ok=True),
        dict(name="a", pem="b", first="c", port=1, commit=ID)],
    2: [dict(op="ping"), dict(op="renew", pem="-----BEGIN"), dict(op="text", value="Zażółć 👋"), dict(op="feed", name="BLE"),
        dict(op="event", topic="dom", text="x", hops=5, eid=ID[:32]),
        dict(op="tunnel", target=ID, visited=[ID[::-1]], rid=ID[:32])],
    3: [dict(op="file", name="zdjęcie.jpg", size=600000, hash=ID)],
    6: [dict(error="x"), dict(ok=True), dict(offset=5), dict(system="Linux", services=["a"]),
        dict(names=["b"]), dict(value=7)],
}
PIECES = [b"{", b"}", b"[", b"]", b'"', b",", b":", b"\\", b"\\u0000", b"\\ud800", b"null", b"true",
          b"-1", b"1e999", b"18446744073709551616", b"0" * 40, b"\0", b"\xff", b"\xc0\xaf", b"\r\n",
          b'"op":"file",', b'"ok":true,', b'"nonce":"",', "\u202e".encode(), b"../", b"[" * 3000,
          b'{"a":' * 3000, b" " * 5000]


def mutate(rng, data):
    data = bytearray(data)
    for _ in range(rng.choice((1, 1, 2, 5))):
        at = rng.randrange(len(data) + 1)
        action = rng.randrange(6)
        if action == 0 and data:
            data[at % len(data)] ^= 1 << rng.randrange(8)
        elif action == 1:
            data[at:at] = rng.choice(PIECES)
        elif action == 2:
            del data[at:at + rng.randrange(1, 9)]
        elif action == 3:
            end = min(len(data), at + rng.randrange(1, 60))
            data[at:at] = data[at:end]
        elif action == 4:
            data[at:at + 1] = rng.randbytes(rng.randrange(1, 9))
        else:
            del data[at:]
    return bytes(data)


class Fuzz(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(f"{SEED} {self.id()}")
        self.addCleanup(lambda: self._outcome.success or print(f"\nPW_FUZZ_SEED={SEED}"))

    def healthy(self):
        """A trap in the native library does not raise. It leaves a code."""
        trap = getattr(core, "blood_cdylib_last_trap", None)
        if not hasattr(core, "mem") and trap:
            self.assertEqual(trap(), 0)

    def test_control_messages(self):
        for i in range(CASES * 4):
            kind = self.rng.choice(list(MESSAGES))
            source = json.dumps(self.rng.choice(MESSAGES[kind]), ensure_ascii=self.rng.random() < .5,
                                separators=(",", ":")).encode()
            data = mutate(self.rng, source) if i % 20 else source
            kind = kind if self.rng.random() < .9 else self.rng.randrange(256)
            try:
                result = canonical(kind, data)
            except ValueError:
                self.assertTrue(i % 20 or kind not in MESSAGES or kind == 4 or data == source)
                continue
            # The host reads only the canonical form. Reading it again changes nothing.
            self.assertEqual(canonical(kind, result), result)
            value = json.loads(result)
            self.assertIs(type(value), dict)
            if value.get("op") == "file":
                name = filename(value["name"])
                self.assertEqual(Path(name).name, name)
                self.assertLessEqual(value["size"], 2**40)
        self.healthy()

    def test_headers(self):
        limits = {1: 8192, 2: 65536, 3: 4096, 4: 262144, 5: 1024, 6: 65536}
        for _ in range(CASES * 4):
            header = mutate(self.rng, b"PW\x01" + bytes([self.rng.randrange(8)]) + b"\0"
                            + self.rng.randbytes(3))[:9]
            size = core.pw_size(header, len(header))
            if size:
                self.assertEqual((len(header), header[:3], header[4]), (8, b"PW\x01", 0))
                self.assertLessEqual(size, limits[header[3]])
        self.healthy()

    def test_names(self):
        for _ in range(CASES * 4):
            raw = mutate(self.rng, "zdjęcie (1).tar.gz".encode())
            name = raw.decode(errors="replace")
            try:
                filename(name)
            except ValueError:
                continue
            self.assertFalse(set(name) & set('/\\:*?"<>|\0\n\r\u202e\u2066'))
            self.assertNotIn(name[0], ".")
            self.assertNotIn(name[-1], ". ")
            self.assertLessEqual(len(name.encode()), 200)
        self.healthy()

    def test_claims_and_codes(self):
        sdp = ("v=0\r\no=- 1 2 IN IP4 0.0.0.0\r\ns=-\r\nt=0 0\r\nm=application 9 UDP/DTLS/SCTP "
               "webrtc-datachannel\r\nc=IN IP4 0.0.0.0\r\na=candidate:1 1 udp 1 192.168.1.2 9 typ host\r\n")
        body = json.dumps(dict(role="offer", sid=ID[:32], sender=ID, recipient=ID[::-1], offer="",
                               issued=1, expires=2, sdp=sdp), separators=(",", ":")).encode()
        code = b"2.c0a80102.50000.abcdef." + b"a" * 24 + b"." + b"A" * 43 + b"." + b"B" * 22
        line = b"candidate:1 1 udp 2130706431 192.168.1.2 50000 typ host"
        for _ in range(CASES * 2):
            data = mutate(self.rng, body)
            result = invitation.canonical(data)
            self.assertTrue(result is None or result == invitation.canonical(result))
            for function, source in ((core.pw_guest_code, code),):
                data = mutate(self.rng, source)[:200]
                self.assertIn(function(data, len(data)), (0, 1))
            data = mutate(self.rng, line)[:1024]
            self.assertIn(core.pw_candidate(0, data, len(data)), range(256))
        self.healthy()

    def test_states(self):
        """Arbitrary records and numbers. Hosts pass their own, a bug must not trap."""
        numbers = (0, 1, 2, 255, 262144, 2**31, 2**32, 2**40, 2**63 - 1, 2**63, 2**64 - 1)
        for _ in range(CASES):
            n = self.rng.choice
            for name, size, args in (
                    ("pw_step", 17, (n(range(8)), n(numbers), n(numbers), n((0, 1)))),
                    ("pw_session", 17, (n(range(9)), n(numbers), n(numbers))),
                    ("pw_trial", 18, (n(range(9)), n(numbers), n(numbers))),
                    ("pw_flow", 24, (n(range(7)), n(numbers))),
                    ("pw_probe", 10, (n(range(4)), n(numbers))),
                    ("pw_budget", 8, (n(numbers), n(numbers), n(numbers)))):
                self.assertIn(core.pw_renewal(*(n(numbers) for _ in range(4))), range(1, 5))
                record = C.create_string_buffer(
                    self.rng.choice((bytes(size), b"\xff" * size, self.rng.randbytes(size))), size)
                with self.subTest(name=name, record=record.raw.hex(), args=args):
                    getattr(core, name)(record, size, *args)
                    self.healthy()


class Live(unittest.TestCase):
    """The same against open ports."""

    def test_node_survives(self):
        rng = random.Random(f"{SEED} live")
        with tempfile.TemporaryDirectory() as directory:
            a, b = (Node(Path(directory) / name, name, lambda _: False, "127.0.0.1", False)
                    for name in "ab")
            try:
                a.ask = b.ask = lambda _: True
                b.toggle_invitation()
                a.pair("127.0.0.1", b.pairport)
                b.ask = lambda _: False
                end = time.monotonic() + 5
                while a.uid not in b.peers and time.monotonic() < end:
                    time.sleep(.01)
                for i in range(max(20, CASES // 5)):
                    pairing = i % 5 == 0
                    if pairing and not b.invitation_seconds():
                        b.toggle_invitation()
                    port = b.pairport if pairing else b.port
                    kind = 1 if pairing else rng.choice((2, 2, 3))
                    data = mutate(rng, json.dumps(rng.choice(MESSAGES[kind])).encode())
                    frame = b"PW\x01" + bytes([kind]) + b"\0" + (len(data) & 0xffffff).to_bytes(3, "big")
                    if rng.random() < .3:
                        frame = mutate(rng, frame)
                    with socket.create_connection(("127.0.0.1", port), 5) as raw:
                        if i % 7 == 0:
                            raw.sendall(rng.randbytes(200))
                            continue
                        try:
                            with context(a.path, False).wrap_socket(raw) as s:
                                s.settimeout(1)
                                s.sendall(frame + data)
                                s.unwrap()
                        except (OSError, ssl.SSLError, ValueError):
                            pass
                end = time.monotonic() + 12
                while (b.strangers or b.sessions or b.busy or b.expected) and time.monotonic() < end:
                    time.sleep(.05)
                self.assertFalse(b.strangers or b.sessions or b.busy or b.expected)
                self.assertEqual(list(b.peers), [a.uid])
                self.assertFalse(list(b.inbox.iterdir()))
                self.assertIn("Czat", a.ping(b.uid)["services"])
            finally:
                a.close()
                b.close()


if __name__ == "__main__":
    unittest.main()
