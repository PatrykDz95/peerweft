"""No unverified remote description may ever reach the transport."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import invitation as inv
from node import Node
from wire import identity

ADDRESS = "a=candidate:1 1 udp 2130706431 127.0.0.1 50000 typ host"
FINGERPRINT = "a=fingerprint:sha-256 " + ":".join(["AB"] * 32)


def sdp(setup="actpass", *, drop="", extra=()):
    lines = [
        "v=0", "o=- 1 1 IN IP4 0.0.0.0", "s=-", "t=0 0", "a=group:BUNDLE 0",
        "m=application 50000 UDP/DTLS/SCTP webrtc-datachannel",
        "c=IN IP4 127.0.0.1", "a=mid:0", "a=sctp-port:5000", ADDRESS,
        "a=end-of-candidates", "a=ice-ufrag:abcd", "a=ice-pwd:" + "x" * 22,
        FINGERPRINT, "a=setup:" + setup,
    ]
    lines = [line for line in lines if not drop or not line.startswith(drop)]
    return "".join(line + "\r\n" for line in [*lines, *extra])


OFFER, ANSWER = sdp(), sdp("active")


class Invitation(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.a, self.b = [
            Node(self.root / label, label, lambda _: True, "127.0.0.1", False)
            for label in ("A", "B")
        ]
        for n in (self.a, self.b):
            self.addCleanup(n.close)
        self.b.toggle_invitation()
        self.a.pair("127.0.0.1", self.b.pairport)
        for _ in range(200):
            if self.a.uid in self.b.peers:
                break
            time.sleep(.01)
        self.assertIn(self.a.uid, self.b.peers)
        self.left, self.right = self.transport(), self.transport()

    def transport(self):
        t = Mock(spec_set=["create_offer", "create_answer", "apply_answer", "close"])
        t.create_offer.return_value = OFFER
        t.create_answer.return_value = ANSWER
        return t

    def offer(self):
        return self.a.invitations.offer(self.b.uid, self.left)

    def answer(self, text, transport=None):
        return self.b.invitations.answer(self.a.uid, text, transport or self.right)

    def accept(self, text):
        self.a.invitations.accept(self.b.uid, text)

    def phases(self):
        return (self.a.invitations.phase(self.b.uid), self.b.invitations.phase(self.a.uid))

    def refuse(self, reason, action, *args):
        with self.assertRaises(inv.Refused) as caught:
            action(*args)
        self.assertEqual(caught.exception.reason, reason)

    def refuse_answer(self, reason, text):
        """The live offer survives a bad file, but nothing reaches the transport."""
        self.refuse(reason, self.accept, text)
        self.left.apply_answer.assert_not_called()

    def refuse_offer(self, reason, text):
        transport = self.transport()
        self.refuse(reason, self.answer, text, transport)
        transport.create_answer.assert_not_called()
        transport.close.assert_called()

    def forge(self, node, text, **changes):
        """Sign altered claims with a node's real key."""
        claims = json.loads(inv.decode(text.split(".")[1]))
        return self.resign(node, dict(claims, **changes))

    def resign(self, node, claims):
        body = json.dumps(claims, ensure_ascii=False, separators=(",", ":"))
        return inv.sign(node.path, body.encode())

    # Accepted exchange

    def test_exchange(self):
        self.assertEqual(self.phases(), ("idle", "idle"))
        offer = self.offer()
        self.assertEqual(self.phases(), ("waiting", "idle"))
        self.assertIn(self.a.invitations.seconds(self.b.uid), (599, 600))
        self.assertEqual(self.b.invitations.seconds(self.a.uid), 0)
        answer = self.answer(offer)
        self.right.create_answer.assert_called_once_with(OFFER)
        self.assertEqual(self.phases(), ("waiting", "checking"))
        self.accept("\r\n" + answer + "\n")
        self.left.apply_answer.assert_called_once_with(ANSWER)
        self.assertEqual(self.phases(), ("checking", "checking"))
        self.assertFalse(self.a.invitations.confirm(self.b.uid, self.right))
        self.assertTrue(self.a.invitations.confirm(self.b.uid, self.left))
        self.assertEqual(self.phases()[0], "authenticated")
        self.assertEqual(self.a.invitations.seconds(self.b.uid), 0)
        for t in (self.left, self.right):
            t.close.assert_not_called()
        # Existing TCP traffic is untouched until a transport is registered.
        self.a.ping(self.b.uid)
        self.assertEqual(self.a.mesh.routes[self.b.uid].kind, "tcp")

    # Modified and malformed files

    def test_modified_answer(self):
        answer = self.answer(self.offer())
        head, body, tail = answer.split(".")
        claims = json.loads(inv.decode(body))
        altered = inv.encode(json.dumps(
            dict(claims, sdp=ANSWER.replace("50000", "50001")), separators=(",", ":")
        ).encode())
        swap = "A" if tail[0] != "A" else "B"
        for text in (f"{head}.{altered}.{tail}", f"{head}.{body}.{swap}{tail[1:]}"):
            self.refuse_answer("identity", text)
        for text in ("", "x", f"{head}.{body}", f"{answer}.x", f"{head}.{body}.",
                     f"{head}.{body}.{tail[:-2]}", f"{head}.{body}=.{tail}",
                     f"{head}.{body[:9]} {body[9:]}.{tail}", answer + "\0", answer + "ą"):
            with self.subTest(text=text[-20:]):
                self.refuse_answer("format", text)
        self.assertEqual(self.phases()[0], "waiting")
        self.accept(answer)
        self.left.apply_answer.assert_called_once_with(ANSWER)

    def test_every_byte_is_authenticated(self):
        answer = self.answer(self.offer())
        for at in range(0, len(answer), 7):
            changed = answer[:at] + ("A" if answer[at] != "A" else "B") + answer[at + 1:]
            with self.subTest(at=at), self.assertRaises(inv.Refused):
                self.accept(changed)
        self.left.apply_answer.assert_not_called()

    def test_one_spelling_of_the_signature(self):
        answer = self.answer(self.offer())
        # The last character carries four unused bits.
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        alias = alphabet[alphabet.index(answer[-1]) + 1]
        self.refuse_answer("format", answer[:-1] + alias)

    def test_second_valid_signature_changes_nothing(self):
        def twin(text):
            signed, _, tail = text.rpartition(".")
            raw = inv.decode(tail)
            order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
            other = order - int.from_bytes(raw[32:], "big")
            return signed + "." + inv.encode(raw[:32] + other.to_bytes(32, "big"))

        offer = self.offer()
        answer = self.answer(twin(offer))
        self.refuse_offer("used", offer)
        self.accept(twin(answer))
        self.refuse("used", self.accept, answer)
        self.left.apply_answer.assert_called_once_with(ANSWER)

    def test_other_header(self):
        _, body, tail = self.answer(self.offer()).split(".")
        for header in ({"alg": "none"}, {"alg": "HS256", "typ": "peerweft-invitation-v1"},
                       {"alg": "ES256", "typ": "peerweft-invitation-v2"}):
            head = inv.encode(json.dumps(header, separators=(",", ":")).encode())
            self.refuse_answer("version", f"{head}.{body}.{tail}")

    def test_strict_claims(self):
        answer = self.answer(self.offer())
        claims = json.loads(inv.decode(answer.split(".")[1]))
        missing = {k: v for k, v in claims.items() if k != "expires"}
        for changed in (missing, dict(claims, extra=1), dict(claims, issued="1"),
                        dict(claims, role="Answer"), dict(claims, sid="0" * 31),
                        dict(claims, sid="A" * 32), dict(claims, offer=""),
                        dict(claims, recipient=self.b.uid)):
            self.refuse_answer("format", self.resign(self.b, changed))
        for body in (b"{}", b"[]", b"null", b"\xff", json.dumps(claims, indent=1).encode()):
            self.refuse_answer("format", inv.sign(self.b.path, body))

    def test_oversized(self):
        self.offer()
        with patch.object(inv, "decode") as parse:
            self.refuse_answer("size", "A" * (inv.LIMIT + 1))
            parse.assert_not_called()
        for total, ok in ((16384, True), (16385, False)):
            t = self.transport()
            t.create_offer.return_value = pad(OFFER, total)
            self.a.invitations.cancel()
            with self.subTest(total=total):
                if ok:
                    text = self.a.invitations.offer(self.b.uid, t)
                    self.assertLess(len(text), inv.LIMIT)
                    self.answer(text)
                else:
                    self.refuse("description", self.a.invitations.offer, self.b.uid, t)
                    t.close.assert_called()

    # Identity

    def test_wrong_peer(self):
        offer = self.offer()
        answer = self.answer(offer)
        stranger = self.root / "C"
        stranger.mkdir()
        identity(stranger)
        body = inv.decode(answer.split(".")[1])
        self.refuse_answer("identity", inv.sign(stranger, body))
        self.refuse_answer("identity", inv.sign(self.a.path, body))
        self.refuse_answer("recipient", self.forge(self.b, answer, recipient="c" * 64))
        self.refuse_answer("identity", self.forge(self.b, answer, sender="c" * 64))
        self.refuse_offer("recipient", self.forge(self.a, offer, recipient="c" * 64))
        with self.assertRaises(KeyError):
            self.a.invitations.accept("c" * 64, answer)

    def test_reflection_and_role(self):
        offer = self.offer()
        answer = self.answer(offer)
        self.refuse_answer("identity", offer)
        self.refuse_answer("role", self.forge(self.b, offer, sender=self.b.uid,
                                              recipient=self.a.uid))
        self.b.invitations.cancel()
        self.refuse_offer("role", self.forge(self.a, answer, sender=self.a.uid,
                                             recipient=self.b.uid))

    def test_peer_record_must_match_its_certificate(self):
        answer = self.answer(self.offer())
        stranger = self.root / "C"
        stranger.mkdir()
        self.a.peers[self.b.uid]["pem"] = identity(stranger)
        self.refuse_answer("identity", answer)
        self.refuse_answer("identity", inv.sign(stranger, inv.decode(answer.split(".")[1])))

    def test_expired_certificate(self):
        answer = self.answer(self.offer())
        with patch.object(inv, "certificate_dates", return_value=(0, 1)):
            self.refuse_answer("identity", answer)

    # Binding and replay

    def test_answer_for_another_offer(self):
        answer = self.answer(self.offer())
        self.refuse_answer("session", self.forge(self.b, answer, sid="0" * 32))
        self.refuse_answer("session", self.forge(self.b, answer, offer="0" * 64))
        self.a.invitations.cancel(self.b.uid)
        self.refuse_answer("session", answer)
        self.offer()
        self.refuse_answer("session", answer)

    def test_consumed_answer(self):
        answer = self.answer(self.offer())
        self.accept(answer)
        self.refuse("used", self.accept, answer)
        self.a.invitations.confirm(self.b.uid, self.left)
        self.refuse("used", self.accept, answer)
        self.a.invitations.cancel()
        self.refuse("session", self.accept, answer)
        self.left.apply_answer.assert_called_once()

    def test_consumed_offer(self):
        offer = self.offer()
        self.answer(offer)
        self.refuse_offer("used", offer)
        self.assertEqual(self.phases()[1], "checking")
        self.right.close.assert_not_called()
        self.b.invitations.cancel()
        self.refuse_offer("used", offer)
        # A different signature over the same claims is still the same offer.
        self.refuse_offer("used", self.forge(self.a, offer))

    def test_concurrent_import_applies_once(self):
        answer = self.answer(self.offer())
        start, results = threading.Barrier(8), []

        def run():
            start.wait()
            try:
                self.accept(answer)
                results.append("ok")
            except inv.Refused as error:
                results.append(error.reason)

        workers = [threading.Thread(target=run) for _ in range(8)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        self.assertEqual(sorted(results), ["ok"] + ["used"] * 7)
        self.left.apply_answer.assert_called_once_with(ANSWER)

    # Time

    def test_expiry_and_clock_skew(self):
        now = int(time.time())
        with patch.object(inv.time, "time", return_value=now):
            offer = self.offer()
            answer = self.answer(offer)
        for offset, reason in ((600, "expired"), (100000, "expired"), (-121, "clock")):
            with patch.object(inv.time, "time", return_value=now + offset):
                self.refuse_answer(reason, answer)
                self.refuse_offer(reason, offer)
        self.refuse_answer("expired", self.forge(self.b, answer, issued=now, expires=now + 601))
        self.refuse_answer("expired", self.forge(self.b, answer, issued=now, expires=now))
        with patch.object(inv.time, "time", return_value=now - 120):
            self.accept(answer)
        self.left.apply_answer.assert_called_once()

    def test_answer_never_outlives_the_offer(self):
        now = int(time.time())
        with patch.object(inv.time, "time", return_value=now):
            offer = self.offer()
        with patch.object(inv.time, "time", return_value=now + 590):
            answer = json.loads(inv.decode(self.answer(offer).split(".")[1]))
        self.assertEqual((answer["issued"], answer["expires"]), (now + 590, now + 600))

    def test_deadline_uses_the_monotonic_clock(self):
        answer = self.answer(self.offer())
        later = time.monotonic_ns() + 601 * 10**9
        with patch.object(inv.time, "monotonic_ns", return_value=later):
            self.refuse_answer("expired", answer)
            self.a.invitations.sweep()
            self.b.invitations.sweep()
            self.assertEqual(self.phases(), ("closed", "closed"))
        self.left.close.assert_called_once()
        self.right.close.assert_called_once()

    # Lifecycle

    def test_pause_forget_repair_and_close(self):
        def repair():
            self.b.toggle_invitation()
            self.a.pair("127.0.0.1", self.b.pairport)

        for change in (lambda: setattr(self.a, "paused", True), repair,
                       lambda: self.a.forget(self.b.uid), self.a.close):
            self.left, self.right = self.transport(), self.transport()
            answer = self.answer(self.offer())
            change()
            self.left.close.assert_called()
            with self.assertRaises((inv.Refused, KeyError)):
                self.accept(answer)
            self.left.apply_answer.assert_not_called()
            if not self.a.closed.is_set():
                self.a.paused = False
                with self.assertRaises((inv.Refused, KeyError)):
                    self.accept(answer)
                repair()
            self.b.invitations.cancel()

    def test_pause_before_cancellation_reaches_the_attempt(self):
        answer = self.answer(self.offer())
        self.a._transition(1)
        self.refuse_answer("session", answer)

    def test_no_attempt_while_paused_or_unknown(self):
        self.a.paused = True
        with self.assertRaises(ConnectionAbortedError):
            self.offer()
        self.a.paused = False
        with self.assertRaises(KeyError):
            self.a.invitations.offer("c" * 64, self.left)
        self.left.create_offer.assert_not_called()
        self.assertEqual(self.left.close.call_count, 2)

    def test_late_gathering_result(self):
        entered, release, errors = threading.Event(), threading.Event(), []

        def gather():
            entered.set()
            release.wait(5)
            return OFFER

        self.left.create_offer.side_effect = gather

        def run():
            try:
                self.offer()
            except ConnectionAbortedError as error:
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(entered.wait(5))
        self.assertEqual(self.phases()[0], "gathering")
        self.a.invitations.cancel(self.b.uid)
        self.left.close.assert_called()
        fresh = self.transport()
        text = self.a.invitations.offer(self.b.uid, fresh)
        release.set()
        thread.join(5)
        self.assertEqual(len(errors), 1)
        # The stale worker must not close or advance its successor.
        self.assertEqual(self.phases()[0], "waiting")
        fresh.close.assert_not_called()
        self.a.invitations.accept(self.b.uid, self.answer(text))
        fresh.apply_answer.assert_called_once_with(ANSWER)

    def test_transport_failure_closes_the_attempt(self):
        self.left.create_offer.side_effect = OSError("no interface")
        with self.assertRaises(OSError):
            self.offer()
        self.assertEqual(self.phases()[0], "closed")
        self.left.close.assert_called()
        self.left = self.transport()
        answer = self.answer(self.offer())
        self.left.apply_answer.side_effect = OSError("closed")
        with self.assertRaises(OSError):
            self.accept(answer)
        self.assertEqual(self.phases()[0], "closed")
        self.left.close.assert_called()

    def test_one_attempt_per_peer(self):
        self.offer()
        second = self.transport()
        self.refuse("busy", self.a.invitations.offer, self.b.uid, second)
        second.create_offer.assert_not_called()
        second.close.assert_called()
        self.left.close.assert_not_called()

    def test_simultaneous_offers(self):
        low, high = sorted((self.a, self.b), key=lambda n: n.uid)
        first, second = self.transport(), self.transport()
        a = low.invitations.offer(high.uid, first)
        b = high.invitations.offer(low.uid, second)
        unused, replacement = self.transport(), self.transport()
        self.refuse("precedence", low.invitations.answer, high.uid, b, unused)
        unused.create_answer.assert_not_called()
        first.close.assert_not_called()
        answer = high.invitations.answer(low.uid, a, replacement)
        second.close.assert_called()
        low.invitations.accept(high.uid, answer)
        first.apply_answer.assert_called_once_with(ANSWER)

    # Description policy

    def test_description_policy(self):
        offer = self.offer()

        def candidate(text):
            return sdp(drop="a=candidate", extra=["a=candidate:" + text])

        bad = {
            "relay": candidate("1 1 udp 1 192.0.2.1 5000 typ relay raddr 0.0.0.0 rport 0"),
            "peer reflexive": candidate("1 1 udp 1 192.0.2.1 5000 typ prflx raddr 10.0.0.1 rport 1"),
            "mapped loopback": candidate("1 1 udp 1 0.0.0.0 5000 typ srflx raddr 10.0.0.1 rport 1"),
            "tcp": candidate("1 1 tcp 1 192.0.2.1 5000 typ host tcptype active"),
            "hostname": candidate("1 1 udp 1 example.org 5000 typ host"),
            "mdns": candidate("1 1 udp 1 abc.local 5000 typ host"),
            "multicast": candidate("1 1 udp 1 224.0.0.251 5353 typ host"),
            "broadcast": candidate("1 1 udp 1 255.255.255.255 5000 typ host"),
            "octal": candidate("1 1 udp 1 010.0.0.1 5000 typ host"),
            "short": candidate("1 1 udp 1 10.1 5000 typ host"),
            "mapped6": candidate("1 1 udp 1 ::ffff:7f00:1 5000 typ host"),
            "link6": candidate("1 1 udp 1 fe80::1 5000 typ host"),
            "multicast6": candidate("1 1 udp 1 ff02::fb 5353 typ host"),
            "malformed6": candidate("1 1 udp 1 2001:db8::1::2 5000 typ host"),
            "port": candidate("1 1 udp 1 192.0.2.1 65536 typ host"),
            "port0": candidate("1 1 udp 1 192.0.2.1 0 typ host"),
            "component": candidate("1 2 udp 1 192.0.2.1 5000 typ host"),
            "no candidate": sdp(drop="a=candidate"),
            "too many": sdp(extra=[ADDRESS] * 32),
            "incomplete": sdp(drop="a=end-of-candidates"),
            "video": sdp(extra=["m=video 9 UDP/TLS/RTP/SAVPF 96"]),
            "two channels": sdp(extra=["m=application 9 UDP/DTLS/SCTP webrtc-datachannel"]),
            "no fingerprint": sdp(drop="a=fingerprint"),
            "weak fingerprint": sdp(drop="a=fingerprint", extra=["a=fingerprint:sha-1 AB"]),
            "no password": sdp(drop="a=ice-pwd"),
            "two passwords": sdp(extra=["a=ice-pwd:" + "y" * 22]),
            "answer role": sdp("active"),
            "bare newline": OFFER.replace("\r\n", "\n"),
            "unicode separator": OFFER.replace("s=-", "s=-\u2028" + ADDRESS),
            "control": OFFER.replace("s=-", "s=-\x0b" + ADDRESS),
            "unterminated": OFFER[:-2],
            "empty": "",
        }
        for name, text in bad.items():
            with self.subTest(name):
                self.refuse_offer("format", self.forge(self.a, offer, sdp=text, sid="1" * 32))
        good = [candidate("1 1 udp 1 192.0.2.1 5000 typ host"),
                candidate("1 1 UDP 1 2001:db8::1 5000 typ host"),
                candidate("1 1 udp 1 192.0.2.1 5000 typ srflx raddr 10.0.0.1 rport 1"),
                candidate("1 1 udp 1 fd00:0:0:1:2:3:4:5 5000 typ host"),
                sdp(extra=[ADDRESS] * 31)]
        for i, text in enumerate(good):
            with self.subTest(i):
                self.b.invitations.cancel()
                self.answer(self.forge(self.a, offer, sdp=text, sid=f"{i:032x}"))

    def test_loopback_needs_the_test_mode(self):
        offer = self.offer()
        with patch.dict(os.environ):
            os.environ.pop("PW_LOOP", None)
            self.refuse_offer("format", offer)
            self.b.paused = True

    def test_own_description_is_checked_before_export(self):
        self.left.create_offer.return_value = sdp(drop="a=candidate")
        self.refuse("description", self.offer)
        self.left.close.assert_called()
        self.assertEqual(self.phases()[0], "closed")

    # Storage

    def test_nothing_is_stored_or_logged(self):
        answer = self.answer(self.offer())
        with self.assertRaises(inv.Refused) as caught:
            self.accept(answer[:-1])
        self.accept(answer)
        seen = [str(caught.exception), repr(vars(self.a.invitations)),
                repr(vars(self.b.invitations)), repr(self.a.history()), repr(self.b.history())]
        for node in (self.a, self.b):
            seen += [p.read_bytes().decode("latin-1") for p in node.path.rglob("*") if p.is_file()]
        for text in seen:
            for secret in ("ice-pwd", "x" * 22, "50000 typ", answer[-40:]):
                self.assertNotIn(secret, text)

    def test_export_file(self):
        path = self.root / "offer.pwinvite"
        text = self.offer()
        inv.export(path, text)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            inv.export(path, text)
        self.answer(inv.load(path))
        for data, reason in ((b"A" * (inv.LIMIT + 1), "size"), (b"\xff\xfe", "format")):
            path.write_bytes(data)
            self.refuse(reason, inv.load, path)
        self.refuse("format", inv.load, self.root)


def pad(text, total):
    """Grow a description to an exact size with an ignored attribute."""
    return text + "a=x-pad:" + "p" * (total - len(text) - 10) + "\r\n"
