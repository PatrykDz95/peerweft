import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from folder_sync import MAX_BYTES, distinct, inspect, pack, publish, unpack
from test_node import Pair


class SyncTests(Pair):
    def setUp(self):
        super().setUp()
        self.left = self.path / "left"
        self.right = self.path / "right"
        for root in (self.left, self.right):
            root.mkdir()
        self.a.sync.allow(self.key, self.left)

    def sync(self):
        return self.a.sync.start(self.key)

    def grant(self):
        self.b.sync.allow(self.a.uid, self.right)

    def test_roundtrip(self):
        self.grant()
        (self.left / "one").mkdir()
        f = self.left / "one" / "a.txt"
        g = self.right / "one" / "a.txt"
        f.write_bytes(os.urandom(600001))
        (self.right / "empty").touch()
        self.sync()
        self.assertEqual(f.read_bytes(), g.read_bytes())
        self.assertTrue((self.left / "empty").exists())
        self.wait(lambda: not self.b.sync.busy.locked())
        before = f.read_bytes()
        g.write_bytes(b"edited")
        self.b.sync.start(self.a.uid)
        self.assertEqual(f.read_bytes(), b"edited")
        old, = (self.left / ".peerweft-versions").glob("*/one/a.txt")
        self.assertEqual(old.read_bytes(), before)
        self.wait(lambda: not self.a.sync.busy.locked())
        f.write_bytes(b"left")
        g.write_bytes(b"right")
        self.assertIn("Pominięto: 1", self.sync())
        self.assertEqual((f.read_bytes(), g.read_bytes()), (b"left", b"right"))
        self.wait(lambda: not self.b.sync.busy.locked())
        self.assertIn("Pominięto: 1", self.sync())

    def test_deletion(self):
        self.grant()
        (self.left / "x").write_bytes(b"keep")
        self.sync()
        self.wait(lambda: not self.b.sync.busy.locked())
        (self.right / "x").unlink()
        self.assertIn("Pominięto: 1", self.sync())
        self.assertFalse((self.right / "x").exists())
        self.assertEqual((self.left / "x").read_bytes(), b"keep")

    def test_no_inherited_permission(self):
        self.b.peers[self.a.uid]["auto"] = True
        (self.left / "x").write_bytes(b"secret")
        with self.assertRaises((OSError, ValueError, EOFError)):
            self.sync()
        self.grant()
        self.b.ask = lambda _: False
        with self.assertRaises((OSError, ValueError, EOFError)):
            self.sync()
        self.assertFalse(list(self.right.iterdir()))

    def test_withdraw_during_preview(self):
        self.grant()
        (self.left / "x").write_bytes(b"secret")
        def revoke(_):
            self.a.sync.allow(self.key, None)
            return True
        self.a.ask = revoke
        with self.assertRaises((OSError, ValueError)):
            self.sync()
        self.assertFalse(list(self.right.iterdir()))

    def test_unsupported_disk_leaves_original_in_place(self):
        self.grant()
        (self.left / "doc").write_bytes(b"first")
        self.sync()
        self.wait(lambda: not self.b.sync.busy.locked())
        (self.left / "doc").write_bytes(b"second")
        with patch("folder_sync.os.link", side_effect=OSError("unsupported")), self.assertRaises((OSError, ValueError)):
            self.sync()
        self.assertEqual((self.right / "doc").read_bytes(), b"first")
        self.assertFalse((self.right / ".peerweft-versions").exists())

    def test_edit_after_preview(self):
        self.grant()
        f = self.left / "x"
        f.write_bytes(b"first")
        def change(_):
            f.write_bytes(b"different")
            return True
        self.a.ask = change
        with self.assertRaises((OSError, ValueError)):
            self.sync()
        self.assertFalse((self.right / "x").exists())

    def test_corrupted_transfer_and_recovery(self):
        from wire import send
        self.grant()
        (self.left / "data.bin").write_bytes(b"correct")
        def broken(sock, kind, data):
            send(sock, kind, b"damaged" if data == b"correct" else data)
        with patch("folder_sync.send", broken), self.assertRaises((OSError, ValueError)):
            self.sync()
        self.wait(lambda: not self.b.sync.busy.locked())
        self.assertFalse(list(self.right.iterdir()))
        self.sync()
        self.assertEqual((self.right / "data.bin").read_bytes(), b"correct")

    def test_forget_clears_grant_and_pause_invalidates_plan(self):
        self.grant()
        (self.left / "x").write_bytes(b"copy")
        def interrupt(_):
            self.b.paused = True
            self.b.paused = False
            return True
        self.b.ask = interrupt
        with self.assertRaises((OSError, ValueError)):
            self.sync()
        self.assertFalse(list(self.right.iterdir()))
        self.a.forget(self.key)
        self.assertNotIn(self.key, self.a.sync.grants)

    def test_reject_profile_and_redirects(self):
        for path in (self.a.path, self.a.inbox, self.path):
            with self.assertRaises(ValueError):
                self.a.sync.allow(self.key, path)
        self.grant()
        try:
            (self.right / "jump").symlink_to(self.a.path, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with self.assertRaises((OSError, ValueError)):
            self.sync()


class InventoryTests(unittest.TestCase):
    def test_paths_and_limits(self):
        for names in (["Foo/x", "foo/y"], ["é", "e\u0301"], ["x", "x/y"], ["../x"],
                      ["/x"], ["a\\b"], ["C:/x"], ["a/.env"], ["a/CON"], ["foo~1/x"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                distinct(names)
        for packet in (b"", bytes(17), pack(bytes(16), {"x": (MAX_BYTES + 1, bytes(32))}),
                       bytes(16) + (bytes(36) + b"x\0") * 2):
            with self.assertRaises(ValueError):
                unpack(packet)

    def test_changed_during_hash(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x"
            path.write_bytes(b"before")
            with self.assertRaises(ValueError):
                inspect(path, lambda: path.write_bytes(b"after"))

    def test_race_and_failed_publish(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            f = root / "a"
            f.write_bytes(b"one")
            staged = root / ".stage"
            staged.write_bytes(b"two")
            check = lambda: None
            before = inspect(f, check)
            with self.assertRaises(FileExistsError):
                publish(root, "a", staged, None, check)
            link = os.link
            def fail(path, dest):
                if path == staged:
                    raise OSError("no space")
                link(path, dest)
            with patch("folder_sync.os.link", fail), self.assertRaises(OSError):
                publish(root, "a", staged, before, check)
            self.assertEqual(f.read_bytes(), b"one")
