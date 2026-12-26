import ctypes
import json
import unittest
import xml.etree.ElementTree as ET

from node import choose_ip
from wire import Transfer, canonical, core, filename


class Engine(unittest.TestCase):
    def test_select(self):
        self.assertEqual(
            choose_ip(["10.0.1.4", "192.168.3.15"], [("192.168.2.1", 23)]),
            "192.168.3.15",
        )
        self.assertIsNone(choose_ip(["127.0.0.1"], [("192.168.2.1", 23)]))

    def test_discovery(self):
        for port, want in [(b"123", 123), (b"0", 0), (b"65536", 0), (b"bad", 0)]:
            data = b"1" * 104 + port
            self.assertEqual(core.pw_invite(data, len(data)), want)

    def test_control(self):
        for kind, b in [
            (2, b'{"op":"clip","value":12}'),
            (2, b'{"op":"file"}'),
            (3, b'{"op":"ping"}'),
            (1, b'{"ok":1}'),
            (6, b'{"offset":-1}'),
        ]:
            with self.assertRaises(ValueError):
                canonical(kind, b)
        txt = {"op": "text", "value": "Zażółć 👋"}
        self.assertEqual(json.loads(canonical(2, json.dumps(txt).encode())), txt)

    def test_ring(self):
        ring = ctypes.create_string_buffer(32784)

        def accept(i):
            return core.pw_event(ring, len(ring), i.to_bytes(16, "big"), 16, 3, 1)

        for i in range(2048):
            self.assertEqual(accept(i), 3)
        self.assertEqual(accept(0), 0)
        self.assertEqual(accept(2048), 3)
        self.assertEqual(accept(0), 3)
        self.assertEqual(accept(2048), 0)

    def test_approval(self):
        allowed = True
        f = Transfer(0, 0, lambda: allowed)
        self.assertEqual(f.remaining_chunk, 0)
        allowed = False
        with self.assertRaises(ConnectionAbortedError):
            f.finish(True)
        with self.assertRaises(ValueError):
            Transfer(100, 101, lambda: True)
        with self.assertRaises(ValueError):
            Transfer(20, 0, lambda: True).accepted(19)

    def test_windows_files(self):
        for s in ("com².txt", "LPT1 .doc", "nUl.txt", "CONOUT$.dat"):
            with self.assertRaises(ValueError):
                filename(s)

    def test_map(self):
        out = ctypes.create_string_buffer(65536)
        for num in range(7):
            device = dict(
                name="<abc>&",
                status="10 ms",
                online=True,
                selected=False,
                direction=1,
                done=37,
                total=100,
            )
            src = json.dumps(
                dict(
                    width=720,
                    height=380,
                    tick=7821,
                    local_name="PC",
                    devices=[device] * num,
                    page=1,
                    pages=1,
                )
            ).encode()
            n = core.pw_scene(src, len(src), out, len(out))
            svg = ET.fromstring(out[:n])
            nodes = list(svg.iter("{http://www.w3.org/2000/svg}text"))
            self.assertEqual(sum(t.text == "<abc>&" for t in nodes), num)
            self.assertEqual(sum("37%" in t.text for t in nodes), num)

    def test_battery_snapshot(self):
        from extras import battery_percent

        for value in (0, 1, 83, 100):
            self.assertEqual(battery_percent(bytes([value])), value)
        for data in (b"", bytes([101]), bytes([255]), bytes([50, 20])):
            with self.assertRaises(ValueError):
                battery_percent(data)

    def test_validity(self):
        for now, expected in [(49, 3), (50, 0), (100, 1), (2592100, 2)]:
            self.assertEqual(core.pw_validity(now, 50, 2592100), expected)

    def test_session_deadline_and_ticket(self):
        state = ctypes.create_string_buffer(17)

        def invoke(op, now, ticket=0):
            return core.pw_session(state, len(state), op, now, ticket)

        ticket = invoke(0, 0)
        self.assertEqual(invoke(3, 0), 120)
        self.assertEqual(invoke(4, 119999), 1)
        self.assertFalse(invoke(5, 120000, ticket))
        invoke(1, 120001)
        invoke(2, 120002)
        self.assertFalse(invoke(6, 120003, ticket))
        self.assertTrue(invoke(6, 120004, invoke(0, 120004)))
