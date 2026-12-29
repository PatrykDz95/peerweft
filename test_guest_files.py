"""Both ends of the guest file protocol, without a network."""
import hashlib
import json
import tempfile
import threading
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import guest_files
from guest_files import Files, Store, safe_name
from wire import core

BLOCK = 262144


class Side:
    def __init__(self, root, name):
        path = root / name
        (path / "Odebrane").mkdir(parents=True)
        self.log = []
        self.node = SimpleNamespace(path=path, inbox=path / "Odebrane", lock=threading.RLock(),
                                    log=lambda *a: self.log.append(a))
        self.out, self.events = deque(), []
        self.files = Files(self.out.append, lambda *e: self.events.append(e), Store(self.node), core)

    def names(self):
        return [kind for kind, _ in self.events if kind != "progress"]


class GuestFiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.a, self.b = Side(self.root, "a"), Side(self.root, "b")
        for side in (self.a, self.b):
            self.addCleanup(side.files.close)

    def file(self, name, size):
        path = self.root / name
        path.write_bytes(bytes(i % 251 for i in range(min(size, 1000))) * (size // 1000 + 1))
        with path.open("r+b") as f:
            f.truncate(size)
        return path

    def step(self):
        for source, target in ((self.a, self.b), (self.b, self.a)):
            if source.out:
                target.files.receive(source.out.popleft())

    def settle(self):
        while self.a.out or self.b.out:
            self.step()

    def begin(self, name="demo.jpg", size=BLOCK):
        path = self.file(name, size)
        self.a.files.add(path)
        self.a.files.pump()
        self.settle()
        return path

    def inbox(self, side):
        return sorted(p.name for p in side.node.inbox.iterdir())

    def leftovers(self):
        return [p.name for s in (self.a, self.b) for p in s.node.path.glob("*.part")]

    def test_resume_scope_expiry_cancel_and_revocation(self):
        from unittest.mock import patch
        node, files = self.b.node, self.b.files
        node.closed = threading.Event()
        self.addCleanup(guest_files.discard_resume, node)
        offer = b'Ox["a",300000,"resume"]'
        with self.assertRaises(ValueError):
            files.receive(offer)
        owner = ("https://one.example/", "A" * 64)
        files.owner = owner
        for action in ("expire", "revoke", "cancel", "change"):
            files.receive(offer)
            files.decide("all")
            for _ in range(16):
                files.receive(b"Dx" + bytes(16384))
            path = files.incoming.path
            if action == "cancel":
                files.stop()
            else:
                files.close(interrupted=True)
                self.assertTrue(path.exists())
                key = ("a", 300000)
                self.assertIsNone(files.store.take(("other", owner[1]), key))
                self.assertIsNone(files.store.take(owner, ("b", 300000)))
                if action == "expire":
                    with patch("guest_files.time.monotonic", return_value=node.guest_resume[6]):
                        self.assertIsNone(files.store.take(owner, key))
                elif action == "change":
                    path.write_bytes(b"changed")
                    self.assertIsNone(files.store.take(owner, key))
                else:
                    guest_files.discard_resume(node, owner)
            self.assertFalse(path.exists())

    def test_share_only_serves_explicit_unchanged_files(self):
        folder = self.root / "shared"
        folder.mkdir()
        (folder / ".hidden").write_bytes(b"private")
        visible = folder / "test.txt"
        visible.write_bytes(b"original")
        files = self.b.files
        share = guest_files.FolderShare(folder, self.b.node.path)
        self.assertEqual(len(share.items), 1)
        self.assertNotIn(b".hidden", share.packet)
        self.assertNotIn(str(self.root).encode(), share.packet)
        files.publish_share(share)
        get = b"G" + share.token + bytes([0])
        with self.assertRaises(ValueError):
            files.receive(b"G../secret")
        for bad in (b"G" + bytes(17), get[:-1] + bytes([1])):
            files.receive(bad)
            self.assertEqual(self.b.out[-1], b"B1")
        files.receive(get)
        self.assertEqual(self.b.out[-1][:1], b"O")
        files.receive(get)
        self.assertEqual(self.b.out[-1], b"B0")
        files.publish_share(None)
        self.assertEqual(files.outgoing.state, "idle")
        self.assertEqual(self.b.out[-2][:1], b"C")
        files.receive(get)
        self.assertEqual(self.b.out[-1], b"B1")
        files.publish_share(share)
        visible.write_bytes(b"changed")
        files.receive(get)
        self.assertEqual(self.b.out[-1], b"B1")
        with self.assertRaises(ValueError):
            guest_files.FolderShare(self.b.node.path, self.b.node.path)

    def test_share_rejects_replaced_files_and_oversized_inventory(self):
        folder = self.root / "photos"
        folder.mkdir()
        item = folder / "test"
        item.write_bytes(b"photo")
        share = guest_files.FolderShare(folder, self.b.node.path)
        item.rename(folder / "old")
        item.write_bytes(b"other")
        with self.assertRaises(ValueError):
            share.open(0)
        for i in range(100):
            (folder / str(i)).touch()
        with self.assertRaises(ValueError):
            guest_files.FolderShare(folder, self.b.node.path)

    def test_session_media_archive(self):
        store = self.b.files.store
        self.assertFalse(store.organize)
        store.organize = True
        def upload(name, size):
            self.begin(name, size)
            self.b.files.decide(True)
            self.settle()
            return self.b.events[-1]
        kind, saved = upload("trip.heic", 123)
        self.assertEqual(kind, "saved")
        self.assertEqual(Path(saved).parts[0], "Telefon")
        original = self.b.node.inbox / saved
        self.assertEqual(original.stat().st_size, 123)
        self.assertEqual(upload("another.heic", 123), ("duplicate", saved))
        self.assertEqual(self.a.events[-1], ("sent", "another.heic"))
        kind, other = upload("trip.heic", 128)
        self.assertNotEqual(other, saved)
        self.assertEqual(original.stat().st_size, 123)
        original.write_bytes(b"edited")
        self.assertEqual(upload("new.mov", 123)[0], "saved")
        self.assertEqual(upload("plain.txt", 12), ("saved", "plain.txt"))
        self.assertFalse(self.leftovers())

    def test_archive_rejects_redirect(self):
        outside = self.root / "other"
        outside.mkdir()
        try:
            (self.b.node.inbox / "Telefon").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        self.b.files.store.organize = True
        self.begin("photo.jpg", 20)
        self.b.files.decide(True)
        self.settle()
        self.assertEqual(self.b.names()[-1], "failed")
        self.assertFalse(list(outside.iterdir()))
        self.assertFalse(self.leftovers())

    def test_sizes_and_receipts(self):
        for size in (0, 1, 16384, 16385, BLOCK - 1, BLOCK, BLOCK + 1, 3 * BLOCK + 7):
            with self.subTest(size=size):
                path = self.begin(f"{size}.bin", size)
                self.assertEqual(self.b.events[-1], ("file", (path.name, size)))
                self.assertFalse((self.b.node.inbox / path.name).exists())
                self.b.files.decide(True)
                self.settle()
                self.assertEqual((self.b.node.inbox / path.name).read_bytes(), path.read_bytes())
                self.assertEqual(self.a.events[-1], ("sent", path.name))
                self.assertEqual(self.b.names()[-1], "saved")
        self.assertFalse(self.leftovers())

    def test_both_directions_at_once(self):
        paths = [self.file(n, 2 * BLOCK + i) for i, n in enumerate(("up.bin", "down.bin"))]
        for side, path in zip((self.a, self.b), paths):
            side.files.add(path)
            side.files.pump()
        self.settle()
        for side in (self.a, self.b):
            side.files.decide(True)
        self.settle()
        for side, path in zip((self.b, self.a), paths):
            self.assertEqual((side.node.inbox / path.name).read_bytes(), path.read_bytes())

    def test_queue_continues_after_a_refusal(self):
        for i in range(4):
            self.a.files.add(self.file(f"{i}.txt", i))
        for i, answer in enumerate((False, True, "all", None)):
            self.a.files.pump()
            self.settle()
            if answer is not None:
                self.b.files.decide(answer)
                self.settle()
        self.assertEqual(self.inbox(self.b), ["1.txt", "2.txt", "3.txt"])
        self.assertEqual([k for k in self.a.names()], ["declined", "sent", "sent", "sent"])
        # The last file needed no question.
        self.assertEqual(self.b.names().count("file"), 3)

    def test_endless_refused_offers(self):
        with self.assertRaises(ValueError):
            for i in range(guest_files.REFUSED + 1):
                self.b.files.receive(bytes((79, i)) + b'["x",1]')
                self.b.files.decide(False)
        self.assertEqual(self.b.names().count("refused"), guest_files.REFUSED)

    def test_existing_files_are_never_replaced(self):
        existing = self.b.node.inbox / "demo.jpg"
        existing.write_text("mine")
        self.begin()
        self.b.files.decide(True)
        self.settle()
        self.assertEqual(existing.read_text(), "mine")
        self.assertEqual(len(self.inbox(self.b)), 2)
        self.assertTrue(self.b.log[0][1].endswith("-demo.jpg"))

    def test_window_bounds_unread_data(self):
        self.begin(size=8 * BLOCK)
        self.b.files.decide(True)
        self.a.files.receive(self.b.out.popleft())
        for _ in range(5):
            self.a.files.pump()
        self.assertEqual(sum(len(p) - 2 for p in self.a.out), 512 * 1024)

    def test_cancel_from_either_side_and_start_again(self):
        for canceller in (self.a, self.b):
            with self.subTest(side=canceller is self.a):
                self.begin(size=8 * BLOCK)
                self.b.files.decide(True)
                for _ in range(20):
                    self.step()
                canceller.files.stop()
                # A new file starts while packets of the old one are still on the way.
                fresh = self.file("fresh.txt", 5)
                self.a.files.add(fresh)
                for _ in range(200):
                    self.step()
                    self.a.files.pump()
                self.settle()
                self.b.files.decide(True)
                self.settle()
                self.assertIn("stopped", self.a.names())
                self.assertIn("stopped", self.b.names())
                self.assertEqual(self.a.events[-1], ("sent", "fresh.txt"))
                self.assertFalse(self.leftovers())
                self.assertNotIn("demo.jpg", self.inbox(self.b))
                self.a.events.clear()
                self.b.events.clear()

    def test_late_acceptance_belongs_to_the_old_file(self):
        self.begin("old.txt", 5)
        self.b.files.decide(True)
        late = self.b.out.popleft()
        self.a.files.stop()
        self.a.files.add(self.file("new.txt", 5))
        self.a.files.pump()
        self.a.files.receive(late)
        self.assertEqual(self.a.files.outgoing.state, "offered")

    def test_wrong_digest_and_protocol_violations(self):
        def offered(size=5):
            side = Side(self.root, f"x{len(list(self.root.iterdir()))}")
            self.addCleanup(side.files.close)
            side.files.receive(b"O\x01" + json.dumps(["x", size]).encode())
            return side

        side = offered()
        side.files.decide(True)
        side.files.receive(b"D\x01hello")
        with self.assertRaises(ValueError):
            side.files.receive(b"E\x01" + hashlib.sha256(b"other").digest())
        side.files.close()
        self.assertFalse(self.inbox(side))
        self.assertFalse(list(side.node.path.glob("*.part")))
        for packets in ([b"D\x01hello"], [b"E\x01" + bytes(32)], [b"O\x02" + b'["y",1]'],
                        [b"Z\x01"], [b"D"], [b""]):
            with self.subTest(packets), self.assertRaises(ValueError):
                side = offered()
                for p in packets:
                    side.files.receive(p)
        for packet in (b"D\x01", b"D\x01too long", b"E\x01" + hashlib.sha256(b"").digest()):
            with self.subTest(packet), self.assertRaises(ValueError):
                side = offered()
                side.files.decide(True)
                side.files.receive(packet)
        for fields in (["x"], ["x", 1, 2], [5, 1], ["x", -1], ["x", True], ["x", 1.5], ["", 1],
                       ["x", guest_files.TO_COMPUTER + 1], {"x": 1}):
            with self.subTest(fields), self.assertRaises(ValueError):
                self.b.files.receive(b"O\x01" + json.dumps(fields).encode())
        self.begin(size=8 * BLOCK)
        for packet in (b"Y\x01x", b"V\x01", b"K\x01" + b"9999999", b"K\x01-1", b"K\x010"):
            with self.subTest(packet):
                self.a.files.outgoing.state = "sending" if packet[:1] != b"V" else "offered"
                self.a.files.outgoing.window = guest_files.C.create_string_buffer(24)
                with self.assertRaises(ValueError):
                    self.a.files.receive(packet)
        # Unknown numbers are leftovers, not violations.
        for tag in b"YNKV":
            self.a.files.receive(bytes((tag, 77)))

    def test_full_or_failing_disk_declines(self):
        self.begin("big.bin", BLOCK)
        self.b.files.store.room = lambda: BLOCK
        self.b.files.decide(True)
        self.settle()
        self.assertEqual((self.a.events[-1][0], self.b.events[-1][0]), ("declined", "full"))
        self.b.files.store.room = lambda: 1 << 40
        self.begin("big.bin", 8 * BLOCK)
        self.b.files.decide(True)
        self.step()

        class Broken:
            def write(self, _):
                raise OSError(28, "No space left on device")

            def close(self):
                pass

        self.b.files.incoming.handle.close()
        self.b.files.incoming.handle = Broken()
        self.settle()
        self.assertEqual((self.a.events[-1][0], self.b.events[-1][0]), ("stopped", "failed"))
        self.assertFalse(self.leftovers())

    def test_source_file_shrinks_or_disappears(self):
        path = self.begin("shrinks.bin", 8 * BLOCK)
        self.b.files.decide(True)
        with path.open("r+b") as f:
            f.truncate(1000)
        self.settle()
        self.assertEqual((self.a.names()[-1], self.b.names()[-1]), ("failed", "stopped"))
        gone = self.file("gone.bin", 5)
        self.a.files.add(gone)
        gone.unlink()
        self.a.files.pump()
        self.assertEqual(self.a.events[-1], ("failed", "gone.bin"))
        self.a.files.add(self.root)
        self.assertEqual(self.a.names()[-1], "unsuitable")

    def test_what_a_crash_left_is_deleted_at_the_next_start(self):
        from node import Node

        self.begin()
        self.b.files.decide(True)
        self.assertEqual(len(self.leftovers()), 1)
        resumable = self.b.node.path / ("0" * 64 + "1" * 64 + ".part")
        resumable.write_bytes(b"kept for a paired computer")
        # As if the process had ended here: the file is closed, but still there.
        self.b.files.incoming.handle.close()
        Node(self.b.node.path, "PC", host="127.0.0.1", discover=False).close()
        self.assertEqual(self.leftovers(), [resumable.name])

    def test_names_from_a_phone(self):
        self.assertEqual(safe_name("Zdjęcie 🌲.HEIC"), "Zdjęcie 🌲.HEIC")
        self.assertEqual(safe_name("Zrzut 14:30?.png"), "Zrzut 14_30_.png")
        self.assertEqual(safe_name("../../etc/passwd"), "_.._etc_passwd")
        for bad in ("..", "CON", "...", "\x00", "a" * 500):
            with self.subTest(bad):
                name = safe_name(bad)
                self.assertNotIn("/", name)
                self.assertTrue(name.strip(". "))
