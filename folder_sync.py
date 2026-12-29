"""Attended desktop sync. Only explicitly selected roots participate."""
import hashlib
import os
import secrets
import shutil
import stat
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from origin import mark
from wire import Halt, core, filename, recv, send

MAX_FILES = 128
MAX_BYTES = 128 << 20
CHUNK = 262144
UNKNOWN = bytes(33)
ABSENT = b"\1" + bytes(32)


class SyncPrompt(str):
    """Distinguish a local preview from any peer-supplied message."""


def check_path(name):
    parts = name.split("/")
    if len(parts) > 16 or len(name.encode()) > 512:
        raise ValueError("Za długa ścieżka")
    for part in parts:
        filename(part)
        if not part.isprintable() or "~" in part:
            raise ValueError("Nieobsługiwana nazwa")


def distinct(names):
    seen = {}
    files = set(names)
    for name in files:
        check_path(name)
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            key = unicodedata.normalize("NFC", prefix).casefold()
            if seen.setdefault(key, prefix) != prefix or (i < len(parts) and prefix in files):
                raise ValueError("Kolizja nazw w folderach")


def stamp(meta):
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise ValueError("Wymagany zwykły plik bez dowiązań")
    return (meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns)


def inspect(path, check, emit=None):
    before = stamp(path.lstat())
    if before[2] > MAX_BYTES:
        raise ValueError("Za duży plik")
    digest = hashlib.sha256()
    with open(path, "rb", opener=lambda p, f: os.open(
            p, f | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))) as src:
        if stamp(os.fstat(src.fileno())) != before:
            raise ValueError("Podmieniono plik")
        left = before[2]
        while left:
            check()
            data = src.read(min(left, CHUNK))
            if not data:
                raise ValueError("Plik zmienił się podczas odczytu")
            digest.update(data)
            if emit:
                emit(data)
            left -= len(data)
        if stamp(os.fstat(src.fileno())) != before or stamp(path.lstat()) != before:
            raise ValueError("Plik zmienił się podczas odczytu")
    return before[2], digest.digest()


def inventory(root, private, check):
    from extras import survey
    entries, total, _ = survey(root, private)
    paths = {path.relative_to(root).as_posix(): (path, meta)
             for path, _, folder, meta in entries if not folder}
    if total > MAX_BYTES or len(paths) > MAX_FILES:
        raise ValueError("Limit synchronizacji: 128 plików i 128 MiB")
    distinct(paths)
    result = {}
    for name, (path, meta) in paths.items():
        check()
        if path.resolve(strict=True) != path or stamp(path.lstat()) != stamp(meta):
            raise ValueError("Zmiana w folderze")
        result[name] = inspect(path, check)
    return result


def pack(token, files):
    return token + b"".join(size.to_bytes(4, "big") + digest + name.encode() + b"\0"
                            for name, (size, digest) in files.items())


def unpack(packet):
    if len(packet) < 16 or len(packet) > 16 + MAX_FILES * 549:
        raise ValueError("Błędny spis")
    files, total, pos = {}, 0, 16
    while pos < len(packet):
        end = packet.index(b"\0", pos + 36)
        name = packet[pos + 36:end].decode()
        size = int.from_bytes(packet[pos:pos+4], "big")
        total += size
        if name in files or len(files) >= MAX_FILES or total > MAX_BYTES:
            raise ValueError("Błędny spis plików")
        files[name] = size, packet[pos+4:pos+36]
        pos = end + 1
    distinct(files)
    return packet[:16], files


def version(files, name):
    return b"\2" + files[name][1] if name in files else ABSENT


def plan(base, local, remote):
    names = sorted(local.keys() | remote.keys())
    distinct(names)
    if len(names) > MAX_FILES:
        raise ValueError("Po scaleniu będzie ponad 128 plików")
    result = {}
    for name in names:
        a, b = version(local, name), version(remote, name)
        # A first import is shown explicitly on both screens. Once a path
        # has been acknowledged, its disappearance is never an import.
        prior = base.get(name, UNKNOWN)
        if name not in base and ABSENT in (a, b):
            # Unknown history must first be reviewed as a missing side.
            # Explicitly propose filling only the empty side, never replacing.
            if core.pw_sync(prior + a + b, 99) != 5:
                raise ValueError("Nieznany stan pliku")
            prior = ABSENT
        record = prior + a + b
        op = core.pw_sync(record, len(record))
        if not op:
            raise ValueError("Nie można porównać wersji")
        result[name] = op
    for side, incoming, code in ((local, remote, 3), (remote, local, 2)):
        if sum((incoming if op == code else side).get(name, (0,))[0]
               for name, op in result.items()) > MAX_BYTES:
            raise ValueError("Po scaleniu folder przekroczy 128 MiB")
    return result


def destination(root, name, create=False):
    check_path(name)
    current = root
    for part in name.split("/")[:-1]:
        current /= part
        if create:
            current.mkdir(mode=0o700, exist_ok=True)
        if (current.is_symlink() or current.is_junction() or not current.is_dir()
                or current.resolve(strict=True) != current or current.stat().st_dev != root.stat().st_dev):
            raise ValueError("Nieprawidłowy podfolder")
    return current / name.split("/")[-1]


class Grant:
    def __init__(self, path, node, key):
        from extras import watch_root
        self.root = watch_root(path, node.path)
        self.identity = self.root.stat()
        self.peer = node.peers[key]
        self.token = secrets.token_bytes(16)
        self.other = None
        self.base = {}
        self.stop = Halt()


class Sync:
    def __init__(self, node):
        self.node = node
        self.grants = {}
        self.busy = threading.Lock()

    def allow(self, key, path):
        with self.node.lock:
            grant = Grant(path, self.node, key) if path is not None else None
            previous = self.grants.pop(key, None)
            if previous:
                previous.stop.set()
            if grant:
                self.grants[key] = grant

    def start(self, key):
        generation = self.node._transition(0)
        with self.node.connect(key) as sock:
            send(sock, 2, {"op": "sync1"})
            try:
                return self.exchange(key, sock, generation, True)
            except EOFError:
                raise ValueError("Drugi komputer zakończył sesję. Sprawdź zgodę na synchronizację.") from None

    def exchange(self, key, sock, generation, first=False):
        if not self.busy.acquire(False):
            raise ValueError("Synchronizacja już trwa")
        try:
            grant = self.grants.get(key)
            if not grant or not self.node.affordable(key):
                raise ValueError("Brak zgody na synchronizację")
            grant.stop.attach(sock)
            try:
                return self.run(key, sock, generation, first, grant)
            finally:
                grant.stop.detach()
        finally:
            self.busy.release()

    def run(self, key, sock, generation, first, grant):
        node = self.node
        root = grant.root
        deadline = time.monotonic() + 240

        def check():
            if (not node.active(generation) or self.grants.get(key) is not grant
                    or node.peers.get(key) is not grant.peer or time.monotonic() > deadline
                    or root.resolve(strict=True) != root
                    or not os.path.samestat(root.stat(), grant.identity)):
                raise ConnectionAbortedError("Przerwano synchronizację")

        def write(data):
            check()
            sock.settimeout(min(90, max(1, deadline - time.monotonic())))
            send(sock, 4, data)

        def read():
            check()
            sock.settimeout(min(90, max(1, deadline - time.monotonic())))
            data = recv(sock, 2, stop=grant.stop)
            check()
            return data

        def swap(data):
            if first:
                write(data)
                return read()
            reply = read()
            write(data)
            return reply

        check()
        if swap(b"GRANT") != b"GRANT":
            raise ValueError("Brak zgody drugiego komputera")
        local = inventory(root, node.path, check)
        token, remote = unpack(swap(pack(grant.token, local)))
        base = grant.base if grant.other == token else {}
        changes = plan(base, local, remote)
        mirror = {1: 1, 2: 3, 3: 2, 4: 4, 5: 5}
        if swap(b"P" + bytes(changes.values())) != b"P" + bytes(mirror[x] for x in changes.values()):
            raise ValueError("Niezgodne plany. Porównaj ponownie.")
        labels = {2: "Wyślij", 3: "Odbierz", 4: "Konflikt · pomiń", 5: "Brak z jednej strony · pomiń"}
        lines = []
        for name, op in changes.items():
            if op == 1:
                continue
            label = labels[op]
            if op in (2, 3):
                source = local if op == 2 else remote
                target = remote if op == 2 else local
                label += " i zastąp" if name in target else " nowy"
                label += f" · {source[name][0]} B"
            lines.append(label + " · " + name)
        outgoing = [name for name in changes if changes[name] == 2]
        incoming = [name for name in changes if changes[name] == 3]
        if lines:
            check()
            prompt = (f"Synchronizacja · {grant.peer['name']} · {key[:12]}\n{root}\n"
                      "Zastosować plan? Poprzednie wersje pozostaną w .peerweft-versions.\n\n"
                      + "\n".join(lines))
            if not node.question(key, SyncPrompt(prompt)):
                raise ValueError("Anulowano synchronizację")
        if swap(b"OK") != b"OK":
            raise ValueError("Drugi komputer nie potwierdził planu")
        needed = (sum(remote[name][0] for name in incoming)
                  + sum(local[name][0] for name in outgoing))
        if needed and shutil.disk_usage(root).free < needed + (64 << 20):
            raise ValueError("Za mało miejsca na dysku")
        with tempfile.TemporaryDirectory(prefix=".peerweft-stage-", dir=root) as work:
            staged = {}
            if incoming:
                # Reject unsupported filesystems before moving any original.
                probe = Path(work) / "probe"
                probe.touch(exist_ok=False)
                try:
                    os.link(probe, Path(work) / "linked")
                except OSError as error:
                    raise ValueError("Folder nie obsługuje bezpiecznego zapisu przez dowiązania twarde") from error

            # No source bytes leave the machine until the entire snapshot
            # matches the digest the user approved.
            prepared = []
            for name in outgoing:
                check()
                path = destination(root, name)
                copy = Path(work) / ("send-" + str(len(prepared)))
                with copy.open("xb") as target:
                    if inspect(path, check, target.write) != local[name]:
                        raise ValueError("Plik zmienił się przed wysłaniem")
                prepared.append(copy)

            def upload():
                for path in prepared:
                    with path.open("rb") as stream:
                        while data := stream.read(CHUNK):
                            write(data)

            def download():
                for name in incoming:
                    left, expected = remote[name]
                    digest = hashlib.sha256()
                    path = staged[name] = Path(work) / str(len(staged))
                    with path.open("xb") as target:
                        while left:
                            data = read()
                            if len(data) != min(CHUNK, left):
                                raise ValueError("Błędny rozmiar danych")
                            target.write(data)
                            digest.update(data)
                            left -= len(data)
                        target.flush()
                        os.fsync(target.fileno())
                    if digest.digest() != expected:
                        raise ValueError("Niezgodna zawartość pliku")
                    mark(path)

            for action in ((upload, download) if first else (download, upload)):
                action()
            if inventory(root, node.path, check) != local or swap(b"READY") != b"READY":
                raise ValueError("Zmiana w folderze. Porównaj ponownie.")
            for name, path in staged.items():
                check()
                publish(root, name, path, local.get(name), check)
            if swap(b"DONE") != b"DONE":
                raise ValueError("Brak potwierdzenia synchronizacji")
        check()
        grant.other = token
        grant.base = {name: version(remote if op == 3 else local, name)
                      for name, op in changes.items() if op <= 3}
        for name, op in changes.items():
            if op in (4, 5):
                grant.base[name] = base.get(name, UNKNOWN)
        result = (f"Wysłano: {len(outgoing)} · Odebrano: {len(incoming)} · "
                  f"Pominięto: {sum(op > 3 for op in changes.values())}")
        node.log("Synchronizacja", result)
        return result


def publish(root, name, staged, previous, check):
    target = destination(root, name, True)
    backup = None
    if previous:
        if inspect(target, check) != previous:
            raise ValueError("Plik zmienił się po zatwierdzeniu")
        versions = root / ".peerweft-versions"
        versions.mkdir(mode=0o700, exist_ok=True)
        if versions.is_symlink() or versions.is_junction() or versions.resolve(strict=True) != versions:
            raise ValueError("Nieprawidłowy katalog wersji")
        folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=versions))
        backup = destination(folder, name, True)
        check()
        target.rename(backup)
    try:
        if backup and inspect(backup, check) != previous:
            raise ValueError("Zachowano zmieniony plik w katalogu wersji")
        check()
        if destination(root, name) != target:
            raise ValueError("Zmieniono katalog")
        os.link(staged, target)
    except BaseException:
        if backup and not os.path.lexists(target):
            if destination(root, name) == target:
                os.link(backup, target)
                backup.unlink()
        raise
    staged.unlink()
