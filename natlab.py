"""Two routers with address translation, in Linux network namespaces.

Run as root on Linux with iproute2 and iptables: python natlab.py
It never touches the host's network and contacts no external service.
Each computer runs a real Peerweft node. This script plays both users and
carries the invitation text between them.
"""

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

STUN = "198.51.100.1:3478"
PREFIX = f"pw{os.getpid()}"


# Processes inside the namespaces

def stun_server(address):
    from aioice import stun

    host, port = address.split(":")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind((host, int(port)))
        while True:
            data, source = s.recvfrom(2048)
            with contextlib.suppress(ValueError):
                request = stun.parse_message(data)
                reply = stun.Message(message_method=stun.Method.BINDING,
                                     message_class=stun.Class.RESPONSE,
                                     transaction_id=request.transaction_id)
                reply.attributes["XOR-MAPPED-ADDRESS"] = source
                reply.add_fingerprint()
                s.sendto(bytes(reply), source)
                print(time.monotonic(), *source, flush=True)


def computer(folder):
    """Execute one JSON command per line on a real node."""
    from node import Node

    n = Node(folder, Path(folder).name, lambda _: True, "0.0.0.0", False)
    key, = n.peers

    def run(op, value=None):
        if op == "stun":
            return n.direct.use_stun(value)
        if op in ("offer", "answer", "accept"):
            return getattr(n.direct, op)(key, *([value] if value else []))
        if op == "status":
            route = n.mesh.routes.get(key)
            return [n.direct.status(key), n.direct.paths.get(key), route and route.kind,
                    n.direct.unmapped(key)]
        if op == "ping":
            return n.ping(key)
        if op == "text":
            return n.call(key, "text", value=value)
        if op == "push":
            return n.push(key, value)
        if op == "history":
            return [what for _, _, what in n.history()]
        if op == "inbox":
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in n.inbox.iterdir()}
        if op == "stop":
            return n.direct.stop(key)

    print(json.dumps("ready"), flush=True)
    try:
        for line in sys.stdin:
            try:
                result = {"ok": run(*json.loads(line))}
            except Exception as error:
                result = {"error": f"{type(error).__name__}: {error}"}
            print(json.dumps(result), flush=True)
    finally:
        n.close()


# Topology

def sh(*args):
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(args)}: {done.stderr.strip()}")


def inside(name, *args):
    return ["ip", "netns", "exec", f"{PREFIX}{name}", *args]


@contextlib.contextmanager
def topology(symmetric=(), blocked=(), idle=15, dual=False):
    """A behind router RA and B behind RB. Only the routers and STUN share a network."""
    names = ("wan", "ra", "rb", "a", "b")
    try:
        for name in names:
            sh("ip", "netns", "add", PREFIX + name)
            sh(*inside(name, "ip", "link", "set", "lo", "up"))
        sh(*inside("wan", "ip", "link", "add", "core", "type", "bridge"))
        sh(*inside("wan", "ip", "addr", "add", "198.51.100.1/24", "dev", "core"))
        sh(*inside("wan", "ip", "link", "set", "core", "up"))
        for i, (router, host) in enumerate((("ra", "a"), ("rb", "b")), 1):
            sh(*inside(router, "ip", "link", "add", "wan0", "type", "veth",
                       "peer", "name", router, "netns", PREFIX + "wan"))
            sh(*inside("wan", "ip", "link", "set", router, "master", "core", "up"))
            sh(*inside(router, "ip", "link", "add", "lan0", "type", "veth",
                       "peer", "name", "eth", "netns", PREFIX + host))
            for name, device, address in ((router, "wan0", f"198.51.100.{i}0/24"),
                                          (router, "lan0", f"10.0.{i}.1/24"),
                                          (host, "eth", f"10.0.{i}.2/24")):
                sh(*inside(name, "ip", "addr", "add", address, "dev", device))
                sh(*inside(name, "ip", "link", "set", device, "up"))
            sh(*inside(host, "ip", "route", "add", "default", "via", f"10.0.{i}.1"))
            settings = {"net/ipv4/ip_forward": 1,
                        "net/netfilter/nf_conntrack_udp_timeout": idle,
                        "net/netfilter/nf_conntrack_udp_timeout_stream": idle}
            table = ("iptables", "-w")
            sh(*inside(router, *table, "-t", "nat", "-A", "POSTROUTING", "-o", "wan0", "-j",
                       "MASQUERADE", *(["--random-fully"] if router in symmetric else [])))
            for key, value in settings.items():
                sh(*inside(router, "sh", "-c", f"echo {value} > /proc/sys/{key}"))
            if router in blocked:
                sh(*inside(router, *table, "-A", "FORWARD", "-p", "udp", "-j", "DROP"))
            for chain in ("INPUT", "FORWARD"):
                sh(*inside(router, *table, "-A", chain, "-i", "wan0", "-m", "conntrack",
                           "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"))
                sh(*inside(router, *table, "-A", chain, "-i", "wan0", "-j", "DROP"))
            if dual:
                # The only possible UDP path is routed IPv6. Keep IPv4 for
                # normal application startup, but block it between the LANs.
                sh(*inside(router, *table, "-I", "FORWARD", "-p", "udp", "-j", "DROP"))
                for machine, device, address in (
                    (router, "wan0", f"2001:db8:0::{i}"),
                    (router, "lan0", f"2001:db8:{i}::1"),
                    (host, "eth", f"2001:db8:{i}::2"),
                ):
                    sh(*inside(machine, "ip", "-6", "addr", "add", address + "/64",
                               "dev", device, "nodad"))
                sh(*inside(host, "ip", "-6", "route", "add", "default",
                           "via", f"2001:db8:{i}::1"))
                sh(*inside(router, "ip", "-6", "route", "add", f"2001:db8:{3-i}::/64",
                           "via", f"2001:db8:0::{3-i}"))
                sh(*inside(router, "sh", "-c", "echo 1 > /proc/sys/net/ipv6/conf/all/forwarding"))
                rule = ("ip6tables", "-w", "-A", "FORWARD")
                if router in blocked:
                    sh(*inside(router, *rule, "-p", "udp", "-j", "DROP"))
                sh(*inside(router, *rule, "-i", "wan0", "-m", "conntrack",
                           "--ctstate", "ESTABLISHED,RELATED", "-j", "ACCEPT"))
                sh(*inside(router, *rule, "-i", "wan0", "-j", "DROP"))
        yield
    finally:
        for name in names:
            subprocess.run(["ip", "netns", "del", PREFIX + name], capture_output=True)


class Remote:
    def __init__(self, namespace, folder):
        env = {k: v for k, v in os.environ.items() if k != "PW_LOOP"}
        self.process = subprocess.Popen(
            inside(namespace, sys.executable, __file__, "computer", str(folder)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
        assert json.loads(self.process.stdout.readline()) == "ready"

    def ask(self, *command):
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def __call__(self, *command):
        reply = self.ask(*command)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["ok"]

    def vanish(self):
        """Lose power: no farewell packets."""
        self.process.kill()
        self.process.wait()

    def close(self):
        if self.process.poll() is not None:
            return
        self.process.stdin.close()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            raise


def paired(root):
    """Pair two profiles before the computers are separated."""
    from node import Node

    os.environ["PW_LOOP"] = "1"
    a, b = [Node(root / x, x, lambda _: True, "127.0.0.1", False) for x in "AB"]
    b.toggle_invitation()
    a.pair("127.0.0.1", b.pairport)
    while a.uid not in b.peers:
        time.sleep(.01)
    for n, other, address in ((a, b, "10.0.2.2"), (b, a, "10.0.1.2")):
        n.peers[other.uid]["ip"] = address
        n.save()
        n.close()


@contextlib.contextmanager
def computers(stun=None, **options):
    with tempfile.TemporaryDirectory() as folder, topology(**options), \
            contextlib.ExitStack() as stack:
        root = Path(folder)
        paired(root)
        log = stack.enter_context(open(root / "stun.log", "w"))
        server = subprocess.Popen(inside("wan", sys.executable, __file__, "stun", STUN), stdout=log)
        stack.callback(server.wait)
        stack.callback(server.kill)
        sides = []
        for namespace, name in (("a", "A"), ("b", "B")):
            sides.append(Remote(namespace, root / name))
            stack.callback(sides[-1].close)
            if stun:
                sides[-1]("stun", stun)
        yield (*sides, root)


# Scenarios

def finish(*sides, limit=45):
    """Wait until every side reports a final state."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        states = [side("status") for side in sides]
        if all(s[0] in ("authenticated", "no_route", "no_answer", "disconnected") for s in states):
            return states
        time.sleep(.2)
    raise AssertionError(f"No final state: {states}")


def exchange(a, b, delay=0):
    offer = a("offer")
    answer = b("answer", offer)
    time.sleep(delay)
    started = time.monotonic()
    a("accept", answer)
    return started


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def no_mapping(operator=None):
    """In this topology both sides need public mappings."""
    with computers() as (a, b, _):
        check("error" in a.ask("ping"), "the two networks are not separated")
        if operator:
            (a if operator == "a" else b)("stun", STUN)
        started = exchange(a, b)
        state, = finish(a)
        check(state[0] == "no_route", state)
        check(time.monotonic() - started < 40, "the attempt did not end in time")
        for side in (a, b):
            code, path, route, missing = side("status")
            check(code != "authenticated" and not path and not route, "unexpected route")
            check(not missing, "configured lab STUN did not yield a mapping")
            check("error" in side.ask("ping"), "unexpected fallback")
        b("stop")


def with_stun(delay):
    """A mapped address, a late answer, then messages and files both ways.

    Linux gives a forgotten mapping the same port again. Other routers may not,
    so check at the server that the offering side never let its mapping lapse.
    """
    with computers(STUN) as (a, b, root):
        for attempt in range(2):
            begun = time.monotonic()
            started = exchange(a, b, 0 if attempt else delay)
            seen = [line.split() for line in (root / "stun.log").read_text().splitlines()]
            seen = [(float(t), port) for t, host, port in seen
                    if host == "198.51.100.10" and float(t) > begun]
            times = [t for t, _ in seen] + [started]
            check(len({port for _, port in seen}) == 1, "the mapped port changed")
            check(max(y - x for x, y in zip(times, times[1:])) < 15, "the mapping lapsed")
            states = finish(a, b)
            elapsed = time.monotonic() - started
            for state in states:
                check(state[0] == "authenticated" and state[2] == "ice" and not state[3], states)
                check(set(state[1]) & {"srflx", "prflx"}, f"not a mapped path: {state[1]}")
            for side, other, name in ((a, b, "A"), (b, a, "B")):
                side("text", f"hello {name}{attempt}")
                received = [t for t in other("history") if f"hello {name}{attempt}" in t]
                check(len(received) == 1, "message lost or repeated")
                path = root / f"{name}{attempt}.bin"
                path.write_bytes(os.urandom(2 << 20))
                side("push", str(path))
                check(other("inbox")[path.name] == hashlib.sha256(path.read_bytes()).hexdigest(),
                      "file differs")
            print(f"    connected {elapsed:.1f} s after the answer, path {states[0][1]}")
            # Idle longer than the router remembers a mapping.
            time.sleep(20)
            check(a("ping") and b("ping"), "idle connection lost")
            a("stop")
            finish(b)
            b("stop")


def disappears():
    """The other computer loses power. The loss is noticed and stays visible."""
    with computers(STUN) as (a, b, _):
        exchange(a, b)
        finish(a, b)
        b.vanish()
        started = time.monotonic()
        while (state := a("status"))[0] != "disconnected":
            check(time.monotonic() - started < 60, f"loss not noticed: {state}")
            time.sleep(.5)
        print(f"    noticed after {time.monotonic() - started:.0f} s")
        check("error" in a.ask("ping"), "a dead route still answers")
        a("stop")


def sleeps():
    """B sleeps in the middle of a file and wakes up. The next exchange finishes the file.

    A frozen process keeps its sockets and sends nothing, like a laptop with a
    closed lid. Unlike a lost computer it later finds out by itself.
    """
    with computers(STUN) as (a, b, root):
        exchange(a, b)
        finish(a, b)
        path = root / "sleep.bin"
        path.write_bytes(os.urandom(32 << 20))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()

        def saved():
            return sum(p.stat().st_size for p in (root / "B").glob("*.part"))

        with ThreadPoolExecutor(1) as pool:
            push = pool.submit(a.ask, "push", str(path))
            end = time.monotonic() + 30
            while saved() < 8 << 20:
                check(time.monotonic() < end and not push.done(), "the transfer did not start")
                time.sleep(.01)
            b.process.send_signal(signal.SIGSTOP)
            started = time.monotonic()
            try:
                check("error" in push.result(60), "a sleeping computer confirmed the file")
                state, = finish(a)
                check(state[0] == "disconnected" and not state[2], state)
                print(f"    noticed after {time.monotonic() - started:.0f} s")
            finally:
                b.process.send_signal(signal.SIGCONT)
        started = time.monotonic()
        while (state := b("status"))[0] != "disconnected":
            check(time.monotonic() - started < 45, f"loss not noticed after waking up: {state}")
            time.sleep(.2)
        done = saved()
        check(not b("inbox") and 8 << 20 <= done < 32 << 20, "unexpected files after waking up")
        print(f"    awake for {time.monotonic() - started:.0f} s, {done >> 20} of 32 MiB kept")
        for side in (a, b):
            check("error" in side.ask("ping"), "unexpected fallback")
        exchange(a, b)
        for state in finish(a, b):
            check(state[0] == "authenticated", state)
        a("push", str(path))
        check(b("inbox") == {path.name: digest}, "the file differs after waking up")
        check(not saved(), "an unfinished file remained")


def symmetric():
    """Unpredictable ports on both routers. Reported as no route, never relayed."""
    with computers(STUN, symmetric=("ra", "rb")) as (a, b, _):
        exchange(a, b)
        state, = finish(a)
        check(state[0] == "no_route", state)
        b("stop")


def udp_blocked():
    """STUN gives no answer. The offer still appears quickly and says so."""
    with computers(STUN, blocked=("ra",)) as (a, b, _):
        started = time.monotonic()
        offer = a("offer")
        check(time.monotonic() - started < 8, "gathering took too long")
        check(a("status")[3], "a missing STUN reply was not reported")
        a("accept", b("answer", offer))
        state, = finish(a)
        check(state[0] == "no_route", state)
        b("stop")


def ipv6_lab():
    for blocked in ((), ("ra",)):
        with computers(dual=True, blocked=blocked) as (a, b, root):
            exchange(a, b)
            if blocked:
                state, = finish(a)
                check(state[0] == "no_route" and not state[2], state)
                check("error" in a.ask("ping"), "unexpected fallback")
                b("stop")
                continue
            for state in finish(a, b):
                check(state[:3] == ["authenticated", ["host", "host"], "ice"], state)
            path = root / "ipv6.bin"
            path.write_bytes(os.urandom(600001))
            for sender, receiver in ((a, b), (b, a)):
                sender("push", str(path))
                check(receiver("inbox")[path.name] == hashlib.sha256(path.read_bytes()).hexdigest(),
                      "IPv6 payload differs")
    print("OK  IPv6 host-only delivery and blocked UDP", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--required", action="store_true", help="fail if prerequisites are missing")
    parser.add_argument("--ipv6", action="store_true", help="run the dual-stack cases only")
    parser.add_argument("delay", type=int, nargs="?", default=40)
    args = parser.parse_args(argv)
    tools = ["ip", "iptables"] + (["ip6tables"] if args.ipv6 else [])
    if sys.platform != "linux" or os.geteuid() or not all(map(shutil.which, tools)):
        if args.required:
            parser.error("required NAT lab needs root, iproute2 and iptables on Linux")
        print("SKIPPED: needs root, iproute2 and iptables on Linux")
        return
    if args.ipv6:
        return ipv6_lab()
    delay = args.delay
    for name, run in (("host addresses only", no_mapping),
                      ("STUN on offerer only", lambda: no_mapping("a")),
                      ("STUN on answerer only", lambda: no_mapping("b")),
                      (f"STUN, answer after {delay} s", lambda: with_stun(delay)),
                      ("the other computer disappears", disappears),
                      ("the other computer sleeps during a file", sleeps),
                      ("symmetric translation", symmetric),
                      ("UDP blocked", udp_blocked)):
        started = time.monotonic()
        run()
        print(f"OK  {name}  ({time.monotonic() - started:.0f} s)", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["stun"]:
        stun_server(sys.argv[2])
    elif sys.argv[1:2] == ["computer"]:
        computer(sys.argv[2])
    else:
        main()
