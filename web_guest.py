"""One-scan link to a browser. Never insert a browser into Node.peers.

The QR code gives the phone everything it needs to connect at once, so nothing
has to travel back. See web/PROTOCOL.md for the format and the trust boundary.
"""

import asyncio
import base64
import collections
import contextlib
import ctypes as C
import hmac
import ipaddress
import os
import queue
import secrets
import socket
import string
import time

from guest_files import PART, Files
from node import addresses

LABEL = "peerweft-guest-v2"
SCAN = 120
IDLE = 900
# Browsers repeat connectivity checks every few seconds. Without one, stop sending
# after 30 seconds (RFC 7675). A phone that comes back sooner than SILENCE goes on.
QUIET, CONSENT, SILENCE = 15, 30, 120
# A phone that began but did not finish, for example because its page was reloaded.
HANDSHAKE = 10
STATE, BEGIN, _, READY, CONSUMED, CONFIRMED, CANCEL = range(7)
PHASES = ("idle", "opening", "waiting", "deciding", "live", "closed")


def local_addresses():
    """Addresses a phone could reach, the one with the default route first."""
    found = [ip for ip in addresses() if not ip.startswith("127.") or os.getenv("PW_LOOP")]
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        # Selects a route. Sends nothing, and the address is reserved for examples.
        s.connect(("192.0.2.1", 9))
        preferred = s.getsockname()[0]
        found.sort(key=lambda ip: ip != preferred)
    return found


def text_id(n):
    """ICE credentials may use only letters, digits, + and /."""
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))


class Listener:
    """Answer the connectivity checks of one phone. Never send a check.

    Only an explicitly selected STUN operator may receive a binding request.
    Invalid packets get no reply. aiortc's DTLS transport uses this object in
    place of a complete ICE transport.
    """

    role, state = "controlled", "completed"

    def __init__(self):
        self.user, self.password = text_id(6), text_id(24)
        self.transports = []
        self.proved = collections.OrderedDict()
        self.phone = self.peer = self.started = None
        self.inbox = asyncio.Queue(1024)
        self.seen = time.monotonic()
        self.closed = False
        self.binding = None

    def send_stun(self, request, address):
        if not self.closed and self.binding and self.binding[3]():
            self.transports[0].sendto(bytes(request), address)

    async def mapped(self, operator, active):
        """One short, opt-in lookup on the socket the browser will reach."""
        from aioice import stun

        async with asyncio.timeout(5):
            answers = await asyncio.get_running_loop().getaddrinfo(
                *operator, family=socket.AF_INET, type=socket.SOCK_DGRAM)
            address = answers[0][4]
            if not active() or self.closed:
                raise OSError("Stopped")
            request = stun.Message(stun.Method.BINDING, stun.Class.REQUEST)
            transaction = stun.Transaction(request, address, self, retransmissions=2)
            self.binding = address, request.transaction_id, transaction, active
            try:
                reply, _ = await transaction.run()
            except stun.TransactionError as exc:
                raise OSError("STUN failed") from exc
            finally:
                self.binding = None
            host, port = reply.attributes.get("XOR-MAPPED-ADDRESS", ("", 0))
            ip = ipaddress.IPv4Address(host)
            if not ip.is_global or ip.is_multicast or ip.is_reserved or not 1024 <= port <= 65535:
                raise ValueError("No usable public mapping")
            return host, port

    async def open(self, hosts):
        """Use one port on every address, so that the QR code stays small."""
        for _ in range(20):
            port = 0
            try:
                for host in hosts:
                    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                        lambda: Endpoint(self), local_addr=(host, port))
                    self.transports.append(transport)
                    port = transport.get_extra_info("sockname")[1]
                return port
            except OSError:
                if not port:
                    raise
                for transport in self.transports:
                    transport.close()
                self.transports.clear()
        raise OSError("No common port")

    def received(self, transport, data, address):
        if self.closed or not 0 < len(data) <= 2048:
            return
        if self.binding and transport is self.transports[0] and address == self.binding[0]:
            from aioice import stun

            try:
                reply = stun.parse_message(data)
            except (ValueError, KeyError, UnicodeError, IndexError, TypeError):
                return
            if (reply.message_method == stun.Method.BINDING
                    and reply.message_class == stun.Class.RESPONSE
                    and reply.transaction_id == self.binding[1]):
                self.binding[2].response_received(reply, address)
            return
        path = transport, address
        if data[0] < 4:
            self.check(path, data)
        elif 20 <= data[0] <= 63:
            user = self.proved.get(path)
            # The first phone that starts DTLS keeps the code for itself.
            if user is None or self.phone not in (None, user) or self.inbox.full():
                return
            self.phone = user
            self.peer = self.peer or path
            self.started = self.started or time.monotonic()
            self.inbox.put_nowait(data)

    def check(self, path, data):
        from aioice import stun

        try:
            request = stun.parse_message(data)
            local, _, remote = request.attributes["USERNAME"].partition(":")
            if (request.message_method != stun.Method.BINDING
                    or request.message_class != stun.Class.REQUEST
                    or local != self.user or not 4 <= len(remote) <= 256
                    or not request.check_message_integrity(self.password.encode())
                    or self.phone not in (None, remote)):
                return
        except (ValueError, KeyError, UnicodeError):
            return
        self.proved[path] = remote
        self.proved.move_to_end(path)
        while len(self.proved) > 32:
            self.proved.popitem(last=False)
        self.seen = time.monotonic()
        if "USE-CANDIDATE" in request.attributes or path == self.peer:
            self.peer = path
        reply = stun.Message(message_method=stun.Method.BINDING, message_class=stun.Class.RESPONSE,
                             transaction_id=request.transaction_id)
        reply.attributes["XOR-MAPPED-ADDRESS"] = path[1]
        reply.add_message_integrity(self.password.encode())
        reply.add_fingerprint()
        path[0].sendto(bytes(reply), path[1])

    async def _recv(self):
        data = await self.inbox.get()
        if data is None:
            raise ConnectionError
        return data

    async def _send(self, data):
        if self.closed or not self.peer:
            raise ConnectionError
        if time.monotonic() - self.seen < CONSENT:
            self.peer[0].sendto(data, self.peer[1])

    async def close(self):
        """Let queued packets leave. See Direct._persist for the Windows reason."""
        end = time.monotonic() + 1
        while time.monotonic() < end and any(
                t.get_write_buffer_size() or getattr(t, "_write_fut", None) for t in self.transports):
            await asyncio.sleep(.005)
        self.closed = True
        while self.inbox.full():
            self.inbox.get_nowait()
        self.inbox.put_nowait(None)
        for transport in self.transports:
            transport.close()


class Endpoint(asyncio.DatagramProtocol):
    def __init__(self, listener):
        self.listener = listener

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        self.listener.received(self.transport, data, address)


def comparison(fingerprint):
    """The start of the phone's certificate digest, as both screens show it."""
    text = fingerprint.replace(":", "").upper()[:16]
    return " ".join(text[i:i + 4] for i in range(0, 16, 4))


class GuestLink:
    """One QR code and at most one browser session on a private event loop.

    `emit(kind, value)` reports to the interface and `active()` ends everything
    when it turns false. Commands arrive through `outbox` from any thread.
    Reports: code, compare, connected, quiet, chat, and those from guest_files.
    """

    def __init__(self, engine, emit, active, store, hosts, operator=None):
        self.operator = operator
        self.engine, self.emit, self.active = engine, emit, active
        self.store, self.hosts = store, hosts[:3]
        self.record = C.create_string_buffer(18)
        self.ticket = 0
        self.secret = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b"=").decode()
        self.outbox = queue.Queue(maxsize=256)
        self.channel = self.failure = self.listener = None

    def step(self, op, value=0):
        return self.engine.pw_trial(self.record, len(self.record), op,
                                    time.monotonic_ns() // 1000000, value)

    def phase(self):
        return PHASES[self.step(STATE)]

    def cancel(self):
        self.step(CANCEL)

    def frame(self, kind, data):
        header = C.create_string_buffer(8)
        if not self.engine.pw_frame(kind, len(data), header, 8):
            raise ValueError("Invalid frame size")
        return header.raw + data

    def say(self, text):
        self.channel.send(self.frame(3, text.encode()))

    async def run(self, rtc):
        from aiortc.rtcdtlstransport import (
            RTCCertificate,
            RTCDtlsFingerprint,
            RTCDtlsParameters,
            RTCDtlsTransport,
            certificate_digest,
        )
        from aiortc.rtcsctptransport import RTCSctpCapabilities, RTCSctpTransport

        class Dtls(RTCDtlsTransport):
            phone = None

            def _validate_peer_identity(self, _):
                # Nobody knows this certificate in advance. The secret proves the
                # QR code inside the channel, and a person compares the digest.
                certificate = self._ssl.get_peer_certificate(as_cryptography=True)
                self.phone = certificate_digest(certificate, "sha-256")

        self.ticket = self.step(BEGIN, SCAN)
        listener = self.listener = Listener()
        certificate = RTCCertificate.generateCertificate()
        dtls = Dtls(listener, [certificate])
        dtls._set_role("server")
        sctp = RTCSctpTransport(dtls)
        ended = asyncio.Event()
        self.files = Files(lambda data: self.channel.send(self.frame(4, data)),
                           self.emit, self.store, self.engine)
        sctp.on("datachannel", lambda channel: self.incoming(channel, ended, dtls))

        async def connect():
            await dtls.start(RTCDtlsParameters([RTCDtlsFingerprint("sha-256", "")]))
            if dtls.state != "connected":
                ended.set()
                return
            await sctp.start(RTCSctpCapabilities(65536), 5000)

        work, quiet = None, False
        try:
            port = await listener.open(self.hosts)
            advertised = self.hosts
            if self.operator:
                try:
                    host, port = await listener.mapped(self.operator, self.active)
                except (OSError, ValueError):
                    self.failure = "mapping"
                    return
                advertised = [host]
            if not self.active():
                return
            digest, = [f.value for f in certificate.getFingerprints() if f.algorithm == "sha-256"]
            self.step(READY, self.ticket)
            self.emit("code", ".".join((
                "2", "".join(socket.inet_aton(ip).hex() for ip in advertised), str(port),
                listener.user, listener.password,
                base64.urlsafe_b64encode(bytes.fromhex(digest.replace(":", ""))).rstrip(b"=").decode(),
                self.secret)))
            work = asyncio.ensure_future(connect())
            while self.active() and not ended.is_set():
                phase = self.phase()
                now = time.monotonic()
                if phase == "closed":
                    break
                if sctp._advertised_rwnd < 0:
                    # An endless message from a sender that ignores the window.
                    self.failure = "protocol"
                    break
                if phase == "waiting" and listener.started and now - listener.started > HANDSHAKE:
                    self.failure = "silent"
                    break
                if phase == "live":
                    silence = now - listener.seen
                    if silence > SILENCE or now - self.used > IDLE:
                        self.failure = "silent" if silence > SILENCE else "idle"
                        break
                    if quiet != (silence > QUIET):
                        quiet = not quiet
                        self.emit("quiet", quiet)
                await self.commands()
                await asyncio.sleep(.03)
        finally:
            live = self.phase() == "live"
            self.cancel()
            self.files.close()
            if work:
                work.cancel()
            with contextlib.suppress(ConnectionError, TimeoutError):
                async with asyncio.timeout(3):
                    # A refusal must arrive before the farewell.
                    while self.channel and not live and self.channel.bufferedAmount:
                        await asyncio.sleep(.01)
                    await sctp.stop()
                    await dtls.stop()
            await listener.close()

    def incoming(self, channel, ended, dtls):
        if (self.channel or channel.label != LABEL or not channel.ordered
                or channel.maxRetransmits is not None or channel.maxPacketLifeTime is not None):
            ended.set()
            return
        self.channel = channel
        self.used = time.monotonic()
        self.recent = collections.deque(maxlen=20)
        channel.on("close", ended.set)

        @channel.on("message")
        def message(data):
            if ended.is_set() or not self.active():
                return
            try:
                self.received(data, dtls)
            except (ValueError, OSError, RecursionError, ConnectionError):
                self.failure = self.failure or "protocol"
                ended.set()

    def received(self, data, dtls):
        if (not isinstance(data, bytes) or not 9 <= len(data) <= 10 + PART or data[3] not in (3, 4)
                or self.engine.pw_size(data[:8], 8) != len(data) - 8):
            raise ValueError("Invalid frame")
        phase, payload = self.phase(), data[8:]
        if phase == "waiting":
            if data[3] != 3 or not hmac.compare_digest(payload, self.secret.encode()):
                raise ValueError("Wrong secret")
            if not self.step(CONSUMED, self.ticket):
                raise ValueError("Too late")
            self.emit("compare", comparison(dtls.phone))
            return
        if phase != "live":
            raise ValueError("Not approved")
        self.used = time.monotonic()
        if data[3] == 4:
            self.files.receive(payload)
            return
        if len(self.recent) == 20 and self.used - self.recent[0] < 1:
            raise ValueError("Too many messages")
        self.recent.append(self.used)
        self.emit("chat", payload.decode())

    async def commands(self):
        phase = self.phase()
        if phase not in ("deciding", "live"):
            return
        while True:
            try:
                kind, value = self.outbox.get_nowait()
            except queue.Empty:
                break
            self.used = time.monotonic()
            if kind == "approve" and phase == "deciding":
                if not value:
                    self.failure = "declined"
                    self.say("declined")
                    self.cancel()
                elif self.step(CONFIRMED, self.ticket):
                    self.say("ready")
                    self.emit("connected", "")
                return
            if phase != "live":
                continue
            if kind == "chat":
                self.say(value)
            elif kind == "files":
                for path in value:
                    self.files.add(path)
            elif kind == "decide":
                self.files.decide(value)
            elif kind == "stop":
                self.files.stop()
        if phase == "live":
            self.files.pump()
