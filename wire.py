"""Binary framing and certificate-backed transports for Peerweft."""

import ctypes as C
import datetime as dt
import hashlib
import json
import os
import ssl
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256

LIB = {
    "linux": "libpeerweft.so",
    "darwin": "libpeerweft.dylib",
    "win32": "peerweft.dll",
}[sys.platform]
if not Path(__file__).with_name(LIB).exists() or os.getenv("PW_WASM"):
    from wasmcore import Portable

    core = Portable()
else:
    core = C.CDLL(str(Path(__file__).with_name(LIB)))
    U, B, P = C.c_uint64, C.c_uint8, C.c_void_p
    for name, types, result in [
        ("session", [P, U, B, U, U], U),
        ("seconds", [U, U], U),
        ("retry_at", [U, U], U),
        ("validity", [U, U, U], B),
        ("battery", [P, U], B),
        ("frame", [B, U, P, U], U),
        ("scene", [P, U, P, U], U),
        ("select", [P, U, P, U], U),
        ("invite", [P, U], U),
        ("event", [P, U, P, U, U, B], U),
        ("step", [P, U, B, U, U, B], U),
        ("probe", [P, U, B, U], B),
        ("queue", [B, B, U, U, B], B),
        ("copy", [U, U, U, U, B, U], B),
        ("backoff", [U], U),
        ("control", [B, P, U, P, U], U),
        ("size", [P, U], U),
        ("allowed", [B, B], B),
        ("layout", [U, U], U),
        ("motion", [U, B, B], U),
        ("route", [B, B, B], B),
        ("admit", [U, U, U, B, B], B),
        ("chunk", [U, U], U),
        ("state", [U], B),
        ("name", [P, U], B),
    ]:
        f = getattr(core, "pw_" + name)
        f.argtypes, f.restype = types, result


def read(sock, n):
    buf = bytearray()
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise EOFError("Połączenie zamknięte")
        buf.extend(part)
    return bytes(buf)


def canonical(k, data):
    if not 0 < len(data) <= 65536:
        raise ValueError("Przekroczony limit danych")
    out = C.create_string_buffer(65536)
    length = core.pw_control(k, data, len(data), out, len(out))
    if not length:
        raise ValueError("Nieprawidłowa wiadomość Peerweft")
    return out[:length]


def send(s, k, data):
    if k != 4:
        data = canonical(
            k, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        )
    h = C.create_string_buffer(8)
    if not core.pw_frame(k, len(data), h, 8):
        raise ValueError("Przekroczony limit ramki")
    s.sendall(h.raw + data)


def recv(s, phase):
    h = read(s, 8)
    n = core.pw_size(h, 8)
    k = h[3]
    if not n or not core.pw_allowed(phase, k):
        raise ValueError("Nieprawidłowa ramka")
    data = read(s, n)
    if k == 4:
        return data
    return json.loads(canonical(k, data))


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def certificate_dates(pem):
    cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
    return int(cert.not_valid_before_utc.timestamp()), int(cert.not_valid_after_utc.timestamp())


def identity(folder):
    key, cert = folder / "private.pem", folder / "public.pem"
    if not cert.exists():
        sk = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name(
            [x509.NameAttribute(x509.NameOID.COMMON_NAME, os.urandom(16).hex())]
        )
        now = dt.datetime.now(dt.timezone.utc)
        signed = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .serial_number(x509.random_serial_number())
            .public_key(sk.public_key())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=365))
            .add_extension(
                x509.BasicConstraints(ca=False, path_length=None), critical=True
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(sk.public_key()), False
            )
            .sign(sk, SHA256())
        )
        with os.fdopen(
            os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as f:
            f.write(
                sk.private_bytes(
                    ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()
                )
            )
        cert.write_bytes(signed.public_bytes(ser.Encoding.PEM))
    return cert.read_text()


def context(folder, server, trust=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.load_cert_chain(folder / "public.pem", folder / "private.pem")
    if trust is None:  # isolated pairing listener only
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx.verify_mode = ssl.CERT_REQUIRED
        if trust:
            ctx.load_verify_locations(cadata=trust)
    return ctx


def filename(name):
    b = name.encode()
    if not core.pw_name(b, len(b)):
        raise ValueError("Niepoprawna nazwa pliku")
    return name


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Transfer:
    """One opaque Blood session per direction. No mutable state shared by sockets."""

    VERIFY = 262145
    DONE = 262146

    def __init__(self, total, resume, authorized):
        self.record = C.create_string_buffer(17)
        self.authorized = authorized
        self._advance(1, total, resume)

    def _advance(self, action, value, offset=0):
        result = core.pw_step(
            self.record, len(self.record), action, value, offset, int(self.authorized())
        )
        if result == 0:
            if not self.authorized():
                raise ConnectionAbortedError("Wstrzymano")
            raise ValueError("Odrzucony etap transferu")
        self.request = result

    @property
    def remaining_chunk(self):
        return 0 if self.request >= self.VERIFY else self.request

    def accepted(self, n):
        self._advance(2, n)

    def finish(self, verified):
        self._advance(3, int(verified))
        if self.request != self.DONE:
            raise ValueError("Brak potwierdzenia")
