import shutil
import tempfile
import unittest
from pathlib import Path

from windows_trial import FILES, REQUIRED, ROOT, WEB, validate


class WindowsTrial(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        for name in REQUIRED:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        for name in [*FILES, *("web/" + item for item in WEB)]:
            shutil.copyfile(ROOT / name, self.root / "runtime" / name)
        validate(self.root)

    def test_refuse_local_state_and_code_injection(self):
        for name in ("private.pem", "key-store.json", "peers.json", "sitecustomize.py",
                     "profile-" + "0" * 32, "active-profile", "other._pth", "extra.dll", "web/extra.js"):
            with self.subTest(name=name):
                f = self.root / "runtime" / name
                f.touch()
                with self.assertRaises(ValueError):
                    validate(self.root)
                f.unlink()

    def test_require_phone_engine_and_unmodified_app(self):
        for name in ("runtime/peerweft.wasm", "runtime/web/app.js", "runtime/keystore.py"):
            path = self.root / name
            data = path.read_bytes()
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                validate(self.root)
            path.write_bytes(data)
        (self.root / "runtime/pythonw.exe").unlink()
        with self.assertRaises(ValueError):
            validate(self.root)
