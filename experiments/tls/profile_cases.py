"""Test the Blood selector against disposable profiles created by the desktop."""
import ssl
import subprocess
import tempfile
import time
from pathlib import Path

import profiles
import wire


def exercise_profiles(binary):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        marker = root / profiles.MARKER
        wire.identity(root)
        (root / "name").write_text("Łódź", encoding="utf-8")

        def check(code=0):
            proc = subprocess.run([binary, "--profile-test"], cwd=root, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=6)
            assert proc.returncode == code, (proc.returncode, code)
            if code:
                assert not proc.stdout
                return
            pem = (profiles.selected(root) / "public.pem").read_text()
            expected = wire.fingerprint(ssl.PEM_cert_to_DER_cert(pem)).encode()
            assert proc.stdout == expected
            return expected

        original = check()
        first = profiles.prepare_fresh(root, root, "Dom")
        selected = check()
        assert selected != original
        second = profiles.prepare_fresh(root, first, "Biuro")
        assert check() not in (selected, original)
        marker.write_bytes(first.name.encode())
        assert check() == selected

        # A separate instance must fail without modifying the selected root.
        ready = root / "probe-output"
        with ready.open("wb") as stream:
            holder = subprocess.Popen([binary, "--profile-hold"], cwd=root, stdin=subprocess.PIPE,
                                      stdout=stream)
            try:
                until = time.monotonic() + 6
                while ready.stat().st_size != 64:
                    if time.monotonic() >= until or holder.poll() is not None:
                        raise RuntimeError("Profile lock probe did not start")
                    time.sleep(.025)
                check(20)
                transfer = subprocess.run([binary, "1", "--fixture"], cwd=root, timeout=5)
                assert transfer.returncode == 20
                assert marker.read_bytes() == first.name.encode()
            finally:
                holder.kill()
                holder.wait(timeout=5)
                holder.stdin.close()
        assert check() == selected
        qt = root / "active.lock"
        qt.touch()
        check(21)
        qt.unlink()
        for bad in (b"", b"../", b"profile-" + b"F" * 32, first.name.encode() + b"\n",
                    b"profile-" + b"0" * 32, b"\xff" * 40):
            marker.write_bytes(bad)
            check(21)
        marker.write_bytes(first.name.encode())
        for file, bad in (("name", b"\xff"), ("name", b"a" * 181), ("name", b"a\nb"),
                          ("private.pem", (second / "private.pem").read_bytes()),
                          ("public.pem", b"invalid")):
            path = first / file
            saved = path.read_bytes()
            path.unlink()
            check(21)
            path.write_bytes(bad)
            check(21)
            path.write_bytes(saved)
        assert check() == selected
        marker.unlink()
        assert check() == original
        try:
            marker.symlink_to(root / "absent")
        except OSError:
            print("Symlink creation unavailable on this runner", flush=True)
        else:
            check(21)
            marker.unlink()
            link = root / ("profile-" + "0" * 32)
            link.symlink_to(first, target_is_directory=True)
            marker.write_bytes(link.name.encode())
            check(21)
            marker.write_bytes(first.name.encode())
            (first / "name").unlink()
            (first / "name").symlink_to(root / "name")
            check(21)
        print("Profile selection, rollback, lock contention and crash recovery OK", flush=True)
