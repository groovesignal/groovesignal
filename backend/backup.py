"""Backups of the one file that can't be made again: plays, saved albums with their sides and pictures, settings and keys. The receiver
makes a copy a day next to it and keeps the last week's. Someone signed in can download one, and put one back.

Putting one back happens at the next start, before anything has the file open: prepare() leaves a checked copy, take() swaps it in."""
import asyncio
import contextlib
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from .history import History
from .login import Login
from .push import Push
from .saved import SavedAlbums
from .settings import Settings

KEEP = 7  # copies, one a day
DAY = 86400
MOST = 2_000_000_000  # bytes of an uploaded one
OLD = 30 * DAY  # then one from before a backup was put back goes
COPY = re.compile(r"\d{4}-\d\d-\d\d(-\d{6}-replaced)?")
PASSING = re.compile(r"(upload|download)-[0-9a-f]{8}")  # on its way in or out: an hour, and in no list
KEY = re.compile(r"[0-9a-fA-F]{64}")
OURS = re.compile(r"CREATE (TABLE|INDEX|UNIQUE INDEX) ")  # as SQLite keeps it, however it was written: no triggers, views or virtual tables
FOREIGN = "That isn't a GrooveSignal backup."
SERVICES = {"lastfm": "Last.fm", "listenbrainz": "ListenBrainz", "discogs": "Discogs"}
# What stays as it is here when a backup is put back: whoever does it goes on signed in, and nobody gets in who was locked out since.
# What was never chosen here comes from the backup, as on a new computer.
STAYS = ("password", "session_key", "names", "ask_password", "pages", "api", "api_control", "api_key", "backup_downloaded")


class Backups:
    """The copies. All but run() may take a while: for a worker thread."""

    def __init__(self, path, report=lambda **fields: None, clock=time.time):
        self.path, self.report, self.clock = path, report, clock
        self.folder = Path(path).parent / "backups"
        self.lock = threading.Lock()
        self.restored = False  # whether one was put back at this start

    def file(self, name):
        if not isinstance(name, str) or not (COPY.fullmatch(name) or PASSING.fullmatch(name)):
            raise ValueError("There is no such backup.")
        return self.folder / f"{name}.db"

    def name(self, replaced=False):
        return time.strftime("%Y-%m-%d-%H%M%S-replaced" if replaced else "%Y-%m-%d", time.gmtime(self.clock()))

    def passing(self, kind):
        """A name for an "upload" or a "download". It is its own, so that nobody puts back another file than the one they looked at."""
        self.tidy()
        return f"{kind}-{secrets.token_hex(4)}"

    def tidy(self, starting=False):
        """Take away what has had its time."""
        with contextlib.suppress(OSError):
            for file in list(self.folder.iterdir()):
                age = self.clock() - file.stat().st_mtime
                if file.suffix == ".db" and (PASSING.fullmatch(file.stem) and (starting or age > 3600) or COPY.fullmatch(file.stem) and file.stem.endswith("-replaced") and age > OLD):
                    file.unlink(missing_ok=True)

    def drop(self, name):
        with contextlib.suppress(OSError):
            self.file(name).unlink(missing_ok=True)

    def new(self, name):
        """An empty file only this user can read, with nothing left of an earlier try."""
        self.folder.mkdir(mode=0o700, exist_ok=True)
        for end in ("", "-wal", "-shm", "-journal"):
            (self.folder / f"{name}.db{end}").unlink(missing_ok=True)
        file = self.folder / f"{name}.db"
        os.close(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        return file

    def room(self, size):
        if shutil.disk_usage(self.folder).free < size + 50_000_000:
            raise ValueError("The receiver's disk is too full for that.")

    def copies(self):
        """The newest first."""
        found = []
        with contextlib.suppress(OSError):
            for file in self.folder.iterdir():
                if COPY.fullmatch(file.stem) and file.suffix == ".db":
                    found.append({"name": file.stem, "time": file.stat().st_mtime, "size": file.stat().st_size})
        return sorted(found, key=lambda copy: copy["time"], reverse=True)

    def make(self, replaced=False, name=None):
        """A copy of everything as it is now, and its name. Without the key that signs in: whoever finds one can't use it for that."""
        with self.lock:
            name, part = name or self.name(replaced), self.new("part")
            self.room(os.path.getsize(self.path))
            with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db:
                db.execute("VACUUM INTO ?", (str(part),))  # one moment's state, whatever is written meanwhile; fails when the file is damaged
            with contextlib.closing(sqlite3.connect(part, timeout=5)) as db, db:
                db.execute("PRAGMA secure_delete = ON")
                db.execute("DELETE FROM settings WHERE name = 'session_key'")
            now = self.clock()  # one from before a backup goes by its age, and a Raspberry Pi can start with the clock of last month
            os.utime(part, (max(now, os.path.getmtime(self.path)) if replaced else now,) * 2)
            settle(part)
            part.replace(self.file(name))
            for old in [copy for copy in self.copies() if not copy["name"].endswith("-replaced")][KEEP:]:
                self.file(old["name"]).unlink(missing_ok=True)
        return name

    def due(self):
        """Whether the last copy is a day old and something was written since."""
        last = max((copy["time"] for copy in self.copies() if not copy["name"].endswith("-replaced") and copy["time"] < self.clock() + DAY), default=0)  # else its clock was wrong
        written = max(os.path.getmtime(file) for file in (self.path, f"{self.path}-wal") if os.path.exists(file))
        return abs(self.clock() - last) >= DAY - 1800 and written > last

    def daily(self):
        self.tidy()
        try:
            if self.due():
                self.make()
        except (sqlite3.Error, OSError, ValueError) as error:
            self.report(event="backup", outcome="error", error=f"{type(error).__name__}: {error}"[:120])

    async def run(self, first=600):
        await asyncio.sleep(first)  # not while everything starts
        while True:
            await asyncio.to_thread(self.daily)
            await asyncio.sleep(3600)

    def look(self, name):
        """What is in a copy, for whoever is about to put it back. ValueError when it is none."""
        file = self.file(name)
        try:
            with open(file, "rb") as opened:
                if opened.read(16) != b"SQLite format 3\0":
                    raise ValueError(FOREIGN)
            with contextlib.closing(sqlite3.connect(file, timeout=5, isolation_level=None)) as db:
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("PRAGMA journal_mode = DELETE")
                if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise ValueError("That backup is damaged.")
                parts = db.execute("SELECT name, type, sql FROM sqlite_master").fetchall()
                if not {"plays", "settings"} <= {name for name, kind, _ in parts if kind == "table"} \
                        or not all(kind in ("table", "index") and (sql is None or OURS.match(sql)) for _, kind, sql in parts):
                    raise ValueError(FOREIGN)
                found = {"name": name} | held(db)
        except FileNotFoundError:
            raise ValueError("There is no such backup.") from None
        except sqlite3.DatabaseError:
            raise ValueError(FOREIGN) from None
        here = None
        with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db:  # it may be damaged
            here = held(db)
        return found | {"here": here}

    def other_key(self, name):
        """Whether a copy has another key for the microphone than the one used here."""
        keys = []
        for file in (self.file(name), self.path):
            with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(file, timeout=5)) as db:
                keys.append(db.execute("SELECT value FROM settings WHERE name = 'microphone_key'").fetchone())
        return len(keys) == 2 and None not in keys and keys[0] != keys[1]

    def connects(self, name):
        """The services whose account in a copy isn't the one here: putting it back connects that, also one disconnected since."""
        found = []
        for file in (self.file(name), self.path):
            found.append({})
            with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(file, timeout=5)) as db:
                found[-1] = dict(db.execute("SELECT name, value FROM settings WHERE name GLOB '*_user'"))
        return [title for name, title in SERVICES.items() if (user := found[0].get(f"{name}_user")) and user != found[1].get(f"{name}_user")]

    def prepare(self, name, stays=()):
        """Make a copy ready to be put back at the next start. stays: names of more settings that stay as they are, or (name, value) to set."""
        self.look(name)
        with self.lock:
            part = self.new("part")
            self.room(self.file(name).stat().st_size + (os.path.getsize(self.path) if os.path.exists(self.path) else 0))  # take() keeps that one too
            shutil.copyfile(self.file(name), part)
            kept = {pair[0]: pair[1] for pair in stays if isinstance(pair, tuple)}
            key = []
            with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db:  # it may be damaged
                key = db.execute("SELECT name, value FROM settings WHERE name = 'microphone_key'").fetchall()
                kept = {key: value for key, value in db.execute("SELECT name, value FROM settings") if key in STAYS or key in stays} | kept
            wrong = []
            try:  # everything that will use it opens it here first: an older one gets what it lacks
                settings = Settings(str(part), lambda **fields: wrong.append(fields))
                with settings.open() as db:
                    db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value", kept.items())
                    db.executemany("INSERT OR IGNORE INTO settings VALUES (?, ?)", key)  # the microphone's, when the copy has none
                history = History(str(part), lambda **fields: wrong.append(fields))
                history.plays(5)
                history.close()
                SavedAlbums(str(part)).list()
                Push(settings)
                Login(str(part))
                with settings.open() as db:
                    wrong += [name for name, value in db.execute("SELECT name, value FROM settings") if not isinstance(value, str) or name == "microphone_key" and not KEY.fullmatch(value)]
                with contextlib.closing(sqlite3.connect(part, timeout=5)) as db:
                    db.execute("PRAGMA journal_mode = DELETE")
            except Exception:  # whatever an odd file does: here it stops nothing, at the next start it would
                wrong.append("file")
            if wrong:
                self.new("part").unlink()
                raise ValueError(FOREIGN)
            settle(part)
            part.replace(self.folder / "waiting.db")
        if PASSING.fullmatch(name):
            self.drop(name)

    def downloaded(self, at=None):
        """When one was downloaded last, or note that it was now."""
        with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            if at:
                db.execute("INSERT INTO settings VALUES ('backup_downloaded', ?) ON CONFLICT DO UPDATE SET value = excluded.value", (str(int(at)),))
            row = db.execute("SELECT value FROM settings WHERE name = 'backup_downloaded'").fetchone()
        return int(row[0]) if row else None


def held(db):
    """How much is in a file, for whoever compares two."""
    plays, last = db.execute("SELECT count(*), max(began) FROM plays WHERE removed IS NULL OR NOT removed").fetchone()
    albums = db.execute("SELECT count(*) FROM saved_albums").fetchone()[0] if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'saved_albums'").fetchone() else 0
    return {"plays": plays, "albums": albums, "last": last}


def settle(file):
    """On the disk for good, also when the power fails now."""
    with open(file, "rb+") as opened:
        os.fsync(opened.fileno())


def take(path, report=lambda **fields: None, clock=time.time):
    """At the start: put back the copy that waits, if there is one, and whether that was done. What was there is kept as a copy too.
    Whatever is wrong with the copies, the receiver starts."""
    backups = Backups(path, report, clock)
    waiting = backups.folder / "waiting.db"
    backups.tidy(starting=True)
    try:
        if not waiting.exists():
            return False
        if os.path.exists(path):
            try:
                backups.make(replaced=True)
            except sqlite3.Error:  # damaged, which may be why: kept as it is
                raw = backups.new("part")
                shutil.copyfile(path, raw)
                with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(raw, timeout=5)) as db, db:
                    db.execute("PRAGMA secure_delete = ON")
                    db.execute("DELETE FROM settings WHERE name = 'session_key'")  # as in make(), if it still can be
                raw.replace(backups.file(backups.name(replaced=True)))
        for end in ("-wal", "-shm", "-journal"):  # before the swap: with another file they would damage it
            Path(path + end).unlink(missing_ok=True)
        waiting.replace(path)
        report(event="backup", outcome="restored")
        return True
    except (OSError, ValueError) as error:
        with contextlib.suppress(OSError):
            waiting.unlink(missing_ok=True)  # not again and again
        report(event="backup", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
        return False
