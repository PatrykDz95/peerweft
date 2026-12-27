"""One-use guest signaling only. Never insert a browser into Node.peers."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


HEADER = encode(b'{"alg":"HS256","typ":"peerweft-guest-v1"}')


def pack(key, fields):
    body = json.dumps(fields, separators=(",", ":"), ensure_ascii=True).encode()
    message = HEADER + "." + encode(body)
    return message + "." + encode(hmac.digest(key, message.encode(), "sha256"))


def description(sdp, offer):
    if (not isinstance(sdp, str) or not 1 <= len(sdp) <= 16384
            or not re.fullmatch(r"(?:[a-z]=[ -~]*\r\n)+", sdp)):
        raise ValueError("Invalid description")
    lines = sdp.splitlines()
    media = [line for line in lines if line.startswith("m=")]
    fingerprints = [line for line in lines if line.startswith("a=fingerprint:sha-256 ")]
    if (len(media) != 1 or not re.fullmatch(
            r"m=application [0-9]{1,5} UDP/DTLS/SCTP webrtc-datachannel", media[0])
            or len(fingerprints) != 1 or not re.fullmatch(
                r"a=fingerprint:sha-256 (?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2}", fingerprints[0])
            or (offer and any(line.lower().startswith(("a=candidate", "a=end-of-candidates"))
                              for line in lines))):
        raise ValueError("Invalid guest session")
    return sdp


class Guest:
    """One owner on the signaling loop. No network activity before approval."""
    def __init__(self):
        self._key = secrets.token_bytes(32)
        self.expires = int(time.time()) + 120
        self.deadline = time.monotonic() + 120
        self._offer = None

    def close(self):
        self._key = self._offer = None

    def _active(self):
        if not self._key or time.time() >= self.expires or time.monotonic() >= self.deadline:
            self.close()
            raise ValueError("Invitation closed")

    def fragment(self):
        self._active()
        return f"{self.expires}.{encode(self._key)}"

    def approve(self, token, *, confirmed):
        self._active()
        if not confirmed:
            self.close()
            raise ValueError("Declined")
        if (self._offer or not isinstance(token, str) or len(token) > 32768
                or not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", token, re.ASCII)):
            raise ValueError("Invalid invitation")
        header, payload, signature = token.split(".")
        mac = hmac.digest(self._key, f"{header}.{payload}".encode(), "sha256")
        if header != HEADER or not hmac.compare_digest(signature, encode(mac)):
            raise ValueError("Invalid signature")
        try:
            fields = json.loads(base64.urlsafe_b64decode(payload + "==="))
            if (not isinstance(fields, list) or len(fields) != 4
                    or fields[:3] != ["offer", self.expires, ""] or type(fields[1]) is not int
                    or pack(self._key, fields) != token):
                raise ValueError
            sdp = description(fields[3], True)
        except (ValueError, RecursionError):
            raise ValueError("Invalid offer") from None
        self._offer = encode(hashlib.sha256(token.encode()).digest())
        return sdp

    def answer(self, sdp):
        self._active()
        if not self._offer:
            raise ValueError("Missing approval")
        try:
            result = pack(self._key, ["answer", self.expires, self._offer, description(sdp, False)])
            if len(result) > 32768:
                raise ValueError("Answer too large")
            return result
        finally:
            self.close()
