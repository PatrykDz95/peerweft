"""One bounded guest transfer at a time, with per-fragment credit."""
import hashlib
import json
import re

from wire import Transfer, filename

LIMIT = 10 * 1024 * 1024
PART = 16384
MAX_OFFERS = 20
MAX_TOTAL = 5 * LIMIT


class Files:
    def __init__(self, send, emit, active):
        self.send, self.emit, self.active = send, emit, active
        self.offers = self.total = 0
        self.reset()

    def reset(self):
        self.state = "idle"
        self.data = None
        self.pos = self.boundary = 0
        self.flow = None

    def begin(self, name, size, digest):
        if (self.state != "idle" or type(size) is not int or not 0 <= size <= LIMIT
                or type(name) is not str or type(digest) is not str
                or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError
        if self.offers >= MAX_OFFERS or self.total + size > MAX_TOTAL:
            raise ValueError("Guest session quota reached")
        self.name, self.size, self.digest = filename(name), size, digest
        self.offers += 1
        self.total += size
        self.flow = Transfer(size, 0, self.active)
        self.boundary = self.flow.remaining_chunk

    def offer(self, name, data):
        self.begin(name, len(data), hashlib.sha256(data).hexdigest())
        self.state, self.data = "sending", data
        self.send(b"O" + json.dumps([name, self.size, self.digest]).encode())

    def accept(self, approve):
        if self.state != "waiting":
            raise ValueError
        if not approve:
            self.send(b"N")
            self.reset()
            self.emit("refused", "")
            return
        self.state, self.data = "receiving", bytearray()
        self.send(b"A")

    def step(self, n):
        self.pos += n
        if self.pos == self.boundary:
            self.flow.accepted(self.flow.remaining_chunk)
            self.boundary += self.flow.remaining_chunk
            self.emit("progress", str(self.pos * 100 // self.size))

    def receive(self, packet):
        if not self.active():
            raise ValueError
        if packet.startswith(b"O") and len(packet) <= 2048:
            fields = json.loads(packet[1:].decode())
            if type(fields) is not list or len(fields) != 3:
                raise ValueError
            self.begin(*fields)
            self.state = "waiting"
            self.emit("file", (self.name, self.size))
        elif self.state == "sending" and packet == b"N" and self.pos == 0:
            self.reset()
            self.emit("refused", "")
        elif self.state == "sending" and packet == b"A":
            if self.pos == self.size:
                self.send(b"E")
                self.state = "receipt"
            else:
                chunk = self.data[self.pos:min(self.boundary, self.pos + PART)]
                self.send(b"D" + chunk)
                self.step(len(chunk))
        elif self.state == "receiving" and packet.startswith(b"D"):
            n = len(packet) - 1
            if not n or n != min(PART, self.boundary - self.pos):
                raise ValueError
            self.data.extend(packet[1:])
            self.step(n)
            self.send(b"A")
        elif self.state == "receiving" and packet == b"E":
            self.flow.finish(hashlib.sha256(self.data).hexdigest() == self.digest)
            self.state = "saving"
            self.emit("download", bytes(self.data))
        elif self.state == "receipt" and packet == b"V":
            self.flow.finish(True)
            self.reset()
            self.emit("sent", "")
        else:
            raise ValueError

    def saved(self):
        if self.state != "saving":
            raise ValueError
        self.send(b"V")
        self.reset()
        self.emit("saved", "")
