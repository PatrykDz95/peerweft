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
        proc = subprocess.Popen([binary, str(listener.getsockname()[1])], cwd=local)
        try:
            with listener.accept()[0] as raw:
                raw.settimeout(5)
                try:
                    with ctx.wrap_socket(raw, server_side=True) as conn:
                        assert conn.version() == "TLSv1.3"
                        assert conn.getpeercert(True) == ssl.PEM_cert_to_DER_cert(client)
                        if mode == "wrong-pin":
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
                           ("wrong-reply", (8,))):
        exercise(Path(sys.argv[1]).resolve(), mode, expected)
