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

    def test_explicit_pages_preflight(self):
        from unittest.mock import patch
        from web.verify import HERE, ROOT, TYPES, check_pages, headers
        from io import BytesIO

        policy = headers((HERE / "_headers").read_text().split("\n", 1)[1])

        class Response(BytesIO):
            status = 200

            def getheader(self, key, default):
                return default

            def getheaders(self):
                return [*policy.items(), ("content-type", sorted(TYPES[self.path.suffix])[0])]

        with patch("web.verify.http.client.HTTPSConnection") as https:
            for label in ("bad.example", "", "-bad", "x:443", "bad/path", "a#secret", "a" * 64):
                with self.assertRaises(ValueError):
                    check_pages(label)
            https.assert_not_called()
            connection = https.return_value

            def respond():
                method, url = connection.request.call_args.args
                self.assertEqual(method, "GET")
                self.assertEqual(connection.request.call_args.kwargs, {"headers": {"Accept-Encoding": "identity"}})
                name = url[1:] or "index.html"
                path = (ROOT if name.endswith(".wasm") else HERE) / name
                reply = Response(path.read_bytes())
                reply.path = path
                return reply

            connection.getresponse.side_effect = respond
            check_pages("owner-preview")
            self.assertEqual(https.call_count, 9)
            https.assert_called_with("owner-preview.pages.dev", timeout=8)
            self.assertEqual(connection.close.call_count, 9)
            with patch.object(Response, "status", 302), self.assertRaises(ValueError):
                check_pages("owner-preview")
            with patch.object(Response, "read", lambda _, n: b"x" * n), self.assertRaises(ValueError):
                check_pages("owner-preview")
