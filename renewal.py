"""Certificates that end after a year, and how paired devices extend them.

The first certificate of a profile gives the device its permanent ID. Later
ones use the same key, so nothing else in the profile changes. A new
certificate reaches a paired device only over a session that the current one
has authenticated, near its end, and a person there confirms once a year that
the device is still theirs. A computer that was stolen and forgotten therefore
loses its access although it could ask for more.
"""

import re
import ssl
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import NamedTuple

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec

import keystore
from wire import certify, core, fingerprint

DAY = 86400
# Show the new certificate to everyone this long before the end of the old one,
# even if some paired device has not answered. This computer can still ask it.
OVERLAP = 2 * DAY
# Pauses between attempts to tell one device: not reached, and not confirmed.
RETRY, DECLINED = 600, 6 * 3600
# At most one question a day on the side that is asked.
QUESTION = 20 * 3600
LATER = "Zapytaj później"


class Certificate(NamedTuple):
    pem: str
    id: str
    start: int
    end: int
    name: str = ""

    def status(self, now):
        """0 current, 1 ends within 30 days, 2 ended, 3 not valid yet."""
        return core.pw_validity(int(now), self.start, self.end)

    def usable(self, now):
        return self.status(now) < 2


@lru_cache(512)
def parse(pem, name=""):
    """A certificate as this app makes them. Everything else is refused."""
    if len(pem) > 4096:
        raise ValueError("Nieprawidłowy certyfikat")
    try:
        der = ssl.PEM_cert_to_DER_cert(pem)
        cert = x509.load_der_x509_certificate(der)
        key = cert.public_key()
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError
        # TLS trusts a pinned certificate without checking who signed its dates.
        cert.verify_directly_issued_by(cert)
    except (ValueError, TypeError, InvalidSignature):
        raise ValueError("Nieprawidłowy certyfikat") from None
    return Certificate(ssl.DER_cert_to_PEM_cert(der), fingerprint(der),
                       int(cert.not_valid_before_utc.timestamp()),
                       int(cert.not_valid_after_utc.timestamp()), name)


@lru_cache(1024)
def same_key(a, b):
    a, b = (x509.load_pem_x509_certificate(c.pem.encode("ascii")).public_key() for c in (a, b))
    return a == b


def accepted(peer):
    """Certificates that a paired device may show. TLS still checks the dates."""
    return [parse(peer[field]) for field in ("pem", "next") if peer.get(field)]


def genuine(key, peer):
    """Does the stored record belong to this ID? The first certificate proves it."""
    first = parse(peer.get("first") or peer["pem"])
    return first.id == key and all(same_key(first, c) for c in accepted(peer))


def current(key, peer):
    """The certificate for checking a signature of a paired device."""
    if not genuine(key, peer):
        raise ValueError("Uszkodzony wpis urządzenia")
    certificates = accepted(peer)
    now = time.time()
    return next((c for c in certificates if c.usable(now)), certificates[-1]).pem


def trust(peers):
    return "".join(c.pem for p in peers for c in accepted(p))


def owner(peers, der):
    """The permanent ID behind a certificate from a TLS session, or None."""
    shown = fingerprint(der)
    return next((k for k, p in peers.items()
                 if any(c.id == shown for c in accepted(p)) and genuine(k, p)), None)


class Renewal:
    """The certificates of this computer and those that others ask to extend."""

    def __init__(self, node):
        self.node = node
        self.folder = node.path
        self.due = {}
        self.asked = {}
        self.telling = set()
        self.load()

    def load(self):
        first = parse((self.folder / keystore.CERTIFICATE).read_text(), keystore.CERTIFICATE)
        later = []
        for path in self.folder.glob("certificate-*.pem"):
            if not re.fullmatch(r"certificate-[0-9a-f]{16}\.pem", path.name) or path.is_symlink():
                raise ValueError("Unexpected certificate file")
            certificate = parse(path.read_text(), path.name)
            if not same_key(first, certificate):
                raise ValueError("Certificate of another key")
            later.append(certificate)
        self.first = first
        self.all = [first, *sorted(later, key=lambda c: c.start)]

    # This computer

    def told(self, certificate):
        return [k for k, p in self.node.peers.copy().items() if p.get("told") == certificate.id]

    def shown_to(self, peer):
        """For connections to one device: the old one until it has accepted the new."""
        now = time.time()
        usable = [c for c in self.all if c.usable(now)]
        if usable and peer.get("told") != self.all[-1].id:
            return usable[0]
        return self.active()

    def active(self):
        """For everyone who connects. Informed devices accept both meanwhile."""
        now = time.time()
        usable = [c for c in self.all if c.usable(now)]
        if len(usable) < 2:
            return (usable or self.all)[-1]
        old, new = usable[-2:]
        if old.end - now < OVERLAP or len(self.told(new)) == len(self.node.peers):
            return new
        return old

    def issue(self):
        now = datetime.now(timezone.utc)
        pem = certify(keystore.load(self.folder), now - timedelta(minutes=5),
                      now + timedelta(days=365))
        new = parse(pem)
        name = f"certificate-{new.id[:16]}.pem"
        keystore.replace(self.folder / name, pem.encode("ascii"))
        self.all.append(new._replace(name=name))
        self.node.log("Certyfikat", "Utworzono nowy na kolejny rok")

    def tick(self):
        """Keep the certificates in order. Return the latest and whom to tell now."""
        n, now = self.node, time.time()
        with n.lock:
            newest = self.all[-1]
            if n.closed.is_set():
                return newest, []
            if newest.status(now) == 3 and len(self.all) > 1 and not self.told(newest):
                # Made while the clock was ahead, and nobody has accepted it.
                (self.folder / newest.name).unlink(missing_ok=True)
                self.all.pop()
                return newest, []
            if newest.status(now) in (1, 2):
                self.issue()
            for k, p in n.peers.items():
                if p.get("next") and not parse(p["pem"]).usable(now) and parse(p["next"]).usable(now):
                    p.setdefault("first", p["pem"])
                    p["pem"] = p.pop("next")
                    n.save()
            newest = self.all[-1]
            if len(self.all) == 1:
                return newest, []
            clock = time.monotonic()
            ready = [k for k, p in n.peers.items() if p.get("told") != newest.id
                     and k not in self.telling and self.due.get(k, 0) <= clock]
            self.telling.update(ready)
        return newest, ready

    def tell(self, key, certificate):
        """Offer the new certificate to one paired device and note the answer."""
        n = self.node
        pause = DECLINED
        try:
            n.call(key, "renew", pem=certificate.pem)
            with n.lock:
                if key in n.peers and certificate in self.all:
                    n.peers[key]["told"] = certificate.id
                    n.save()
        except ValueError:
            pass
        except (OSError, EOFError, KeyError):
            pause = RETRY
        finally:
            with n.lock:
                self.telling.discard(key)
                self.due[key] = time.monotonic() + pause

    def notice(self):
        """None, or the status and the text for the user."""
        now = time.time()
        shown = self.active()
        status = shown.status(now)
        day = time.strftime("%Y-%m-%d", time.gmtime(shown.end))
        if not status:
            return None
        if status == 1:
            peers = len(self.node.peers)
            done = len(self.told(self.all[-1])) if len(self.all) > 1 else 0
            return 1, (f"Certyfikat wygasa {day} UTC. Odnowienie potwierdziło urządzeń: {done} z "
                       f"{peers}. Uruchom pozostałe i odpowiedz na nich na pytanie.")
        return status, ("Certyfikat wygasł. Sprawdź zegar." if status == 2 else
                        "Certyfikat nie jest jeszcze ważny. Sprawdź datę i godzinę urządzenia.")

    # A paired device

    def receive(self, key, pem, generation):
        """A paired device asks to be trusted for another year."""
        n = self.node
        peer = n.peers[key]
        try:
            new = parse(pem)
        except ValueError as exc:
            return dict(error=str(exc))
        known = accepted(peer)
        if any(c.id == new.id for c in known):
            return dict(ok=True)
        # The session proved this key. Another one would be another device.
        if not same_key(known[-1], new):
            return dict(error="Certyfikat innego urządzenia")
        verdict = core.pw_renewal(int(time.time()), known[-1].end, new.start, new.end)
        if verdict != 1:
            return dict(error="Za wcześnie na odnowienie" if verdict == 2 else
                        "Nieprawidłowe daty certyfikatu. Sprawdź zegary")
        now = time.monotonic()
        with n.lock:
            if self.asked.get(key, 0) > now:
                return dict(error=LATER)
            self.asked[key] = now + QUESTION
        day = time.strftime("%Y-%m-%d", time.gmtime(new.end))
        answer = n.question(key, (
            f"{peer['name']} (ID {key[:16]}) prosi o dostęp do {day}.\n\nCzy nadal masz to "
            "urządzenie i mu ufasz? Bez zgody utraci dostęp po wygaśnięciu certyfikatu."))
        if answer is None:
            with n.lock:
                self.asked.pop(key, None)
            return dict(error=LATER)
        with n.lock:
            latest = n.peers.get(key)
            if not answer or not n.active(generation) or latest is None or latest["pem"] != peer["pem"]:
                return dict(error="Odmowa")
            latest["next"] = new.pem
            n.save()
        n.log(peer["name"], f"Odnowiono zaufanie do {day}")
        return dict(ok=True)

    def forget(self, key):
        self.due.pop(key, None)
        self.asked.pop(key, None)
