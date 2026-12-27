"""Optional WebRTC transport for direct trials. See NAT_TRAVERSAL.md.

Each attempt owns one thread with a private event loop. Peerweft requests keep
using blocking sockets: every request gets a data channel and a socket pair, and
the usual mutual TLS runs inside.
"""

import asyncio
import concurrent.futures
import contextlib
import ctypes as C
import functools
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import weakref
from collections import deque
from importlib import metadata
from pathlib import Path
from dataclasses import dataclass

from mesh import endpoint
from wire import core

STREAMS = 16
CHANNEL, PROTOCOL = "peerweft", "peerweft-stream-1"
ROOM, SENT, CREDIT, RECEIVED, CONSUMED = range(5)
# aioice doubles its retransmission delay up to 32 seconds and then gives up,
# long before a person has carried the answer back. Restarting a check keeps
# packets at most two seconds apart until the attempt itself expires.
RESTART = 4.0
# Home routers may forget an idle UDP mapping after 30 seconds. Until the answer
# arrives, only the offering side's own packets keep its mapped port open.
KEEPALIVE = 10.0
# After a loss, time for the application to notice before its socket is closed.
DRAIN = 3.0


@functools.cache
def unavailable():
    """Reason for the interface, or None when the optional packages are usable."""
    try:
        versions = metadata.version("aiortc"), metadata.version("aioice")
    except metadata.PackageNotFoundError:
        return "Brak dodatku do połączeń bezpośrednich. Instalację opisuje NETWORK.md"
    # Checks and gathering rely on two private methods of this exact release.
    if versions != ("1.18.0", "0.15.1"):
        return "Nieobsługiwana wersja dodatku do połączeń bezpośrednich"
    return None


class NoMedia(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Empty stand-in for PyAV when it is not installed.

    aiortc imports it for audio and video codecs. Data channels never use them,
    and the package adds more than 100 MB of FFmpeg libraries to a bundle.
    """

    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] == "av":
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def exec_module(self, module):
        def missing(name):
            if name.startswith("__"):
                raise AttributeError(name)
            return type(name, (), {})

        module.__getattr__ = missing


@functools.cache
def library():
    """Import aiortc once, on the first attempt."""
    if importlib.util.find_spec("av") is None:
        finder = NoMedia()
        sys.meta_path.append(finder)
        try:
            import aiortc
        finally:
            sys.meta_path.remove(finder)
    else:
        import aiortc
    return aiortc


class Stream:
    """Copy between one data channel and one local socket."""

    def __init__(self, channel, pipe):
        self.channel, self.pipe = channel, pipe
        self.record = C.create_string_buffer(24)
        self.inbox = deque()
        self.ended = self.aborted = False
        self.open, self.credit, self.arrived = (asyncio.Event() for _ in range(3))
        if channel.readyState == "open":
            self.open.set()
        channel.on("open", self.open.set)
        channel.on("message", self.message)
        channel.on("close", self.abort)
        self.task = asyncio.get_running_loop().create_task(self.run())
        # Not a finally block: a task cancelled before its first step runs none.
        self.task.add_done_callback(self.finish)

    def flow(self, op, n=0):
        return core.pw_flow(self.record, len(self.record), op, n)

    def abort(self):
        # A second cancellation would cut the drain short.
        if not self.aborted:
            self.aborted = True
            self.task.cancel()

    def finish(self, _):
        self.pipe.close()
        self.channel.close()

    def message(self, data):
        if isinstance(data, bytes):
            if self.ended or not self.flow(RECEIVED, len(data)):
                return self.abort()
            self.inbox.append(data)
        elif data == "end" and not self.ended:
            self.ended = True
        elif re.fullmatch("[1-9][0-9]{0,6}", data, re.ASCII) and self.flow(CREDIT, int(data)):
            return self.credit.set()
        else:
            return self.abort()
        self.arrived.set()

    async def outbound(self):
        loop = asyncio.get_running_loop()
        await self.open.wait()
        while True:
            while not (room := self.flow(ROOM)):
                self.credit.clear()
                await self.credit.wait()
            data = await loop.sock_recv(self.pipe, room)
            if not data:
                self.channel.send("end")
                return
            self.flow(SENT, len(data))
            self.channel.send(data)

    async def inbound(self):
        loop = asyncio.get_running_loop()
        while True:
            while not self.inbox:
                if self.ended:
                    self.pipe.shutdown(socket.SHUT_WR)
                    return
                self.arrived.clear()
                await self.arrived.wait()
            data = self.inbox.popleft()
            await loop.sock_sendall(self.pipe, data)
            if credit := self.flow(CONSUMED, len(data)):
                self.channel.send(str(credit))

    async def run(self):
        out, back = [asyncio.ensure_future(x()) for x in (self.outbound, self.inbound)]
        try:
            await asyncio.wait((out, back), return_when=asyncio.FIRST_EXCEPTION)
            for done in (out, back):
                if done.done():
                    done.result()
        except (OSError, ValueError, RuntimeError):
            pass
        except Exception as error:
            # aiortc raises its own errors when the channel is already closing.
            if type(error).__module__.partition(".")[0] != "aiortc":
                raise
        finally:
            out.cancel()
            back.cancel()
            # The loop must stop watching the socket before its number is reused.
            await asyncio.gather(out, back, return_exceptions=True)
            await self.drain()

    async def drain(self):
        """Release an application thread that waits for space to write.

        Windows does not wake it when the other end of the pair closes. So signal
        the end, make space until the application closes its side, then close.
        """
        with contextlib.suppress(OSError):
            async with asyncio.timeout(DRAIN):
                self.pipe.shutdown(socket.SHUT_WR)
                while await asyncio.get_running_loop().sock_recv(self.pipe, 65536):
                    pass


class Direct:
    """Negotiator and TrialTransport over one peer connection.

    `accept(self, sock)` runs for each incoming request. `changed(self, state)`
    runs with "connected" at most once and "closed" once, as soon as the transport
    stops working. All use worker threads.
    """

    def __init__(self, accept=lambda _, sock: sock.close(), changed=lambda *_: None, stun=None):
        reason = unavailable()
        if reason:
            raise RuntimeError(reason)
        try:
            library()
        except ImportError as error:
            raise RuntimeError("Dodatek do połączeń bezpośrednich jest niekompletny "
                               f"({error.name})") from None
        self.accept, self.changed, self.stun = accept, changed, stun
        # None without STUN. Otherwise whether the server revealed an address.
        self.mapped = None
        self.closed = threading.Event()
        self.noticed = False
        self.registered = threading.Event()
        self.streams = set()
        self.limit = STREAMS
        self.opened = 0
        self.loop = asyncio.new_event_loop()
        self.stop = asyncio.Event()
        self.ready = asyncio.Event()
        self.connected = asyncio.Event()
        self.pc = None
        self.thread = threading.Thread(target=self._run, name="peerweft-direct", daemon=True)
        self.thread.start()

    # Thread and event loop

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        finally:
            self.closed.set()
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.close()
            self._notice()

    def _notice(self):
        if not self.noticed:
            self.noticed = True
            threading.Thread(target=self.changed, args=(self, "closed"), daemon=True).start()

    async def _main(self):
        rtc = library()
        servers = []
        if self.stun:
            # An empty list matters: aiortc would otherwise contact a public server.
            self.mapped = False
            with contextlib.suppress(OSError):
                async with asyncio.timeout(5):
                    found = await self.loop.getaddrinfo(
                        *self.stun, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                    self.stun = found[0][4]
                    servers = [rtc.RTCIceServer("stun:%s:%d" % self.stun)]
        self.pc = rtc.RTCPeerConnection(rtc.RTCConfiguration(iceServers=servers))
        self.pc.on("connectionstatechange", self._state)
        self.pc.on("datachannel", self._incoming)
        self.ready.set()
        try:
            await self.stop.wait()
        finally:
            self.closed.set()
            self._notice()
            streams = [stream.task for stream in self.streams]
            for stream in list(self.streams):
                stream.abort()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(5):
                    await self.pc.close()
            if streams:
                await asyncio.wait(streams, timeout=DRAIN + 1)

    def _call(self, make, timeout):
        """Run a coroutine on the private loop from a blocking caller."""
        if self.closed.is_set():
            raise ConnectionAbortedError("Połączenie bezpośrednie zamknięte")
        work = make()
        try:
            future = asyncio.run_coroutine_threadsafe(work, self.loop)
        except RuntimeError:
            work.close()
            raise ConnectionAbortedError("Połączenie bezpośrednie zamknięte") from None
        try:
            return future.result(timeout)
        except concurrent.futures.CancelledError:
            raise ConnectionAbortedError("Połączenie bezpośrednie zamknięte") from None
        except TimeoutError:
            future.cancel()
            raise
        except OSError:
            raise
        except Exception as error:
            # Library messages may quote a description. Keep the type only.
            raise ConnectionError(
                f"Nie udało się zestawić połączenia ({type(error).__name__})") from None

    def close(self):
        """Signal only. Safe under any lock and from any thread."""
        self.closed.set()
        with contextlib.suppress(RuntimeError):
            self.loop.call_soon_threadsafe(self.stop.set)

    def _state(self):
        state = self.pc.connectionState
        if state == "connected" and not self.connected.is_set():
            self.connected.set()
            threading.Thread(target=self.changed, args=(self, "connected"), daemon=True).start()
        elif state in ("failed", "closed"):
            self.close()

    # Negotiation

    def create_offer(self):
        return self._call(self._offer, 15)

    def create_answer(self, offer):
        return self._call(lambda: self._answer(offer), 15)

    def apply_answer(self, answer):
        self._call(lambda: self._remote("answer", answer), 15)

    async def _offer(self):
        await self.ready.wait()
        # An offer needs one channel. Requests open their own later.
        self.pc.createDataChannel("peerweft-control")
        self._persist()
        return await self._local(self.pc.createOffer)

    async def _answer(self, offer):
        await self.ready.wait()
        await self._remote("offer", offer)
        self._persist()
        return await self._local(self.pc.createAnswer)

    async def _remote(self, kind, sdp):
        await self.pc.setRemoteDescription(library().RTCSessionDescription(sdp, kind))

    async def _local(self, make):
        await self.pc.setLocalDescription(await make())
        # Leave out addresses that the other side would refuse, such as Teredo
        # or a 33rd virtual adapter, rather than fail the whole invitation.
        local, lines, kept = int(bool(os.getenv("PW_LOOP"))), [], 0
        for line in self.pc.localDescription.sdp.split("\r\n"):
            if line.startswith("a=candidate:"):
                raw = line.encode()
                if kept == 32 or not core.pw_candidate(local, raw, len(raw)):
                    continue
                kept += 1
                if self.stun and " typ srflx " in line:
                    self.mapped = True
            lines.append(line)
        if self.mapped:
            self.loop.create_task(self._keep_mapping())
        return "\r\n".join(lines)

    async def _keep_mapping(self):
        from aioice import stun

        connection = self.pc.sctp.transport.transport._connection
        while not self.connected.is_set():
            await asyncio.sleep(KEEPALIVE)
            for protocol in connection._protocols:
                if ":" not in protocol.local_candidate.host:
                    message = stun.Message(message_method=stun.Method.BINDING,
                                           message_class=stun.Class.REQUEST)
                    with contextlib.suppress(OSError):
                        protocol.send_stun(message, self.stun)

    def _persist(self):
        from aioice.stun import TransactionTimeout

        connection = self.pc.sctp.transport.transport._connection
        original = connection._pair_request

        async def request(pair, message, consent=False):
            while not consent:
                with contextlib.suppress(TransactionTimeout, TimeoutError):
                    return await asyncio.wait_for(original(pair, message), RESTART)
            return await original(pair, message, consent)

        async def close():
            # On Windows asyncio drops queued packets when a UDP socket closes,
            # and never reports the close if one is in flight. The other side
            # would miss the farewell and wait half a minute for a timeout.
            end = self.loop.time() + 1
            while self.loop.time() < end and any(
                    p.transport.get_write_buffer_size() or getattr(p.transport, "_write_fut", None)
                    for p in connection._protocols):
                await asyncio.sleep(.005)
            await finish()

        finish = connection.close
        connection._pair_request = request
        connection.close = close

    # Requests

    def _incoming(self, channel):
        if channel.label == "peerweft-control":
            return
        if (channel.label != CHANNEL or channel.protocol != PROTOCOL or not channel.ordered
                or channel.maxRetransmits is not None or channel.maxPacketLifeTime is not None
                or len(self.streams) >= self.limit):
            channel.close()
            return
        sock = self._adopt(channel)
        threading.Thread(target=self.accept, args=(self, sock), daemon=True).start()

    def _adopt(self, channel):
        sock, pipe = socket.socketpair()
        pipe.setblocking(False)
        stream = Stream(channel, pipe)
        self.streams.add(stream)
        stream.task.add_done_callback(lambda _: self.streams.discard(stream))
        return sock

    async def _open(self):
        await self.connected.wait()
        if len(self.streams) >= self.limit:
            raise ConnectionRefusedError("Zbyt wiele równoczesnych żądań")
        sctp = self.pc.sctp
        while (parity := sctp._data_channel_id) is None:
            await asyncio.sleep(.01)
        # aiortc reuses the lowest free number at once. If the other side has not
        # finished closing the old channel, it silently ignores the new one.
        # Count upwards instead. A number returns after about 32,000 requests.
        while True:
            self.opened += 1
            number = parity + 2 * (self.opened % 32000)
            if number > 1 and number not in sctp._data_channels:
                break
        return self._adopt(self.pc.createDataChannel(CHANNEL, protocol=PROTOCOL, id=number))

    def open_stream(self):
        return self._call(self._open, 10)

    # Evidence

    def path(self):
        """Candidate types of the pair in use, as reported by the library."""
        return self._call(self._path, 5)

    async def _path(self):
        if not self.connected.is_set():
            return None
        # RTCPeerConnection.getStats covers media only in this release.
        stats = self.pc.sctp.transport._get_stats()
        for item in stats.values():
            chosen = stats.get(getattr(item, "selectedCandidatePairId", None))
            if chosen:
                return (stats[chosen.localCandidateId].candidateType,
                        stats[chosen.remoteCandidateId].candidateType)
        return None


@dataclass
class TrialReport:
    """Only store facts for the current attempt, never raw network data."""
    started: float
    stun: bool
    elapsed: int | None = None
    verified: bool = False
    pair: tuple = ()
    sent: int | None = None
    received: int | None = None

    def finish(self):
        if self.elapsed is None:
            self.elapsed = round((time.monotonic() - self.started) * 1000)

    def preview(self, state):
        build = "source"
        with contextlib.suppress(OSError, UnicodeError):
            commit = Path(__file__).with_name("BUILD_ID").read_text().strip()
            if re.fullmatch("[0-9a-f]{40}", commit):
                build = commit[:12]
        kinds = {"host", "srflx", "prflx", "relay"}
        pair = [k if k in kinds else "?" for k in self.pair]
        return dict(build=build, os=sys.platform, stun=self.stun, ping=self.verified,
                    local=pair[0] if len(pair) == 2 else "?",
                    remote=pair[1] if len(pair) == 2 else "?",
                    elapsed_ms=self.elapsed, sent_bytes=self.sent,
                    received_bytes=self.received, outcome=state)


class Links:
    """Direct attempts of one node, from invitation files to a live route.

    Ordinary paths stay in use while the users exchange files. The trial takes
    over only when a connection exists. If that connection then breaks, ordinary
    paths stay off until `stop`, so a failure is never hidden by a fallback.
    """

    ENDED = {"offer": "no_answer", "answer": "no_route", "connect": "no_route",
             "live": "disconnected"}

    def __init__(self, node):
        self.node = node
        self.transports, self.stages, self.outcomes, self.paths = {}, {}, {}, {}
        self.reports = {}
        self.running = weakref.WeakSet()
        self.config = node.path / "direct.json"
        self.stun = None
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):
            self.stun = endpoint(json.loads(self.config.read_text())["stun"])

    def use_stun(self, value):
        """Remember an operator chosen by the user. Empty text turns STUN off."""
        value = value.strip()
        if value and ":" not in value:
            value += ":3478"
        selected = endpoint(value) if value else None
        temporary = self.config.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps({"stun": value}))
            temporary.replace(self.config)
        except OSError:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
        self.stun = selected

    def _start(self, key, stage, exchange):
        operator = self.stun
        report = TrialReport(time.monotonic(), operator is not None)
        transport = Direct(self._accept, lambda t, state: self._changed(key, t, state), operator)
        self.running.add(transport)
        text = exchange(transport)
        with self.node.lock:
            if transport.closed.is_set():
                raise ConnectionAbortedError("Anulowano próbę połączenia")
            self.transports[key] = transport
            self.reports[key] = report
            self.stages[key] = stage
            self.outcomes.pop(key, None)
        return text

    def offer(self, key):
        return self._start(key, "offer", lambda t: self.node.invitations.offer(key, t))

    def answer(self, key, text):
        return self._start(key, "answer", lambda t: self.node.invitations.answer(key, text, t))

    def accept(self, key, text):
        self.node.invitations.accept(key, text)
        with self.node.lock:
            if self.stages.get(key) == "offer":
                self.stages[key] = "connect"

    def stop(self, key):
        """End the attempt and return to ordinary paths."""
        n = self.node
        with n.lock:
            transport = self.transports.pop(key, None)
            for known in (self.stages, self.outcomes, self.paths, self.reports):
                known.pop(key, None)
            n.invitations.cancel(key)
            n.mesh.end_trial(key)
            if transport:
                transport.close()

    def close(self):
        """Wait briefly for the private threads. Call without the node lock."""
        end = time.monotonic() + 3
        for transport in list(self.running):
            transport.close()
            transport.thread.join(max(0, end - time.monotonic()))

    def record_file(self, key, peer, size, *, sent):
        n = self.node
        with n.lock:
            if (n.peers.get(key) is peer and self.stages.get(key) == "live"
                    and n.mesh.trials.get(key) is self.transports.get(key)):
                report = self.reports[key]
                if sent:
                    report.sent = size
                else:
                    report.received = size

    def summary(self, key):
        with self.node.lock:
            state = self.status(key)
            report = self.reports.get(key)
            return report.preview(state) if report else None

    def unmapped(self, key):
        """True if the chosen STUN server gave this attempt no public address."""
        transport = self.transports.get(key)
        return bool(transport and transport.mapped is False)

    def status(self, key):
        """A stable code for the interface. Empty without any attempt."""
        n = self.node
        with n.lock:
            phase = n.invitations.phase(key)
            if phase == "checking" and self.stages.get(key) == "answer":
                return "answered"
            if phase not in ("idle", "closed"):
                return phase
            # A closing transport reports its outcome a moment later.
            active = key in self.transports or key in n.mesh.trials
            return self.outcomes.get(key, "ended" if active else "")

    def _accept(self, transport, sock):
        # The other computer may finish connecting first and send a request early.
        transport.registered.wait(5)
        for key, current in list(self.transports.items()):
            if current is transport:
                return self.node.mesh.accept_trial(key, transport, sock)
        sock.close()

    def _changed(self, key, transport, state):
        if state == "connected":
            reason = self._authenticate(key, transport)
            if reason is None:
                return
            with self.node.lock:
                if self.transports.get(key) is transport:
                    self.outcomes[key] = reason
            transport.close()
            return
        n = self.node
        with n.lock:
            if self.transports.get(key) is not transport:
                return
            self.reports[key].finish()
            del self.transports[key]
            stage = self.stages.pop(key)
            self.paths.pop(key, None)
            self.outcomes.setdefault(key, "paused" if n.paused else self.ENDED[stage])
            attempt = n.invitations.attempts.get(key)
            if attempt and attempt.transport is transport:
                n.invitations.cancel(key)
            if n.mesh.trials.get(key) is transport:
                n.mesh.cancel(key)
            # Ordinary paths are off now, so a user with a closed window must learn of it.
            if stage == "live" and not n.paused and key in n.peers:
                n.log(n.peers[key]["name"], "Połączenie bezpośrednie przerwane")

    def _authenticate(self, key, transport):
        """Register the route, then prove it with a ping. Return a failure code."""
        n = self.node
        with n.lock:
            if self.transports.get(key) is not transport or n.invitations.phase(key) != "checking":
                return "no_route"
            try:
                n.mesh.begin_trial(key, transport)
            except ConnectionAbortedError:
                return "paused"
        transport.registered.set()
        for delay in (0.1, 0.3, 1, 2, 4):
            try:
                n.ping(key)
                path = transport.path()
            except ssl.SSLCertVerificationError:
                return "identity"
            except (OSError, ValueError, EOFError, KeyError):
                if transport.closed.wait(delay):
                    return "no_route"
                continue
            with n.lock:
                if n.mesh.trials.get(key) is not transport or not n.invitations.confirm(key, transport):
                    return "no_route"
                self.stages[key] = "live"
                self.paths[key] = path
                report = self.reports[key]
                report.finish()
                report.verified = True
                report.pair = path or ()
                name = n.peers[key]["name"]
            n.log(name, "Połączono bezpośrednio")
            return None
        return "no_route"
