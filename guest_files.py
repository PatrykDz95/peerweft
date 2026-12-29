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
import os
import stat
import re
import secrets
import shutil
import time
import threading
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


def discard_resume(node, owner=None):
    """At most one private partial per running profile."""
    with node.lock:
        item = getattr(node, "guest_resume", None)
        if item and (owner is None or item[0] == owner):
            node.guest_resume = None
            item[1].cancel()
            with contextlib.suppress(OSError):
                item[3].unlink(missing_ok=True)


class Store:
    """The same inbox and the same naming as files from paired computers."""

    def __init__(self, node):
        self.node = node
        self.organize = False
        self.receipts = {}

    def retain(self, owner, key, path, offset, digest):
        node = self.node
        def expire():
            with node.lock:
                if node.guest_resume is item:
                    discard_resume(node)
        with node.lock:
            if node.closed.is_set():
                return False
            discard_resume(node)
            timer = threading.Timer(600, expire)
            timer.daemon = True
            item = (owner, timer, key, path, offset, digest, time.monotonic() + 600, path.stat())
            node.guest_resume = item
            timer.start()
            return True

    def take(self, owner, key):
        node = self.node
        with node.lock:
            item = getattr(node, "guest_resume", None)
            if not item or item[0] != owner or item[2] != key:
                return None
            _, timer, _, path, offset, digest, deadline, before = item
            try:
                current = path.lstat()
                if (time.monotonic() >= deadline or current.st_size != offset
                        or current.st_mtime_ns != before.st_mtime_ns
                        or current.st_ctime_ns != before.st_ctime_ns
                        or current.st_ino != before.st_ino or current.st_dev != before.st_dev):
                    discard_resume(node)
                    return None
                handle = path.open("ab")
            except OSError:
                discard_resume(node)
                return None
            timer.cancel()
            node.guest_resume = None
            return path, handle, offset, digest

    def room(self):
        return shutil.disk_usage(self.node.inbox).free

    def create(self):
        path = self.node.path / f"guest-{secrets.token_hex(8)}.part"
        return path, path.open("xb")

    def media_copy(self, path, name, digest):
        """Only verified uploads. Never tell the sender whether a copy existed."""
        with self.node.lock:
            folder = self.node.inbox
            for part in time.strftime("Telefon/%Y/%m").split("/"):
                folder /= part
                folder.mkdir(mode=0o700, exist_ok=True)
                if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
                    raise OSError("Invalid media directory")
            key = (folder, digest)
            previous = self.receipts.get(key)
            if previous:
                saved, meta = previous
                try:
                    current = saved.lstat()
                except FileNotFoundError:
                    pass
                else:
                    if FolderShare.unchanged(meta, current):
                        path.unlink()
                        return str(saved.relative_to(self.node.inbox)), True
            origin.mark(path)
            final = folder / name
            try:
                os.link(path, final)
            except FileExistsError:
                final = folder / (secrets.token_hex(8) + Path(name).suffix.lower())
                os.link(path, final)
            path.unlink()
            self.receipts[key] = final, final.stat()
            if len(self.receipts) > 1024:
                self.receipts.pop(next(iter(self.receipts)))
            relative = str(final.relative_to(self.node.inbox))
        self.node.log("Telefon", "↓ " + relative)
        return relative, False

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
        if (self.state != "idle" or type(fields) is not list or not (len(fields) == 2 or (len(fields) == 3 and fields[2] == "resume" and self.files.owner))
                or type(fields[0]) is not str or not 0 < len(fields[0]) <= 1024
                or type(fields[1]) is not int or not 0 <= fields[1] <= TO_COMPUTER):
            raise ValueError("Invalid offer")
        self.refused += 1
        if self.refused > REFUSED:
            raise ValueError("Too many refused files")
        self.number, self.name, self.size = number, safe_name(fields[0]), fields[1]
        self.state = "asked"
        self.resume = len(fields) == 3
        self.key = (fields[0], self.size)
        if self.resume:
            self.files.emit("resumable", (self.name, self.size))
        elif self.trusted:
            self.decide(True)
        else:
            self.files.emit("file", (self.name, self.size))

    def decide(self, answer):
        if self.state != "asked":
            return
        if not answer:
            return self.refuse("refused")
        self.refused = 0
        self.trusted = self.trusted or (not self.resume and answer == "all")
        self.pos, self.hash = 0, hashlib.sha256()
        try:
            saved = self.files.store.take(self.files.owner, self.key) if self.resume else None
            if saved:
                self.path, self.handle, self.pos, self.hash = saved
            if self.size - self.pos + (1 << 20) > self.files.store.room():
                return self.refuse("full")
            if not saved:
                self.path, self.handle = self.files.store.create()
        except OSError:
            return self.refuse("failed")
        self.checkpoint = self.pos, self.hash.copy()
        self.flow = Transfer(self.size, self.pos, lambda: True)
        self.boundary = self.pos + self.flow.remaining_chunk
        self.window = C.create_string_buffer(24)
        self.state = "receiving"
        prefix = self.pos.to_bytes(4, "big") + self.hash.digest() if self.pos else b""
        self.files.send(b"Y" + self.number + prefix)

    def suspend(self):
        if self.state != "receiving" or not self.resume:
            return
        offset, digest = self.checkpoint
        if not offset:
            return
        try:
            self.handle.truncate(offset)
            self.handle.close()
            if self.files.store.retain(self.files.owner, self.key, self.path, offset, digest):
                self.path = None
        except OSError:
            pass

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
                if self.resume and self.pos < self.size:
                    self.checkpoint = self.pos, self.hash.copy()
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
                store = self.files.store
                duplicate = False
                if getattr(store, "organize", False) and Path(self.name).suffix.lower() in (
                    ".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".avif", ".mov", ".mp4", ".m4v"
                ):
                    name, duplicate = store.media_copy(self.path, self.name, self.hash.digest())
                else:
                    name = store.publish(self.path, self.name)
            except OSError:
                return self.refuse("failed")
            self.path = self.handle = None
            self.state = "idle"
            self.files.send(b"V" + number)
            self.files.emit("duplicate" if duplicate else "saved", name)


class FolderShare:
    """A fixed session inventory. Remote requests are indices, never paths."""

    def __init__(self, source, private):
        from extras import survey
        entries, _, self.skipped = survey(source, private)
        self.items = []
        rows = []
        for path, name, folder, meta in entries:
            if folder:
                continue
            if meta.st_size > TO_PHONE or meta.st_nlink != 1:
                self.skipped += 1
                continue
            if len(rows) == 100:
                raise ValueError("Wybierz folder zawierający do 100 plików.")
            self.items.append((path, meta))
            rows.append([name, meta.st_size])
        if not rows:
            raise ValueError("Brak dostępnych plików do 200 MiB.")
        self.label = entries[0][0].name
        self.token = secrets.token_bytes(16)
        self.packet = b"L" + self.token + json.dumps(rows, ensure_ascii=False).encode()
        if len(self.packet) > PART + 2:
            raise ValueError("Lista nazw jest za długa. Wybierz mniejszy folder.")

    @staticmethod
    def unchanged(before, now):
        return (os.path.samestat(before, now) and now.st_nlink == 1
                and stat.S_ISREG(now.st_mode) and before.st_size == now.st_size
                and before.st_mtime_ns == now.st_mtime_ns and before.st_ctime_ns == now.st_ctime_ns)

    def open(self, index):
        path, meta = self.items[index]
        if path.resolve(strict=True) != path or not self.unchanged(meta, path.lstat()):
            raise ValueError("File changed")
        handle = open(path, "rb", opener=lambda name, flags: os.open(
            name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)))
        try:
            if not self.unchanged(meta, os.fstat(handle.fileno())):
                raise ValueError("File changed")
            return handle, path.name, meta
        except BaseException:
            handle.close()
            raise


class Outgoing:
    def __init__(self, files):
        self.files = files
        self.queue = collections.deque()
        self.share_meta = None
        self.state, self.handle, self.count = "idle", None, 0

    def reset(self):
        if self.handle:
            self.handle.close()
        self.share_meta = None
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

    def offer(self):
        self.count += 1
        self.number = bytes((self.count % 256,))
        self.state = "offered"
        self.files.send(b"O" + self.number + json.dumps([self.name, self.size]).encode())

    def request(self, share, index):
        if self.state != "idle" or self.queue:
            return self.files.send(b"B0")
        try:
            self.handle, self.name, self.share_meta = share.open(index)
        except (OSError, ValueError, RuntimeError):
            return self.files.send(b"B1")
        self.size = self.share_meta.st_size
        self.offer()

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
            self.offer()
        while self.state == "sending":
            if self.share_meta and not FolderShare.unchanged(self.share_meta, os.fstat(self.handle.fileno())):
                return self.abandon("failed")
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
        self.share = None
        self.owner = None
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

    def publish_share(self, share):
        if self.outgoing.share_meta is not None:
            self.outgoing.abandon("stopped")
        self.share = share
        self.send(share.packet if share else b"L0")

    def receive(self, packet):
        tag, number, body = packet[:1], packet[1:2], packet[2:]
        if not number:
            raise ValueError("Short packet")
        if tag == b"G":
            if len(packet) != 18:
                raise ValueError("Invalid selection")
            if (not self.share or packet[1:17] != self.share.token
                    or packet[17] >= len(self.share.items)):
                return self.send(b"B1")
            return self.outgoing.request(self.share, packet[17])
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

    def close(self, interrupted=False):
        self.share = None
        if interrupted:
            self.incoming.suspend()
        self.outgoing.queue.clear()
        self.outgoing.reset()
        self.incoming.reset()
