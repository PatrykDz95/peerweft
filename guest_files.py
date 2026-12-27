"""Files between this computer and one guest, straight from and to the disk.

Each direction carries one file at a time and is independent of the other. A
packet is a tag, the sender's file number and a body, so a late reply to a
cancelled file is recognized and dropped. web/files.js is the other end.
"""

import collections
import contextlib
import ctypes as C
import hashlib
import json
import re
import secrets
import shutil
import time
from pathlib import Path

import origin
from wire import Transfer, filename

PART = 16384
# Refused in a row. A phone that goes on is broken or hostile.
REFUSED = 100
TO_COMPUTER = 4 << 30
# The browser keeps a received file in memory until it is saved.
TO_PHONE = 200 << 20
ROOM, SENT, CREDIT, RECEIVED, CONSUMED = range(5)


def safe_name(name):
    """Phones allow names that another desktop could not store."""
    with contextlib.suppress(ValueError):
        return filename(name)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f]', "_", name).strip(". ")[:80].strip(". ")
    with contextlib.suppress(ValueError):
        return filename(name)
    return filename("plik-" + secrets.token_hex(3))


class Store:
    """The same inbox and the same naming as files from paired computers."""

    def __init__(self, node):
        self.node = node

    def room(self):
        return shutil.disk_usage(self.node.inbox).free

    def create(self):
        path = self.node.path / f"guest-{secrets.token_hex(8)}.part"
        return path, path.open("xb")

    def publish(self, path, name):
        with self.node.lock:
            final = self.node.inbox / name
            if final.exists():
                final = self.node.inbox / f"{secrets.token_hex(4)}-{name}"
            origin.mark(path)
            path.rename(final)
        self.node.log("Telefon", "↓ " + final.name)
        return final.name


class Incoming:
    def __init__(self, files):
        self.files = files
        self.state, self.path, self.handle = "idle", None, None
        self.trusted = False
        self.refused = 0

    def reset(self):
        if self.handle:
            self.handle.close()
        if self.path:
            with contextlib.suppress(OSError):
                self.path.unlink(missing_ok=True)
        self.state, self.path, self.handle = "idle", None, None

    def refuse(self, event, name=None):
        self.files.send(b"N" + self.number)
        self.reset()
        self.files.emit(event, name or self.name)

    def offer(self, number, body):
        fields = json.loads(body.decode())
        if (self.state != "idle" or type(fields) is not list or len(fields) != 2
                or type(fields[0]) is not str or not 0 < len(fields[0]) <= 1024
                or type(fields[1]) is not int or not 0 <= fields[1] <= TO_COMPUTER):
            raise ValueError("Invalid offer")
        self.refused += 1
        if self.refused > REFUSED:
            raise ValueError("Too many refused files")
        self.number, self.name, self.size = number, safe_name(fields[0]), fields[1]
        self.state = "asked"
        if self.trusted:
            self.decide(True)
        else:
            self.files.emit("file", (self.name, self.size))

    def decide(self, answer):
        if self.state != "asked":
            return
        if not answer:
            return self.refuse("refused")
        self.refused = 0
        self.trusted = self.trusted or answer == "all"
        try:
            if self.size + (1 << 20) > self.files.store.room():
                return self.refuse("full")
            self.path, self.handle = self.files.store.create()
        except OSError:
            return self.refuse("failed")
        self.flow, self.pos = Transfer(self.size, 0, lambda: True), 0
        self.boundary = self.flow.remaining_chunk
        self.window, self.hash = C.create_string_buffer(24), hashlib.sha256()
        self.state = "receiving"
        self.files.send(b"Y" + self.number)

    def receive(self, tag, number, body):
        if tag == b"O":
            return self.offer(number, body)
        if self.state == "idle" or number != self.number:
            return
        if tag == b"C":
            self.reset()
            self.files.emit("stopped", self.name)
        elif self.state != "receiving":
            raise ValueError("Not accepted")
        elif tag == b"D":
            if (not 0 < len(body) <= self.boundary - self.pos
                    or not self.files.window(self.window, RECEIVED, len(body))):
                raise ValueError("Invalid part")
            try:
                self.handle.write(body)
            except OSError:
                return self.refuse("failed")
            self.hash.update(body)
            self.pos += len(body)
            if self.pos == self.boundary:
                self.flow.accepted(self.flow.remaining_chunk)
                self.boundary += self.flow.remaining_chunk
            credit = self.files.window(self.window, CONSUMED, len(body))
            if credit:
                self.files.send(b"K" + number + str(credit).encode())
            self.files.progress("↓", self.name, self.pos, self.size)
        elif tag == b"E":
            self.flow.finish(body == self.hash.digest())
            try:
                self.handle.close()
                name = self.files.store.publish(self.path, self.name)
            except OSError:
                return self.refuse("failed")
            self.path = self.handle = None
            self.state = "idle"
            self.files.send(b"V" + number)
            self.files.emit("saved", name)


class Outgoing:
    def __init__(self, files):
        self.files = files
        self.queue = collections.deque()
        self.state, self.handle, self.count = "idle", None, 0

    def reset(self):
        if self.handle:
            self.handle.close()
        self.state, self.handle = "idle", None

    def add(self, path):
        path = Path(path)
        if not path.is_file() or path.stat().st_size > TO_PHONE:
            self.files.emit("unsuitable", path.name)
        else:
            self.queue.append(path)

    def abandon(self, event):
        self.files.send(b"C" + self.number)
        self.reset()
        self.files.emit(event, self.name)

    def pump(self):
        """Offer the next file, or send as much as the phone has asked for."""
        if self.state == "idle" and self.queue:
            path = self.queue.popleft()
            self.name = path.name
            try:
                self.handle = path.open("rb")
                self.size = path.stat().st_size
            except OSError:
                self.reset()
                return self.files.emit("failed", self.name)
            self.count += 1
            self.number = bytes((self.count % 256,))
            self.state = "offered"
            self.files.send(b"O" + self.number + json.dumps([self.name, self.size]).encode())
        while self.state == "sending":
            if self.pos == self.size:
                self.state = "receipt"
                self.files.send(b"E" + self.number + self.hash.digest())
                return
            room = min(self.files.window(self.window, ROOM), self.boundary - self.pos)
            if not room:
                return
            try:
                data = self.handle.read(room)
            except OSError:
                data = b""
            if not data:
                # The file became shorter while it was being sent.
                return self.abandon("failed")
            self.files.window(self.window, SENT, len(data))
            self.hash.update(data)
            self.pos += len(data)
            if self.pos == self.boundary:
                self.flow.accepted(self.flow.remaining_chunk)
                self.boundary += self.flow.remaining_chunk
            self.files.send(b"D" + self.number + data)
            self.files.progress("↑", self.name, self.pos, self.size)

    def receive(self, tag, number, body):
        if self.state == "idle" or number != self.number:
            return
        if tag == b"N":
            event = "declined" if self.state == "offered" else "stopped"
            self.reset()
            self.files.emit(event, self.name)
        elif tag == b"Y" and self.state == "offered":
            self.flow, self.pos = Transfer(self.size, 0, lambda: True), 0
            self.boundary = self.flow.remaining_chunk
            self.window, self.hash = C.create_string_buffer(24), hashlib.sha256()
            self.state = "sending"
            self.pump()
        elif tag == b"K" and self.state in ("sending", "receipt"):
            if (not re.fullmatch(rb"[1-9][0-9]{0,6}", body)
                    or not self.files.window(self.window, CREDIT, int(body))):
                raise ValueError("Invalid credit")
            self.pump()
        elif tag == b"V" and self.state == "receipt":
            self.flow.finish(True)
            self.reset()
            self.files.emit("sent", self.name)
        else:
            raise ValueError("Unexpected reply")


class Files:
    def __init__(self, send, emit, store, engine):
        self.send, self.emit, self.store, self.engine = send, emit, store, engine
        self.reported = 0.0
        self.incoming, self.outgoing = Incoming(self), Outgoing(self)
        self.add, self.decide, self.pump = (
            self.outgoing.add, self.incoming.decide, self.outgoing.pump)

    def window(self, record, op, n=0):
        return self.engine.pw_flow(record, len(record), op, n)

    def progress(self, arrow, name, pos, size):
        now = time.monotonic()
        if now - self.reported > .1 or pos == size:
            self.reported = now
            self.emit("progress", (arrow + " " + name, pos, size))

    def receive(self, packet):
        tag, number, body = packet[:1], packet[1:2], packet[2:]
        if not number:
            raise ValueError("Short packet")
        if tag in (b"O", b"D", b"E", b"C"):
            self.incoming.receive(tag, number, body)
        elif tag in (b"Y", b"N", b"K", b"V"):
            self.outgoing.receive(tag, number, body)
        else:
            raise ValueError("Unknown packet")

    def stop(self):
        """Cancel both directions and forget queued files. The session goes on."""
        self.outgoing.queue.clear()
        if self.outgoing.state != "idle":
            self.outgoing.abandon("stopped")
        if self.incoming.state != "idle":
            self.incoming.refuse("stopped")

    def close(self):
        self.outgoing.queue.clear()
        self.outgoing.reset()
        self.incoming.reset()
