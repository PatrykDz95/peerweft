"""Reference peer only. Run the Blood client with disposable identities."""
import hashlib
import socket
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import wire


def receive_fixture(conn, mode, data):
    offer = wire.recv(conn, 1)
    assert offer == dict(op="file", name="fixture.bin", size=len(data),
                         hash=hashlib.sha256(data).hexdigest())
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
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5)
        command = [binary, str(listener.getsockname()[1])]
        if mode.startswith("file-"):
            data = b"" if mode == "file-empty" else bytes(range(256)) * 2201
            (local / "fixture.bin").write_bytes(data)
            command.append("--fixture")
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
                except ssl.SSLError:
                    if mode not in ("revoked", "untrusted"):
                        raise
            code = proc.wait(timeout=5)
            assert code in expected, (mode, code)
            print(mode, "OK")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    for mode, expected in (("trusted", (0,)), ("wrong-pin", (7,)), ("untrusted", (6,)),
                           ("revoked", (6, 8)), ("truncated", (8,)), ("bad-status", (8,)),
                           ("wrong-reply", (8,)), ("file-empty", (0,)),
                           ("file-full", (0,)), ("file-resume", (0,)),
                           ("file-invalid", (8,)), ("file-deny", (8,)), ("file-nack", (8,))):
        exercise(Path(sys.argv[1]).resolve(), mode, expected)
