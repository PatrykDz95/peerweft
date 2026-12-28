"""Serve the phone page from this computer while a guest code is on the screen.

Only a fixed set of files read in advance. No directory, no other method, no
request data in any log. The page never carries a secret: a browser keeps the
part of an address after # to itself.
"""

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = {
    "index.html": "text/html; charset=utf-8", "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8", "engine.js": "text/javascript; charset=utf-8",
    "files.js": "text/javascript; charset=utf-8", "guest.js": "text/javascript; charset=utf-8",
    "peerweft.webmanifest": "application/manifest+json", "peerweft.svg": "image/svg+xml",
    "peerweft.wasm": "application/wasm",
}


def policy():
    """The headers for public hosting, except the promise to use HTTPS."""
    lines = (ROOT / "web/_headers").read_text().splitlines()[1:]
    return [tuple(line.strip().split(": ", 1)) for line in lines
            if not line.strip().startswith("Strict-Transport-Security")]


def assets():
    return {"/" + name: ((ROOT if name.endswith(".wasm") else ROOT / "web") / name).read_bytes()
            for name in FILES}


class Page(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16
    allow_reuse_address = False

    def __init__(self, host):
        self.files, self.policy = assets(), policy()
        self.files["/"] = self.files["/index.html"]
        # A browser needs nine files and may open a few idle connections.
        self.slots = threading.BoundedSemaphore(32)
        super().__init__((host, 0), Request)
        self.url = f"http://{host}:{self.server_port}/"
        self.thread = threading.Thread(target=self.serve_forever, args=(.1,), daemon=True)
        self.thread.start()

    def server_bind(self):
        # The base class looks up the host name in DNS, which can take seconds.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        """A phone that leaves in the middle of a file is not an error."""

    def close(self):
        self.shutdown()
        self.server_close()
        self.thread.join(2)


class Request(BaseHTTPRequestHandler):
    timeout = 5
    server_version, sys_version = "Peerweft", ""

    def handle(self):
        # Browsers may try HTTPS first and fall back when it fails. Waiting for
        # the end of a request line inside a TLS hello would delay that.
        if self.connection.recv(1, socket.MSG_PEEK) != b"\x16":
            super().handle()

    def do_GET(self):
        data = self.server.files.get(self.path)
        if data is None:
            self.send_error(404)
            return
        name = self.path[1:] or "index.html"
        self.send_response(200)
        for key, value in [("Content-Type", FILES[name]), ("Content-Length", str(len(data))),
                           *self.server.policy]:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass
