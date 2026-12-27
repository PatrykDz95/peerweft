"""One-use guest signaling fixtures, isolated from real profiles."""
import base64
import unittest
from unittest.mock import patch

from web_guest import Guest, pack

SDP = ("v=0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
       "a=fingerprint:sha-256 " + ":".join(["AB"] * 32) + "\r\n")


class OneTime(unittest.TestCase):
    def setUp(self):
        self.pc = Guest()
        self.key = base64.urlsafe_b64decode(self.pc.fragment().split(".")[1] + "=")
        self.fields = ["offer", self.pc.expires, "", SDP]
        self.offer = pack(self.key, self.fields)

    def test_one_round_only(self):
        with self.assertRaises(ValueError):
            self.pc.answer(SDP)
        self.assertEqual(self.pc.approve(self.offer, confirmed=lambda code: True), SDP)
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=lambda code: True)
        self.pc.answer(SDP)
        with self.assertRaises(ValueError):
            self.pc.answer(SDP)
        with self.assertRaises(ValueError):
            self.pc.fragment()

    def test_wrong_role_session_target_or_signature(self):
        altered = self.offer[:-2] + ("A" if self.offer[-2] != "A" else "B") + self.offer[-1]
        bad = ["x" * 32769, altered, pack(bytes(32), self.fields)]
        for i, value in [(0, "answer"), (1, self.pc.expires + 1), (2, "wrong"),
                         (3, SDP + "a=candidate:invalid\r\n"), (3, SDP + "m=audio 9\r\n"),
                         (3, SDP.replace("sha-256", "sha-1"))]:
            fields = self.fields.copy()
            fields[i] = value
            bad.append(pack(self.key, fields))
        for token in bad:
            with self.assertRaises(ValueError):
                self.pc.approve(token, confirmed=lambda code: True)
        self.assertEqual(self.pc.approve(self.offer, confirmed=lambda code: True), SDP)

    def test_comparison_rejected_and_expired(self):
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=lambda code: False)
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=lambda code: True)
        self.setUp()

        def late(code):
            self.assertRegex(code, r"^[A-F0-9]{4}( [A-F0-9]{4}){3}$")
            self.pc.deadline = 0
            return True

        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=late)

    def test_approval_requires_comparison(self):
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=True)

    def test_declined(self):
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=lambda code: False)
        with self.assertRaises(ValueError):
            self.pc.approve(self.offer, confirmed=lambda code: True)

    def test_expired_after_approval(self):
        self.pc.approve(self.offer, confirmed=lambda code: True)
        with patch("web_guest.time.monotonic", return_value=self.pc.deadline):
            with self.assertRaises(ValueError):
                self.pc.answer(SDP)

    def test_expired_before_approval(self):
        with patch("web_guest.time.time", return_value=self.pc.expires):
            with self.assertRaises(ValueError):
                self.pc.approve(self.offer, confirmed=lambda code: True)
