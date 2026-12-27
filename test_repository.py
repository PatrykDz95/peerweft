"""Rules for the repository itself: no secrets, pinned code from elsewhere."""

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
SECRETS = {
    # Written so that this file does not match itself.
    "private key": rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----\s+[A-Za-z0-9+/=]{20}",
    "GitHub token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40})",
    "cloud key": rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "API key": rb"\bsk-[A-Za-z0-9_-]{32}",
    "invitation": rb"\beyJhbGciOiJFUzI1NiIsInR5cCI6InBlZXJ3ZWZ0[\w-]*\.[\w-]{40}",
    "phone code": rb"#2\.[0-9a-f]{8,24}\.\d{1,5}\.[\w+/]{6}\.[\w+/]{24}\.[\w-]{43}\.[\w-]{22}",
}
PRIVATE = re.compile(
    r"(^|/)(private\.pem|key-store\.json|peers\.json|topics\.json|activity\.db.*|active-profile|"
    r"profile-[0-9a-f]{32}|Odebrane|\.env)(/|$)|\.(pem|key|pwinvite|part|p12|pfx)$")


def tracked():
    try:
        names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise unittest.SkipTest("needs a Git checkout") from None
    return [ROOT / name for name in names.stdout.decode().split("\0") if name]


class Repository(unittest.TestCase):
    def test_no_secrets(self):
        for path in tracked():
            name = path.relative_to(ROOT).as_posix()
            self.assertIsNone(PRIVATE.search(name), name)
            if path.is_file():
                data = path.read_bytes()
                for kind, pattern in SECRETS.items():
                    self.assertIsNone(re.search(pattern, data), f"{kind} in {name}")

    def test_patterns_find_what_they_should(self):
        samples = {
            "private key": b"-----BEGIN " + b"PRIVATE KEY-----\n" + b"M" * 40,
            "GitHub token": b"ghp_" + b"a" * 36,
            "cloud key": b"AKIA" + b"A" * 16,
            "API key": b"sk-" + b"a" * 32,
            "invitation": b"eyJhbGciOiJFUzI1NiIsInR5cCI6InBlZXJ3ZWZ0" + b"LWl." + b"a" * 40,
            "phone code": b"#2.c0a80102.50000.abcdef." + b"a" * 24 + b"." + b"A" * 43 + b"." + b"B" * 22,
        }
        self.assertEqual(samples.keys(), SECRETS.keys())
        for kind, sample in samples.items():
            self.assertTrue(re.search(SECRETS[kind], sample), kind)

    def test_workflows_run_reviewed_code_without_rights(self):
        files = list((ROOT / ".github/workflows").glob("*.yml"))
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                for action in re.findall(r"uses:\s*(\S+)", text):
                    self.assertRegex(action, r"^[\w-]+/[\w./-]+@[0-9a-f]{40}$")
                self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n(?!  )")
                self.assertNotIn("pull_request_target", text)
                self.assertNotIn("secrets.", text)
                self.assertEqual(text.count("persist-credentials: false"),
                                 text.count("actions/checkout@"))
                # A download must be checked before it runs.
                if "releases/download" in text:
                    self.assertRegex(text, r"sha256sum -c|Get-FileHash")
                for line in re.findall(r"pip install (.*)", text):
                    self.assertRegex(line, r"-r requirements[\w-]*\.txt")
                    self.assertNotIn("==", line)

    def test_packages_are_locked(self):
        names = {p.stem for p in ROOT.glob("requirements*.in")}
        self.assertEqual(names, {p.stem for p in ROOT.glob("requirements*.txt")})
        for name in names:
            text = (ROOT / f"{name}.txt").read_text(encoding="utf-8").replace("\\\n", " ")
            packages = [x for x in text.splitlines() if x and not x.lstrip().startswith("#")]
            self.assertTrue(packages)
            for line in packages:
                with self.subTest(file=name, package=line[:40]):
                    self.assertRegex(line, r"^[\w.\[\]-]+==[^\s;]+.*--hash=sha256:[0-9a-f]{64}")


if __name__ == "__main__":
    unittest.main()
