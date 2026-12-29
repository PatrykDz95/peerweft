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
import re
import secrets
import socket
import sqlite3
import string
import time

from guest_files import PART, Files, discard_resume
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


def public_endpoint(host, port):
    ip = ipaddress.IPv4Address(host)
    if not ip.is_global or ip.is_multicast or ip.is_reserved or not 1024 <= port <= 65535:
        raise ValueError("Invalid public endpoint")
    return str(ip), port


def phone_answer(text, secret):
    """Authenticate the fixed-size envelope before interpreting routing data."""
    if not isinstance(text, str) or not text.isascii() or len(text) > 700:
        raise ValueError("Bad response")
    body, _, tag = text.rpartition(".")
    if not hmac.compare_digest(hmac.digest(secret.encode(), body.encode(), "sha256").hex(), tag):
        raise ValueError("Wrong session")
    fields = re.fullmatch(
        r"pw3\.([0-9a-f]{8})\.([1-9][0-9]{3,4})\.([a-zA-Z0-9+/]{4,256})\."
        r"([a-zA-Z0-9+/]{22,256})\.([0-9a-f]{64})", body)
    if not fields:
        raise ValueError("Bad response")
    ip, port, user, password, digest = fields.groups()
    address = public_endpoint(socket.inet_ntoa(bytes.fromhex(ip)), int(port))
    return address, user, password, bytes.fromhex(digest).hex(":").upper()


class FullIce:
    """One two-way attempt. Only the authenticated phone may trigger peer checks."""
    def __init__(self, rtc, operator):
        self.rtc = rtc
        self.operator = operator
        self.user, self.password = text_id(6), text_id(24)
        self.transport = self.peer = None

    async def gather(self, active):
        async with asyncio.timeout(10):
            results = await asyncio.get_running_loop().getaddrinfo(
                *self.operator, family=socket.AF_INET, type=socket.SOCK_DGRAM)
            host, port = public_endpoint(*results[0][4])
            if not active():
                raise OSError("Stopped")
            self.prefix = "3.%s.%d." % (socket.inet_aton(host).hex(), port)
            gatherer = self.rtc.RTCIceGatherer(
                iceServers=[self.rtc.RTCIceServer(f"stun:{host}:{port}")],
                local_username=self.user, local_password=self.password)
            return await self.open(gatherer)

    async def open(self, gatherer):
        self.transport = self.rtc.RTCIceTransport(gatherer)
        # Discard unauthenticated early checks and prevent peer-reflexive
        # expansion to addresses outside the one approved by the operator.
        connection = self.transport._connection
        original = connection.request_received

        def checked(message, addr, protocol):
            if self.peer == addr:
                original(message, addr, protocol)

        connection.request_received = checked
        await gatherer.gather()
        for candidate in gatherer.getLocalCandidates():
            if candidate.type == "srflx" and candidate.protocol == "udp":
                return public_endpoint(candidate.ip, candidate.port)
        raise OSError("No public IPv4 mapping")

    async def connect(self, response):
        address, user, password, fingerprint = response
        candidate = self.rtc.RTCIceCandidate(component=1, foundation="1", ip=address[0],
            port=address[1], priority=1694498815, protocol="udp", type="srflx")
        await self.transport.addRemoteCandidate(candidate)
        await self.transport.addRemoteCandidate(None)
        self.peer = address
        await self.transport.start(self.rtc.RTCIceParameters(usernameFragment=user, password=password))
        if self.transport.state != "completed":
            raise ConnectionError("No direct path")
        return fingerprint


CHAT, UPLOAD, DOWNLOAD = 1, 2, 4
ALL_GRANTS = CHAT | UPLOAD | DOWNLOAD


class Phones:
    """Profile-local, origin-scoped certificate pins. No guest data or credentials."""
    LIMIT = 16
    LIFETIME = 30 * 86400

    def __init__(self, node, origin):
        if not re.fullmatch(r"https://[a-z0-9.-]{1,253}/", origin):
            raise ValueError("A dedicated HTTPS origin is required")
        self.node, self.origin = node, origin
        with node.lock, node.db as db:
            db.execute("create table if not exists phone_pins("
                       "origin text, pin text, alias text, created integer, "
                       "primary key(origin,pin), unique(origin,alias))")
            if "grants" not in {row[1] for row in db.execute("pragma table_info(phone_pins)")}:
                db.execute("alter table phone_pins add column grants integer not null default 0")

    @classmethod
    def review(cls, node):
        """Read all profile origins without requiring a configured web page."""
        with node.lock:
            if not node.db.execute(
                    "select 1 from sqlite_master where type='table' and name='phone_pins'").fetchone():
                return []
            has_grants = any(row[1] == "grants" for row in node.db.execute(
                "pragma table_info(phone_pins)"))
            rows = node.db.execute(
                "select origin,pin,alias,created," + ("grants" if has_grants else "0") +
                " from phone_pins order by origin,alias limit ?", (cls.LIMIT,)).fetchall()
            for origin, pin, alias, created, grants in rows:
                if not (isinstance(origin, str) and re.fullmatch(r"https://[a-z0-9.-]{1,253}/", origin)
                        and isinstance(pin, str) and re.fullmatch(r"[0-9A-F]{64}", pin)
                        and isinstance(alias, str) and re.fullmatch(r"[\w .-]{1,32}", alias)
                        and type(created) is int and type(grants) is int and 0 <= grants <= ALL_GRANTS):
                    raise ValueError("Invalid phone record")
            return rows

    def entries(self):
        with self.node.lock:
            now = int(time.time())
            return self.node.db.execute(
                "select pin,alias from phone_pins where origin=? and created>? "
                "and created<=? order by alias limit ?",
                (self.origin, now - self.LIFETIME, now, self.LIMIT)).fetchall()

    def grants(self, pin):
        with self.node.lock:
            if pin not in dict(self.entries()):
                return 0
            value = self.node.db.execute(
                "select grants from phone_pins where origin=? and pin=?", (self.origin, pin)).fetchone()[0]
            return value if type(value) is int and 0 <= value <= ALL_GRANTS else 0

    def change(self, pin, grants):
        with self.node.lock, self.node.db as db:
            if pin not in dict(self.entries()) or type(grants) is not int or not 1 <= grants <= ALL_GRANTS:
                raise ValueError("Invalid grant")
            if not grants & UPLOAD:
                discard_resume(self.node, (self.origin, pin))
            db.execute("update phone_pins set grants=? where origin=? and pin=?",
                       (grants, self.origin, pin))

    def remember(self, pin, alias, grants=0):
        if type(grants) is not int or not 0 <= grants <= ALL_GRANTS:
            raise ValueError("Invalid grant")
        alias = alias.strip()
        if not re.fullmatch(r"[0-9A-F]{64}", pin) or not re.fullmatch(r"[\w .-]{1,32}", alias):
            raise ValueError("Nieprawidłowa nazwa lub certyfikat telefonu.")
        with self.node.lock, self.node.db as db:
            now = int(time.time())
            db.execute("delete from phone_pins where created<=? or created>?",
                       (now - self.LIFETIME, now))
            if db.execute("select count(*) from phone_pins").fetchone()[0] >= self.LIMIT:
                raise ValueError("Lista telefonów jest pełna. Usuń jeden z wpisów.")
            db.execute("insert into phone_pins values(?,?,?,?,?)", (self.origin, pin, alias, now, grants))
            discard_resume(self.node, (self.origin, pin))

    def forget(self, pin):
        with self.node.lock, self.node.db as db:
            discard_resume(self.node, (self.origin, pin))
            db.execute("delete from phone_pins where origin=? and pin=?", (self.origin, pin))


class GuestLink:
    """One QR code and at most one browser session on a private event loop.

    `emit(kind, value)` reports to the interface and `active()` ends everything
    when it turns false. Commands arrive through `outbox` from any thread.
    Reports: code, compare, connected, quiet, chat, and those from guest_files.
    """

    def __init__(self, engine, emit, active, store, hosts, operator=None, full=False,
                 phones=None, expected_pin=None):
        self.phones, self.expected_pin = phones, expected_pin
        self.phone_pin = None
        self.grants = ALL_GRANTS
        self.full = full
        self.response = queue.Queue(maxsize=1)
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

        self.deadline = time.monotonic() + SCAN
        self.ticket = self.step(BEGIN, SCAN)
        full = FullIce(rtc, self.operator) if self.full else None
        self.listener = listener = Listener()
        self.files = Files(lambda data: self.channel.send(self.frame(4, data)),
                           self.emit, self.store, self.engine)
        if full:
            try:
                host, port = await full.gather(self.active)
            except (OSError, ValueError):
                self.failure = "mapping"
                self.cancel()
                self.files.close()
                if full.transport:
                    await full.transport.stop()
                return
        certificate = RTCCertificate.generateCertificate()
        dtls = RTCDtlsTransport(full.transport, [certificate]) if full else Dtls(listener, [certificate])
        dtls._set_role("server")
        sctp = RTCSctpTransport(dtls)
        ended = asyncio.Event()
        sctp.on("datachannel", lambda channel: self.incoming(channel, ended, dtls))

        async def connect():
            fingerprint = ""
            if full:
                while self.active() and self.phase() == "waiting":
                    try:
                        response = self.response.get_nowait()
                    except queue.Empty:
                        await asyncio.sleep(.05)
                        continue
                    break
                else:
                    return
                try:
                    parsed = phone_answer(response, self.secret)
                except ValueError:
                    self.failure = "response"
                    ended.set()
                    return
                self.emit("checking", "")
                try:
                    async with asyncio.timeout(25):
                        fingerprint = await full.connect(parsed)
                except (OSError, ValueError):
                    self.failure = "ice"
                    ended.set()
                    return
                dtls.phone = fingerprint
                listener.started = time.monotonic()
            await dtls.start(RTCDtlsParameters([RTCDtlsFingerprint("sha-256", fingerprint)]))
            if dtls.state != "connected":
                if full:
                    self.failure = "identity"
                ended.set()
                return
            await sctp.start(RTCSctpCapabilities(65536), 5000)

        work, quiet = None, False
        try:
            if full:
                advertised = [host]
            else:
                port = await listener.open(self.hosts)
                advertised = self.hosts
            if self.operator and not full:
                try:
                    host, port = await listener.mapped(self.operator, self.active)
                except (OSError, ValueError):
                    self.failure = "mapping"
                    return
                advertised = [host]
            if not self.active():
                return
            digest, = [f.value for f in certificate.getFingerprints() if f.algorithm == "sha-256"]
            if not self.step(READY, self.ticket):
                self.failure = "expired"
                return
            self.emit("code", (full.prefix if full else "") + ".".join((
                "2", "".join(socket.inet_aton(ip).hex() for ip in advertised), str(port),
                (full or listener).user, (full or listener).password,
                base64.urlsafe_b64encode(bytes.fromhex(digest.replace(":", ""))).rstrip(b"=").decode(),
                self.secret)))
            work = asyncio.ensure_future(connect())
            next_check = 0.0
            while self.active() and not ended.is_set():
                phase = self.phase()
                now = time.monotonic()
                if phase == "closed":
                    if not self.failure:
                        self.failure = "expired"
                    break
                if full and (full.transport.state == "failed" or (work.done() and work.exception())):
                    self.failure = "ice"
                    break
                if sctp._advertised_rwnd < 0:
                    # An endless message from a sender that ignores the window.
                    self.failure = "protocol"
                    break
                if phase == "waiting" and listener.started and now - listener.started > HANDSHAKE:
                    self.failure = "silent"
                    break
                if phase == "live":
                    if self.phone_pin and now >= next_check:
                        next_check = now + 1
                        try:
                            current = self.phones.grants(self.phone_pin)
                        except sqlite3.Error:
                            current = 0
                        if not current or current != self.grants:
                            self.failure = "revoked"
                            break
                    silence = 0 if full else now - listener.seen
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
            self.files.close(interrupted=live and self.active() and self.failure in (None, "silent", "ice"))
            if work:
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            with contextlib.suppress(ConnectionError, TimeoutError):
                async with asyncio.timeout(3):
                    # A refusal must arrive before the farewell.
                    while self.channel and not live and self.channel.bufferedAmount:
                        await asyncio.sleep(.01)
                    await sctp.stop()
                    await dtls.stop()
            await listener.close()
            if full:
                await full.transport.stop()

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
            except (ValueError, OSError, RecursionError, ConnectionError, sqlite3.Error):
                self.failure = self.failure or "protocol"
                ended.set()

    def received(self, data, dtls):
        if (not isinstance(data, bytes) or not 9 <= len(data) <= 10 + PART or data[3] not in (3, 4)
                or self.engine.pw_size(data[:8], 8) != len(data) - 8):
            raise ValueError("Invalid frame")
        phase, payload = self.phase(), data[8:]
        if phase == "waiting":
            persistent = self.phones is not None and hmac.compare_digest(
                payload, self.secret.encode() + b".pin")
            enroll = self.phones is not None and hmac.compare_digest(
                payload, self.secret.encode() + b".new")
            if data[3] != 3 or not (persistent or enroll or hmac.compare_digest(payload, self.secret.encode())):
                raise ValueError("Wrong secret")
            if persistent != (self.expected_pin is not None):
                self.failure = "pin"
                raise ValueError("Wrong invitation mode")
            if persistent or enroll:
                self.grants = 0
                self.phone_pin = dtls.phone.replace(":", "").upper()
            if not self.matches():
                self.failure = "pin"
                raise ValueError("Phone not allowed")
            if not self.step(CONSUMED, self.ticket):
                raise ValueError("Too late")
            self.emit("compare", comparison(dtls.phone))
            return
        if phase != "live":
            raise ValueError("Not approved")
        self.used = time.monotonic()
        grant = CHAT if data[3] == 3 else UPLOAD if payload[:1] in (b"O", b"D", b"E", b"C") else DOWNLOAD
        if not self.grants & grant:
            self.failure = "permission"
            raise ValueError("Operation denied")
        if data[3] == 4 and payload[:1] != b"G":
            self.files.receive(payload)
            return
        if data[3] == 4 and not self.phone_pin:
            self.failure = "permission"
            raise ValueError("No guest folder access")
        if len(self.recent) == 20 and self.used - self.recent[0] < 1:
            raise ValueError("Too many messages")
        self.recent.append(self.used)
        if data[3] == 4:
            self.files.receive(payload)
            return
        self.emit("chat", payload.decode())

    def matches(self):
        if self.expected_pin is None:
            return True
        return bool(self.phones and self.phone_pin and
                    hmac.compare_digest(self.phone_pin, self.expected_pin) and
                    self.expected_pin in dict(self.phones.entries()))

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
                elif not self.matches():
                    self.failure = "pin"
                    self.cancel()
                elif self.step(CONFIRMED, self.ticket):
                    if self.phone_pin:
                        if not self.active():
                            self.cancel()
                            return
                        try:
                            if not isinstance(value, tuple) or len(value) != 2:
                                raise ValueError("Missing permission")
                            alias, grants = value
                            if type(grants) is not int or not 1 <= grants <= ALL_GRANTS:
                                raise ValueError("Invalid permission")
                            if self.expected_pin:
                                self.phones.change(self.phone_pin, grants)
                            else:
                                self.phones.remember(self.phone_pin, alias, grants)
                        except (sqlite3.Error, ValueError):
                            self.failure = "save"
                            self.cancel()
                            return
                        self.grants = grants
                    if self.phone_pin and self.grants & UPLOAD:
                        self.files.owner = (self.phones.origin, self.phone_pin)
                    suffix = ":r" if self.files.owner else ""
                    self.say(f"ready:{self.grants}{suffix}" if self.phone_pin else "ready")
                    self.emit("connected", "")
                return
            if phase != "live":
                continue
            if kind == "chat" and self.grants & CHAT:
                self.say(value)
            elif kind == "share" and self.phone_pin and self.grants & DOWNLOAD:
                self.files.publish_share(value)
                self.emit("sharing", value.label if value else "")
            elif kind == "files" and self.grants & DOWNLOAD:
                for path in value:
                    self.files.add(path)
            elif kind == "decide" and self.grants & UPLOAD:
                self.files.decide(value)
            elif kind == "stop":
                self.files.stop()
        if phase == "live":
            self.files.pump()
