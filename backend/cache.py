"""Covers and MusicBrainz answers used before, so music heard again needs no internet for them (the
same playlists come back every holiday season). One SQLite file next to the history, with a size limit; what was not used
for the longest goes first. It can be deleted at any time: saved albums live in the history file and are never dropped.

It holds which albums a song is on, never which cover a song got: a song can be on several albums, so that is chosen anew
each time. Used from any thread.
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import urllib.request
import zlib
from pathlib import Path

from . import AGENT, fetch

LIMIT = 5_000_000_000  # bytes, unless the settings say otherwise; 30 MB is several hundred covers
SPARE = 500_000_000  # bytes left free on the disk: the history needs them more
LEAST = 30_000_000  # bytes it may use on any disk, or every cover would be loaded again each time it shows
UNUSED = 400 * 86400  # seconds after which something not used goes anyway; last year's Christmas playlist stays
FRESH = 30 * 86400  # seconds after which MusicBrainz is asked again
RETRY = 6 * 3600  # seconds before a cover that could not be loaded is tried again
MAX_COVER = 2_000_000  # bytes
KEY = re.compile(r"[0-9a-f]{32}")


def larger(url):
    """The same cover big enough for the now-playing page; the history has the Tuneshine's size."""
    return re.sub(r"/\d+x\d+(cc|bb)\.jpg$", r"/600x600\1.jpg", re.sub(r"(_thumb|/front-)250(?=\.jpg$|$)", r"\g<1>500", url))


def stable(url):
    """The archive moves files between servers, so one cover has many addresses; this one always leads to it."""
    return re.sub(r"^https://[^/]+\.archive\.org/\d+/items/(?=mbid-)", "https://archive.org/download/", url)


def key(url):
    return hashlib.sha256(larger(stable(url)).encode()).hexdigest()[:32]


def fetch_image(urls, agent=AGENT, urlopen=fetch.covers):
    """(image, type) from the first address that has one, or (None, None)."""
    for url in dict.fromkeys(urls):
        try:
            with urlopen(urllib.request.Request(url, headers={"User-Agent": agent}), timeout=20) as response:
                kind = response.headers.get_content_type()
                image = fetch.read(response, MAX_COVER)
            if kind in ("image/jpeg", "image/png"):
                return image, kind
        except (OSError, http.client.HTTPException):
            pass
    return None, None


def from_env(report):
    """The cache next to the GROOVESIGNAL_HISTORY file, or None without one."""
    path = os.getenv("GROOVESIGNAL_HISTORY")
    try:
        return Cache(Path(path).with_name("cache.db"), report) if path else None
    except (sqlite3.Error, OSError) as error:
        report(event="cache", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
        return None


class Cache:
    def __init__(self, path, report=lambda **fields: None, urlopen=fetch.covers, limit=LIMIT, clock=time.time):
        self.report, self.urlopen, self.limit, self.clock = report, urlopen, limit, clock
        self.lock = threading.RLock()
        self.waiting, self.worker = [], None  # covers to load, and the thread loading them
        self.folder = Path(path).parent
        self.failed = {}  # key of a cover that could not be loaded -> when
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # it tells what you listen to
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5, check_same_thread=False)
        try:
            # WAL, as in the history: many small writes without waiting for the disk, and safe when power fails.
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute("PRAGMA cache_size=-256")
            self.db.execute("CREATE TABLE IF NOT EXISTS items (key TEXT PRIMARY KEY, kind TEXT, got REAL, used REAL, "
                            "size INTEGER, body BLOB)")
            self.db.execute("CREATE INDEX IF NOT EXISTS items_used ON items (used, size)")
            self.size = self.total()
        except sqlite3.Error:
            self.db.close()
            raise

    def total(self):
        return self.db.execute("SELECT coalesce(sum(size), 0) FROM items").fetchone()[0]

    def clear(self):
        """Drop everything and give the space back."""
        with self.lock:
            self.db.execute("DELETE FROM items")
            self.shrink()
            self.size = 0
            self.failed.clear()

    def shrink(self):
        self.db.execute("VACUUM")
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # until then the space is still taken, for a while even twice

    def allow(self, limit):
        """Another limit. When there is more already, what was not used for the longest goes, and its space is given back."""
        with self.lock:
            self.limit = limit
            if self.total() <= limit:
                return
            try:
                self.db.execute("DELETE FROM items WHERE key IN (SELECT key FROM (SELECT key, sum(size) OVER (ORDER BY used DESC, key) "
                                "AS so_far FROM items) WHERE so_far > ?)", (limit,))
                self.size = self.total()
                self.shrink()
            except sqlite3.Error as error:
                self.problem(error)

    def room(self):
        """The limit, or what is there already when the disk is nearly full: then new covers take the place of old ones."""
        try:
            return self.limit if shutil.disk_usage(self.folder).free > SPARE else min(self.limit, max(self.size, LEAST))
        except OSError:
            return self.limit

    def close(self):
        with self.lock:
            self.db.close()

    def problem(self, error):
        self.report(event="cache", outcome="error", error=f"{type(error).__name__}: {error}"[:120])

    def get(self, name):
        """(kind, when it was stored, content), or None."""
        try:
            with self.lock:
                row = self.db.execute("SELECT kind, got, body, used FROM items WHERE key = ?", (name,)).fetchone()
                if row and self.clock() - row[3] > 3600:  # not a write for every read
                    self.db.execute("UPDATE items SET used = ? WHERE key = ?", (self.clock(), name))
            return row and row[:3]
        except sqlite3.Error as error:
            self.problem(error)
            return None

    def put(self, name, kind, body):
        now = self.clock()
        try:
            with self.lock:
                limit = self.room()
                self.db.execute("INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?, ?)",
                                (name, kind, now, now, len(body), body))
                self.db.execute("DELETE FROM items WHERE used < ?", (now - UNUSED,))
                self.size = self.total()
                while self.size > limit:
                    # Its pages are used again, so the file stops growing.
                    self.db.execute("DELETE FROM items WHERE key IN (SELECT key FROM items ORDER BY used LIMIT 20)")
                    self.size = self.total()
        except sqlite3.Error as error:
            self.problem(error)

    # MusicBrainz answers.
    def answer(self, name):
        """(a stored answer, whether it is recent), or (None, False)."""
        row = self.get(name)
        try:
            return (json.loads(zlib.decompress(row[2])), self.clock() - row[1] < FRESH) if row else (None, False)
        except (ValueError, zlib.error):
            return None, False

    def keep(self, name, answer):
        # Not an empty one: MusicBrainz may know the song tomorrow.
        if isinstance(answer, dict) and any(v for v in answer.values() if isinstance(v, list)):
            self.put(name, "json", zlib.compress(json.dumps(answer, separators=(",", ":")).encode()))

    # Covers.
    def path(self, url):
        """Where the receiver serves its copy of a cover, or None when it has none."""
        name = key(url or "")
        try:
            with self.lock:
                found = self.db.execute("SELECT 1 FROM items WHERE key = ?", (name,)).fetchone()
            return f"/api/covers/{name}" if found else None
        except sqlite3.Error as error:
            self.problem(error)
            return None

    def touch(self, name):
        """Note that a copy was used, without reading it. Whether there is one."""
        try:
            with self.lock:
                row = self.db.execute("SELECT used FROM items WHERE key = ?", (name,)).fetchone()
                if row and self.clock() - row[0] > 3600:  # not a write for every look
                    self.db.execute("UPDATE items SET used = ? WHERE key = ?", (self.clock(), name))
            return bool(row)
        except sqlite3.Error as error:
            self.problem(error)
            return False

    def cover(self, name):
        row = self.get(name)
        return (row[2], row[0]) if row else None

    def want(self, url):
        """A cover is shown: load it in the background for the next time, or note that the copy was used."""
        if not (url or "").startswith("https://"):
            return
        if self.touch(key(url)):
            return
        with self.lock:
            if url in self.waiting or self.clock() - self.failed.get(key(url), -RETRY) < RETRY:
                return
            self.waiting.append(url)
            if self.worker is None:
                self.worker = threading.Thread(target=self.load, daemon=True)
                self.worker.start()

    def load(self):
        while True:
            with self.lock:
                if not self.waiting:
                    self.worker = None
                    return
                url = self.waiting[0]
            image, kind = None, None
            try:
                if not self.path(url):  # the same cover can wait under two addresses
                    image, kind = fetch_image((larger(stable(url)), url), urlopen=self.urlopen)
                    if image:
                        self.put(key(url), kind, image)
                    else:
                        self.failed[key(url)] = self.clock()
            except Exception as error:  # an odd answer must not end the loading of the others
                self.failed[key(url)] = self.clock()
                self.problem(error)
            finally:
                with self.lock:
                    self.waiting.pop(0)
