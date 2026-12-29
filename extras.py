import json
import os
import secrets
import shutil
import stat
import tempfile
import time
import zipfile
from enum import IntEnum
from pathlib import Path

from keystore import replace
from node import RESERVE, bg
from wire import Halt, core, filename


class Backup:
    """One-way, non-destructive copies. A watch is opt-in per paired device."""

    def __init__(self, node):
        self.n = node
        self.db = node.path / "backup.json"
        self.rules = json.loads(self.db.read_text()) if self.db.exists() else {}
        # Versions that failed for a reason of their own, until the next start.
        self.refused = {}
        self.running = {}
        self.errors = {}
        self.cache = node.path / "copy-staging"
        if self.cache.is_dir() and not self.cache.is_symlink() and not self.cache.is_junction():
            for old in self.cache.glob("copy-*"):
                shutil.rmtree(old, ignore_errors=True)
        bg(self.run)

    def toggle(self, k, path=None, *, recursive=False):
        if path:
            path = watch_root(path, self.n.path)
            meta = path.stat()
        with self.n.lock:
            if k in self.running:
                self.running[k].set()
            self.refused = {pair: v for pair, v in self.refused.items() if pair[0] != k}
            if path:
                self.rules[k] = {"dir": str(path), "sent": {}, "recursive": recursive,
                                 "identity": [meta.st_dev, meta.st_ino]}
            else:
                self.rules.pop(k, None)
            self.save()

    def save(self):
        replace(self.db, json.dumps(self.rules).encode())

    def once(self, k, rule):
        root = watch_root(rule["dir"], self.n.path)
        meta = root.stat()
        if rule.get("recursive") and str(root) != rule["dir"]:
            raise ValueError("Zmieniono ścieżkę folderu. Wybierz go ponownie.")
        if "identity" in rule and rule["identity"] != [meta.st_dev, meta.st_ino]:
            raise ValueError("Folder został zastąpiony. Wybierz go ponownie.")
        if rule.get("recursive") is True:
            return self.tree(k, rule, root)
        for f in root.iterdir():
            if self.rules.get(k) is not rule or self.n.paused:
                return
            if f.is_symlink() or f.is_junction() or hidden(f, f.lstat()) or not f.is_file():
                continue
            stat = f.stat()
            if stat.st_nlink != 1:
                continue
            stamp = [stat.st_size, stat.st_mtime_ns]
            previous = rule["sent"].get(f.name)
            age = max(0, (time.time_ns() - stat.st_mtime_ns) // 1000000)
            if not core.pw_copy(
                *stamp, *(previous or [0, 0]), int(previous is not None), age
            ) or self.refused.get((k, f)) == stamp:
                continue
            with self.n.lock:
                if self.rules.get(k) is not rule or k in self.running:
                    return
                stop = self.running[k] = Halt()
            try:
                self.n.push(k, f, stop)
            except (OSError, EOFError, ValueError) as error:
                if self.n.paused or self.rules.get(k) is not rule:
                    return
                # Files have a name in their errors, connections do not.
                if not isinstance(error, ValueError) and not getattr(error, "filename", None):
                    return
                self.refused[k, f] = stamp
                self.n.log("Kopie", f"{f.name}: {getattr(error, 'strerror', None) or error}")
                continue
            finally:
                with self.n.lock:
                    self.running.pop(k, None)
            with self.n.lock:
                if self.rules.get(k) is not rule:
                    return
                rule["sent"][f.name] = stamp
                self.save()

    def tree(self, k, rule, root):
        """One receipt per incremental batch. Never mirror deletions."""
        entries, _, _ = survey(root, self.n.path)
        batch, versions, present = [], {}, set()
        total = 0
        for path, name, folder, meta in entries:
            if folder:
                continue
            if meta.st_nlink != 1:
                raise ValueError("Kopie automatyczne nie obsługują dowiązań twardych")
            present.add(name)
            stamp = [meta.st_size, meta.st_mtime_ns]
            prior = rule["sent"].get(name)
            age = max(0, (time.time_ns() - meta.st_mtime_ns) // 1000000)
            if core.pw_copy(*stamp, *(prior or [0, 0]), int(prior is not None), age):
                if self.refused.get((k, path)) != stamp:
                    batch.append((path, name, False, meta))
                    versions[name] = stamp
                    total += meta.st_size
        with self.n.lock:
            if self.rules.get(k) is not rule or self.n.closed.is_set() or self.n.paused:
                return
            stale = rule["sent"].keys() - present
            if stale:
                for name in stale:
                    del rule["sent"][name]
                self.save()
            if not batch or k in self.running:
                return
            stop = self.running[k] = Halt()
        try:
            if shutil.disk_usage(self.n.path).free < total + RESERVE:
                raise ValueError("Za mało miejsca na kopię folderu")
            self.cache.mkdir(mode=0o700, exist_ok=True)
            if self.cache.is_symlink() or self.cache.is_junction():
                raise ValueError("Nieprawidłowy katalog tymczasowy")
            with tempfile.TemporaryDirectory(dir=self.cache, prefix="copy-") as work:
                target = Path(work) / filename(root.name + ".zip")
                pack_folder(batch, target, lambda: not (
                    stop.is_set() or self.n.closed.is_set() or self.n.paused))
                try:
                    self.n.push(k, target, stop)
                except ValueError:
                    with self.n.lock:
                        if self.rules.get(k) is rule and not self.n.paused:
                            for path, name, _, _ in batch:
                                self.refused[k, path] = versions[name]
                    raise
                with self.n.lock:
                    if self.rules.get(k) is rule:
                        rule["sent"].update(versions)
                        self.save()
        finally:
            with self.n.lock:
                self.running.pop(k, None)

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
                    self.errors.pop(k, None)
                except Exception as e:
                    if self.rules.get(k) is rule and self.errors.get(k) != str(e):
                        self.errors[k] = str(e)
                        self.n.log("Kopie", str(e))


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
        self.packed, self.packing = node.path / "outgoing", set()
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

    def add_folder(self, k, entries, total):
        """Queue a private ZIP of a surveyed folder. It goes away with its entry."""
        if shutil.disk_usage(self.n.path).free < total + RESERVE:
            raise ValueError("Za mało miejsca na dysku, aby spakować folder")
        place = self.packed / secrets.token_hex(8)
        self.packing.add(place.name)
        place.mkdir(parents=True, mode=0o700)
        target = place / (entries[0][1] + ".zip")
        try:
            pack_folder(entries, target, lambda: not self.n.closed.is_set())
            with self.n.lock:
                if self.n.closed.is_set() or k not in self.n.peers:
                    raise ValueError("Urządzenie nie jest już dostępne")
                self.add(k, [target])
        except BaseException:
            shutil.rmtree(place, ignore_errors=True)
            raise
        finally:
            self.packing.discard(place.name)

    def clean(self):
        """Delete packed folders that no entry needs, also after a crash."""
        with self.n.lock:
            if self.n.closed.is_set() or not self.packed.is_dir():
                return
            needed = {Path(row[2]).parent.name for row in self.items()}
            for place in self.packed.iterdir():
                if place.name not in needed and place.name not in self.packing:
                    shutil.rmtree(place, ignore_errors=True)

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
                    stop = self.sending[i] = Halt()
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
            self.clean()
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


FOLDER_ENTRIES, FOLDER_DEPTH, FOLDER_BYTES = 10000, 32, 4 * 1024**3


def hidden(path, meta):
    """Files that a person does not see, for example desktop.ini or .env."""
    flags = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    return path.name.startswith(".") or bool(getattr(meta, "st_file_attributes", 0) & flags)


def watch_root(source, private):
    """Exclude the profile and redirected source paths on each scan."""
    source = Path(source)
    root, profile = source.resolve(strict=True), Path(private).resolve()
    if source.is_symlink() or source.is_junction() or not root.is_dir() or not root.name:
        raise ValueError("Wybierz zwykły folder")
    if root.is_relative_to(profile) or profile.is_relative_to(root):
        raise ValueError("Ten folder zawiera profil Peerweft. Wybierz inny")
    return root


def survey(source, private):
    """Bound and validate the tree before opening any file."""
    root = watch_root(source, private)
    device, seen = root.stat().st_dev, set()
    entries, skipped, total = [], 0, 0

    def visit(path, depth):
        nonlocal skipped, total
        name = path.relative_to(root.parent).as_posix()
        if len(entries) + skipped >= FOLDER_ENTRIES:
            raise ValueError("Folder jest za duży: najwyżej 10 000 pozycji")
        meta = path.lstat()
        if depth and hidden(path, meta):
            skipped += 1
            return
        folder = stat.S_ISDIR(meta.st_mode)
        flags = getattr(meta, "st_file_attributes", 0)
        if not folder and not stat.S_ISREG(meta.st_mode) or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"{name}: folder może zawierać tylko zwykłe pliki, bez skrótów systemowych")
        if meta.st_dev != device:
            raise ValueError(f"{name}: ten podfolder leży na innym dysku")
        try:
            filename(path.name)
        except ValueError:
            raise ValueError(f"{name}: tej nazwy nie można bezpiecznie zapisać na innym komputerze") from None
        if name.casefold() in seen:
            raise ValueError(f"{name}: dwie nazwy różnią się tylko wielkością liter")
        seen.add(name.casefold())
        entries.append((path, name, folder, meta))
        if len(entries) > FOLDER_ENTRIES or depth > FOLDER_DEPTH:
            raise ValueError("Folder jest za duży: najwyżej 10 000 pozycji i 32 poziomy")
        if folder:
            for child in path.iterdir():
                visit(child, depth + 1)
            return
        total += meta.st_size
        if total > FOLDER_BYTES:
            raise ValueError("Folder przekracza 4 GB. Wyślij go w częściach")

    visit(root, 0)
    return sorted(entries, key=lambda row: row[1]), total, skipped


def pack_folder(entries, target, running=lambda: True):
    """Write the listed files into a new ZIP. The receiver never unpacks it by itself."""
    changed = "Plik zmienił się podczas pakowania: "
    with open(target, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        try:
            with zipfile.ZipFile(stream, "w") as archive:
                for path, name, folder, meta in entries:
                    if folder:
                        archive.mkdir(name)
                        continue
                    with path.open("rb") as src, archive.open(name, "w", force_zip64=True) as dst:
                        if not os.path.samestat(meta, os.fstat(src.fileno())):
                            raise ValueError(changed + name)
                        left = meta.st_size
                        while left:
                            if not running():
                                raise ConnectionAbortedError("Przerwano")
                            data = src.read(min(left, 262144))
                            if not data:
                                raise ValueError(changed + name)
                            dst.write(data)
                            left -= len(data)
                        if src.read(1) or os.fstat(src.fileno()).st_mtime_ns != meta.st_mtime_ns:
                            raise ValueError(changed + name)
        except BaseException:
            stream.close()
            Path(target).unlink(missing_ok=True)
            raise
