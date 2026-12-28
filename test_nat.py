"""A direct-only experiment must never silently use the working LAN path."""
import socket
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from node import Node


class Trial(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # The regular ping would sometimes use the transport that a test counts.
        quiet = patch.object(Node, "watch", lambda _: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        self.a, self.b = [
            Node(self.root / label, label, lambda _: True, "127.0.0.1", False)
            for label in ("A", "B")
        ]
        for n in (self.a, self.b):
            self.addCleanup(n.close)
        self.b.toggle_invitation()
        self.key = self.a.pair("127.0.0.1", self.b.pairport)
        for _ in range(200):
            if self.a.uid in self.b.peers:
                break
            time.sleep(.01)
        self.assertIn(self.a.uid, self.b.peers)
        self.mesh = self.a.mesh
        self.receiver = Mock()

    def fake_open(self):
        if self.a.uid not in self.b.mesh.trials:
            self.b.mesh.begin_trial(self.a.uid, self.receiver)
        local, remote = socket.socketpair()
        self.b.mesh.accept_trial(self.a.uid, self.receiver, remote)
        return local

    def test_trial_overrides_working_tcp(self):
        self.a.ping(self.key)
        transport = Mock()
        transport.open_stream.side_effect = self.fake_open
        self.mesh.begin_trial(self.key, transport)
        self.a.ping(self.key)
        transport.open_stream.assert_called_once()
        route = self.mesh.routes[self.key]
        self.assertEqual(route.kind, "ice")
        self.assertIsNone(route.ip)
        self.mesh.end_trial(self.key)
        self.b.mesh.end_trial(self.a.uid)
        transport.close.assert_called_once()
        self.a.ping(self.key)
        self.assertEqual(self.mesh.routes[self.key].kind, "tcp")

    def test_failure_does_not_fall_back(self):
        self.a.peers[self.key].update(mesh=True, reverse=True)
        transport = Mock()
        transport.open_stream.side_effect = TimeoutError("no route")
        self.mesh.begin_trial(self.key, transport)
        with ExitStack() as stack:
            blocked = [stack.enter_context(patch.object(self.mesh, method))
                       for method in ("direct", "_route", "_standby")]
            self.mesh.maintain()
            with self.assertRaises(TimeoutError):
                self.a.ping(self.key)
            self.assertNotIn(self.key, self.mesh.routes)
            for fn in blocked:
                fn.assert_not_called()

    def test_no_retry_after_application_write(self):
        transport = Mock()
        transport.open_stream.side_effect = self.fake_open
        self.mesh.begin_trial(self.key, transport)
        with self.assertRaises(ConnectionResetError):
            with self.a.connect(self.key) as stream:
                stream.sendall(b"PW")
                raise ConnectionResetError()
        transport.open_stream.assert_called_once()

    def test_pause_invalidates_session(self):
        transport = Mock()
        self.mesh.begin_trial(self.key, transport)
        self.a.paused = True
        self.a.paused = False
        transport.close.assert_called_once()
        with self.assertRaises(ConnectionError):
            self.a.ping(self.key)
        self.a.forget(self.key)
        self.assertNotIn(self.key, self.mesh.trials)

    def test_stale_incoming_stream_is_closed(self):
        self.b.mesh.begin_trial(self.a.uid, Mock())
        with self.fake_open() as stream:
            stream.settimeout(1)
            self.assertEqual(stream.recv(1), b"")

    def test_failure_without_any_other_path(self):
        self.a.peers[self.key].update(ip="127.0.0.1", port=0)
        transport = Mock()
        transport.open_stream.side_effect = ConnectionRefusedError()
        self.mesh.begin_trial(self.key, transport)
        with patch.object(self.mesh, "direct") as direct:
            with self.assertRaises(ConnectionRefusedError):
                self.a.ping(self.key)
            direct.assert_not_called()
        transport.open_stream.assert_called_once()

    def test_trial_rejects_incoming_tcp(self):
        self.b.mesh.begin_trial(self.a.uid, self.receiver)
        with self.assertRaises((OSError, EOFError)):
            self.a.ping(self.key)
        self.assertNotIn(self.key, self.a.up)
