from node import *
import tempfile

with tempfile.TemporaryDirectory() as d:
    a, b = [Node(Path(d) / i, i, lambda x: True) for i in "ab"]
    time.sleep(4)
    print(a.near, b.near, a.history(), b.history())
    if b.uid in a.near:
        b.until = time.monotonic() + 15
        a.pair(a.near[b.uid][1], a.invites[b.uid])
        time.sleep(0.2)
        print(a.ping(b.uid))
    a.close()
    b.close()
