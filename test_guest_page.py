import http.client
import re
import socket
import threading
import time
import unittest

from guest_page import FILES, ROOT, Page, policy
from web.build import FILES as HOSTED


class GuestPage(unittest.TestCase):
    def setUp(self):
        self.page = Page("127.0.0.1")
        self.addCleanup(self.page.close)

    def request(self, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.page.server_port, timeout=5)
        try:
            c.request(method, path)
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def test_same_files_and_rules_as_public_hosting(self):
        self.assertEqual({*FILES, "_headers"}, set(HOSTED))
        self.assertNotIn("Strict-Transport-Security", dict(policy()))
        for name, kind in FILES.items():
            with self.subTest(name):
                status, headers, body = self.request("/" + name)
                source = ROOT / name if name == "peerweft.wasm" else ROOT / "web" / name
                self.assertEqual((status, body), (200, source.read_bytes()))
                self.assertEqual(headers["Content-Type"], kind)
                for key, value in policy():
                    self.assertEqual(headers[key], value)
        self.assertEqual(self.request("/")[2], self.request("/index.html")[2])

    def test_page_uses_only_served_files(self):
        text = (ROOT / "web/index.html").read_text()
        used = set(re.findall(r'(?:src|href)="([^"]+)"', text))
        for script in ("app.js", "engine.js", "files.js", "guest.js"):
            used |= set(re.findall(r'(?:from|fetch\()\s*"\./([^"]+)"', (ROOT / "web" / script).read_text()))
        self.assertEqual(used | {"index.html"}, set(FILES))

    def test_nothing_else(self):
        for path in ("/profile.json", "/_headers", "/../node.py", "/%2e%2e/node.py", "/app.js?x=1",
                     "/web/app.js", "http://example.org/"):
            with self.subTest(path):
                self.assertEqual(self.request(path)[0], 404)
        for method in ("POST", "PUT", "HEAD", "OPTIONS"):
            with self.subTest(method):
                self.assertEqual(self.request("/", method)[0], 501)

    def test_idle_clients_do_not_block_or_outlive_the_page(self):
        idle = [socket.create_connection(("127.0.0.1", self.page.server_port)) for _ in range(40)]
        for s in idle:
            self.addCleanup(s.close)
        time.sleep(.3)
        for s in idle[:8]:
            s.close()
        time.sleep(.2)
        self.assertEqual(self.request("/")[0], 200)
        started = time.monotonic()
        self.page.close()
        self.assertLess(time.monotonic() - started, 2)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.page.server_port), timeout=1).close()

    def test_browser_that_tries_https_first(self):
        with socket.create_connection(("127.0.0.1", self.page.server_port), timeout=2) as s:
            # The start of a TLS hello without a byte that looks like a line end.
            s.sendall(b"\x16\x03\x01\x02\x00\x01" + bytes(300))
            try:
                self.assertEqual(s.recv(100), b"")
            except ConnectionResetError:
                pass
        self.assertEqual(self.request("/")[0], 200)

    def test_no_log_and_no_banner(self):
        status, headers, body = self.request("/missing-secret")
        self.assertNotIn("Python", headers["Server"])
        self.assertNotIn(b"missing-secret", body)

    def test_many_phones(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.request("/peerweft.wasm")[0]))
                   for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results, [200] * 6)
