import json
import os
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import invitation
import keystore
from node import Node
from profiles import open_identity, prepare_fresh, selected
from wire import context, identity


class Memory:
    """A key store that outlives the process, like the real ones."""

    passwords = {}
    broken = None

    def put(self, ident, secret):
        if self.broken:
            raise keystore.Unavailable(self.broken)
        self.passwords[ident] = secret
        return ""

    def get(self, ident, _):
        if ident not in self.passwords:
            raise keystore.Unavailable("missing")
        return self.passwords[ident]

    def delete(self, ident):
        self.passwords.pop(ident, None)


def memory():
    return "keychain"


def missing():
    raise keystore.Unavailable("no store")


def restart():
    keystore._open.clear()


class Profile(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.key = self.root / keystore.KEY
        self.record = self.root / keystore.RECORD
        Memory.passwords, Memory.broken = {}, None
        for patcher in (patch.dict(keystore.STORES, keychain=Memory),
                        patch.dict(keystore._open, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def leftovers(self):
        return list(self.root.glob(".key-*"))


class Protection(Profile):
    def test_new_key_is_never_written_in_plain(self):
        written = []
        original = os.fsync
        with patch.object(os, "fsync", lambda fd: (original(fd), written.append(
                [p.read_bytes() for p in self.root.iterdir()]))):
            self.assertIsNone(open_identity(self.root, memory))
        self.assertTrue(written)
        self.assertFalse(any(b"BEGIN PRIVATE KEY" in data for step in written for data in step))
        self.assertTrue(self.key.read_bytes().startswith(keystore.ENCRYPTED))
        self.assertEqual(keystore.protection(self.root), "keychain")
        secret, = Memory.passwords.values()
        self.assertNotIn(secret, self.record.read_bytes() + self.key.read_bytes())
        if os.name != "nt":
            for path in (self.key, self.record):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_existing_profile_keeps_its_identity(self):
        node = Node(self.root, "Laptop", host="127.0.0.1", discover=False)
        node.close()
        plain = self.key.read_bytes()
        self.assertIsNone(open_identity(self.root, memory))
        self.assertNotEqual(self.key.read_bytes(), plain)
        self.assertFalse(self.leftovers())
        restart()
        again = Node(self.root, "Laptop", host="127.0.0.1", discover=False)
        self.addCleanup(again.close)
        self.assertEqual(again.uid, node.uid)
        # The second start changes nothing.
        before = self.key.read_bytes(), self.record.read_bytes()
        self.assertIsNone(open_identity(self.root, memory))
        self.assertEqual((self.key.read_bytes(), self.record.read_bytes()), before)
        self.assertEqual(len(Memory.passwords), 1)

    def test_encrypted_peers_pair_and_sign(self):
        folders = [self.root / name for name in "ab"]
        nodes = []
        for folder in folders:
            folder.mkdir()
            open_identity(folder, memory)
            nodes.append(Node(folder, folder.name, lambda _: True, "127.0.0.1", False))
            self.addCleanup(nodes[-1].close)
        restart()
        a, b = nodes
        b.toggle_invitation()
        self.assertEqual(a.pair("127.0.0.1", b.pairport), b.uid)
        self.assertIn("Czat", a.ping(b.uid)["services"])
        signed = invitation.sign(a.path, b"{}")
        self.assertEqual(invitation.verify(signed, a.pem), b"{}")

    def test_interrupted_upgrade(self):
        identity(self.root)
        plain = self.key.read_bytes()
        replace = os.replace
        for stop in (0, 1):
            calls = []

            def crash(source, target):
                calls.append(target)
                if len(calls) > stop:
                    raise OSError("power loss")
                replace(source, target)

            with patch.object(os, "replace", crash):
                self.assertEqual(open_identity(self.root, memory), "power loss")
            restart()
            # Whatever was reached, the old key still opens the profile.
            self.assertEqual(self.key.read_bytes(), plain)
            context(self.root, True)
            self.assertFalse(self.leftovers())
        self.assertIsNone(open_identity(self.root, memory))
        restart()
        context(self.root, True)
        self.assertEqual(len(Memory.passwords), 1)

    def test_store_that_forgets_is_not_trusted(self):
        identity(self.root)
        plain = self.key.read_bytes()
        with patch.object(Memory, "get", lambda *_: b"other"):
            self.assertTrue(open_identity(self.root, memory))
        self.assertEqual(self.key.read_bytes(), plain)
        self.assertFalse(self.record.exists() or Memory.passwords)

    def test_no_store_falls_back_only_for_plain_keys(self):
        self.assertEqual(open_identity(self.root, missing), "no store")
        self.assertIsNone(keystore.protection(self.root))
        if os.name != "nt":
            self.key.chmod(0o644)
            open_identity(self.root, missing)
            self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        other = self.root / "other"
        other.mkdir()
        Memory.broken = "refused"
        self.assertEqual(open_identity(other, memory), "refused")
        context(other, True)
        self.assertFalse((other / keystore.RECORD).exists())
        Memory.broken = None
        # The next start with a working store catches up.
        self.assertIsNone(open_identity(self.root, memory))
        self.assertEqual(keystore.protection(self.root), "keychain")

    def test_foreign_key_is_not_encrypted(self):
        other = self.root / "other"
        other.mkdir()
        identity(self.root)
        identity(other)
        self.key.write_bytes((other / keystore.KEY).read_bytes())
        with self.assertRaises(ValueError):
            open_identity(self.root, memory)
        self.assertFalse(Memory.passwords)


class History(Profile):
    def node(self):
        node = Node(self.root, "Laptop", host="127.0.0.1", discover=False)
        self.addCleanup(node.close)
        return node

    def disk(self):
        return b"".join(p.read_bytes() for p in self.root.glob("activity.db*"))

    def test_messages_are_not_readable_on_disk(self):
        node = self.node()
        node.log("Anna", "stara wiadomość tajne-1")
        self.assertIn(b"tajne-1", self.disk())
        node.close()
        open_identity(self.root, memory)
        restart()
        node = self.node()
        self.assertEqual(node.history()[0][1:], ("Anna", "stara wiadomość tajne-1"))
        node.log("Bartek", "nowa tajne-2")
        self.assertEqual(node.history()[0][1:], ("Bartek", "nowa tajne-2"))
        node.close()
        data = self.disk()
        for text in (b"tajne", b"Anna", b"Bartek"):
            self.assertNotIn(text, data)

    def test_chat_binding_is_sealed_and_restored(self):
        open_identity(self.root, memory)
        node = self.node()
        key = "a" * 64
        node.log("Laptop", "↑ confidential", chat_peer=key)
        node.close()
        for value in (key.encode(), b"confidential", b"Laptop"):
            self.assertNotIn(value, self.disk())
        restart()
        node = self.node()
        node.peers[key] = {"name": "Renamed"}
        self.assertEqual(node.conversation(key)[0][1], "↑ confidential")
        self.assertEqual(node.history()[0][1], "Laptop")

    def test_changed_or_moved_entry_is_reported(self):
        open_identity(self.root, memory)
        node = self.node()
        for text in ("pierwsza", "druga"):
            node.log("Anna", text)
        first, second = (row[0] for row in node.db.execute("select what from log order by rowid"))
        with node.db:
            node.db.execute("update log set what=? where rowid=1", (second,))
            node.db.execute("update log set what=? where rowid=2", (second[:-1] + b"x",))
        for entry in node.history():
            self.assertEqual(entry[1:], ("Peerweft", "Nie można odczytać wpisu"))
        with node.db:
            node.db.execute("update log set what=? where rowid=1", (first,))
        self.assertEqual(node.history()[1][2], "pierwsza")


class Lockout(Profile):
    def setUp(self):
        super().setUp()
        open_identity(self.root, memory)
        restart()
        self.saved = self.key.read_bytes()

    def refused(self):
        for use in (lambda: context(self.root, True), lambda: invitation.sign(self.root, b"{}"),
                    lambda: open_identity(self.root, memory),
                    lambda: open_identity(self.root, missing)):
            with self.assertRaises(keystore.Locked) as caught:
                use()
            for secret in Memory.passwords.values():
                self.assertNotIn(secret.decode(), str(caught.exception))
        self.assertEqual(self.key.read_bytes(), self.saved)

    def test_copied_folder_does_not_open(self):
        Memory.passwords.clear()
        self.refused()

    def test_wrong_password(self):
        Memory.passwords = dict.fromkeys(Memory.passwords, b"0" * 64)
        self.refused()

    def test_damaged_record(self):
        good = json.loads(self.record.read_text())
        for bad in (b"", b"[]", b"\xff", b"{}", b"x" * 20000,
                    *(json.dumps({**good, **change}).encode() for change in (
                        {"version": 2}, {"version": True}, {"store": "plain"}, {"store": []},
                        {"id": "../x"}, {"id": good["id"] + "\n"}, {"blob": None}, {"extra": 1}))):
            with self.subTest(bad=bad[:40]):
                self.record.write_bytes(bad)
                self.refused()
        self.record.unlink()
        self.refused()

    def test_new_profile_is_the_way_out(self):
        Memory.passwords.clear()
        (self.root / "name").write_text("Laptop", encoding="utf-8")
        path = prepare_fresh(self.root, self.root, "Laptop", memory)
        self.assertEqual(selected(self.root), path)
        self.assertEqual(keystore.protection(path), "keychain")
        self.assertEqual(self.key.read_bytes(), self.saved)
        restart()
        Memory.passwords.clear()
        with self.assertRaises(keystore.Locked):
            selected(self.root)
        self.assertNotEqual(prepare_fresh(self.root, path, "Laptop", memory), path)

    def test_no_password_prompt_on_a_terminal(self):
        # OpenSSL asks on the terminal when nobody supplies a password.
        with patch.object(ssl.SSLContext, "load_cert_chain") as load:
            with self.assertRaises(ValueError):
                Memory.passwords.clear()
                context(self.root, True)
            load.assert_not_called()


@unittest.skipUnless(sys.platform == "win32" or os.getenv("PW_SYSTEM_KEYS"),
                     "set PW_SYSTEM_KEYS=1 to use the key store of this account")
class System(unittest.TestCase):
    """Real store. Removes its entry afterwards."""

    def test_round_trip_across_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(open_identity(root))
            record = json.loads((root / keystore.RECORD).read_text())
            store = keystore.STORES[record["store"]]()
            try:
                self.assertEqual(record["store"], keystore.system())
                child = subprocess.run(
                    [sys.executable, "-c", "import sys, pathlib, wire;"
                     "wire.context(pathlib.Path(sys.argv[1]), True)", directory],
                    cwd=Path(__file__).parent, stdin=subprocess.DEVNULL, timeout=60)
                self.assertEqual(child.returncode, 0)
                restart()
                with self.assertRaises(OSError):
                    store.get("0" * 32, record["blob"])
            finally:
                store.delete(record["id"])
            if record["store"] != "dpapi":
                with self.assertRaises(keystore.Locked):
                    context(root, True)


if __name__ == "__main__":
    unittest.main()
