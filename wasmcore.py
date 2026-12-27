"""Portable execution of the same compiled Blood protocol on macOS and Windows."""

import threading
from pathlib import Path

import wasmtime as w


class Portable:
    def __init__(self):
        self.lock = threading.Lock()
        self.s = w.Store()
        m = w.Module.from_file(
            self.s.engine, str(Path(__file__).with_name("peerweft.wasm"))
        )
        self.f = w.Instance(self.s, m, []).exports(self.s)
        self.f["__wasm_call_ctors"](self.s)
        self.mem = self.f["memory"]
        self.ptr = self.f["blood_alloc"](self.s, 131072, 8)
        if not self.ptr:
            raise MemoryError()

    def pw_frame(self, k, n, h, length):
        with self.lock:
            ok = self.f["pw_frame"](self.s, k, n, self.ptr, length)
            if ok:
                h.raw = bytes(self.mem.read(self.s, self.ptr, self.ptr + 8))
            return ok

    def pw_control(self, kind, src, size, dst, capacity):
        return self._render("pw_control", (kind,), src, size, dst, capacity)

    def pw_invitation(self, local, src, size, dst, capacity):
        return self._render("pw_invitation", (local,), src, size, dst, capacity)

    def pw_scene(self, src, size, dst, capacity):
        return self._render("pw_scene", (), src, size, dst, capacity)

    def _render(self, symbol, prefix, src, size, dst, capacity):
        if not (0 < size == len(src) <= 65536 and capacity == len(dst) == 65536):
            return 0
        with self.lock:
            self.mem.write(self.s, src, self.ptr)
            out = self.ptr + 65536
            n = self.f[symbol](self.s, *prefix, self.ptr, size, out, capacity)
            if n > 0:
                dst[:n] = bytes(self.mem.read(self.s, out, out + n))
            return n

    def _buffers(self, name, left, size, right=b"", *scalars):
        if len(left) != size or size > 65536 or len(right) > 65536:
            return 0
        with self.lock:
            self.mem.write(self.s, bytes(left), self.ptr)
            args = [self.ptr, size]
            if name not in ("pw_step", "pw_probe", "pw_session", "pw_trial", "pw_flow", "pw_budget"):
                if right:
                    self.mem.write(self.s, right, self.ptr + 65536)
                args.extend((self.ptr + 65536, len(right)))
            res = self.f[name](self.s, *args, *scalars)
            if not isinstance(left, bytes):
                left[:] = bytes(self.mem.read(self.s, self.ptr, self.ptr + size))
            return res

    def pw_session(self, record, n, *args):
        return self._buffers("pw_session", record, n, b"", *args)

    def pw_trial(self, record, n, *args):
        return self._buffers("pw_trial", record, n, b"", *args)

    def pw_flow(self, record, n, *args):
        return self._buffers("pw_flow", record, n, b"", *args)

    def pw_candidate(self, local, line, n):
        # The generic call below expects the buffer first.
        if len(line) != n or not 0 < n <= 1024:
            return 0
        with self.lock:
            self.mem.write(self.s, line, self.ptr)
            return self.f["pw_candidate"](self.s, local, self.ptr, n)

    def pw_probe(self, record, n, *args):
        return self._buffers("pw_probe", record, n, b"", *args)

    def pw_budget(self, record, n, *args):
        return self._buffers("pw_budget", record, n, b"", *args)

    def pw_step(self, record, n, *args):
        return self._buffers("pw_step", record, n, b"", *args)

    def pw_reply(self, operation, n, payload, m):
        if len(payload) != m:
            return 0
        return self._buffers("pw_reply", operation, n, payload)

    def pw_glare(self, own, n, remote, m):
        if len(remote) != m:
            return 0
        return self._buffers("pw_glare", own, n, remote)

    def pw_select(self, ips, n, nets, m):
        if len(nets) != m:
            return 0
        return self._buffers("pw_select", ips, n, nets)

    def pw_event(self, ring, n, eid, m, hops, subscribed):
        if len(eid) != m:
            return 0
        return self._buffers("pw_event", ring, n, eid, hops, subscribed)

    def __getattr__(self, name):
        def call(*args):
            with self.lock:
                if isinstance(args[0], bytes):
                    if len(args[0]) > 200 or len(args[0]) != args[1]:
                        return 101 if name == "pw_battery" else 0
                    self.mem.write(self.s, args[0], self.ptr)
                    args = (self.ptr, args[1])
                return self.f[name](self.s, *args)

        return call
