import tempfile
import unittest
from pathlib import Path

from web.build import FILES, build, verify


class StaticAssets(unittest.TestCase):
    def test_isolated_staging(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "web"
            hashes = build(target)
            self.assertEqual(len(hashes), 10)
            self.assertEqual(list(verify(target)), hashes)
            with self.assertRaises(FileExistsError):
                build(target)
            surprise = target / "profile.json"
            surprise.touch()
            with self.assertRaises(ValueError):
                list(verify(target))
            surprise.unlink()
            (target / "app.js").write_text("different")
            with self.assertRaises(ValueError):
                list(verify(target))

    def test_desktop_bundle_has_every_asset_and_module(self):
        import ast

        import stage_desktop

        self.assertEqual({*stage_desktop.WEB, "peerweft.wasm"}, set(FILES))
        root = Path(stage_desktop.__file__).parent
        needed, unread = set(), ["launch"]
        while unread:
            name = unread.pop()
            # Bundles use the WASM engine and never load the native bindings.
            if name + ".py" in needed or name == "bindings" or not (root / f"{name}.py").is_file():
                continue
            needed.add(name + ".py")
            for node in ast.walk(ast.parse((root / f"{name}.py").read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    unread += [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    unread.append(node.module or "")
        self.assertEqual(needed, {f for f in stage_desktop.FILES if f.endswith(".py")})

    def test_fresh_launch_and_local_icon(self):
        import json
        root = Path(__file__).parent / "web"
        manifest = json.loads((root / "peerweft.webmanifest").read_text())
        for key in ("id", "start_url", "scope"):
            self.assertEqual(manifest[key], "/")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual([icon["src"] for icon in manifest["icons"]], ["/peerweft.svg"])
        self.assertIn("manifest-src 'self'", (root / "_headers").read_text())
        self.assertIn("worker-src 'none'", (root / "_headers").read_text())

    def test_policy(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "web"
            build(target)
            headers = (target / "_headers").read_text()
            for rule in ("frame-ancestors 'none'", "default-src 'none'", "connect-src 'self'",
                         "nosniff", "no-referrer", "camera=()", "microphone=()", "no-store"):
                self.assertIn(rule, headers)
            self.assertNotIn("'unsafe-inline'", headers)
            self.assertNotIn("'unsafe-eval'", headers)

    def test_offline_response_verification(self):
        from web.verify import TYPES, check

        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "web"
            build(target)
            policy = (target / "_headers").read_text().split("\n", 1)[1]
            (target / "_headers").unlink()
            for asset in list(target.iterdir()):
                mime = sorted(TYPES[asset.suffix])[0]
                (target / (asset.name + ".headers")).write_text(
                    f"HTTP/2 200\nContent-Type: {mime}\n" + policy)
            check(target)
            head = target / "index.html.headers"
            original = head.read_text()
            for bad in (original.replace("200", "302", 1),
                        original.replace("frame-ancestors 'none'", ""),
                        original.replace("text/html", "text/plain"),
                        original + "Referrer-Policy: unsafe-url\n"):
                head.write_text(bad)
                with self.assertRaises(ValueError):
                    check(target)
            head.write_text(original)
            js = target / "app.js"
            js.write_bytes(b"x" + js.read_bytes()[1:])
            with self.assertRaises(ValueError):
                check(target)
