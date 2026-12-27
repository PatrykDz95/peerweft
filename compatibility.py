"""Loopback-only test against an earlier trusted source tree.

Pairing is not part of it. Versions before the commitment in pairing.py cannot
pair with this one on purpose. Computers that are already paired stay paired.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from node import Node

OLD = """
import json,sys
from pathlib import Path
from node import Node
root=Path(sys.argv[1])
b=Node(root/'old','older',lambda _:True,'127.0.0.1',False)
print(json.dumps([b.uid,b.pem,b.port]),flush=True)
uid,pem,port=json.loads(sys.stdin.readline())
b.peers[uid]=dict(name="newer",ip="127.0.0.1",port=port,pem=pem,auto=True)
b.save()
print('trusted',flush=True)
try:
    line=sys.stdin.readline().strip()
    if line=='reply':
        assert (b.inbox/'demo.bin').read_bytes()==(root/'demo.bin').read_bytes()
        k=next(iter(b.peers))
        b.call(k,'text',value='Odpowiedź 0.2')
        b.push(k,b.inbox/'demo.bin')
        print('ok',flush=True)
finally:b.close()
"""


def check(source):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        child = subprocess.Popen(
            [sys.executable, "-c", OLD, d],
            cwd=source,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**os.environ, "PW_WASM": "1", "PYTHONPATH": ""},
        )
        a = Node(path / "new", "newer", lambda _: True, "127.0.0.1", False)
        try:
            k, pem, port = json.loads(child.stdout.readline())
            a.peers[k] = dict(name="older", ip="127.0.0.1", port=port, pem=pem, auto=True)
            a.save()
            child.stdin.write(json.dumps([a.uid, a.pem, a.port]) + "\n")
            child.stdin.flush()
            assert child.stdout.readline().strip() == "trusted"
            f = path / "demo.bin"
            f.write_bytes(os.urandom(600001))
            assert "Czat" in a.ping(k)["services"]
            a.call(k, "text", value="Wiadomość 0.3")
            a.push(k, f)
            out, _ = child.communicate("reply\n", timeout=12)
            assert child.returncode == 0 and out.strip() == "ok"
            assert (a.inbox / f.name).read_bytes() == f.read_bytes()
            assert any("Odpowiedź 0.2" in v for _, _, v in a.history())
            print("Previous <-> current OK")
        finally:
            a.close()
            if child.poll() is None:
                child.kill()
                child.wait()


if __name__ == "__main__":
    check(sys.argv[1])
