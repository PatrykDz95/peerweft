"""Reference peer only. Run the Blood client with disposable identities."""
import hashlib
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import wire


def receive_fixture(conn, mode, data):
    offer = wire.recv(conn, 1)
    assert offer == dict(op="file", name="fixture.bin", size=len(data),
                         hash=hashlib.sha256(data).hexdigest())
    if mode in ("file-ui-pause", "file-ui-close"):
        # Withhold approval, then observe the worker socket close before the
        # fixture process deadline. A timeout is a test failure.
        try:
            assert not conn.recv(1)
        except (ConnectionResetError, ConnectionAbortedError, ssl.SSLEOFError):
            pass
        return
    if mode == "file-deny":
        wire.send(conn, 6, {"error": "declined"})
        assert not conn.recv(1)
        return
    offset = {"file-resume": 12345, "file-invalid": len(data) + 1}.get(mode, 0)
    wire.send(conn, 6, {"offset": offset})
    if mode == "file-invalid":
        assert not conn.recv(1)
        return
    received = bytearray(data[:offset])
    while len(received) < len(data):
        chunk = wire.recv(conn, 2)
        assert len(chunk) == min(262144, len(data) - len(received))
        received.extend(chunk)
    assert received == data
    wire.send(conn, 6, {"ok": mode != "file-nack"})


def exercise(binary, mode, expected):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        root = Path(tmp)
        local, peer, other = (root / name for name in ("local", "peer", "other"))
        for path in (local, peer, other):
            path.mkdir()
        client, server, stranger = map(wire.identity, (local, peer, other))
        (local / "peer.pem").write_text(stranger if mode == "untrusted" else server)
        pin = stranger if mode == "wrong-pin" else server
        (local / "pin").write_bytes(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pin)).digest())
        ctx = wire.context(peer, True, stranger if mode == "revoked" else client)
        # No resumption in this test. Avoid writing tickets after a client rejects a pin.
        ctx.num_tickets = 0
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        command = [binary, str(listener.getsockname()[1])]
        if mode.startswith("file-"):
            data = b"" if mode == "file-empty" else bytes(range(256)) * 2201
            (local / "fixture.bin").write_bytes(data)
            (local / "source").write_text("fixture.bin")
            command.append("--" + mode[5:] if mode.startswith("file-ui-") else "--fixture")
        proc = subprocess.Popen(command, cwd=local)
        try:
            with listener.accept()[0] as raw:
                raw.settimeout(5)
                try:
                    with ctx.wrap_socket(raw, server_side=True) as conn:
                        assert conn.version() == "TLSv1.3"
                        assert conn.getpeercert(True) == ssl.PEM_cert_to_DER_cert(client)
                        if mode.startswith("file-"):
                            receive_fixture(conn, mode, data)
                        elif mode == "wrong-pin":
                            assert not conn.recv(1), "Sent data before pin verification"
                        else:
                            assert mode not in ("revoked", "untrusted")
                            assert wire.recv(conn, 1) == {"op": "ping"}
                            if mode == "truncated":
                                conn.sendall(b"PW\x01\x06\0\0\0\x08abc")
                            elif mode == "bad-status":
                                body = b'{"system":false,"services":0}'
                                conn.sendall(b"PW\x01\x06" + len(body).to_bytes(4, "big") + body)
                            elif mode == "wrong-reply":
                                wire.send(conn, 6, {"ok": True})
                            else:
                                wire.send(conn, 6, {"system": "Linux", "services": ["Pliki"]})
                except (ssl.SSLError, ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                    if mode not in ("revoked", "untrusted", "wrong-pin"):
                        raise
            code = proc.wait(timeout=5)
            assert code in expected, (mode, code)
            print(mode, "OK", flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def desktop(binary):
    """Reuse a disposable paired identity against the shipping inbox implementation."""
    from node import Node

    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / "local"
        peer = Node(Path(tmp) / "peer", "Receiver", lambda _: True, "127.0.0.1", False)
        try:
            sender = Node(local, "Sender", lambda _: True, "127.0.0.1", False)
            try:
                peer.toggle_invitation()
                assert sender.pair("127.0.0.1", peer.pairport) == peer.uid
                for _ in range(100):
                    if sender.uid in peer.peers:
                        break
                    time.sleep(.02)
                assert sender.uid in peer.peers
                (local / "peer.pem").write_text(sender.peers[peer.uid]["pem"])
                (local / "pin").write_bytes(bytes.fromhex(peer.uid))
            finally:
                sender.close()
            command = [binary, str(peer.port)]

            def run():
                return subprocess.run(command, cwd=local, timeout=10).returncode

            assert run() == 0
            data = bytes(range(256)) * 2201
            (local / "fixture.bin").write_bytes(data)
            partial = peer.path / (sender.uid + hashlib.sha256(data).hexdigest() + ".part")
            partial.write_bytes(data[:12345])
            command.append("--" + mode[5:] if mode.startswith("file-ui-") else "--fixture")
            assert run() == 0 and not partial.exists()
            dest = peer.inbox / "fixture.bin"
            assert dest.read_bytes() == data
            assert run() == 0 and list(peer.inbox.iterdir()) == [dest]
            peer.forget(sender.uid)
            (local / "fixture.bin").write_bytes(b"revoked")
            assert run() in (6, 8)
            assert dest.read_bytes() == data and list(peer.inbox.iterdir()) == [dest]
            print("Desktop ping, resume, duplicate and revocation OK")
        finally:
            peer.close()


def native_inbox(binary, mode):
    with tempfile.TemporaryDirectory() as tmp:
        local, peer = Path(tmp) / "receiver", Path(tmp) / "sender"
        inbox = local / "inbox"
        inbox.mkdir(parents=True)
        peer.mkdir()
        server, sender = wire.identity(local), wire.identity(peer)
        (local / "peer.pem").write_text(sender)
        (local / "pin").write_bytes(hashlib.sha256(ssl.PEM_cert_to_DER_cert(sender)).digest())
        ctx = wire.context(peer, False, server)
        dest = inbox / "fixture.bin"
        if mode == "collision":
            dest.write_bytes(b"keep")
        data = b"" if mode == "empty" else bytes(range(256)) * 2201
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            addr = reservation.getsockname()
        proc = subprocess.Popen([binary, str(addr[1]), "--receive-test"], cwd=local)
        try:
            until = time.monotonic() + 6
            while not (local / "ready").exists():
                if proc.poll() is not None or time.monotonic() >= until:
                    raise RuntimeError(f"Native listener failed to start: {proc.poll()}")
                time.sleep(.025)
            if mode == "both":
                (peer / "peer.pem").write_text(server)
                (peer / "pin").write_bytes(hashlib.sha256(ssl.PEM_cert_to_DER_cert(server)).digest())
                (peer / "fixture.bin").write_bytes(data)
                subprocess.run([binary, str(addr[1]), "--fixture"], cwd=peer, check=True, timeout=10)
                assert proc.wait(timeout=5) == 0
                assert list(inbox.iterdir()) == [dest] and dest.read_bytes() == data
                print("Blood to Blood over mTLS OK", flush=True)
                return
            raw = socket.create_connection(addr, timeout=3)
            with raw, ctx.wrap_socket(raw) as conn:
                conn.settimeout(5)
                assert conn.version() == "TLSv1.3"
                token = "0" * 64 if mode == "corrupt" else hashlib.sha256(data).hexdigest()
                wire.send(conn, 3, dict(op="file", name=dest.name, size=len(data), hash=token))
                assert wire.recv(conn, 4, "file") == {"offset": 0}
                for pos in range(0, len(data), 262144):
                    wire.send(conn, 4, data[pos:pos + 262144])
                    if mode == "interrupt":
                        break
                if mode in ("full", "empty"):
                    assert wire.recv(conn, 4, "receipt") == {"ok": True}
            code = proc.wait(timeout=6)
            if mode in ("full", "empty"):
                assert code == 0 and dest.read_bytes() == data
            else:
                assert code == 8, (mode, code)
                if mode == "collision":
                    assert dest.read_bytes() == b"keep"
                else:
                    assert not dest.exists()
            assert list(inbox.iterdir()) == ([dest] if dest.exists() else [])
            print("native inbox", mode, "OK", flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def native_consent(binary, mode, window=None):
    """The native receiver asks first. Only a fresh yes to this offer opens a file.

    With `window` a real Win32 window reads the question and answers it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        local, peer = Path(tmp) / "receiver", Path(tmp) / "sender"
        inbox = local / "inbox"
        for path in (inbox, local / "peer", peer):
            path.mkdir(parents=True)
        server, sender = wire.identity(local), wire.identity(peer)
        (local / "peer.pem").write_text(sender)
        pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(sender)).digest()
        (local / "pin").write_bytes(pin)
        (local / "peer/name").write_text("Laptop Łucji", encoding="utf-8")
        name, data = "zdjęcie & wakacje.jpg", bytes(range(256)) * 2201
        token = hashlib.sha256(data).hexdigest()
        if mode == "prepared":
            (local / "decision").write_text("yes " + token)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            addr = reservation.getsockname()
        proc = subprocess.Popen([binary, str(addr[1]), window or "--receive-ask"], cwd=local)

        def wait(path):
            until = time.monotonic() + 6
            while not path.exists():
                if proc.poll() is not None or time.monotonic() >= until:
                    raise RuntimeError(f"No {path.name} from the native receiver: {proc.poll()}")
                time.sleep(.01)

        try:
            wait(local / "ready")
            raw = socket.create_connection(addr, timeout=3)
            with raw, wire.context(peer, False, server).wrap_socket(raw) as conn:
                conn.settimeout(5)
                wire.send(conn, 3, dict(op="file", name=name, size=len(data), hash=token))
                if mode != "prepared" and not window:
                    wait(local / "question")
                    text = (local / "question").read_bytes()
                    assert json.loads(text) == dict(
                        device="Laptop Łucji", name=name, size=len(data), id=token)
                    assert not list(inbox.iterdir()), "Opened a file before the answer"
                    answer = "yes " + hashlib.sha256(text).hexdigest()
                    if mode == "decline":
                        answer = "no" + answer[3:]
                    elif mode == "other":
                        answer = "yes " + "0" * 64
                    if mode == "pause":
                        (local / "paused").touch()
                    elif mode == "untrust":
                        (local / "pin").unlink()
                    elif mode != "expire":
                        # In one step, so that the receiver never reads a part of it.
                        (local / "answer").write_text(answer)
                        (local / "answer").replace(local / "decision")
                if mode in ("accept", "revoke"):
                    assert wire.recv(conn, 4, "file") == {"offset": 0}
                    for pos in range(0, len(data), 262144):
                        if mode == "revoke" and pos + 262144 >= len(data):
                            (local / "pin").write_bytes(bytes(32))
                        try:
                            wire.send(conn, 4, data[pos:pos + 262144])
                        except OSError:
                            # It may notice the change and hang up before the last piece.
                            assert mode == "revoke", mode
                if mode == "accept":
                    assert wire.recv(conn, 4, "receipt") == {"ok": True}
                else:
                    try:
                        wire.recv(conn, 4, "receipt")
                        raise AssertionError("Accepted " + mode)
                    except (ValueError, EOFError, OSError) as error:
                        assert mode == "revoke" or "Odmowa" in str(error), (mode, error)
            code = proc.wait(timeout=6)
            expected = 0 if mode == "accept" or window else 22 if mode == "pause" else 8
            assert code == expected, (mode, window, code)
            files = list(inbox.iterdir())
            assert [f.name for f in files] == ([name] if mode == "accept" else [])
            assert all(f.read_bytes() == data for f in files)
            if sys.platform == "win32" and files:
                assert "ZoneId=3" in Path(f"{files[0]}:Zone.Identifier").read_text()
            assert not (local / "question").exists()
            print("native consent", window or mode, "OK", flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def pair_folders(tmp):
    """Two disposable profiles that trust each other."""
    local, peer = Path(tmp) / "native", Path(tmp) / "reference"
    for path in (local / "inbox", local / "peer", peer / "peer"):
        path.mkdir(parents=True)
    ours, theirs = wire.identity(local), wire.identity(peer)
    for folder, pem in ((local, theirs), (peer, ours)):
        (folder / "peer.pem").write_text(pem)
        (folder / "pin").write_bytes(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest())
        (folder / "peer/name").write_text("Laptop", encoding="utf-8")
    return local, peer, ours, theirs


def wait_for(path, proc, limit=6):
    until = time.monotonic() + limit
    while not path.exists():
        if proc.poll() is not None or time.monotonic() >= until:
            raise RuntimeError(f"No {path.name}: {proc.poll()}")
        time.sleep(.01)


def finish(proc, limit):
    started = time.monotonic()
    code = proc.wait(timeout=limit)
    return code, time.monotonic() - started


def native_sender(binary, mode, verb="--send"):
    """A chosen file goes out in pieces. A stop signal works at every point."""
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        local, peer, client, _ = pair_folders(tmp)
        folder = Path(tmp) / "wysyłka & kopie"
        folder.mkdir()
        source = folder / "duży plik.bin"
        data = os.urandom(1 << 20) * (8 if mode == "stalled" else 2)
        source.write_bytes(data)
        chosen = source
        if mode == "folder":
            chosen = folder
        elif mode == "missing":
            chosen = folder / "nie ma"
        elif mode == "link":
            chosen = folder / "link"
            chosen.symlink_to(source)
        (local / "source").write_text(str(chosen), encoding="utf-8")
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        proc = subprocess.Popen([binary, str(listener.getsockname()[1]), verb], cwd=local)
        try:
            with listener.accept()[0] as raw:
                raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
                raw.settimeout(5)
                ctx = wire.context(peer, True, client)
                ctx.num_tickets = 0
                with ctx.wrap_socket(raw, server_side=True) as conn:
                    if mode in ("folder", "missing", "link"):
                        assert not conn.recv(1), "Offered " + mode
                        assert finish(proc, 5)[0] == 8
                        print("native sender", mode, "refused OK", flush=True)
                        return
                    offer = wire.recv(conn, 1)
                    assert offer == dict(op="file", name=source.name, size=len(data),
                                         hash=hashlib.sha256(data).hexdigest())
                    if mode == "cancel-waiting":
                        (local / "cancel").touch()
                    elif mode == "pause-waiting":
                        (local / "paused").touch()
                    else:
                        if mode == "shrink":
                            os.truncate(source, 300000)
                        wire.send(conn, 6, {"offset": 0})
                        if mode == "full":
                            got = b"".join(wire.recv(conn, 2) for _ in range(0, len(data), 262144))
                            assert got == data
                            wire.send(conn, 6, {"ok": True})
                        elif mode == "shrink":
                            # Windows buffers less than a piece. Without a reader it would wait.
                            assert wire.recv(conn, 2) == data[:262144]
                        elif mode == "cancel-sending":
                            assert wire.recv(conn, 2) == data[:262144]
                            time.sleep(.3)
                            (local / "cancel").touch()
                    limit = 14 if mode == "stalled" else 4
                    code, took = finish(proc, limit)
                    expected = {"full": 0, "shrink": 8, "stalled": 8}.get(mode, 22)
                    assert code == expected, (mode, code, took)
                    if mode == "stalled":
                        assert took > 5, took
            print("native sender", verb, mode, "OK", flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def peak_memory(pid):
    """MiB on Linux, elsewhere 0."""
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        return int(status.partition("VmHWM:")[2].split()[0]) // 1024
    except (OSError, IndexError):
        return 0


def native_stream(binary, size, tmp_root=None):
    """Blood to Blood with a file that does not fit into the allowed memory."""
    with tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
        receiver, sender, _, _ = pair_folders(tmp)
        block = os.urandom(1 << 20)
        source = Path(tmp) / "film.bin"
        with open(source, "wb") as f:
            for i in range(size):
                f.write(i.to_bytes(4, "big") + block[4:])
        (sender / "source").write_text(str(source), encoding="utf-8")
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = str(reservation.getsockname()[1])
        inbox = subprocess.Popen([binary, port, "--receive-ask"], cwd=receiver)
        outbox = None
        try:
            wait_for(receiver / "ready", inbox)
            outbox = subprocess.Popen([binary, port, "--send"], cwd=sender)
            wait_for(receiver / "question", inbox, 20)
            token = hashlib.sha256((receiver / "question").read_bytes()).hexdigest()
            (receiver / "answer").write_text("yes " + token)
            (receiver / "answer").replace(receiver / "decision")
            peaks = [0, 0]
            until = time.monotonic() + 60
            while (outbox.poll() is None or inbox.poll() is None) and time.monotonic() < until:
                for i, proc in enumerate((outbox, inbox)):
                    peaks[i] = max(peaks[i], peak_memory(proc.pid))
                time.sleep(.005)
            assert (outbox.poll(), inbox.poll()) == (0, 0)
            result = receiver / "inbox/film.bin"
            assert wire.digest(result) == wire.digest(source)
            assert os.listdir(receiver / "inbox") == ["film.bin"]
            if sys.platform == "linux" and size >= 60:
                assert 0 < min(peaks) and max(peaks) < 32, f"{peaks} MiB for {size} MiB"
            print(f"native stream {size} MiB OK, peak {peaks} MiB", flush=True)
        finally:
            for proc in (inbox, outbox):
                if proc and proc.poll() is None:
                    proc.kill()
                    proc.wait()


def native_receiver_stop(binary, mode):
    """Stopping the receiver leaves neither the file nor a part of it."""
    with tempfile.TemporaryDirectory() as tmp:
        local, peer, server, _ = pair_folders(tmp)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            addr = reservation.getsockname()
        proc = subprocess.Popen([binary, str(addr[1]), "--receive-test"], cwd=local)
        try:
            wait_for(local / "ready", proc)
            if mode == "listening":
                (local / "cancel").touch()
            else:
                data = bytes(600000)
                with socket.create_connection(addr, timeout=3) as raw:
                    with wire.context(peer, False, server).wrap_socket(raw) as conn:
                        conn.settimeout(5)
                        wire.send(conn, 3, dict(op="file", name="fixture.bin", size=len(data),
                                                hash=hashlib.sha256(data).hexdigest()))
                        assert wire.recv(conn, 4, "file") == {"offset": 0}
                        wire.send(conn, 4, data[:262144])
                        time.sleep(.3)
                        assert len(os.listdir(local / "inbox")) == 1
                        (local / ("paused" if mode == "pause" else "cancel")).touch()
                        assert finish(proc, 4)[0] == 22
            assert finish(proc, 4)[0] == 22
            assert not os.listdir(local / "inbox")
            print("native receiver stop", mode, "OK", flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    from profile_cases import exercise_profiles
    exercise_profiles(Path(sys.argv[1]).resolve())
    for mode, expected in (("trusted", (0,)), ("wrong-pin", (7,)), ("untrusted", (6,)),
                           ("revoked", (6, 8)), ("truncated", (8,)), ("bad-status", (8,)),
                           ("wrong-reply", (8,)), ("file-empty", (0,)),
                           ("file-full", (0,)), ("file-resume", (0,)),
                           ("file-invalid", (8,)), ("file-deny", (8,)), ("file-nack", (8,))):
        exercise(Path(sys.argv[1]).resolve(), mode, expected)
    if sys.platform == "win32":
        for action in ("send", "pause", "close"):
            exercise(Path(sys.argv[1]).resolve(), "file-ui-" + action, (0,))
    desktop(Path(sys.argv[1]).resolve())
    for mode in ("empty", "full", "corrupt", "interrupt", "collision", "both"):
        native_inbox(Path(sys.argv[1]).resolve(), mode)
    for mode in ("accept", "decline", "expire", "pause", "untrust", "other", "prepared", "revoke"):
        native_consent(Path(sys.argv[1]).resolve(), mode)
    if sys.platform == "win32":
        for action, mode in (("yes", "accept"), ("no", "decline"), ("close", "decline"),
                             ("pause", "decline")):
            native_consent(Path(sys.argv[1]).resolve(), mode, "--ask-" + action)
    for mode in ("full", "cancel-waiting", "pause-waiting", "cancel-sending", "shrink", "stalled",
                 "folder", "missing", *(() if sys.platform == "win32" else ("link",))):
        native_sender(Path(sys.argv[1]).resolve(), mode)
    if sys.platform == "win32":
        native_sender(Path(sys.argv[1]).resolve(), "full", "--ui-drop")
    for mode in ("listening", "cancel", "pause"):
        native_receiver_stop(Path(sys.argv[1]).resolve(), mode)
    native_stream(Path(sys.argv[1]).resolve(), 60)
    if os.getenv("PW_NO_LINKS"):
        # A folder on a file system without hard links, prepared by the caller.
        place = Path(os.environ["PW_NO_LINKS"])
        (place / "a").touch()
        try:
            os.link(place / "a", place / "b")
            raise SystemExit("This file system has hard links")
        except OSError:
            pass
        tempfile.tempdir = str(place)
        for mode in ("full", "collision", "corrupt", "interrupt"):
            native_inbox(Path(sys.argv[1]).resolve(), mode)
        native_stream(Path(sys.argv[1]).resolve(), 8)
        print("Without hard links OK")
