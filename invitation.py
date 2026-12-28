"""Signed offer and answer files for a manual direct trial.

See INVITATIONS.md for the format and the trust boundary. Nothing in the
desktop or on the network calls this module yet.
"""

import base64
import ctypes as C
import json
import os
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric import utils
from cryptography.hazmat.primitives.hashes import SHA256

import keystore
from renewal import current
from wire import certificate_dates, core

LIMIT = 32768
LIFETIME = 600
PHASES = ("idle", "gathering", "waiting", "checking", "authenticated", "closed")
STATE, OFFER, ANSWER, GATHERED, CONSUMED, CONFIRMED, CANCEL, LEFT = range(8)

REASONS = {
    "format": "To nie jest prawidłowe zaproszenie Peerweft",
    "size": "Zaproszenie jest za duże",
    "version": "Zaproszenie pochodzi z niezgodnej wersji Peerweft",
    "identity": "Zaproszenia nie podpisało wybrane urządzenie",
    "recipient": "Zaproszenie jest przeznaczone dla innego urządzenia",
    "role": "Wybrano ofertę zamiast odpowiedzi lub odwrotnie",
    "expired": "Zaproszenie wygasło",
    "clock": "Zegary urządzeń się różnią. Sprawdź datę i godzinę",
    "session": "Odpowiedź nie pasuje do bieżącej oferty",
    "used": "To zaproszenie zostało już wykorzystane",
    "busy": "Trwa już próba połączenia. Najpierw ją anuluj",
    "precedence": "Oba urządzenia utworzyły ofertę. Wczytaj swoją na drugim urządzeniu",
    "description": "Brak adresu, z którym można połączyć się bezpośrednio",
}


class Refused(ValueError):
    """A stable reason for the interface. Never carries file contents."""

    def __init__(self, reason):
        super().__init__(REASONS[reason])
        self.reason = reason


class Negotiator(Protocol):
    """One attempt. Calls may block, except close. After close they must fail."""
    def create_offer(self) -> str: ...
    def create_answer(self, offer: str) -> str: ...
    def apply_answer(self, answer: str) -> None: ...
    def close(self) -> None: ...


# JWS compact serialization (RFC 7515) with ES256 and one fixed header.

def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode(text):
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        raise Refused("format") from None
    # Python skips unknown characters and unused bits. Accept one spelling only.
    if encode(data) != text:
        raise Refused("format")
    return data


HEADER = encode(b'{"alg":"ES256","typ":"peerweft-invitation-v1"}')


def sign(folder, body, header=HEADER):
    """The header separates uses of the same key. A signature fits one of them."""
    key = keystore.load(folder)
    signed = header + "." + encode(body)
    r, s = utils.decode_dss_signature(key.sign(signed.encode("ascii"), ec.ECDSA(SHA256())))
    return signed + "." + encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def digest(text):
    # Cover the signed part only. ECDSA allows a second valid signature.
    return sha256(text.rpartition(".")[0].encode("ascii")).hexdigest()


def canonical(body):
    out = C.create_string_buffer(65536)
    local = int(bool(os.getenv("PW_LOOP")))
    size = core.pw_invitation(local, body, len(body), out, len(out)) if body else 0
    return out[:size] if size else None


def verify(text, pem, header=HEADER, limit=LIMIT):
    """Return the signed bytes. The pinned certificate is the only trust root."""
    if len(text) > limit:
        raise Refused("size")
    if not re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]{86}", text, re.ASCII):
        raise Refused("format")
    head, body, tail = text.split(".")
    if head != header:
        raise Refused("version")
    data, raw = decode(body), decode(tail)
    signature = utils.encode_dss_signature(
        int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    public = x509.load_pem_x509_certificate(pem.encode("ascii")).public_key()
    if (core.pw_validity(int(time.time()), *certificate_dates(pem)) > 1
            or not isinstance(public, ec.EllipticCurvePublicKey)
            or not isinstance(public.curve, ec.SECP256R1)):
        raise Refused("identity")
    try:
        public.verify(signature, f"{head}.{body}".encode("ascii"), ec.ECDSA(SHA256()))
    except InvalidSignature:
        raise Refused("identity") from None
    return data


def export(path, text):
    """Write a new private file. The user deletes it after the exchange."""
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(text.encode("ascii") + b"\n")


def load(path):
    if not Path(path).is_file():
        raise Refused("format")
    with open(path, "rb") as f:
        data = f.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise Refused("size")
    try:
        return data.decode("ascii")
    except UnicodeDecodeError:
        raise Refused("format") from None


@dataclass(eq=False)
class Attempt:
    ticket: int
    generation: int
    sid: str
    issued: int
    expires: int
    transport: Negotiator = field(repr=False)
    digest: str = ""


class Invitations:
    """At most one live attempt per peer. Blood decides every transition."""

    def __init__(self, node):
        self.node = node
        # Kept after a peer is forgotten, so that no ticket is ever issued twice.
        self.records = {}
        self.attempts = {}
        self.used = OrderedDict()

    def _step(self, key, op, value=0):
        record = self.records.setdefault(key, C.create_string_buffer(18))
        return core.pw_trial(record, len(record), op, time.monotonic_ns() // 1000000, value)

    def phase(self, key):
        with self.node.lock:
            return PHASES[self._step(key, STATE)]

    def seconds(self, key):
        with self.node.lock:
            return self._step(key, LEFT)

    def _current(self, key, attempt):
        return self.attempts.get(key) is attempt and self.node.active(attempt.generation)

    def _begin(self, key, op, transport, sid, issued, expires):
        n = self.node
        generation = n._transition(0)
        if not generation or n.closed.is_set():
            raise ConnectionAbortedError("Sieć wstrzymana")
        if key not in n.peers:
            raise KeyError(key)
        ticket = self._step(key, op, expires - issued)
        if not ticket:
            raise Refused("busy")
        self._release(key)
        attempt = Attempt(ticket, generation, sid, issued, expires, transport)
        self.attempts[key] = attempt
        return attempt

    def _release(self, key):
        old = self.attempts.pop(key, None)
        if old:
            old.transport.close()

    def _abandon(self, key, attempt, transport):
        with self.node.lock:
            if attempt is not None and self.attempts.get(key) is attempt:
                self.cancel(key)
        transport.close()

    def _publish(self, key, attempt, role, offer, sdp):
        """Sign a local description, unless the attempt ended while gathering."""
        body = canonical(json.dumps(dict(
            role=role, sid=attempt.sid, sender=self.node.uid, recipient=key,
            offer=offer, issued=attempt.issued, expires=attempt.expires, sdp=sdp,
        ), ensure_ascii=False, separators=(",", ":")).encode())
        if not body:
            raise Refused("description")
        text = sign(self.node.path, body)
        with self.node.lock:
            if not self._current(key, attempt) or not self._step(key, GATHERED, attempt.ticket):
                raise ConnectionAbortedError("Anulowano próbę połączenia")
            attempt.digest = digest(text)
        return text

    def _open(self, key, text, role):
        """Every check that needs no live attempt. Runs before any transport call."""
        text = text.strip(" \t\r\n")
        try:
            pem = current(key, self.node.peers[key])
        except ValueError:
            raise Refused("identity") from None
        data = verify(text, pem)
        if canonical(data) != data:
            raise Refused("format")
        claims = json.loads(data)
        if claims["sender"] != key:
            raise Refused("identity")
        if claims["recipient"] != self.node.uid:
            raise Refused("recipient")
        if claims["role"] != role:
            raise Refused("role")
        status = core.pw_fresh(int(time.time()), claims["issued"], claims["expires"])
        if status:
            raise Refused("clock" if status == 2 else "expired")
        return claims, text

    def offer(self, key, transport):
        """Return the text for the other user. Takes ownership of the transport."""
        attempt = None
        try:
            now = int(time.time())
            with self.node.lock:
                attempt = self._begin(key, OFFER, transport, secrets.token_hex(16),
                                      now, now + LIFETIME)
            return self._publish(key, attempt, "offer", "", transport.create_offer())
        except BaseException:
            self._abandon(key, attempt, transport)
            raise

    def answer(self, key, text, transport):
        """Consume a verified offer and return the answer text."""
        attempt = None
        try:
            claims, text = self._open(key, text, "offer")
            now = int(time.time())
            with self.node.lock:
                if claims["sid"] in self.used:
                    raise Refused("used")
                if PHASES[self._step(key, STATE)] == "waiting":
                    own = self.node.uid.encode("ascii")
                    if core.pw_glare(own, len(own), key.encode("ascii"), len(key)) != 2:
                        raise Refused("precedence")
                    self.cancel(key)
                attempt = self._begin(key, ANSWER, transport, claims["sid"],
                                      now, min(claims["expires"], now + LIFETIME))
                self.used[claims["sid"]] = None
                if len(self.used) > 1024:
                    self.used.popitem(last=False)
            return self._publish(key, attempt, "answer", digest(text),
                                 transport.create_answer(claims["sdp"]))
        except BaseException:
            self._abandon(key, attempt, transport)
            raise

    def accept(self, key, text):
        """Consume a verified answer. A refused file leaves the offer waiting."""
        claims, _ = self._open(key, text, "answer")
        with self.node.lock:
            attempt = self.attempts.get(key)
            if (attempt is None or not self._current(key, attempt)
                    or claims["sid"] != attempt.sid or claims["offer"] != attempt.digest):
                raise Refused("session")
            if not self._step(key, CONSUMED, attempt.ticket):
                closed = PHASES[self._step(key, STATE)] == "closed"
                raise Refused("expired" if closed else "used")
        try:
            attempt.transport.apply_answer(claims["sdp"])
        except BaseException:
            self._abandon(key, attempt, attempt.transport)
            raise

    def confirm(self, key, transport):
        """Record an authenticated ping over this exact transport."""
        with self.node.lock:
            attempt = self.attempts.get(key)
            return bool(attempt and attempt.transport is transport
                        and self._current(key, attempt)
                        and self._step(key, CONFIRMED, attempt.ticket))

    def cancel(self, key=None):
        with self.node.lock:
            for uid in list(self.attempts) if key is None else [key]:
                self._step(uid, CANCEL)
                self._release(uid)

    def sweep(self):
        """Close transports whose deadline has passed."""
        with self.node.lock:
            for uid in list(self.attempts):
                if PHASES[self._step(uid, STATE)] == "closed":
                    self._release(uid)
