import json
import threading
import time
from enum import IntEnum
from pathlib import Path

from keystore import replace
from node import bg
from wire import core


class Backup:
    """One-way, non-destructive copies. A watch is opt-in per paired device."""

    def __init__(self, node):
        self.n = node
        self.db = node.path / "backup.json"
        self.rules = json.loads(self.db.read_text()) if self.db.exists() else {}
        # Versions that failed for a reason of their own, until the next start.
        self.refused = {}
        bg(self.run)

    def toggle(self, k, path=None):
        with self.n.lock:
            if path:
                self.rules[k] = {"dir": str(path), "sent": {}}
            else:
                self.rules.pop(k, None)
            self.save()

    def save(self):
        replace(self.db, json.dumps(self.rules).encode())

    def once(self, k, rule):
        for f in Path(rule["dir"]).iterdir():
            if self.rules.get(k) is not rule or self.n.paused:
                return
            if f.is_symlink() or f.name.startswith(".") or not f.is_file():
                continue
            stat = f.stat()
            stamp = [stat.st_size, stat.st_mtime_ns]
            previous = rule["sent"].get(f.name)
            age = max(0, (time.time_ns() - stat.st_mtime_ns) // 1000000)
            if not core.pw_copy(
                *stamp, *(previous or [0, 0]), int(previous is not None), age
            ) or self.refused.get((k, f)) == stamp:
                continue
            try:
                self.n.push(k, f)
            except (OSError, EOFError, ValueError) as error:
                if self.n.paused or self.rules.get(k) is not rule:
                    return
                # Files have a name in their errors, connections do not.
                if not isinstance(error, ValueError) and not getattr(error, "filename", None):
                    return
                self.refused[k, f] = stamp
                self.n.log("Kopie", f"{f.name}: {getattr(error, 'strerror', None) or error}")
                continue
            with self.n.lock:
                rule["sent"][f.name] = stamp
                self.save()

    def run(self):
        while not self.n.closed.wait(15):
            for k, rule in self.rules.copy().items():
                seen = self.n.up.get(k)
                if k not in self.n.peers or not seen:
                    continue
                if core.pw_state(int(time.monotonic() - seen[0])) != 1:
                    continue
                try:
                    self.once(k, rule)
                except Exception as e:
                    self.n.log("Kopie", e)


async def nearby():
    from bleak import BleakScanner

    return await BleakScanner.discover(timeout=5)


def battery_percent(value):
    """The BLE Battery Level characteristic contains one percentage byte."""
    result = core.pw_battery(bytes(value), len(value))
    if result == 101:
        raise ValueError("Nieprawidłowy poziom baterii BLE")
    return result


async def battery(device):
    from bleak import BleakClient

    async with BleakClient(device) as client:
        value = await client.read_gatt_char("00002a19-0000-1000-8000-00805f9b34fb")
        return battery_percent(value)


class Decision(IntEnum):
    WAIT = 1
    FORGET = 2
    INVALID = 3
    SEND = 4


class Outbox:
    """Persistent FIFO of explicitly queued local files with automatic resume."""

    def __init__(self, node):
        self.n = node
        self.retries = {}
        self.active = set()
        self.sending = {}
        # A worker may still finish an entry after the UI removed it.
        # Never assign that ID to another file, even when the queue is empty.
        with node.lock, node.db as db:
            db.execute("begin immediate")
            schema = db.execute(
                "select sql from sqlite_master where type='table' and name='queue'"
            ).fetchone()
            migrate = schema and "AUTOINCREMENT" not in schema[0].upper()
            if migrate:
                db.execute("alter table queue rename to queue_legacy")
            db.execute(
                "create table if not exists queue("
                "id integer primary key autoincrement, peer, path, size, stamp, state)"
            )
            if migrate:
                db.execute(
                    "insert into queue select id,peer,path,size,stamp,state from queue_legacy"
                )
                db.execute("drop table queue_legacy")
        bg(self.run)

    def add(self, k, paths):
        with self.n.lock, self.n.db:
            for path in paths:
                f = Path(path)
                if f.is_symlink() or not f.is_file():
                    raise ValueError("Wybierz zwykłe pliki")
                st = f.stat()
                self.n.db.execute(
                    "insert into queue(peer,path,size,stamp,state) values(?,?,?,?,?)",
                    (k, str(f), st.st_size, st.st_mtime_ns, "ready"),
                )

    def items(self):
        with self.n.lock:
            if self.n.closed.is_set():
                return []
            return self.n.db.execute("select * from queue order by id").fetchall()

    def remove(self, i):
        with self.n.lock:
            if self.n.closed.is_set():
                return
            self.retries.pop(i, None)
            with self.n.db:
                self.n.db.execute("delete from queue where id=?", (i,))
            if i in self.sending:
                self.sending[i].set()

    def in_progress(self, i):
        with self.n.lock:
            return i in self.sending

    def retry_seconds(self, i):
        with self.n.lock:
            due = self.retries.get(i, (0, 0))[1]
        now = time.monotonic_ns() // 1000000
        return core.pw_seconds(now, due)

    def once(self, scheduled=False, peer=None):
        for i, k, path, size, stamp, state in self.items():
            if peer not in (None, k):
                continue
            attempts, due = self.retries.get(i, (0, 0))
            try:
                f = Path(path)
                valid = False
                if f.is_file() and not f.is_symlink():
                    st = f.stat()
                    valid = (st.st_size, st.st_mtime_ns) == (size, stamp)
                with self.n.lock:
                    if self.n.closed.is_set():
                        return
                    if not self.n.db.execute(
                        "select 1 from queue where id=? and peer=? and path=? and stamp=?",
                        (i, k, path, stamp),
                    ).fetchone():
                        continue
                    decision = Decision(
                        core.pw_queue(
                            int(
                                self.n.paused
                                or self.n.closed.is_set()
                                or state != "ready"
                            ),
                            int(k in self.n.peers),
                            time.monotonic_ns() // 1000000,
                            due if scheduled else 0,
                            int(valid),
                        )
                    )
                if decision == Decision.WAIT:
                    continue
                if decision == Decision.FORGET:
                    self.remove(i)
                    continue
                if decision == Decision.INVALID:
                    raise ValueError("Plik źródłowy uległ zmianie")
                with self.n.lock:
                    if self.n.closed.is_set():
                        return
                    if i in self.sending or not self.n.db.execute(
                            "select 1 from queue where id=?", (i,)).fetchone():
                        continue
                    stop = self.sending[i] = threading.Event()
                try:
                    self.n.push(k, f, stop)
                    self.remove(i)
                finally:
                    with self.n.lock:
                        self.sending.pop(i, None)
            except (OSError, EOFError):
                with self.n.lock:
                    if self.n.closed.is_set():
                        return
                    if self.n.db.execute("select 1 from queue where id=?", (i,)).fetchone():
                        self.retries[i] = (
                            attempts + 1,
                            core.pw_retry_at(time.monotonic_ns() // 1000000, attempts + 1),
                        )
                continue
            except Exception as e:
                if self.n.paused:
                    return
                self.n.log("Kolejka", str(e))
                self.remove(i)

    def run(self):
        # One worker per device, so that a pending approval or a slow transfer
        # does not hold back files for the others.
        while not self.n.closed.wait(2):
            for k in {row[1] for row in self.items()}:
                with self.n.lock:
                    if k in self.active:
                        continue
                    self.active.add(k)
                bg(self.drain, k)

    def drain(self, k):
        try:
            self.once(scheduled=True, peer=k)
        finally:
            with self.n.lock:
                self.active.discard(k)

def pack_folder(source, target, private):
    """Create one user-owned snapshot. No extraction and no new wire operations."""
    import os
    import stat
    import zipfile
    from wire import filename

    source, target = Path(source), Path(target)
    root, profile = source.resolve(strict=True), Path(private).resolve()
    if (source.is_symlink() or source.is_junction() or not root.is_dir()
            or root.is_relative_to(profile) or profile.is_relative_to(root)
            or target.resolve().is_relative_to(root) or target.resolve().is_relative_to(profile)):
        raise ValueError("Wybierz osobny folder i zapisz ZIP poza nim i profilem Peerweft.")
    filename(target.name)
    if target.suffix.lower() != ".zip":
        raise ValueError("Wybierz nowy plik ZIP.")
    names = set()
    total = 0

    def visit(path, archive, depth):
        nonlocal total
        if depth > 32 or len(names) >= 10000:
            raise ValueError("Folder przekracza limit 10 000 pozycji lub 32 poziomów.")
        filename(path.name)
        name = path.relative_to(root.parent).as_posix()
        meta = path.lstat()
        flags = getattr(meta, "st_file_attributes", 0)
        if (flags & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN)
                or name.casefold() in names or path.resolve(strict=True) != path
                or meta.st_dev != root_device or path.name.casefold() in {
                    "private.pem", "key-store.json", "active-profile", "activity.db"}):
            raise ValueError("Folder zawiera ukryte, niejednoznaczne lub chronione dane.")
        names.add(name.casefold())
        if stat.S_ISDIR(meta.st_mode):
            archive.mkdir(name)
            for child in path.iterdir():
                visit(child, archive, depth + 1)
            return
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            raise ValueError("Folder może zawierać tylko zwykłe pliki i katalogi.")
        total += meta.st_size
        if total > 4 * 1024**3:
            raise ValueError("Folder przekracza limit 4 GB.")
        with path.open("rb") as src:
            if not os.path.samestat(meta, os.fstat(src.fileno())):
                raise ValueError("Plik zmienił się podczas pakowania.")
            with archive.open(name, "w", force_zip64=True) as dst:
                remaining = meta.st_size
                while remaining:
                    data = src.read(min(remaining, 262144))
                    if not data:
                        raise ValueError("Plik zmienił się podczas pakowania.")
                    dst.write(data)
                    remaining -= len(data)
                if src.read(1) or os.fstat(src.fileno()).st_mtime_ns != meta.st_mtime_ns:
                    raise ValueError("Plik zmienił się podczas pakowania.")

    root_device = root.stat().st_dev
    with open(target, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        try:
            with zipfile.ZipFile(stream, "w") as archive:
                visit(root, archive, 0)
            stream.flush()
        except BaseException:
            stream.close()
            target.unlink(missing_ok=True)
            raise
