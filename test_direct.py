"""Peerweft requests over real WebRTC connections, on loopback only."""
import contextlib
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from collections import deque
from pathlib import Path
from unittest.mock import patch

import direct
from invitation import Refused
from node import Node
from wire import context, identity, send


def wait(predicate, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("Timeout")


class Loopback(unittest.TestCase):
    def setUp(self):
        reason = direct.unavailable()
        if reason:
            self.skipTest("install requirements-ice.txt")
        self.enterContext(patch.dict(os.environ, PW_LOOP="1"))
        self.enterContext(patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]))
        self.addCleanup(self.no_threads)

    def no_threads(self):
        wait(lambda: not any(t.name == "peerweft-direct" for t in threading.enumerate()))


class Transport(Loopback):
    def connect(self, accept=lambda _, sock: sock.close()):
        events = []
        a = direct.Direct(changed=lambda _, state: events.append(("a", state)))
        self.addCleanup(a.close)
        b = direct.Direct(accept, lambda _, state: events.append(("b", state)))
        self.addCleanup(b.close)
        a.apply_answer(b.create_answer(a.create_offer()))
        wait(lambda: a.connected.is_set() and b.connected.is_set())
        return a, b, events

    def accepted(self):
        queue = []
        a, b, _ = self.connect(lambda _, sock: queue.append(sock))
        left = a.open_stream()
        left.sendall(b"x")
        wait(lambda: queue)
        right = queue.pop()
        for s in (left, right):
            self.addCleanup(s.close)
            s.settimeout(10)
        self.assertEqual(right.recv(1), b"x")
        return a, b, left, right

    def test_late_answer_behind_a_filter(self):
        """The offering side receives nothing until its user imports the answer."""
        # Ten times faster than real life. Stock aioice stops after 63 seconds
        # and leaves gaps of up to 32 seconds before that.
        self.enterContext(patch("aioice.stun.RETRY_RTO", .05))
        self.enterContext(patch.object(direct, "RESTART", .4))
        a, b = direct.Direct(), direct.Direct()
        for t in (a, b):
            self.addCleanup(t.close)
        offer = a.create_offer()
        blocked = threading.Event()
        blocked.set()
        dropped = []
        for protocol in a.pc.sctp.transport.transport._connection._protocols:
            deliver = protocol.datagram_received

            def receive(data, address, deliver=deliver):
                dropped.append(1) if blocked.is_set() else deliver(data, address)

            protocol.datagram_received = receive
        answer = b.create_answer(offer)
        time.sleep(7)
        self.assertGreater(len(dropped), 20)
        blocked.clear()
        started = time.monotonic()
        a.apply_answer(answer)
        wait(lambda: a.connected.is_set() and b.connected.is_set(), 5)
        self.assertLess(time.monotonic() - started, 2)

    def test_echo_and_half_close(self):
        a, b, left, right = self.accepted()
        data = os.urandom(300001)
        worker = threading.Thread(target=left.sendall, args=(data,))
        worker.start()
        received = bytearray()
        while len(received) < len(data):
            received += right.recv(7001)
        worker.join()
        self.assertEqual(received, data)
        left.shutdown(socket.SHUT_WR)
        self.assertEqual(right.recv(1), b"")
        right.sendall(b"late reply")
        right.close()
        self.assertEqual(left.recv(100), b"late reply")
        self.assertEqual(left.recv(1), b"")
        left.close()
        wait(lambda: not a.streams and not b.streams)

    def test_slow_receiver_stops_the_sender(self):
        a, b, left, right = self.accepted()
        sent = [0]

        def produce():
            block = b"z" * 65536
            while sent[0] < 16 << 20:
                try:
                    left.sendall(block)
                except OSError:
                    return
                sent[0] += len(block)

        left.settimeout(3)
        worker = threading.Thread(target=produce)
        worker.start()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        stream = next(iter(b.streams))
        self.assertLessEqual(sum(map(len, stream.inbox)), 512 * 1024)
        # Window plus the two operating system socket buffers.
        self.assertLess(sent[0], 4 << 20)

    def test_farewell_is_sent_before_the_socket_closes(self):
        """asyncio on Windows drops queued packets when a UDP transport closes."""
        class Windows:
            def __init__(self, inner, loop):
                self.inner, self.loop = inner, loop
                self.queue, self._write_fut, self.closing = deque(), None, False

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def get_write_buffer_size(self):
                return sum(len(data) for data, _ in self.queue)

            def sendto(self, data, address=None):
                if not self.closing:
                    self.queue.append((data, address))
                    if self._write_fut is None:
                        self.write()

            def write(self, _=None):
                if self.closing:
                    return
                self._write_fut = None
                if self.queue:
                    self.inner.sendto(*self.queue.popleft())
                    self._write_fut = self.loop.create_future()
                    self._write_fut.add_done_callback(self.write)
                    self.loop.call_later(.001, self._write_fut.set_result, None)

            def close(self):
                self.closing = True
                if not self.queue and self._write_fut is None:
                    self.inner.close()

        a, b, left, right = self.accepted()

        def install():
            for protocol in b.pc.sctp.transport.transport._connection._protocols:
                protocol.transport = Windows(protocol.transport, b.loop)

        b.loop.call_soon_threadsafe(install)
        left.settimeout(5)

        def produce():
            with contextlib.suppress(OSError):
                while True:
                    left.sendall(b"z" * 65536)

        def consume():
            with contextlib.suppress(OSError):
                while right.recv(65536):
                    pass
            right.close()

        workers = [threading.Thread(target=x) for x in (produce, consume)]
        for w in workers:
            w.start()
        time.sleep(1)
        started = time.monotonic()
        b.close()
        wait(a.closed.is_set, 3)
        b.thread.join(4)
        self.assertFalse(b.thread.is_alive())
        self.assertLess(time.monotonic() - started, 4)
        for w in workers:
            w.join(10)

    def test_loss_releases_a_blocked_writer(self):
        """Without help from the operating system, as on Windows."""
        # The hard close at the end would wake the writer on Linux and macOS.
        self.enterContext(patch.object(direct, "DRAIN", 30))
        a, b, left, right = self.accepted()
        progress = [0]

        def produce():
            left.settimeout(20)
            while True:
                left.sendall(b"z" * 65536)
                progress[0] += 1
                left.setblocking(False)
                try:
                    if left.recv(1) == b"":
                        return left.close()
                except BlockingIOError:
                    left.settimeout(20)

        worker = threading.Thread(target=produce)
        worker.start()
        wait(lambda: progress[0] > 4)
        # Blocked: nobody reads on the other side.
        while True:
            before = progress[0]
            time.sleep(.5)
            if progress[0] == before:
                break
        right.close()
        b.close()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        a.thread.join(5)
        self.assertFalse(a.thread.is_alive())

    def test_abrupt_loss_reaches_both_sockets(self):
        a, b, left, right = self.accepted()
        b.close()
        for s in (left, right):
            self.assertEqual(s.recv(1), b"")
        wait(lambda: a.closed.is_set())
        with self.assertRaises(ConnectionAbortedError):
            a.open_stream()

    def test_abort_before_the_first_step(self):
        a, b, _ = self.connect()

        async def abort():
            sock = await a._open()
            next(iter(a.streams)).abort()
            return sock

        with a._call(abort, 5) as sock:
            sock.settimeout(5)
            self.assertEqual(sock.recv(1), b"")
        wait(lambda: not a.streams and not b.streams)

    def test_stream_limit(self):
        queue = []
        a, b, _ = self.connect(lambda _, sock: queue.append(sock))
        mine = [a.open_stream() for _ in range(direct.STREAMS)]
        for s in mine:
            self.addCleanup(s.close)
        wait(lambda: len(queue) == direct.STREAMS)
        for s in queue:
            self.addCleanup(s.close)
        with self.assertRaises(ConnectionRefusedError):
            a.open_stream()
        # A peer that ignores its own limit is refused by the other side.
        a.limit = 99
        extra = a.open_stream()
        self.addCleanup(extra.close)
        extra.settimeout(5)
        self.assertEqual(extra.recv(1), b"")
        self.assertEqual(len(queue), direct.STREAMS)

    def test_channel_numbers_are_not_reused(self):
        """A reused number is ignored if the other side is still closing it."""
        a, b, _ = self.connect()
        seen = []
        for t in (a, b) * 3:
            with t.open_stream():
                seen += [s.channel.id for s in t.streams]
            wait(lambda: not a.streams and not b.streams)
        self.assertEqual(len(set(seen)), 6)
        self.assertEqual({n % 2 for n in seen[::2]} & {n % 2 for n in seen[1::2]}, set())
        a.opened = 31999
        with a.open_stream() as sock:
            sock.settimeout(5)
            self.assertEqual(sock.recv(1), b"")

    def test_unexpected_channels_and_messages(self):
        queue = []
        a, b, _ = self.connect(lambda _, sock: queue.append(sock))

        async def odd():
            return [a.pc.createDataChannel("other"),
                    a.pc.createDataChannel(direct.CHANNEL, protocol="v9"),
                    a.pc.createDataChannel(direct.CHANNEL, protocol=direct.PROTOCOL, ordered=False),
                    a.pc.createDataChannel(direct.CHANNEL, protocol=direct.PROTOCOL, maxRetransmits=1)]

        channels = a._call(odd, 5)
        wait(lambda: all(c.readyState == "closed" for c in channels))
        self.assertFalse(queue)
        for bad in ("0", "1", "-1", "reset", "9" * 30, b"q" * 16385):
            with self.subTest(bad[:5]):
                sock = a.open_stream()
                wait(lambda: queue)
                right = queue.pop()
                stream = next(iter(a.streams))
                wait(lambda: stream.channel.readyState == "open")
                a.loop.call_soon_threadsafe(stream.channel.send, bad)
                right.settimeout(5)
                self.assertEqual(right.recv(1), b"")
                sock.close()
                right.close()
                wait(lambda: not a.streams and not b.streams)

    def stun(self, reply):
        """A local server. No test contacts an external one."""
        from aioice import stun

        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", 0))
        seen = []

        def serve():
            while True:
                try:
                    data, source = server.recvfrom(2048)
                except OSError:
                    return
                if not data:
                    return
                seen.append(source)
                if reply:
                    answer = stun.Message(message_method=stun.Method.BINDING,
                                          message_class=stun.Class.RESPONSE,
                                          transaction_id=stun.parse_message(data).transaction_id)
                    answer.attributes["XOR-MAPPED-ADDRESS"] = reply
                    server.sendto(bytes(answer), source)

        threading.Thread(target=serve, daemon=True).start()
        address = server.getsockname()

        def stop():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto(b"", address)
            server.close()

        self.addCleanup(stop)
        return address, seen

    def test_mapped_address_and_keepalive(self):
        self.enterContext(patch.object(direct, "KEEPALIVE", .2))
        address, seen = self.stun(("203.0.113.7", 4444))
        a = direct.Direct(stun=address)
        self.addCleanup(a.close)
        offer = a.create_offer()
        self.assertIs(a.mapped, True)
        self.assertRegex(offer, r"203\.0\.113\.7 4444 typ srflx raddr 127\.0\.0\.1 rport \d+\r")
        wait(lambda: len(seen) >= 4)
        self.assertEqual(len(set(seen)), 1)
        b = direct.Direct()
        self.addCleanup(b.close)
        a.apply_answer(b.create_answer(offer))
        wait(lambda: a.connected.is_set() and b.connected.is_set())
        self.assertIsNone(b.mapped)
        self.assertEqual(a.path(), ("host", "host"))
        time.sleep(.3)
        count = len(seen)
        time.sleep(.5)
        self.assertEqual(len(seen), count)

    def test_silent_or_unknown_server_is_bounded(self):
        address, seen = self.stun(None)
        with patch("asyncio.base_events.socket.getaddrinfo", side_effect=socket.gaierror):
            servers = [address, ("stun.invalid", 3478)]
            for server in servers:
                with self.subTest(server):
                    started = time.monotonic()
                    t = direct.Direct(stun=server)
                    self.addCleanup(t.close)
                    self.assertNotIn("srflx", t.create_offer())
                    self.assertLess(time.monotonic() - started, 7)
                    self.assertIs(t.mapped, False)

    def test_no_server_means_no_request(self):
        """aiortc contacts a public server when it is given no configuration."""
        with patch("aioice.ice.server_reflexive_candidate") as query:
            t = direct.Direct()
            self.addCleanup(t.close)
            t.create_offer()
            query.assert_not_called()

    def test_close_is_prompt_and_final(self):
        t = direct.Direct()
        t.create_offer()
        started = time.monotonic()
        t.close()
        t.close()
        self.assertLess(time.monotonic() - started, .1)
        for action in (t.create_offer, t.open_stream, t.path,
                       lambda: t.apply_answer("x"), lambda: t.create_answer("x")):
            with self.assertRaises(ConnectionAbortedError):
                action()
        t.thread.join(5)
        self.assertFalse(t.thread.is_alive())

    def test_unreviewed_transport_versions_are_rejected(self):
        for versions in (("9.0", "0.15.1"), ("1.18.0", "9.0")):
            with patch.object(direct.metadata, "version", side_effect=versions):
                self.assertIn("Nieobsługiwana", direct.unavailable.__wrapped__())

    def test_incomplete_installation_is_reported(self):
        with patch.object(direct, "library", side_effect=ImportError(name="OpenSSL")):
            with self.assertRaisesRegex(RuntimeError, "OpenSSL"):
                direct.Direct()

    def test_works_without_the_media_package(self):
        """Hide PyAV in a fresh interpreter, even where it is installed."""
        code = (
            "import importlib.util as u, sys\n"
            "find = u.find_spec\n"
            "u.find_spec = lambda name, *a: None if name == 'av' else find(name, *a)\n"
            "class Hide:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        import direct\n"
            "        return direct.NoMedia().find_spec(name)\n"
            "import direct\n"
            "sys.meta_path.insert(0, Hide())\n"
            "import test_direct, unittest\n"
            "name = 'Traffic.test_every_request_type_in_both_directions'\n"
            "suite = unittest.defaultTestLoader.loadTestsFromName(name, test_direct)\n"
            "ok = unittest.TextTestRunner().run(suite).wasSuccessful()\n"
            "assert not hasattr(sys.modules['av'], '__file__')\n"
            "sys.exit(not ok)\n"
        )
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              cwd=Path(__file__).parent, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

    def test_library_errors_carry_no_description(self):
        t = direct.Direct()
        self.addCleanup(t.close)
        with self.assertRaises(ConnectionError) as caught:
            t.create_answer("v=0\r\nsecret")
        self.assertNotIn("secret", str(caught.exception))


class Traffic(Loopback):
    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a, self.b = [Node(self.root / x, x, lambda _: True, "127.0.0.1", False)
                          for x in ("A", "B")]
        for n in (self.a, self.b):
            self.addCleanup(n.close)
        self.b.toggle_invitation()
        self.a.pair("127.0.0.1", self.b.pairport)
        wait(lambda: self.a.uid in self.b.peers)

    def exchange(self):
        offer = self.a.direct.offer(self.b.uid)
        self.assertEqual(self.a.direct.status(self.b.uid), "waiting")
        answer = self.b.direct.answer(self.a.uid, offer)
        self.assertEqual(self.b.direct.status(self.a.uid), "answered")
        self.a.direct.accept(self.b.uid, answer)

    def link(self):
        self.exchange()
        wait(lambda: self.both("authenticated"))
        # From here on, any use of an ordinary path is a failure.
        for n in (self.a, self.b):
            for method in ("direct", "_route"):
                self.enterContext(patch.object(
                    n.mesh, method, side_effect=AssertionError("ordinary path used")))

    def both(self, code):
        return (self.a.direct.status(self.b.uid) == code
                and self.b.direct.status(self.a.uid) == code)

    def sides(self):
        return (self.a, self.b.uid, self.b), (self.b, self.a.uid, self.a)

    def file(self, name, size):
        path = self.root / name
        path.write_bytes(os.urandom(size))
        return path

    def test_every_request_type_in_both_directions(self):
        self.link()
        for n, key, other in self.sides():
            self.assertEqual(n.direct.paths[key], ("host", "host"))
            clips = []
            other.clip = clips.append
            self.assertIn("Czat", n.ping(key)["services"])
            self.assertEqual(n.mesh.routes[key].kind, "ice")
            n.call(key, "text", value="Zażółć " + n.name)
            n.call(key, "clip", value="schowek 👋")
            self.assertEqual(clips, ["schowek 👋"])
            texts = [what for _, _, what in other.history() if "Zażółć" in what]
            self.assertEqual(texts, ["↓ Zażółć " + n.name])
            for name, size in (("empty.bin", 0), ("one.bin", 1), ("large.bin", 8 << 20)):
                path = self.file(n.name + name, size)
                n.push(key, path)
                self.assertEqual((other.inbox / path.name).read_bytes(), path.read_bytes())

    def test_lan_traffic_continues_until_connected(self):
        offer = self.a.direct.offer(self.b.uid)
        self.b.direct.answer(self.a.uid, offer)
        for n, key, _ in self.sides():
            n.ping(key)
            self.assertEqual(n.mesh.routes[key].kind, "tcp")
        self.a.direct.stop(self.b.uid)
        self.b.direct.stop(self.a.uid)
        self.assertTrue(self.both(""))

    def test_concurrent_requests(self):
        self.link()
        results = []

        def probe(n, key):
            for _ in range(4):
                results.append(n.ping(key)["system"])

        path = self.file("parallel.bin", 2 << 20)
        workers = [threading.Thread(target=probe, args=(n, key))
                   for n, key, _ in self.sides() for _ in range(3)]
        workers.append(threading.Thread(target=self.a.push, args=(self.b.uid, path)))
        for w in workers:
            w.start()
        for w in workers:
            w.join(30)
        self.assertEqual(len(results), 24)
        self.assertEqual((self.b.inbox / path.name).read_bytes(), path.read_bytes())

    def test_break_and_resume(self):
        # The sender must notice the loss by itself. See the blocked writer test.
        self.enterContext(patch.object(direct, "DRAIN", 30))
        self.link()
        path = self.file("resume.bin", 6 << 20)
        errors = []

        def push():
            try:
                self.a.push(self.b.uid, path)
            except (OSError, ValueError, EOFError) as error:
                errors.append(error)

        worker = threading.Thread(target=push)
        worker.start()
        wait(lambda: any(pos > 1 << 20 for _, pos, _, _ in list(self.b.jobs.values())))
        self.b.direct.transports[self.a.uid].close()
        worker.join(15)
        if worker.is_alive():
            stack = traceback.format_stack(sys._current_frames()[worker.ident])
            self.fail("The sender hangs:\n" + "".join(stack))
        self.assertEqual(len(errors), 1)
        wait(lambda: self.both("disconnected"))
        for n in (self.a, self.b):
            self.assertEqual(len([1 for _, _, what in n.history() if "przerwane" in what]), 1)
        self.assertFalse((self.b.inbox / path.name).exists())
        part, = self.b.path.glob("*.part")
        done = part.stat().st_size
        self.assertTrue(1 << 20 < done < path.stat().st_size)
        # No silent return to TCP, and an explicit way back.
        with self.assertRaises(ConnectionError):
            self.a.ping(self.b.uid)
        self.exchange()
        wait(lambda: self.both("authenticated"))
        offsets = []
        send_ = send

        def spy(s, kind, data):
            if kind == 6 and "offset" in data:
                offsets.append(data["offset"])
            send_(s, kind, data)

        with patch("node.send", spy):
            self.a.push(self.b.uid, path)
        self.assertEqual(offsets, [done])
        self.assertEqual([p.name for p in self.b.inbox.iterdir()], [path.name])
        self.assertEqual((self.b.inbox / path.name).read_bytes(), path.read_bytes())
        self.assertFalse(list(self.b.path.glob("*.part")))

    def test_stop_returns_to_tcp(self):
        self.exchange()
        wait(lambda: self.both("authenticated"))
        self.a.direct.stop(self.b.uid)
        wait(lambda: self.b.direct.status(self.a.uid) == "disconnected")
        with self.assertRaises((OSError, EOFError)):
            self.a.ping(self.b.uid)
        self.b.direct.stop(self.a.uid)
        self.a.ping(self.b.uid)
        self.assertEqual(self.a.mesh.routes[self.b.uid].kind, "tcp")
        # The user who ended it needs no warning.
        self.assertFalse([1 for _, _, what in self.a.history() if "przerwane" in what])

    def test_wrong_certificate_inside_the_channel(self):
        stranger = self.root / "C"
        stranger.mkdir()
        identity(stranger)

        def impostor(key, transport, raw):
            with raw, contexts(stranger, self.a.pem).wrap_socket(raw, server_side=True) as s:
                s.recv(1)

        def contexts(folder, trust):
            return context(folder, True, trust)

        def quiet(*args):
            try:
                impostor(*args)
            except (OSError, ssl.SSLError):
                pass

        with patch.object(self.b.mesh, "accept_trial", quiet), \
                patch.object(self.a.mesh, "direct", side_effect=AssertionError):
            self.exchange()
            wait(lambda: self.a.direct.status(self.b.uid) == "identity")
        self.assertNotIn(self.b.uid, self.a.mesh.routes)

    def test_pause_and_forget(self):
        self.link()
        self.a.paused = True
        wait(lambda: self.b.direct.status(self.a.uid) == "disconnected")
        wait(lambda: self.a.direct.status(self.b.uid) == "paused")
        self.assertIsNone(self.b.mesh.trials[self.a.uid])
        self.a.paused = False
        self.exchange()
        wait(lambda: self.both("authenticated"))
        self.b.forget(self.a.uid)
        wait(lambda: self.a.direct.status(self.b.uid) == "disconnected")
        self.assertEqual(self.b.direct.status(self.a.uid), "")
        with self.assertRaises(ConnectionError):
            self.a.call(self.b.uid, "text", value="po usunięciu")
        self.assertFalse([1 for _, _, what in self.b.history() if "po usunięciu" in what])

    def test_deadlines_have_distinct_outcomes(self):
        offer = self.a.direct.offer(self.b.uid)
        self.b.direct.answer(self.a.uid, offer)
        later = time.monotonic_ns() + 601 * 10**9
        with patch("invitation.time.monotonic_ns", return_value=later):
            self.a.invitations.sweep()
            self.b.invitations.sweep()
        wait(lambda: self.a.direct.status(self.b.uid) == "no_answer")
        wait(lambda: self.b.direct.status(self.a.uid) == "no_route")
        # An attempt that never connected leaves ordinary paths alone.
        self.a.ping(self.b.uid)
        self.assertEqual(self.a.mesh.routes[self.b.uid].kind, "tcp")

    def test_status_while_a_transport_closes(self):
        self.a.direct.offer(self.b.uid)
        with self.a.lock:
            self.a.invitations.cancel(self.b.uid)
            self.assertEqual(self.a.direct.status(self.b.uid), "ended")
        wait(lambda: self.a.direct.status(self.b.uid) == "no_answer")

    def test_refused_file_keeps_the_offer(self):
        offer = self.a.direct.offer(self.b.uid)
        with self.assertRaises(Refused):
            self.a.direct.accept(self.b.uid, offer)
        with self.assertRaises(Refused):
            self.a.direct.offer(self.b.uid)
        self.assertEqual(self.a.direct.status(self.b.uid), "waiting")
        self.a.direct.accept(self.b.uid, self.b.direct.answer(self.a.uid, offer))
        wait(lambda: self.both("authenticated"))

    def test_report_contains_only_attempt_facts(self):
        self.link()
        links, key = self.a.direct, self.b.uid
        self.a.push(key, self.file("private-name.txt", 4321))
        self.assertEqual(self.b.direct.summary(self.a.uid)["received_bytes"], 4321)
        links.reports[key].pair = ("host", "198.51.100.11")
        links.stun = ("secret.example", 3478)
        row = links.summary(key)
        self.assertEqual(set(row), {"build", "os", "stun", "ping", "local", "remote",
                                    "elapsed_ms", "sent_bytes", "received_bytes", "outcome"})
        self.assertEqual(row["remote"], "?")
        self.assertFalse(row["stun"])
        self.assertTrue(row["ping"])
        self.assertEqual(row["sent_bytes"], 4321)
        for value in (key, "private-name", "198.51.100", "secret.example"):
            self.assertNotIn(value, str(row))
        self.b.direct.stop(self.a.uid)
        wait(lambda: links.status(key) == "disconnected")
        self.assertEqual(links.summary(key)["elapsed_ms"], row["elapsed_ms"])
        self.a.forget(key)
        self.assertIsNone(links.summary(key))

    def test_server_save_failure(self):
        links = self.a.direct
        for old, new in (("", "new.example"), ("old.example", "new.example"),
                         ("old.example", "")):
            for operation in ("write_text", "replace"):
                with self.subTest(old=old, new=new, operation=operation):
                    links.use_stun(old)
                    before = links.stun
                    with patch.object(Path, operation, side_effect=OSError("disk")):
                        with self.assertRaises(OSError):
                            links.use_stun(new)
                    self.assertEqual(links.stun, before)
                    self.assertEqual(direct.Links(self.a).stun, before)
                    self.assertFalse(links.config.with_suffix(".tmp").exists())
                    with patch("direct.Direct") as fake:
                        fake.return_value.closed.is_set.return_value = False
                        links._start(self.b.uid, "offer", lambda _: "")
                        self.assertEqual(fake.call_args.args[-1], before)
                        links.stop(self.b.uid)
                    links.use_stun(new)
                    self.assertNotEqual(links.stun, before)
                    self.assertEqual(direct.Links(self.a).stun, links.stun)

    def test_server_setting(self):
        links = self.a.direct
        self.assertIsNone(links.stun)
        links.use_stun(" STUN.example.org ")
        self.assertEqual(direct.Links(self.a).stun, ("stun.example.org", 3478))
        for bad in ("a b", "http://x:1", "x:0", "x:70000", "[::1]:3478"):
            with self.subTest(bad), self.assertRaises(ValueError):
                links.use_stun(bad)
        self.assertEqual(links.stun, ("stun.example.org", 3478))
        links.use_stun("")
        self.assertIsNone(direct.Links(self.a).stun)
        for damaged in ("", "[]", "{", '{"stun": 5}', '{"stun": "?"}'):
            links.config.write_text(damaged)
            self.assertIsNone(direct.Links(self.a).stun)

    def test_shutdown_leaves_no_threads(self):
        self.link()
        started = time.monotonic()
        self.a.close()
        self.b.close()
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse([t for t in threading.enumerate() if t.name == "peerweft-direct"])

    def test_early_request_waits_for_registration(self):
        """One side may be ready a moment before the other."""
        authenticate = self.b.direct._authenticate

        def slow(*args):
            time.sleep(1)
            return authenticate(*args)

        ping, failures = self.a.ping, []

        def watched(key):
            try:
                return ping(key)
            except Exception as error:
                failures.append(error)
                raise

        with patch.object(self.b.direct, "_authenticate", slow), patch.object(self.a, "ping", watched):
            self.exchange()
            wait(lambda: self.both("authenticated"))
        self.assertFalse(failures)

    def test_transport_lost_while_exporting(self):
        create = self.a.invitations.offer

        def lose(key, transport):
            text = create(key, transport)
            transport.close()
            transport.thread.join(5)
            return text

        with patch.object(self.a.invitations, "offer", lose):
            with self.assertRaises(ConnectionAbortedError):
                self.a.direct.offer(self.b.uid)
        self.assertFalse(self.a.direct.transports)
        self.a.direct.stop(self.b.uid)
        self.exchange()
        wait(lambda: self.both("authenticated"))

    def test_too_many_local_addresses(self):
        with patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"] * 40):
            self.exchange()
            wait(lambda: self.both("authenticated"), 20)
