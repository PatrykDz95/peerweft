import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from node import Node
from profiles import MARKER, claim, prepare_fresh, selected


class Profiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "name").write_text("Laptop", encoding="utf-8")

    def test_isolated_identity(self):
        old = Node(self.root, "Laptop", host="127.0.0.1", discover=False)
        old.close()
        key = (self.root / "private.pem").read_bytes()
        (self.root / "peers.json").write_text('{"previous": {}}')
        (self.root / "topics.json").write_text('["private"]')
        (old.inbox / "keep").write_text("original")
        path = prepare_fresh(self.root, self.root, "Laptop")
        self.assertEqual(selected(self.root), path)
        fresh = Node(path, "Laptop", host="127.0.0.1", discover=False)
        self.addCleanup(fresh.close)
        self.assertNotEqual(fresh.uid, old.uid)
        self.assertFalse(fresh.peers or fresh.topics or fresh.history())
        self.assertFalse(list(fresh.inbox.iterdir()))
        self.assertEqual((old.inbox / "keep").read_text(), "original")
        self.assertEqual((self.root / "private.pem").read_bytes(), key)
        self.assertEqual((self.root / "peers.json").read_text(), '{"previous": {}}')

    def test_selector_failure_keeps_previous_profile(self):
        previous = prepare_fresh(self.root, self.root, "Laptop")
        with patch.object(Path, "replace", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                prepare_fresh(self.root, previous, "Laptop")
        self.assertEqual(selected(self.root), previous)
        self.assertFalse(list(self.root.glob(".selector-*")))

    def test_one_process_owns_a_folder(self):
        first = claim(self.root)
        self.assertTrue(first)
        self.assertIsNone(claim(self.root))
        code = "import sys, profiles; sys.exit(3 if profiles.claim(sys.argv[1]) is None else 0)"
        command = [sys.executable, "-c", code, str(self.root)]
        self.assertEqual(subprocess.run(command, cwd=Path(__file__).parent).returncode, 3)
        first.close()
        self.assertEqual(subprocess.run(command, cwd=Path(__file__).parent).returncode, 0)
        again = claim(self.root)
        self.assertTrue(again)
        again.close()

    def test_reject_invalid_selector_and_missing_keys(self):
        for name in ("../other", "", "profile-" + "0"*32):
            (self.root / MARKER).write_text(name)
            with self.assertRaises(ValueError):
                selected(self.root)
