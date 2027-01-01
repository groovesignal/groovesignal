"""Play history: every confirmed play with the album and cover it got, kept in a small SQLite file so it survives
restarts. Names, times, cover URLs and MusicBrainz ids only; never audio or fingerprints.

Without a file the last KEEP_IN_MEMORY plays are held in memory. A storage problem (a full or missing disk) is
reported and never stops the music side.
"""
import calendar
import os
import sqlite3
import time

from .albums import alike, shares_artist, titles
from .timeline import ending

COLUMNS = ("started", "heard", "track_id", "title", "artist", "album", "isrc", "artwork", "cover", "release_group")
KEEP_IN_MEMORY = 200
SAME_PLAY = 15  # seconds two answers may differ on when a song began and still be one play
LONGEST_PAUSE = 1800  # seconds after which a song that goes on counts as another play


def resumed(began, heard, last_began, last_heard):
    """Whether a song goes on from where it was last heard, after a pause, rather than starting over."""
    if not heard or not last_heard:
        return False
    now, before = (calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")) for stamp in (heard, last_heard))
    return now - before < LONGEST_PAUSE and now - began >= before - last_began - 5


class History:
    """Used from the event loop only."""

    def __init__(self, path=None, report=lambda **fields: None):
        self.report = report
        self.path = path
        self.broken = False  # a file is set up, but it could not be read, or not be written the last time
        try:
            self.db = self.open(path)
        except (sqlite3.Error, OSError) as error:
            report(event="history", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
            self.path, self.broken = None, True
            self.db = self.open(None)

    @staticmethod
    def open(path):
        if path:
            os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # what you listen to is private
        db = sqlite3.connect(path or ":memory:", isolation_level=None, timeout=1)
        try:
            # WAL: a play is one small write, and losing power never damages the file.
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA cache_size=-256")
            db.execute("CREATE TABLE IF NOT EXISTS plays (id INTEGER PRIMARY KEY, began REAL, "
                       + ", ".join(f"{c} TEXT" for c in COLUMNS) + ", removed INTEGER, chosen INTEGER, length REAL)")
            for flag in {"removed", "chosen", "length"} - {row[1] for row in db.execute("PRAGMA table_info(plays)")}:  # from before they were kept
                db.execute(f"ALTER TABLE plays ADD COLUMN {flag} INTEGER")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def run(self, sql, values=()):
        try:
            done = self.db.execute(sql, values)
            if self.path and not sql.startswith("SELECT"):
                self.broken = False
            return done
        except sqlite3.Error as error:
            self.broken = self.broken or bool(self.path)
            self.report(event="history", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
            return None

    def add(self, play, began=None):
        """Store a play and return its id. The song already playing before a restart or a lost connection comes back as
        a new play; when it began at the same moment (began: the time of its first second) it is the same one. So is a
        paused song that goes on from where it stopped (one paused for 73 s was listed twice). After a restart
        Shazam may answer with another entry for the recording: then the name and the moment it began tell (3 of 485 plays,
        at most 2.3 s apart; songs really played twice were 68 s or more). One that comes back in its last seconds keeps its start:
        most likely the record was turned over and the next side fades in (timeline.false_start)."""
        last = self.run("SELECT id, began, track_id, isrc, heard, title, artist, length FROM plays ORDER BY id DESC LIMIT 1")
        last = last and last.fetchone()
        if last and None not in (began, last[1]):
            play_id, last_began, track_id, isrc, last_heard, title, artist, length = last
            same = track_id == play.get("track_id") or isrc and isrc == play.get("isrc")
            if abs(began - last_began) < SAME_PLAY:
                same = same or (alike(titles(title or ""), titles(play.get("title") or ""))
                                and shares_artist(artist or "", play.get("artist") or ""))
            else:
                same = same and resumed(began, play.get("heard"), last_began, last_heard)
                if same and ending(began, play["heard"], length):
                    began = last_began
            if same:
                self.update(play_id, heard=play.get("heard"), began=began)
                return play_id
        done = self.run(f"INSERT INTO plays (began, {', '.join(COLUMNS)}) VALUES (?{', ?' * len(COLUMNS)})",
                        (began, *(play.get(c) for c in COLUMNS)))
        if done and not self.path:
            self.run("DELETE FROM plays WHERE id <= ?", (done.lastrowid - KEEP_IN_MEMORY,))
        return done.lastrowid if done else None

    @property
    def state(self):
        """"ok", "none" (no file is set up, so plays are only in memory) or "broken"."""
        return "broken" if self.broken else "ok" if self.path else "none"

    def update(self, play_id, **fields):
        if play_id is not None and fields:
            self.run(f"UPDATE plays SET {', '.join(f'{c} = ?' for c in fields)} WHERE id = ?", (*fields.values(), play_id))

    def remove(self, *play_ids, removed=True):
        """Take a wrongly recognized song or a whole album off the timeline, or put it back; the plays themselves are kept.
        Whether there are such plays, or None when it could not be stored."""
        done = self.run(f"UPDATE plays SET removed = ? WHERE id IN ({', '.join('?' * len(play_ids))})", (1 if removed else None, *play_ids))
        return done and done.rowcount > 0

    def plays(self, limit, before=None, removed=True):
        """Plays, newest first; before continues from an earlier page's last id. removed=False leaves out what was taken off
        the timeline. chosen: put on its album, or on its own, by hand."""
        rows = self.run(f"SELECT id, {', '.join(COLUMNS)}, began, length, removed, chosen FROM plays WHERE id < ? "
                        f"{'' if removed else 'AND removed IS NULL '}ORDER BY id DESC LIMIT ?", (before or 2 ** 62, limit))
        return [dict(zip(("id", *COLUMNS, "began", "length"), row)) | {"removed": bool(row[-2]), "chosen": bool(row[-1])} for row in rows] if rows else []

    def after(self, play_id, limit):
        """Plays stored after this one, oldest first, with their length when it is known; also those taken off the timeline."""
        rows = self.run(f"SELECT id, {', '.join(COLUMNS)}, began, removed, length FROM plays WHERE id > ? ORDER BY id LIMIT ?", (play_id, limit))
        return [dict(zip(("id", *COLUMNS, "began", "removed", "length"), row)) for row in rows] if rows else []

    def some(self, play_ids):
        """These plays, oldest first."""
        rows = self.run(f"SELECT id, {', '.join(COLUMNS)}, chosen FROM plays WHERE id IN ({', '.join('?' * len(play_ids))}) ORDER BY id", play_ids)
        return [dict(zip(("id", *COLUMNS, "chosen"), row)) for row in rows] if rows else []

    def count(self):
        rows = self.run("SELECT count(*) FROM plays")
        return rows.fetchone()[0] if rows else None

    def since(self, seconds):
        """How many plays were heard in the last so many seconds."""
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
        rows = self.run("SELECT count(*) FROM plays WHERE heard >= ?", (stamp,))
        return rows.fetchone()[0] if rows else None

    def close(self):
        self.db.close()

    def __del__(self):
        self.close()
