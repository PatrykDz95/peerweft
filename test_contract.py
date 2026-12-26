"""Check the compiler ABI and network rules against both engine builds."""

import json
import socket
import unittest

from bindings import TYPES, signatures
from wasmcore import Portable
from wire import canonical, recv, send


class Contract(unittest.TestCase):
    def test_header_matches_wasm(self):
        module = Portable()
        exports = {k for k in module.f if k.startswith("pw_")}
        declarations = list(signatures())
        self.assertIn("pw_reply", exports)
        self.assertEqual(exports, {name for name, _, _ in declarations})

        def wasm_type(t):
            self.assertIn(t, TYPES)
            return "i64" if t == "uint64_t" else "i32"

        for name, args, result in declarations:
            with self.subTest(export=name):
                fn = module.f[name].type(module.s)
                self.assertEqual(list(map(str, fn.params)), list(map(wasm_type, args)))
                self.assertEqual(list(map(str, fn.results)), [wasm_type(result)])

    def test_response_matrix(self):
        samples = [
            ({"ping"}, dict(system="linux", services=[])),
            ({"topics"}, dict(names=["room"])),
            ({"feed"}, dict(value=0)),
            ({"file"}, dict(offset=0)),
            ({"clip", "text", "receipt", "event"}, dict(ok=True)),
            (set(), dict(ok=False)),
        ]
        a, b = socket.socketpair()
        with a, b:
            for op in set().union(*(ops for ops, _ in samples)):
                for expected, data in samples:
                    with self.subTest(operation=op, reply=data):
                        send(a, 6, data)
                        if op in expected:
                            self.assertEqual(recv(b, 4, op), data)
                        else:
                            with self.assertRaises(ValueError):
                                recv(b, 4, op)
                send(a, 6, {"error": "declined"})
                with self.assertRaisesRegex(ValueError, "declined"):
                    recv(b, 4, op)

    def test_mixed_results(self):
        for data in (b'{"ok":true,"offset":0}', b'{"value":101}', b'{"names":[],"error":"x"}'):
            with self.assertRaises(ValueError):
                canonical(6, data)

    def test_channel_unicode_limits(self):
        def event(topic, text):
            data = dict(op="event", topic=topic, text=text, hops=3, eid="a"*32)
            return canonical(2, json.dumps(data, ensure_ascii=False).encode())
        self.assertTrue(event("🌍"*48, "ą"*4000))
        for topic, text in [("a"*49, "hi"), ("a\nb", "hi"), ("room", "x"*4001), ("room", "")]:
            with self.assertRaises(ValueError):
                event(topic, text)
