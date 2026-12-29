import contextlib
import ctypes
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path

from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, Zeroconf

import authorship
import keystore
import pairing
from direct import Links
from invitation import Invitations
from keystore import replace
from folder_sync import Sync
from mesh import Mesh
from origin import mark
from renewal import Renewal, owner, parse, same_key, trust
from private_dns import PrivateDNS
from wire import (
    Halt,
    Transfer,
    canonical,
    context,
    core,
    digest,
    filename,
    fingerprint,
    identity,
    recv,
    send,
    still_open,
)

SERVICE = "_peerweft._tcp.local."
BUSY = "Transfer już trwa"
STOPPED = 600
ANNOUNCE = 5
# Connections that have not proved a paired identity: per address, and together
# for all addresses that never proved one.
PER_ADDRESS, UNKNOWN = 8, 16
# Sessions of paired devices, together and for one of them.
SESSIONS, PER_PEER = 32, 12
# Messages of one paired device: a burst, then one per second.
BURST, INTERVAL = 60, 1000
HISTORY = 5000
NEARBY = 256
# Seconds between checks of the certificates.
RENEWAL = 30
# Seconds after which a signed channel message is shown as late.
LATE = 600
# Free space that stays when a person approves a file, or nobody is asked.
RESERVE, RESERVE_AUTO = 64 << 20, 2 << 30


def bg(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def label(x):
    return "".join(c for c in str(x) if c.isprintable())[:45].strip() or "Peer"


def preview(text, limit=300):
    """What a person agrees to paste. Control characters become visible.

    A pasted line break can start a command in a terminal.
    """
    shown = "".join(c if c.isprintable() else "␤" if c == "\n" else "·" for c in text[:limit])
    hidden = len(text) - limit
    lines = text.count("\n") + 1
    return (f"„{shown}{'…' if hidden > 0 else ''}”\n\nZnaków: {len(text)}, wierszy: {lines}"
            + (f". Nie pokazano {hidden} znaków" if hidden > 0 else ""))


def interfaces():
    from ifaddr import get_adapters

    if os.getenv("PW_LOOP"):
        return [("127.0.0.1", 8)]
    try:
        cards = get_adapters()
    except OSError:
        return [("127.0.0.1", 8)]
    return list(
        {
            (ip.ip, ip.network_prefix)
            for card in cards
            for ip in card.ips
            if isinstance(ip.ip, str) and not ip.ip.startswith(("127.", "169.254."))
        }
    ) or [("127.0.0.1", 8)]


def addresses():
    return sorted(ip for ip, _ in interfaces())


def choose_ip(ips, local):
    candidates = b"".join(socket.inet_aton(ip) for ip in ips)
    networks = b"".join(socket.inet_aton(ip) + bytes([bits]) for ip, bits in local)
    choice = core.pw_select(candidates, len(candidates), networks, len(networks))
    return ips[choice - 1] if choice else None


class Discovery:
    def add_service(self, z, t, n):
        info = z.get_service_info(t, n, 1500)
        if not info:
            return
        a = info.parsed_addresses(IPVersion.V4Only)
        props = info.properties
        raw_id = props.get(b"id") or b""
        instance = n.split(".")[0].encode()
        if len(raw_id) != 64 or len(instance) != 40:
            return
        encoded = raw_id + instance + (props.get(b"pair") or b"")
        pair = core.pw_invite(encoded, len(encoded))
        if not pair:
            return
        key = raw_id.decode("ascii")
        # Anyone in the network can invent devices.
        if key == self.uid or len(self.near) >= NEARBY and key not in self.near:
            return
        target = choose_ip(a, interfaces())
        if not target:
            return
        self.invites[key] = pair
        self.near[key] = (
            # Empty while the other computer does not invite anyone.
            props.get(b"name") and label(props[b"name"].decode(errors="replace")) or "",
            target,
            info.port,
        )

    update_service = add_service

    def remove_service(self, z, t, n):
        for k in self.near.copy():
            if k.startswith(n.split(".")[0]):
                self.near.pop(k, None)

    def announce(self):
        """Follow the local addresses and what the user wants others to see.

        Nothing is sent while paused. A hidden computer still finds others.
        """
        network = shown = problem = None
        while not self.closed.is_set():
            self.beacon.clear()
            local = None if self.paused else addresses()
            wanted = None if self.hidden else bool(self.invitation_seconds())
            if local != network or wanted != shown:
                try:
                    with self.advertising:
                        if local != network or not self.z:
                            self.withdraw()
                            network = shown = None
                            if self.closed.is_set():
                                return
                            if local:
                                self.browse(local)
                            network = local
                        if self.closed.is_set():
                            return
                        if self.z and wanted != shown:
                            self.advertise(local, wanted)
                        shown = wanted
                    problem = None
                except Exception as e:
                    network = shown = None
                    if str(e) != problem:
                        problem = str(e)
                        self.log("mDNS", problem)
            self.beacon.wait(ANNOUNCE)

    def browse(self, local):
        self.z = Zeroconf(interfaces=local, ip_version=IPVersion.V4Only)
        self.browser = ServiceBrowser(self.z, SERVICE, self)

    def advertise(self, local, inviting):
        """Paired devices need the ID. The name is only for choosing a new one."""
        if inviting is None:
            if self.info:
                self.z.unregister_service(self.info)
                self.info = None
            return
        info = ServiceInfo(
            SERVICE,
            self.uid[:40] + "." + SERVICE,
            port=self.port,
            parsed_addresses=local,
            properties={
                "pair": str(self.pairport),
                "name": self.name if inviting else "",
                "id": self.uid,
            },
            server="pw-" + self.uid[:16] + ".local.",
        )
        if self.info:
            self.z.update_service(info)
        else:
            self.z.register_service(info)
        self.info = info

    def show(self, visible):
        """Stay in the local network without being announced there."""
        if visible:
            self.hidden_file.unlink(missing_ok=True)
        else:
            replace(self.hidden_file, b"")
        self.hidden = not visible
        self.beacon.set()

    def withdraw(self):
        z, info = self.z, self.info
        self.z = self.info = None
        # Addresses seen on the previous network say nothing about this one.
        self.near.clear()
        self.invites.clear()
        if z:
            try:
                if info:
                    z.unregister_service(info)
            finally:
                z.close()


class Node(Discovery):
    def __init__(
        self, path, name, ask=lambda msg: False, host="0.0.0.0", discover=True
    ):
        self.path = Path(path)
        self.path.mkdir(0o700, parents=True, exist_ok=True)
        self.inbox = self.path / "Odebrane"
        self.inbox.mkdir(exist_ok=True)
        self.name = label(name)
        self.ask = ask
        identity(self.path)
        self.peers = {}
        self.renewal = Renewal(self)
        # The ID outlives the certificate that it comes from.
        self.uid = self.renewal.first.id
        self.lock = threading.RLock()
        self.closed = threading.Event()
        # Held while a connection reads the private key.
        self.key_use = threading.Lock()
        self.gate = threading.BoundedSemaphore(SESSIONS)
        self.sessions = {}
        # Connections per address that have not proved a paired identity yet.
        self.strangers = {}
        # Addresses from which a paired device has connected.
        self.familiar = OrderedDict()
        self.budgets = {}
        self.questions = {}
        self.expected = {}
        self.chat_index = {}
        self.security_events = deque(maxlen=50)
        self.pair_failures = OrderedDict()
        self.onepair = threading.Lock()
        self.near, self.up, self.jobs, self.busy, self.feeds = {}, {}, {}, set(), {}
        # Incoming files that a person can stop, and those that were stopped.
        self.incoming, self.stopped = {}, {}
        self._session = ctypes.create_string_buffer(17)
        self.invites = {}
        self.z = self.info = None
        self.advertising = threading.Lock()
        self.beacon = threading.Event()
        self.hidden_file = self.path / "hidden"
        self.hidden = self.hidden_file.exists()
        self.hashes = {}
        self.db = sqlite3.connect(self.path / "activity.db", check_same_thread=False)
        # Deleted messages are overwritten, not only marked as free space.
        self.db.execute("pragma secure_delete=on")
        self.db.execute("create table if not exists log(t,who,what)")
        self.box = keystore.box(self.path)
        self.seal_history()
        self.trim()
        self.config = self.path / "peers.json"
        self.peers = json.loads(self.config.read_text()) if self.config.exists() else {}
        for peer in self.peers.values():
            self.recognize(peer["ip"])
        self.sync = Sync(self)
        self.mesh = Mesh(self)
        self.invitations = Invitations(self)
        self.direct = Links(self)
        self.dns = PrivateDNS(self)
        self.topic_file = self.path / "topics.json"
        self.topics = (
            set(json.loads(self.topic_file.read_text()))
            if self.topic_file.exists()
            else set()
        )
        self.seen = ctypes.create_string_buffer(32784)
        self.discard_parts("", 30 * 86400)
        # A phone cannot resume a file, so what a crash left is useless.
        self.discard_parts("guest-")
        self.probes = {}
        self.listeners = []
        for pairing in (False, True):
            s = socket.socket()
            portfile = self.path / ("pairport" if pairing else "port")
            s.setsockopt(
                socket.SOL_SOCKET, socket.SO_REUSEADDR, 1
            ) if os.name != "nt" else None
            if os.getenv("PW_LOOP"):
                host = "127.0.0.1"
            try:
                s.bind((host, int(portfile.read_text()) if portfile.exists() else 0))
            except OSError:
                s.bind((host, 0))
            portfile.write_text(str(s.getsockname()[1]))
            s.listen(12)
            self.listeners.append(s)

        self.port, self.pairport = [s.getsockname()[1] for s in self.listeners]
        for i, s in enumerate(self.listeners):
            bg(self.listen, s, bool(i))
        if discover:
            bg(self.announce)
        self.dns.restore()
        bg(self.watch)

    def _transition(self, command, ticket=0):
        with self.lock:
            return core.pw_session(
                self._session, len(self._session), command,
                time.monotonic_ns() // 1000000, ticket,
            )

    @property
    def pem(self):
        return self.renewal.active().pem

    def context(self, server, trusted=None):
        return self._context(server, trusted, self.renewal.active())

    def context_for(self, peer):
        """A connection to one paired device. No other certificate is trusted."""
        return self._context(False, trust([peer]), self.renewal.shown_to(peer))

    def _context(self, server, trusted, certificate):
        # Nothing here takes self.lock, so a caller may hold it.
        with self.key_use:
            if self.closed.is_set():
                raise ConnectionAbortedError("Aplikacja zamknięta")
            return context(self.path, server, trusted, certificate.name)

    @property
    def paused(self):
        return not self._transition(0)

    @paused.setter
    def paused(self, value):
        self._transition(1 if value else 2)
        if value:
            self.invitations.cancel()
            self.mesh.cancel()
            self.mesh.routes.clear()
        self.beacon.set()

    def toggle_invitation(self):
        seconds = self._transition(3)
        self.beacon.set()
        return seconds

    def invitation_seconds(self):
        return self._transition(4)

    def active(self, generation):
        return bool(self._transition(6, generation))

    def close(self):
        with self.lock:
            if self.closed.is_set():
                return
            self.paused = True
            self.closed.set()
            from guest_files import discard_resume
            discard_resume(self)
            self.beacon.set()
            self.db.close()
            self.dns.close()
        # After this no background task opens the private key again.
        with self.key_use:
            pass
        self.direct.close()
        for s in self.listeners:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        with self.advertising:
            self.withdraw()

    def discard_parts(self, key, age=0):
        """Delete unfinished downloads of one peer, or all abandoned ones."""
        for part in self.path.glob(key + "*.part"):
            with contextlib.suppress(OSError):
                if time.time() - part.stat().st_mtime >= age:
                    part.unlink()

    def save(self):
        with self.lock:
            replace(self.config, json.dumps(self.peers, indent=2).encode())

    def log(self, who, what, *, chat_peer=None):
        # Device labels exclude control characters. Keep the routing tag
        # inside the same sealed record as the name and message.
        if chat_peer is not None:
            who = "\0chat:" + chat_peer + ":" + who
        elif who.startswith("\0"):
            who = label(who)
        with self.lock:
            if self.closed.is_set():
                return
            with self.db:
                row = self.db.execute(
                    "insert into log values(?,?,?)", self.sealed(time.time(), who, str(what)[:4096])
                ).lastrowid
            self.chat_index[row] = chat_peer
            if row % 100 == 0:
                self.trim()

    def sealed(self, t, who, what):
        """Encrypt the text of one entry when the profile has an encrypted key."""
        if not self.box:
            return t, who, what
        return t, None, self.box.seal(json.dumps([who, what]).encode(), repr(t).encode())

    def entry(self, t, who, what):
        if not isinstance(what, bytes):
            return t, who, what
        try:
            return (t, *json.loads(self.box.open(what, repr(t).encode())))
        except (AttributeError, ValueError):
            return t, "Peerweft", "Nie można odczytać wpisu"

    def seal_history(self):
        """Encrypt entries from before the key was protected."""
        if not self.box:
            return
        rows = self.db.execute("select rowid,* from log where typeof(what)!='blob'").fetchall()
        with self.db:
            for row, *entry in rows:
                self.db.execute("update log set t=?,who=?,what=? where rowid=?",
                                (*self.sealed(*entry), row))
        if rows:
            self.db.execute("vacuum")

    def trim(self):
        """Keep the latest entries, so that nobody can fill the disk with text."""
        self.chat_index.clear()
        with self.db:
            self.db.execute(
                "delete from log where rowid <= (select max(rowid) from log) - ?", (HISTORY,))

    def clear_history(self):
        with self.lock:
            with self.db:
                self.db.execute("delete from log")
                self.chat_index.clear()
            self.db.execute("vacuum")

    @staticmethod
    def unpack_chat(who):
        if isinstance(who, str) and who.startswith("\0chat:"):
            key, sep, name = who[6:].partition(":")
            if sep and len(key) == 64:
                return key, name
        return None, who

    def conversation(self, key):
        """Read only explicitly tagged messages, newest 120 in reading order."""
        if not key:
            return []
        messages = []
        with self.lock:
            if self.closed.is_set() or key not in self.peers:
                return []
            for rid, *row in self.db.execute("select rowid,* from log order by rowid desc limit ?", (HISTORY,)):
                if rid in self.chat_index and self.chat_index[rid] != key:
                    continue
                stamp, who, text = self.entry(*row)
                self.chat_index[rid] = self.unpack_chat(who)[0]
                if self.chat_index[rid] == key:
                    messages.append((stamp, text))
                    if len(messages) == 120:
                        break
        return messages[::-1]

    def history(self):
        with self.lock:
            if self.closed.is_set():
                return []
            rows = self.db.execute(
                "select * from log order by rowid desc limit 120"
            ).fetchall()
        return [(t, self.unpack_chat(who)[1], text)
                for t, who, text in (self.entry(*row) for row in rows)]

    def security_event(self, label):
        with self.lock:
            self.security_events.appendleft(time.strftime("%H:%M") + " · " + label)

    def forget(self, k):
        with self.lock:
            self.sync.allow(k, None)
            self.direct.stop(k)
            self.mesh.cancel(k)
            self.peers.pop(k, None)
            self.up.pop(k, None)
            self.probes.pop(k, None)
            self.budgets.pop(k, None)
            self.questions.pop(k, None)
            self.renewal.forget(k)
            self.mesh.routes.clear()
            self.discard_parts(k)
            with self.db:
                if self.db.execute(
                    "select 1 from sqlite_master where name='queue'"
                ).fetchone():
                    self.db.execute("delete from queue where peer=?", (k,))
            self.save()
            self.security_event("Usunięto komputer")

    def listen(self, s, pairing):
        while not self.closed.is_set():
            try:
                raw, addr = s.accept()
            except OSError:
                # A closed listener ends the loop. Running out of descriptors or
                # a connection reset in the backlog must not.
                if self.closed.wait(0.2):
                    return
                continue
            generation = self._transition(0)
            if (
                not self.active(generation)
                or (pairing and (not self.invitation_seconds() or self.pair_blocked(addr[0])))
                or not self.greet(addr[0])
            ):
                raw.close()
                continue
            bg(self.handle, raw, addr[0], pairing, generation, None, None, True)

    def pair_blocked(self, ip):
        with self.lock:
            attempts = self.pair_failures.get(ip, ())
            return len(attempts) >= 5 and time.monotonic() - attempts[-1] < 60

    def pair_failed(self, ip):
        with self.lock:
            now = time.monotonic()
            attempts = self.pair_failures.pop(ip, ())
            recent = [t for t in attempts if now - t < 60]
            self.pair_failures[ip] = recent[-4:] + [now]
            while len(self.pair_failures) > 256:
                self.pair_failures.popitem(last=False)
            return len(recent) == 4

    def greet(self, ip):
        """Admit a connection that has not signed in yet.

        Unknown addresses share a limit. An address of a paired device does not
        count there, so strangers cannot keep paired devices out.
        """
        with self.lock:
            count = self.strangers.get(ip, 0)
            unknown = sum(n for x, n in self.strangers.items() if x not in self.familiar)
            if count >= PER_ADDRESS or ip not in self.familiar and unknown >= UNKNOWN:
                return False
            self.strangers[ip] = count + 1
            return True

    def settle(self, ip):
        with self.lock:
            count = self.strangers.pop(ip) - 1
            if count:
                self.strangers[ip] = count

    def recognize(self, ip):
        with self.lock:
            self.familiar[ip] = None
            self.familiar.move_to_end(ip)
            while len(self.familiar) > 256:
                self.familiar.popitem(last=False)

    def enter(self, key):
        """One paired device may not hold the sessions of all others."""
        with self.lock:
            count = self.sessions.get(key, 0)
            if count >= PER_PEER:
                return False
            self.sessions[key] = count + 1
            return True

    def leave(self, key):
        with self.lock:
            count = self.sessions.pop(key) - 1
            if count:
                self.sessions[key] = count

    def affordable(self, key):
        """Spend one message from the budget of a paired device."""
        with self.lock:
            record = self.budgets.setdefault(key, ctypes.create_string_buffer(8))
            return bool(core.pw_budget(record, 8, time.monotonic_ns() // 1000000, INTERVAL, BURST))

    def question(self, key, text):
        """Ask the user on behalf of a paired device. None means not now.

        One question at a time per device. After three refusals in a row each
        further one doubles a pause, so that nobody clicks "yes" to get rid of it.
        """
        with self.lock:
            state = self.questions.setdefault(key, dict(open=False, refused=0, quiet=0))
            if state["open"] or time.monotonic() < state["quiet"]:
                return None
            state["open"] = True
        answer = False
        try:
            answer = bool(self.ask(text))
            return answer
        finally:
            with self.lock:
                state["open"] = False
                state["refused"] = 0 if answer else state["refused"] + 1
                if state["refused"] >= 3:
                    state["quiet"] = time.monotonic() + min(300, 2 ** (state["refused"] - 1))

    def handle(self, raw, ip, pairing, generation, origin=None, trial=None, greeted=False):
        # Connections from the listener get a session only after they sign in.
        held, entered = not greeted, None
        try:
            with raw:
                raw.settimeout(8)
                trusted = None if pairing else trust(self.peers.copy().values())
                with self.context(True, trusted).wrap_socket(
                    raw, server_side=True
                ) as s:
                    if pairing:
                        if self.pair_blocked(ip):
                            return
                        self.exchange(s, ip, True, generation)
                        return
                    key = owner(self.peers.copy(), s.getpeercert(True))
                    if key is None or (origin and key != origin):
                        return
                    if greeted:
                        self.settle(ip)
                        greeted = False
                        self.recognize(ip)
                        held = self.gate.acquire(False)
                    if not held or not self.enter(key):
                        return
                    entered = key
                    msg = recv(s, 1)
                    with self.lock:
                        if key in self.mesh.trials:
                            if trial is None or self.mesh.trials[key] is not trial:
                                return
                        elif trial is not None:
                            return
                    s.settimeout(95)
                    if msg.get("op") in ("tunnel", "standby"):
                        if not origin:
                            self.mesh.serve(key, msg, s, generation)
                        return
                    if msg.get("op") == "sync1":
                        self.sync.exchange(key, s, generation)
                        return
                    result = self.dispatch(key, msg, s, generation)
                    send(s, 6, result)
        except (OSError, EOFError, ValueError, KeyError, TypeError, RuntimeError) as e:
            if pairing:
                blocked = self.pair_failed(ip)
                self.security_event("Blokada parowania na minutę" if blocked else "Nieudane parowanie")
                self.log("Parowanie", "Wstrzymano próby z jednego adresu na minutę."
                         if blocked else "Nie udało się sparować urządzenia.")
        finally:
            if greeted:
                self.settle(ip)
            if entered:
                self.leave(entered)
            if held:
                self.gate.release()

    def pair(self, ip, port):
        if ip.lower().rstrip(".").endswith(".peerweft.home.arpa"):
            raise ValueError("Użyj adresu IP do parowania")
        generation = self._transition(0)
        if not self.active(generation):
            raise ConnectionAbortedError("Sieć wstrzymana")
        with socket.create_connection((ip, port), 8) as raw:
            with self.context(False).wrap_socket(raw) as s:
                return self.exchange(s, ip, False, generation)

    def exchange(self, s, ip, server, generation):
        if not self.onepair.acquire(False):
            raise ValueError("Trwa już parowanie")
        try:
            with self.lock:
                if not self.active(generation):
                    raise ConnectionAbortedError("Sieć wstrzymana")
                if server and not self._transition(5, generation):
                    raise ValueError("Parowanie zamknięte")
            shown, first = self.renewal.active(), self.renewal.first
            mine = pairing.Side(server, self.uid, self.name, self.port, shown.id)
            nonce = pairing.nonce()
            hello = dict(name=self.name, pem=shown.pem, port=self.port,
                         commit=pairing.commitment(mine, nonce))
            send(s, 1, hello if shown.id == first.id else dict(hello, first=first.pem))
            other = self.pairing_step(s, "commit")
            der = ssl.PEM_cert_to_DER_cert(other["pem"])
            if not server and der != s.getpeercert(True):
                raise ValueError("Błędna tożsamość")
            theirs = parse(other["pem"])
            # A renewed device proves its permanent ID by holding the same key.
            origin = parse(other.get("first") or other["pem"])
            if not same_key(origin, theirs):
                raise ValueError("Błędna tożsamość")
            # Trust ends after a year at the latest, see renewal.py.
            if not theirs.usable(time.time()) or theirs.end - time.time() > 400 * 86400:
                raise ValueError("Certyfikat drugiego urządzenia ma nieprawidłowe daty. Sprawdź zegary")
            uid = origin.id
            name = label(other["name"])
            port = int(other["port"])
            if uid == self.uid or not 1 <= port <= 65535:
                raise ValueError("Błędny węzeł")
            self.context(True, theirs.pem)
            # Reveal only now. The other side can no longer choose its nonce.
            send(s, 1, dict(nonce=nonce))
            side = pairing.Side(not server, uid, other["name"], port, theirs.id)
            reveal = self.pairing_step(s, "nonce")["nonce"]
            if not pairing.opens(side, other["commit"], reveal):
                raise ValueError("Przerwano parowanie: druga strona zmieniła dane")
            code = pairing.code(mine, nonce, side, reveal)
            s.settimeout(95)
            ok = self.ask(
                f"Porównaj cały kod na obu ekranach.\n\n{code}\n\nCzy urządzenie {name} ({ip}) pokazuje ten sam kod?"
            )
            ok = ok and self.active(generation)
            # A positive server reply is the client's signal to start mTLS.
            # The client still sends its decision first, as in older builds.
            if not server:
                send(s, 1, dict(ok=bool(ok)))
            if self.pairing_step(s, "ok")["ok"] is not True or not ok:
                if server:
                    send(s, 1, dict(ok=False))
                raise ValueError("Odrzucono parowanie")
            with self.lock:
                if not self.active(generation):
                    raise ConnectionAbortedError("Sieć wstrzymana")
                peer = dict(name=name, ip=ip, port=port, pem=theirs.pem, auto=False, told=shown.id)
                if origin.id != theirs.id:
                    peer["first"] = origin.pem
                replace(self.config, json.dumps({**self.peers, uid: peer}, indent=2).encode())
                self.direct.stop(uid)
                self.sync.allow(uid, None)
                self.mesh.cancel(uid)
                self.peers[uid] = peer
                self.renewal.forget(uid)
                self.recognize(ip)
                if server:
                    self.pair_failures.pop(ip, None)
            if server:
                send(s, 1, dict(ok=True))
            self.security_event("Sparowano komputer")
            self.log(name, "Sparowano")
            return uid
        finally:
            self.onepair.release()

    @staticmethod
    def pairing_step(s, field):
        """Messages have one order. Anything else ends the exchange."""
        try:
            message = recv(s, 0)
        except ValueError:
            if field != "commit":
                raise
            message = {}
        if field not in message:
            # There is no fallback. The old code could be matched in advance.
            raise ValueError("Drugi komputer ma niezgodną wersję Peerweft. Zaktualizuj oba"
                             if field == "commit" else "Nieprawidłowa kolejność parowania")
        return message

    @contextlib.contextmanager
    def connect(self, key):
        if key not in self.peers:
            key = self.dns.lookup(key) or key
        if self.paused or self.closed.is_set():
            raise ValueError("Sieć wstrzymana")
        with self.mesh.connect(key) as s:
            yield s

    def call(self, key, op, **kwargs):
        with self.connect(key) as s:
            send(s, 2, dict(op=op, **kwargs))
            if op == "ping":
                s.settimeout(5)
            return recv(s, 4, op)

    def ping(self, k):
        if k not in self.peers:
            k = self.dns.lookup(k) or k
        t = time.monotonic()
        peer = self.peers[k]
        generation = self._transition(0)
        result = self.call(k, "ping")
        # Shown next to the device. Keep a long answer from filling the window.
        result = dict(system=label(result["system"]),
                      services=[label(name) for name in result["services"][:8]])
        with self.lock:
            if self.peers.get(k) is peer and self.active(generation):
                self.up[k] = (
                    time.monotonic(),
                    round(1000 * (time.monotonic() - t)),
                    result,
                )
        return result

    def watch(self):
        def millis():
            return time.monotonic_ns() // 1000000

        def probe(k, record):
            action = 2
            try:
                self.ping(k)
                action = 1
            except (OSError, ValueError, KeyError, EOFError):
                pass
            finally:
                with self.lock:
                    core.pw_probe(record, 10, action, millis())

        renew = 0
        while not self.closed.wait(1):
            if self.paused:
                continue
            self.invitations.sweep()
            self.mesh.maintain()
            if time.monotonic() >= renew:
                renew = time.monotonic() + RENEWAL
                certificate, devices = self.renewal.tick()
                for k in devices:
                    bg(self.renewal.tell, k, certificate)
            with self.lock:
                for k in self.peers:
                    if k not in self.probes:
                        self.probes[k] = ctypes.create_string_buffer(10)
                    record = self.probes[k]
                    if core.pw_probe(record, 10, 0, millis()):
                        bg(probe, k, record)

    def dispatch(self, k, m, s, generation):
        if not self.active(generation):
            raise ConnectionAbortedError("Sieć wstrzymana")
        p = self.peers[k]
        op = m["op"]
        if op == "topics":
            return dict(names=sorted(self.topics))
        if op == "renew":
            return self.renewal.receive(k, m["pem"], generation)
        if op in ("event", "text", "clip") and not self.affordable(k):
            return dict(error="Zbyt wiele wiadomości. Spróbuj za chwilę")
        if op == "event":
            self.publish(m["topic"], m["text"], k, m["eid"], m["hops"],
                         m.get("author"), m.get("sent"), m.get("sig"))
            return dict(ok=True)
        if op == "ping":
            return dict(
                system=platform.system(),
                services=["Pliki", "Czat", "Schowek"] + list(self.feeds),
            )
        if op in ("text", "clip") and not isinstance(m.get("value"), str):
            return dict(error="Wymagany tekst")
        if op == "text":
            self.log(p["name"], "↓ " + m["value"][:4000], chat_peer=k)
        elif op == "clip":
            if not self.question(k, f"{p['name']} wysyła tekst. Skopiować do schowka?\n\n"
                                 + preview(m["value"])):
                return dict(error="Odmowa")
            if not hasattr(self, "clip"):
                return dict(error="Brak schowka")
            with self.lock:
                if not self.active(generation) or self.peers.get(k) is not p:
                    return dict(error="Odmowa")
                self.clip(m["value"])
            self.log(p["name"], "Odebrano zawartość schowka")
        elif op == "file":
            return self.receive(k, m, s, generation)
        elif op == "feed" and m["name"] in self.feeds:
            return dict(value=self.feeds[m["name"]])
        else:
            return dict(error="Niedostępna usługa")
        return dict(ok=True)

    def receive(self, k, m, s, generation):
        name = filename(m["name"])
        size = int(m["size"])
        token = m["hash"]
        p = self.peers[k]
        if not re.fullmatch("[a-f0-9]{64}", token) or not 0 <= size <= 2**40:
            raise ValueError("Błędny plik")

        stop = Halt()
        with self.lock:
            if token in self.busy:
                return dict(error=BUSY)
            # The sender tries again by itself. One answer ends that.
            if time.monotonic() - self.stopped.pop((k, token), -STOPPED) < STOPPED:
                return dict(error="Odbiorca przerwał transfer")
            self.busy.add(token)
            self.incoming[token] = stop
        try:
            tmp = self.path / (k + token + ".part")
            missing = size - min(size, tmp.stat().st_size if tmp.exists() else 0)
            granted = p["auto"] and missing <= self.room(RESERVE_AUTO)
            if not granted:
                low = "\nNa dysku zostało mało miejsca." if p["auto"] else ""
                granted = self.question(
                    k, f"{p['name']} wysyła {name} ({size:,} B).{low}\nPrzyjąć do folderu Odebrane?"
                )
            if granted is None:
                return dict(error=BUSY)
            if not granted or not self.active(generation) or self.peers.get(k) is not p:
                return dict(error="Odmowa")
            pos = tmp.stat().st_size if tmp.exists() else 0
            if pos > size:
                tmp.unlink()
                pos = 0
            with self.lock:
                if not core.pw_admit(
                    size, pos, self.room(RESERVE), int(k in self.peers), int(granted)
                ):
                    return dict(error="Brak miejsca lub uprawnień")
                self.expected[token] = size - pos
            flow = Transfer(size, pos, lambda: not stop.is_set() and self.active(generation)
                            and self.peers.get(k) is p)
            send(s, 6, dict(offset=pos))
            stop.attach(s)
            self.jobs[token] = ("↓ " + name, pos, size, k)
            with tmp.open("ab") as out:
                while flow.remaining_chunk:
                    if not flow.authorized():
                        raise ConnectionAbortedError("Wstrzymano")
                    chunk = recv(s, 2, stop=stop)
                    flow.accepted(len(chunk))
                    out.write(chunk)
                    pos += len(chunk)
                    self.expected[token] = size - pos
                    self.jobs[token] = ("↓ " + name, pos, size, k)
            # All bytes are here. From now on the file is complete or refused.
            stop.detach()
            verified = digest(tmp) == token
            if not verified:
                tmp.unlink()
                return dict(error="Błąd sumy kontrolnej")
            dest = self.inbox / name
            # Hash before taking the lock. The whole node waits for it.
            same = dest.is_file() and digest(dest) == token
            mark(tmp)
            with self.lock:
                flow.finish(verified)
                if same and dest.is_file():
                    tmp.unlink()
                else:
                    if dest.exists():
                        dest = self.inbox / (secrets.token_hex(4) + "-" + name)
                    tmp.rename(dest)
            self.direct.record_file(k, p, size, sent=False)
            self.log(p["name"], "↓ " + dest.name)
            return dict(ok=True)
        finally:
            stop.detach()
            self.jobs.pop(token, None)
            with self.lock:
                if self.incoming.pop(token).is_set():
                    # The person does not want it. Keep nothing for a resume.
                    (self.path / (k + token + ".part")).unlink(missing_ok=True)
                self.busy.remove(token)
                self.expected.pop(token, None)
                if k not in self.peers:
                    self.discard_parts(k)

    def stop_receiving(self, token):
        """End one incoming file and refuse the next attempt of its sender."""
        with self.lock:
            stop, job = self.incoming.get(token), self.jobs.get(token)
            if not stop or not job or stop.sock is None:
                return False
            while len(self.stopped) >= 256:
                self.stopped.pop(next(iter(self.stopped)))
            self.stopped[job[3], token] = time.monotonic()
            stop.set()
            return True

    def room(self, reserve):
        """Free space after the reserve and the rest of files on their way."""
        with self.lock:
            free = shutil.disk_usage(self.inbox).free
            return max(0, free - reserve - sum(self.expected.values()))

    def file_hash(self, path):
        """Hash once per file version. An offline peer means many attempts."""
        st = path.stat()
        version = (st.st_size, st.st_mtime_ns)
        known = self.hashes.get(path)
        if known and known[0] == version:
            return known[1]
        token = digest(path)
        self.hashes[path] = (version, token)
        while len(self.hashes) > 256:
            self.hashes.pop(next(iter(self.hashes)), None)
        return token

    def push(self, k, path, stop=None):
        stop = stop or Halt()
        stop.attach(None)
        if k not in self.peers:
            k = self.dns.lookup(k) or k
        generation = self._transition(0)
        p = self.peers[k]
        path = Path(path)
        size = path.stat().st_size
        token = self.file_hash(path)
        job = stop.job = secrets.token_hex(8)
        try:
            with self.connect(k) as s, path.open("rb") as f:
                stop.attach(s)
                send(
                    s,
                    3,
                    dict(op="file", name=filename(path.name), size=size, hash=token),
                )
                try:
                    result = recv(s, 4, "file", stop)
                except ValueError as error:
                    # The receiver may still wait on a connection that broke.
                    if str(error) == BUSY:
                        raise ConnectionRefusedError(BUSY) from None
                    raise
                pos = int(result["offset"])
                flow = Transfer(size, pos, lambda: not stop.is_set() and self.active(generation)
                                and self.peers.get(k) is p)
                f.seek(pos)
                while flow.remaining_chunk:
                    if not flow.authorized():
                        raise ConnectionAbortedError("Wstrzymano")
                    count = flow.remaining_chunk
                    data = f.read(count)
                    if len(data) != count:
                        raise ValueError("Plik uległ zmianie")
                    flow.accepted(len(data))
                    send(s, 4, data)
                    still_open(s)
                    pos += count
                    self.jobs[job] = ("↑ " + path.name, pos, size, k)
                recv(s, 4, "receipt", stop)
                flow.finish(True)
                self.direct.record_file(k, p, size, sent=True)
                self.log(self.peers[k]["name"], "↑ " + path.name)
        except ValueError:
            self.hashes.pop(path, None)
            raise
        finally:
            stop.detach()
            self.jobs.pop(job, None)

    def subscribe(self, topic):
        with self.lock:
            raw = topic.encode("utf-8")
            if topic not in self.topics and not core.pw_topic(raw, len(raw)):
                raise ValueError("Nieprawidłowa nazwa kanału (1–48 znaków)")
            self.topics.symmetric_difference_update([topic])
            replace(self.topic_file, json.dumps(sorted(self.topics)).encode())

    def publish(self, topic, text, via=None, eid=None, hops=5, author=None, sent=None, sig=None):
        if via is None:
            eid, author, sent = secrets.token_hex(16), self.uid, int(time.time())
            sig = authorship.sign(self.path, topic, text, eid, author, sent)
        # Reuse the wire schema before updating the local event ring or history.
        event = dict(op="event", topic=topic, text=text, hops=hops, eid=eid)
        if author:
            event.update(author=author, sent=sent, sig=sig)
        canonical(2, json.dumps(event, ensure_ascii=False).encode())
        who = "Ty"
        if via is not None:
            # Check first. A forged copy must not hide the original that follows.
            known = self.peers.get(author)
            if author == self.uid or known and not authorship.valid(event, author, known):
                return
            who = known["name"] if known else "autor niepotwierdzony"
            if known and abs(time.time() - sent) > LATE:
                who += " (stara wiadomość lub zły zegar)"
            if author != via:
                who += ", przez " + self.peers[via]["name"]
        with self.lock:
            hops = core.pw_event(
                self.seen,
                len(self.seen),
                bytes.fromhex(eid),
                16,
                hops,
                int(topic in self.topics),
            )
            if not hops:
                return
        self.log("#" + topic + " · " + who, text)
        if hops <= 1:
            return

        def relay():
            for peer in self.peers.copy():
                if peer == via or self.closed.is_set():
                    continue
                try:
                    if topic in self.call(peer, "topics")["names"]:
                        self.call(peer, **dict(event, hops=hops - 1))
                except (OSError, EOFError, KeyError, ValueError):
                    pass

        bg(relay)
