"""The code that two people compare while pairing.

A short code is safe only if nobody can search for a matching one. Each side
first sends a commitment to a fresh random nonce and reveals the nonce after it
has the other commitment. Whoever sits in the middle has then fixed both of its
own nonces before it learns what the screens will show, and gets a single guess
per attempt. This is the usual commit-and-reveal construction, as in Bluetooth
numeric comparison and ZRTP. See finding F1 in THREAT_MODEL.md.
"""

import hmac
import secrets
from hashlib import sha256
from typing import NamedTuple


class Side(NamedTuple):
    """What one computer said about itself, exactly as it was sent."""
    server: bool
    uid: str
    name: str
    port: int
    # Differs from the ID after a renewal.
    certificate: str


def _digest(label, *parts):
    h = sha256()
    for part in (label, *parts):
        data = part if isinstance(part, bytes) else str(part).encode()
        # Lengths keep two different lists from giving the same bytes.
        h.update(len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def nonce():
    return secrets.token_hex(32)


def commitment(side, value):
    """Bound to the role and the certificate, so that it cannot be sent back."""
    return _digest("peerweft-pair-v2 commitment", int(side.server), side.uid, bytes.fromhex(value))


def opens(side, commit, value):
    return hmac.compare_digest(commitment(side, value), commit)


def code(side, value, other, reveal):
    """Four groups that are equal only if both sides saw the same exchange."""
    if side.server == other.server:
        raise ValueError("Błędna rola w parowaniu")
    both = sorted(((side, value), (other, reveal)), key=lambda pair: pair[0].server)
    parts = [part for who, secret in both
             for part in (who.uid, who.name, who.port, bytes.fromhex(secret),
                          *((who.certificate,) if who.certificate != who.uid else ()))]
    text = _digest("peerweft-pair-v2 code", *parts)[:16].upper()
    return " ".join(text[i:i + 4] for i in range(0, 16, 4))
