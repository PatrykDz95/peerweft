"""Opt-in Peerweft overlay. Relays only handle opaque inner TLS records."""

import contextlib
import ipaddress
import re
import secrets
import select
import socket
import ssl
import threading
import time
from collections import OrderedDict
from typing import NamedTuple, Protocol

from renewal import owner
from wire import recv, send


def endpoint(value):
    host, sep, port = value.strip().rpartition(":")
    host = host.lower()
    if not sep or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ValueError("Wpisz adres i port, np. host.example.org:443")
    if host.endswith(".peerweft.home.arpa") or host == "peerweft.home.arpa":
        raise ValueError("Prywatna nazwa nie może być adresem internetowym")
    if len(host) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
        for part in host.split(".")
    ):
        raise ValueError("Nieprawidłowy adres")
    if re.fullmatch(r"[0-9.]+", host):
        ipaddress.IPv4Address(host)
    return host, int(port)


def worker(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def shown_by(key, peer, s):
    """Is this paired device at the other end of the TLS session?"""
    return owner({key: peer}, s.getpeercert(True)) == key


def bridge(a, b, allowed):
    """Single owner per SSL socket. Bound idle time and apply backpressure."""
    with a, b:
        a.settimeout(8)
        b.settimeout(8)
        last = time.monotonic()
        try:
            while allowed() and time.monotonic() - last < 110:
                pending = [s for s in (a, b) if isinstance(s, ssl.SSLSocket) and s.pending()]
                ready = pending or select.select([a, b], [], [], 0.5)[0]
                for src in ready:
                    data = src.recv(65536)
                    if not data or not allowed():
                        return
                    (b if src is a else a).sendall(data)
                    last = time.monotonic()
        except (OSError, ValueError):
            return


class Route(NamedTuple):
    hop: str | None
    ip: str | None
    stamp: float
    kind: str


class TrialTransport(Protocol):
    """Single-use session. close must signal shutdown without waiting on Node."""
    def open_stream(self) -> socket.socket: ...
    def close(self) -> None: ...


class Mesh:
    def __init__(self, node):
        self.node = node
        self.waiting = {}
        self.workers = set()
        self.idle = {}
        self.routes = {}
        # Missing means normal routing. None means cancelled, still direct-only.
        self.trials: dict[str, TrialTransport | None] = {}
        self.requests = OrderedDict()
        self.limit = threading.BoundedSemaphore(6)

    def enabled(self, key):
        return key not in self.trials and bool(self.node.peers.get(key, {}).get("mesh"))

    def _reset_path(self, key):
        n = self.node
        # Invalidate outstanding TCP dials and probes for this peer.
        n.peers[key] = n.peers[key].copy()
        n.up.pop(key, None)
        n.probes.pop(key, None)
        self.routes.pop(key, None)

    def begin_trial(self, key, transport: TrialTransport):
        with self.node.lock:
            if self.node.paused or self.node.closed.is_set():
                raise ConnectionAbortedError()
            self._reset_path(key)
            self.cancel(key)
            self.trials[key] = transport

    def end_trial(self, key):
        with self.node.lock:
            if key in self.trials:
                self._reset_path(key)
                self.cancel(key)
                del self.trials[key]

    def accept_trial(self, key, transport, raw):
        """Take ownership of an incoming stream from a registered session."""
        n = self.node
        with n.lock:
            gen = n._transition(0)
            if (not gen or n.closed.is_set() or key not in n.peers
                    or transport is None or self.trials.get(key) is not transport
                    or not n.gate.acquire(False)):
                raw.close()
                return
            worker(n.handle, raw, "ice", False, gen, key, transport)

    def configure(self, key, *, address="", mesh=False, reverse=False, relay=False):
        target = endpoint(address) if address else None
        if reverse and not mesh or relay and not mesh:
            raise ValueError("Najpierw włącz mesh dla urządzenia")
        with self.node.lock:
            peer = self.node.peers[key]
            self.node.peers[key] = dict(peer, endpoint=target, mesh=mesh,
                                         reverse=reverse, relay=relay)
            self.node.save()
            self.cancel(key)
            self.routes.clear()
        self.maintain()

    def cancel(self, key=None):
        with self.node.lock:
            for uid, transport in self.trials.copy().items():
                if transport is not None and (key is None or uid == key):
                    self.trials[uid] = None
                    self.routes.pop(uid, None)
                    self.node.up.pop(uid, None)
                    transport.close()
            for uid, sock in self.idle.copy().items():
                if key is None or uid == key:
                    with contextlib.suppress(OSError):
                        sock.shutdown(socket.SHUT_RDWR)

    def maintain(self):
        n = self.node
        with n.lock:
            if n.paused or n.closed.is_set():
                return
            for key, peer in n.peers.items():
                if peer.get("reverse") and key not in self.workers and self.enabled(key):
                    self.workers.add(key)
                    worker(self._standby, key, peer, n._transition(0))

    def _standby(self, key, peer, gen):
        n = self.node
        delay = 1
        try:
            while n.active(gen) and n.peers.get(key) is peer:
                try:
                    started = time.monotonic()
                    with contextlib.ExitStack() as stack:
                        s = stack.enter_context(self.direct(key))
                        with n.lock:
                            if not n.active(gen) or n.peers.get(key) is not peer:
                                return
                            self.idle[key] = s
                        try:
                            send(s, 2, {"op": "standby"})
                            s.settimeout(35)
                            recv(s, 4, "standby")
                            request = recv(s, 1)
                        except EOFError:
                            if time.monotonic() - started >= 20:
                                delay = 1
                                continue
                            raise
                        finally:
                            with n.lock:
                                self.idle.pop(key, None)
                        if request.get("op") != "tunnel" or not n.active(gen) or n.peers.get(key) is not peer:
                            return
                        delay = 1
                        if not n.gate.acquire(False):
                            return
                        # Hand off the socket and immediately open the next slot.
                        stack.pop_all()
                        worker(self._incoming, key, s, request, gen)
                        continue
                except (KeyError, ValueError, OSError, EOFError):
                    if n.closed.wait(delay):
                        return
                    delay = min(delay * 2, 15)
        finally:
            with n.lock:
                self.workers.discard(key)

    def _incoming(self, key, s, msg, gen):
        try:
            with s:
                self.serve(key, msg, s, gen)
        except (KeyError, ValueError, OSError, EOFError):
            pass
        finally:
            self.node.gate.release()

    def direct(self, key):
        n = self.node
        p = n.peers[key]
        addresses = [p.get("endpoint"), (p["ip"], p["port"])]
        near = n.near.get(key)
        if near:
            addresses.insert(0, near[1:])
        last = None
        for address in dict.fromkeys(tuple(x) for x in addresses if x):
            if n.paused or key in self.trials or n.peers.get(key) is not p:
                raise ConnectionAbortedError()
            try:
                with socket.create_connection(address, timeout=3) as raw:
                    s = n.context_for(p).wrap_socket(raw)
                try:
                    if not shown_by(key, p, s) or n.peers.get(key) is not p:
                        raise ConnectionAbortedError("Niezgodny certyfikat")
                    s.settimeout(100)
                    s.peer_ip = s.getpeername()[0]
                    n.recognize(s.peer_ip)
                    if near and address == tuple(near[1:]):
                        self._remember(key, p, address)
                    return s
                except Exception:
                    s.close()
                    raise
            except OSError as exc:
                last = exc
        raise last or ConnectionError()

    def _remember(self, key, peer, address):
        """Keep a discovered address that the certificate has just confirmed."""
        n = self.node
        with n.lock:
            if n.peers.get(key) is peer and (peer["ip"], peer["port"]) != address:
                peer["ip"], peer["port"] = address
                n.save()

    def _park(self, key, s, gen):
        n = self.node
        peer = n.peers[key]
        taken = threading.Event()
        done = threading.Event()
        with n.lock:
            if key in self.waiting:
                raise ConnectionRefusedError()
            self.waiting[key] = (s, taken, done)
        try:
            end = time.monotonic() + 25
            while not taken.wait(0.25):
                if (not n.active(gen) or n.peers.get(key) is not peer
                        or time.monotonic() > end or select.select([s], [], [], 0)[0]):
                    break
        finally:
            with n.lock:
                if not taken.is_set():
                    self.waiting.pop(key, None)
        if taken.is_set():
            done.wait()

    @contextlib.contextmanager
    def _link(self, key):
        with self.node.lock:
            slot = self.waiting.pop(key, None)
            if slot:
                s, taken, done = slot
                taken.set()
        if slot:
            try:
                send(s, 6, {"ok": True})
                yield s
            finally:
                done.set()
        else:
            with self.direct(key) as s:
                yield s

    @contextlib.contextmanager
    def _route(self, msg):
        n = self.node
        target, path = msg["target"], msg["visited"]
        if len(path) > 5:
            raise ConnectionError("Mesh hop limit")
        keys = [k for k in n.peers.copy() if self.enabled(k) and k not in path]
        # The origin already tried the target. An inbound standby slot is
        # still useful when the target cannot accept new TCP connections.
        if len(path) == 1 and target not in self.waiting and target in keys:
            keys.remove(target)
        keys.sort(key=lambda k: (k != target, k not in self.waiting))
        for key in keys:
            if n.paused:
                break
            peer = n.peers.get(key)
            if not peer or not peer.get("mesh"):
                continue
            with contextlib.ExitStack() as stack:
                try:
                    link = stack.enter_context(self._link(key))
                    link.settimeout(4 + 6 * (5 - len(path)))
                    send(link, 2, msg)
                    recv(link, 4, "tunnel")
                except (KeyError, ValueError, OSError, EOFError):
                    continue
                # Never replay a request once application bytes have been sent.
                yield key, link, peer
                return
        raise ConnectionError("Brak trasy mesh")

    def serve(self, key, msg, s, gen):
        n = self.node
        peer = n.peers[key]
        if not self.enabled(key) or not n.active(gen):
            raise ConnectionRefusedError()
        if msg["op"] == "standby":
            return self._park(key, s, gen)
        path, target = msg["visited"], msg["target"]
        if path[-1] != key or n.uid in path or not self.limit.acquire(False):
            raise ConnectionRefusedError()
        try:
            with n.lock:
                if msg["rid"] in self.requests:
                    raise ConnectionRefusedError()
                self.requests[msg["rid"]] = None
                if len(self.requests) > 1024:
                    self.requests.popitem(last=False)

            def allowed():
                return n.active(gen) and n.peers.get(key) is peer

            if target == n.uid:
                if path[0] not in n.peers or not self.enabled(path[0]) or not allowed():
                    raise ConnectionRefusedError()
                if not n.gate.acquire(False):
                    raise ConnectionRefusedError()
                local, pipe = socket.socketpair()
                worker(n.handle, local, "mesh", False, gen, path[0])
                source = n.peers.get(path[0])
                with pipe:
                    send(s, 6, {"ok": True})
                    bridge(pipe, s, lambda: allowed() and source is not None
                           and n.peers.get(path[0]) is source)
                return
            if not peer.get("relay") or not allowed():
                raise ConnectionRefusedError()
            onward = dict(msg, visited=path + [n.uid])
            with self._route(onward) as (hop, link, dest):
                send(s, 6, {"ok": True})
                bridge(s, link, lambda: allowed() and n.peers.get(hop) is dest)
        finally:
            self.limit.release()

    @contextlib.contextmanager
    def connect(self, key):
        n = self.node
        gen = n._transition(0)
        with n.lock:
            peer = n.peers[key]
            trial = key in self.trials
            transport = self.trials.get(key)
        if trial:
            if transport is None:
                raise ConnectionAbortedError()
            with contextlib.ExitStack() as stack:
                try:
                    raw = stack.enter_context(transport.open_stream())
                    raw.settimeout(10)
                    s = stack.enter_context(n.context_for(peer).wrap_socket(raw))
                    with n.lock:
                        if (not n.active(gen) or n.peers.get(key) is not peer
                                or self.trials.get(key) is not transport
                                or not shown_by(key, peer, s)):
                            raise ConnectionAbortedError()
                        s.settimeout(100)
                        self.routes[key] = Route(None, None, time.monotonic(), "ice")
                    yield s
                except Exception:
                    with n.lock:
                        if self.trials.get(key) is transport:
                            self.routes.pop(key, None)
                            n.up.pop(key, None)
                    raise
            return
        try:
            direct = self.direct(key)
        except OSError:
            self.routes.pop(key, None)
            if not self.enabled(key) or not n.active(gen):
                raise
        else:
            with direct:
                with n.lock:
                    if not n.active(gen) or n.peers.get(key) is not peer:
                        raise ConnectionAbortedError()
                    self.routes[key] = Route(None, direct.peer_ip, time.monotonic(), "tcp")
                yield direct
            return
        msg = dict(op="tunnel", rid=secrets.token_hex(16), target=key, visited=[n.uid])
        with self._route(msg) as (hop, link, dest):
            def allowed():
                return (n.active(gen) and n.peers.get(hop) is dest
                        and n.peers.get(key) is peer)

            local, pipe = socket.socketpair()
            worker(bridge, pipe, link, allowed)
            with local:
                local.settimeout(10)
                with n.context_for(peer).wrap_socket(local) as s:
                    if not shown_by(key, peer, s) or not allowed():
                        raise ConnectionAbortedError("Niezgodny certyfikat")
                    with n.lock:
                        if not allowed():
                            raise ConnectionAbortedError()
                        self.routes[key] = Route(hop, None, time.monotonic(), "relay")
                    s.settimeout(100)
                    yield s
