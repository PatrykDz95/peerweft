import time
from pathlib import Path
import tempfile
import unittest
from node import Node
from wire import canonical
import json


class Overlay(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.nodes = []
        for name in "ABCD":
            n = Node(self.root / name, name, lambda _: True, "127.0.0.1", False)
            self.nodes.append(n)
            self.addCleanup(n.close)
        self.a, self.b, self.c, self.d = self.nodes

    def link(self, a, b):
        b.toggle_invitation()
        a.pair("127.0.0.1", b.pairport)
        self.wait(lambda: a.uid in b.peers)
        for src, dst in ((a,b), (b,a)):
            src.mesh.configure(dst.uid, mesh=True)

    def wait(self, predicate):
        for _ in range(250):
            if predicate():
                return
            time.sleep(.02)
        self.fail("Timed out")

    def block(self, a, b):
        a.peers[b.uid]["port"] = 1

    def test_chain(self):
        a,b,c,d = self.nodes
        self.link(a,d)
        self.link(a,b)
        self.link(b,c)
        self.link(c,d)
        self.block(a,d)
        with self.assertRaises(OSError):
            a.ping(d.uid)
        b.mesh.configure(a.uid, mesh=True, relay=True)
        c.mesh.configure(b.uid, mesh=True, relay=True)
        a.call(d.uid, "text", value="through two relays")
        self.assertIn("through two relays", d.history()[0][2])
        self.assertEqual(a.mesh.routes[d.uid][0], b.uid)
        self.assertFalse(any("through two relays" in x[2] for n in (b,c) for x in n.history()))
        file = self.root / "file.bin"
        file.write_bytes(bytes(range(256))*3000)
        a.push(d.uid, file)
        self.assertEqual(file.read_bytes(), (d.inbox/file.name).read_bytes())
        d.forget(a.uid)
        with self.assertRaises(OSError):
            a.ping(d.uid)

    def test_reverse(self):
        a,b,c,_ = self.nodes
        for x,y in [(a,c),(a,b),(b,c)]:
            self.link(x,y)
        self.block(a,c)
        self.block(b,c)
        b.mesh.configure(a.uid, mesh=True, relay=True)
        c.mesh.configure(b.uid, mesh=True, reverse=True)
        self.wait(lambda: c.uid in b.mesh.waiting)
        self.assertIn("services", a.ping(c.uid))
        self.wait(lambda: c.uid in b.mesh.waiting)
        a.call(c.uid, "text", value="reverse")
        self.assertIn("reverse", c.history()[0][2])

    def test_route_schema(self):
        for path in [[], ["a"*64]*2, ["b"*64], ["malformed"], [x*64 for x in "acdef1"]]:
            with self.assertRaises(ValueError):
                canonical(2, json.dumps(dict(op="tunnel", target="b"*64, visited=path, rid="f"*32)).encode())

    def test_dns(self):
        import dns.query
        import dns.message
        import dns.rcode
        a, b = self.nodes[:2]
        self.link(a, b)
        a.dns.rename(b.uid, "Laptop")
        a.dns.start(0)
        host = "laptop.peerweft.home.arpa."
        a.call(host, "text", value="private name")
        self.assertIn("private name", b.history()[0][2])

        def query(name=host, kind="A", method=dns.query.udp):
            return method(dns.message.make_query(name, kind), "127.0.0.1",
                          port=a.dns.port, timeout=2)

        for method in (dns.query.udp, dns.query.tcp):
            self.assertEqual(query(method=method).answer[0][0].address, "127.0.0.1")
        self.assertIn(b.uid, query(kind="TXT").answer[0].to_text())
        self.assertEqual(query("example.org").rcode(), dns.rcode.REFUSED)
        self.assertEqual(query("other.peerweft.home.arpa").rcode(), dns.rcode.NXDOMAIN)
        with self.assertRaises(ValueError):
            a.dns.rename(b.uid, "bad.alias")
        a.paused = True
        self.assertEqual(query().rcode(), dns.rcode.REFUSED)
        a.paused = False
        a.forget(b.uid)
        self.assertEqual(query().rcode(), dns.rcode.NXDOMAIN)
        a.dns.close(disable=True)
        self.assertFalse(a.dns.config.exists())

    def test_explicit_endpoint_and_persistence(self):
        a,b,c,_ = self.nodes
        self.link(a,b)
        self.link(a,c)
        a.dns.rename(b.uid, "office")
        with self.assertRaises(ValueError):
            a.dns.rename(c.uid, "office")
        with self.assertRaises(ValueError):
            a.mesh.configure(b.uid, address="office.peerweft.home.arpa:80")
        self.block(a,b)
        a.mesh.configure(b.uid, address=f"127.0.0.1:{b.port}")
        a.close()
        fresh = Node(a.path, "A", host="127.0.0.1", discover=False)
        self.addCleanup(fresh.close)
        self.assertIn("services", fresh.ping(b.uid))
        self.assertEqual(fresh.dns.lookup("office.peerweft.home.arpa"), b.uid)
        self.assertFalse(fresh.mesh.enabled(b.uid))

    def test_failover_and_return_to_direct(self):
        a,b,c,d = self.nodes
        for x,y in [(a,d),(a,b),(a,c),(b,d),(c,d)]:
            self.link(x,y)
        for relay in (b,c):
            relay.mesh.configure(a.uid, mesh=True, relay=True)
        self.block(a,d)
        a.ping(d.uid)
        self.assertEqual(a.mesh.routes[d.uid][0], b.uid)
        b.paused = True
        a.ping(d.uid)
        self.assertEqual(a.mesh.routes[d.uid][0], c.uid)
        a.peers[d.uid]["port"] = d.port
        a.ping(d.uid)
        self.assertIsNone(a.mesh.routes[d.uid][0])

    def test_reverse_pause(self):
        a,b = self.nodes[:2]
        self.link(a,b)
        a.mesh.configure(b.uid, mesh=True, reverse=True)
        self.wait(lambda: a.uid in b.mesh.waiting)
        a.paused = True
        self.wait(lambda: a.uid not in b.mesh.waiting)
        self.wait(lambda: not a.mesh.idle)

    def test_wrong_service_is_not_trusted(self):
        a,b,c,_ = self.nodes
        self.link(a,b)
        self.link(a,c)
        self.block(a,b)
        a.mesh.configure(b.uid, address=f"127.0.0.1:{c.port}")
        with self.assertRaises(OSError):
            a.call(b.uid, "text", value="wrong service")
        self.assertFalse(any("wrong service" in row[2] for row in c.history()))

    def test_forwarding_requires_endpoint_consent(self):
        a,b,c,_ = self.nodes
        self.link(a,b)
        self.link(b,c)
        self.link(a,c)
        self.block(a,c)
        b.mesh.configure(a.uid, mesh=True, relay=True)
        c.mesh.configure(a.uid, mesh=False)
        with self.assertRaises(OSError):
            a.ping(c.uid)
        c.mesh.configure(a.uid, mesh=True)
        a.ping(c.uid)
        self.assertEqual(a.mesh.routes[c.uid][0], b.uid)
        import dns.message
        query = dns.message.make_query(a.dns.name(c.uid),"A")
        answer = dns.message.from_wire(a.dns.answer(query.to_wire()))
        self.assertFalse(answer.answer)
