"""Loopback-only DNS for the local user's paired Peerweft devices."""

import ipaddress
import json
import re
import socket
import threading
import time

import dns.flags
import dns.message
import dns.opcode
import dns.rcode
import dns.rdatatype
import dns.rrset
from dns.exception import DNSException

from wire import core, read

ZONE = "peerweft.home.arpa."


class PrivateDNS:
    def __init__(self, node):
        self.node = node
        self.config = node.path / "dns.json"
        self.sockets = []
        self.port = None
        self.error = None
        self.clients = threading.BoundedSemaphore(8)

    def restore(self):
        if self.config.exists():
            try:
                self.start(json.loads(self.config.read_text())["port"], save=False)
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.error = str(error)
                self.node.log("DNS", error)

    def name(self, key):
        p = self.node.peers[key]
        if p.get("alias"):
            return p["alias"] + "." + ZONE
        stem = re.sub("[^a-z0-9]+", "-", p["name"].lower())[:40].strip("-")
        return (stem or "peer") + "-" + key[:12] + "." + ZONE

    def rename(self, key, label):
        label = label.strip().lower()
        raw = label.encode()
        if label and not core.pw_alias(raw, len(raw)):
            raise ValueError("Użyj liter a–z, cyfr i łączników (1–63 znaki)")
        with self.node.lock:
            if label and any(self.name(k) == label + "." + ZONE
                             for k in self.node.peers if k != key):
                raise ValueError("Nazwa jest już zajęta")
            self.node.peers[key]["alias"] = label
            self.node.save()

    def lookup(self, value):
        name = value.strip().lower().rstrip(".") + "."
        with self.node.lock:
            keys = [k for k in self.node.peers if self.name(k) == name]
        return keys[0] if len(keys) == 1 else None

    def answer(self, data, tcp=False):
        q = dns.message.from_wire(data)
        if q.flags & dns.flags.QR or q.opcode() != dns.opcode.QUERY or len(q.question) != 1:
            return None
        item = q.question[0]
        r = dns.message.make_response(q, recursion_available=False)
        r.flags &= ~dns.flags.RA
        host = item.name.to_text().lower()
        n = self.node
        with n.lock:
            if (n.paused or n.closed.is_set() or item.rdclass != 1
                    or not host.endswith("." + ZONE)):
                r.set_rcode(dns.rcode.REFUSED)
            else:
                r.flags |= dns.flags.AA
                key = self.lookup(host)
                if key is None:
                    r.set_rcode(dns.rcode.NXDOMAIN)
                else:
                    route = n.mesh.routes.get(key)
                    if item.rdtype in (dns.rdatatype.A, dns.rdatatype.AAAA) and route:
                        ip = route.ip
                        if route.kind == "tcp" and ip and time.monotonic() - route.stamp < 30:
                            addr = ipaddress.ip_address(ip)
                            kind = "A" if addr.version == 4 else "AAAA"
                            if item.rdtype == dns.rdatatype.from_text(kind):
                                r.answer.append(dns.rrset.from_text(item.name, 5, "IN", kind, str(addr)))
                    elif item.rdtype == dns.rdatatype.TXT:
                        r.answer.append(dns.rrset.from_text(item.name, 5, "IN", "TXT", '"id='+key+'"'))
        return r.to_wire(max_size=4096 if tcp else 512, prefer_truncation=True)

    def start(self, port=53535, save=True):
        if self.sockets:
            raise ValueError("DNS jest już aktywny")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Nieprawidłowy port")
        sockets = []
        try:
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                s = socket.socket(socket.AF_INET, kind)
                sockets.append(s)
                s.bind(("127.0.0.1", port))
                port = s.getsockname()[1]
                s.settimeout(.5)
                if kind == socket.SOCK_STREAM:
                    s.listen(8)
            if save:
                tmp = self.config.with_suffix(".tmp")
                tmp.write_text(json.dumps({"port":port}))
                tmp.replace(self.config)
        except Exception:
            for s in sockets:
                s.close()
            raise
        self.port, self.sockets, self.error = port, sockets, None
        for s in sockets:
            threading.Thread(target=self._serve, args=(s,), daemon=True).start()

    def close(self, disable=False):
        if disable:
            self.config.unlink(missing_ok=True)
        for s in self.sockets:
            s.close()
        self.sockets = []
        self.port = None

    def _serve(self, s):
        while s.fileno() != -1 and not self.node.closed.is_set():
            try:
                if s.type == socket.SOCK_STREAM:
                    client, _ = s.accept()
                    if not self.clients.acquire(False):
                        client.close()
                    else:
                        threading.Thread(target=self._tcp, args=(client,), daemon=True).start()
                else:
                    data, addr = s.recvfrom(4096)
                    response = self.answer(data)
                    if response:
                        s.sendto(response, addr)
            except (DNSException, ValueError, OSError):
                continue

    def _tcp(self, s):
        try:
            with s:
                s.settimeout(2)
                length = int.from_bytes(read(s, 2), "big")
                if 0 < length <= 4096:
                    response = self.answer(read(s, length), True)
                    if response and self.port:
                        s.sendall(len(response).to_bytes(2, "big") + response)
        except (DNSException, OSError, EOFError, ValueError):
            pass
        finally:
            self.clients.release()
