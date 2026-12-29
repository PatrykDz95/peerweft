"""Binary framing and certificate-backed transports for Peerweft."""

import contextlib
import ctypes as C
import datetime as dt
import hashlib
import json
import os
import re
import socket
import stat
import ssl
import sys
import threading
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256

import keystore

LIB = {
    "linux": "libpeerweft.so",
    "darwin": "libpeerweft.dylib",
    "win32": "peerweft.dll",
}[sys.platform]
if not Path(__file__).with_name(LIB).exists() or os.getenv("PW_WASM"):
    from wasmcore import Portable

    core = Portable()
else:
    from bindings import native

    core = native(Path(__file__).with_name(LIB))


def read(sock, n, stop=None):
    """The socket timeout covers all n bytes, not each piece of them.

    Otherwise a sender of one byte every few seconds would hold a worker, or the
    only pairing exchange, for as long as it likes. On Windows a blocked reader
    does not notice that another thread hangs up, so it looks at `stop` itself.
    """
    timeout = sock.gettimeout()
    end = None if timeout is None else time.monotonic() + timeout
    buf = bytearray()
    try:
        while len(buf) < n:
            left = timeout
            if end is not None and (buf or stop):
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError("Przekroczono czas oczekiwania")
            if stop:
                if stop.is_set():
                    raise ConnectionAbortedError("Przerwano")
                left = .25 if left is None else min(left, .25)
            sock.settimeout(left)
            try:
                part = sock.recv(n - len(buf))
            except TimeoutError:
                if stop:
                    continue
                raise
            if not part:
                raise EOFError("Połączenie zamknięte")
            buf.extend(part)
    finally:
        sock.settimeout(timeout)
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


def still_open(s):
    """Fail early if the receiver left while this side only sends.

    Nothing may arrive at that point. A blocked writer does not learn of a
    closed connection by itself on Windows, so senders ask between chunks.
    """
    timeout = s.gettimeout()
    s.settimeout(0)
    try:
        s.recv(1)
    except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
        return
    finally:
        s.settimeout(timeout)
    raise EOFError("Połączenie zamknięte")


def recv(s, phase, operation=None, stop=None):
    h = read(s, 8, stop)
    n = core.pw_size(h, 8)
    k = h[3]
    if not n or not core.pw_allowed(phase, k):
        raise ValueError("Nieprawidłowa ramka")
    data = read(s, n, stop)
    if k == 4:
        return data
    payload = canonical(k, data)
    if operation is not None:
        op = operation.encode("ascii")
        if not core.pw_reply(op, len(op), payload, len(payload)):
            raise ValueError("Odpowiedź nie pasuje do żądania")
    result = json.loads(payload)
    if operation is not None and "error" in result:
        # Shown to the user. The other device chose the text.
        raise ValueError("".join(c if c.isprintable() else " " for c in result["error"][:200]))
    return result


def hang_up(s):
    """End a connection that another thread may be using.

    SSLSocket.shutdown drops the encryption before it closes the socket. In
    between the other thread could send or accept plain bytes.
    """
    with contextlib.suppress(OSError):
        socket.socket.shutdown(s, socket.SHUT_RDWR)


class Halt(threading.Event):
    """Ends one transfer, also while it waits for the other side."""

    def __init__(self):
        super().__init__()
        self.guard, self.sock, self.job = threading.Lock(), None, None

    def attach(self, s):
        with self.guard:
            self.sock = s
            if self.is_set():
                raise ConnectionAbortedError("Przerwano")

    def detach(self):
        # A closed descriptor may soon belong to another connection.
        with self.guard:
            self.sock = None

    def set(self):
        with self.guard:
            super().set()
            if self.sock is not None:
                hang_up(self.sock)


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def certificate_dates(pem):
    cert = x509.load_pem_x509_certificate(pem.encode("ascii"))
    return int(cert.not_valid_before_utc.timestamp()), int(cert.not_valid_after_utc.timestamp())


def certify(key, start, end):
    """A self-signed certificate. Trust comes from pairing, never from its name."""
    subject = x509.Name(
        [x509.NameAttribute(x509.NameOID.COMMON_NAME, os.urandom(16).hex())]
    )
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .not_valid_before(start)
        .not_valid_after(end)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .sign(key, SHA256())
        .public_bytes(ser.Encoding.PEM)
        .decode("ascii")
    )


def identity(folder, store=None):
    """Create the certificate on first use. A store name encrypts the new key."""
    cert = folder / keystore.CERTIFICATE
    if not cert.exists():
        sk = ec.generate_private_key(ec.SECP256R1())
        now = dt.datetime.now(dt.timezone.utc)
        pem = certify(sk, now - dt.timedelta(minutes=5), now + dt.timedelta(days=365))
        keystore.create(folder, sk, store)
        cert.write_bytes(pem.encode("ascii"))
    return cert.read_text()


def context(folder, server, trust=None, certificate=keystore.CERTIFICATE):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    # Ask first. OpenSSL would otherwise prompt for a password on a terminal.
    ctx.load_cert_chain(folder / certificate, folder / keystore.KEY,
                        password=keystore.password(folder))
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


def check_package(path, expected):
    """Compare local bytes only. No download, archive parsing or execution."""
    if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError("Invalid SHA-256")
    path = Path(path)
    if path.suffix.lower() != ".zip" or path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular ZIP file")

    def snapshot(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not before.st_size:
            raise ValueError("Empty or irregular package")
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if snapshot(before) != snapshot(os.fstat(stream.fileno())) or snapshot(before) != snapshot(path.lstat()):
            raise ValueError("Package changed")
    return actual == expected.lower()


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
