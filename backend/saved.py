"""Albums the user saved: each one's track list and cover, kept in the history file, so the next spin shows the right
cover without asking MusicBrainz. Used from any thread: every operation opens the file for itself."""
import contextlib
import json
import os
import re
import sqlite3
import time
import zlib

from . import fetch, sides
from .albums import Album, MusicBrainz, called, credit, length, shares_artist, titles, track_lists
from .cache import fetch_image, larger

ARCHIVE = "https://coverartarchive.org"
ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_EDITIONS = 10  # different running orders kept per album
FIELDS = "release_group, title, artist, first_release, several, editions, art, cover IS NOT NULL"


def cover_path(group_id, art):
    """Where the receiver serves its copy; it changes with the cover, so a browser may keep each one."""
    return f"/api/albums/{group_id}/cover?v={zlib.crc32((art or '').encode()):08x}"


def from_env(report):
    """Saved albums in the GROOVESIGNAL_HISTORY file, or None without one."""
    path = os.getenv("GROOVESIGNAL_HISTORY")
    try:
        return SavedAlbums(path, report) if path else None
    except (sqlite3.Error, OSError) as error:
        report(event="saved_album", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
        return None


class SavedAlbums:
    def __init__(self, path, report=lambda **fields: None, urlopen=fetch.covers):
        self.path, self.report, self.urlopen = path, report, urlopen
        self.stale = set()  # albums whose cover address the display could not load
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # as private as the history it shares the file with
        with self.open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS saved_albums (release_group TEXT PRIMARY KEY, title TEXT, "
                       "artist TEXT, first_release TEXT, several INTEGER, editions TEXT, art TEXT, source TEXT, "
                       "cover BLOB, cover_type TEXT, saved TEXT)")
            # Running orders of the albums recognized by their order, saved or not, for the timeline.
            db.execute("CREATE TABLE IF NOT EXISTS seen_albums (release_group TEXT PRIMARY KEY, title TEXT, artist TEXT, "
                       "orders TEXT)")
            # What the timeline shows an album as, saved or not, where someone picked it on the album's card.
            db.execute("CREATE TABLE IF NOT EXISTS discs (release_group TEXT PRIMARY KEY, disc TEXT)")
            # The sides of saved albums' vinyl editions (sides.py), looked up when one plays.
            db.execute("CREATE TABLE IF NOT EXISTS sides (release_group TEXT PRIMARY KEY, editions TEXT)")
            # The copies someone has of an album, [{kind, sides: songs on each}], and which of them played last.
            db.execute("CREATE TABLE IF NOT EXISTS copies (release_group TEXT PRIMARY KEY, copies TEXT, playing INTEGER)")
            # What the album was shown as until a copy was ticked, if someone had picked that.
            db.execute("CREATE TABLE IF NOT EXISTS before_copies (release_group TEXT PRIMARY KEY, disc TEXT)")
            # Titles albums print for a recording Shazam names differently.
            db.execute("CREATE TABLE IF NOT EXISTS printed (isrc TEXT, title TEXT, PRIMARY KEY (isrc, title)) WITHOUT ROWID")
            db.execute("CREATE TABLE IF NOT EXISTS saved_names (name TEXT, release_group TEXT, "
                       "PRIMARY KEY (name, release_group)) WITHOUT ROWID")
        # {album id: ([{kind, sides}, ...], which of them played last)}, at hand as every look at what plays asks for it
        self.copies = {group_id: (json.loads(copies), playing) for group_id, copies, playing in self.rows("SELECT * FROM copies")}
        self.forgotten = {}  # {album id: its rows} forgotten since the receiver started, for Undo

    @contextlib.contextmanager
    def open(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA cache_size=-256")
            yield db

    def failed(self, error):
        self.report(event="saved_album", outcome="error", error=f"{type(error).__name__}: {error}"[:120])

    # Reading and noting, for the album choice.
    def rows(self, sql, values=()):
        """What a statement gives; nothing, and a report, when the file fails: music goes on without it."""
        try:
            with self.open() as db:
                return db.execute(sql, values).fetchall()
        except sqlite3.Error as error:
            self.failed(error)
            return []

    @staticmethod
    def album(row):
        group_id, title, artist, first, several, editions, art, local = row
        editions = json.loads(editions)
        album = Album(group_id, title, artist, first, art=art, saved=True, several=bool(several), local_cover=bool(local))
        album.listing = editions
        album.editions = tuple(tuple(titles(t[0]) for t in edition) for edition in editions)
        album.order = album.editions[0] if album.editions else ()
        album.tracks = frozenset().union(*(names for order in album.editions for names in order))
        return album

    def get(self, group_id):
        rows = self.rows(f"SELECT {FIELDS} FROM saved_albums WHERE release_group = ?", (group_id,))
        return self.album(rows[0]) if rows else None

    def find(self, match):
        """The saved albums with this song by this artist, newest saved first."""
        names = list(called(match))
        rows = self.rows(f"SELECT {FIELDS} FROM saved_albums WHERE release_group IN (SELECT release_group FROM "
                         f"saved_names WHERE name IN ({', '.join('?' * len(names))})) ORDER BY saved DESC, rowid DESC", names)
        return [album for album in map(self.album, rows) if MusicBrainz.saved_track(album, match)]

    def call(self, isrc, title):
        """Remember a title an album prints for a recording Shazam names differently."""
        self.rows("INSERT OR IGNORE INTO printed VALUES (?, ?)", (isrc, title))

    def names(self):
        """{ISRC: the names albums print for it, where Shazam's title is another one}."""
        found = {}
        for isrc, title in self.rows("SELECT isrc, title FROM printed"):
            found[isrc] = found.get(isrc, frozenset()) | titles(title)
        return found

    def note(self, album):
        """Remember a recognized album's running orders, as the titles printed on it. Whether that worked."""
        orders = {"titles": album.shown[:MAX_EDITIONS], "lengths": album.lengths[:MAX_EDITIONS]}
        return bool(self.rows("INSERT OR REPLACE INTO seen_albums VALUES (?, ?, ?, ?) RETURNING 1",
                              (album.group_id, album.title, album.artist, json.dumps(orders, ensure_ascii=False))))

    def seen(self, group_id):
        """(title, artist, running orders, by several artists, [title, artist, seconds] of each track in each order)
        of an album saved or recognized before, or None. The last is empty, and an artist or a length None, when not known."""
        album = self.get(group_id)
        if album:
            return album.title, album.artist, album.editions, album.several, album.listing
        rows = self.rows("SELECT title, artist, orders FROM seen_albums WHERE release_group = ?", (group_id,))
        if not rows:
            return None
        title, artist, orders = rows[0]
        orders, various = json.loads(orders), artist == "Various Artists"
        if isinstance(orders, list):  # kept by an older version, which had only the simplified names
            return title, artist, tuple(tuple(map(frozenset, order)) for order in orders), various, []
        return (title, artist, tuple(tuple(map(titles, order)) for order in orders["titles"]), various,
                [[[name, None if various else artist, seconds] for name, seconds in zip(order, lengths)]
                 for order, lengths in zip(orders["titles"], orders.get("lengths") or [[None] * len(order) for order in orders["titles"]])])

    def ids(self):
        """Every album saved or recognized before."""
        return [row[0] for row in self.rows("SELECT release_group FROM saved_albums UNION SELECT release_group FROM seen_albums")]

    def shown(self, group_id, title):
        """The cover the last play on this album showed, or None. A play matched too late kept Shazam's, under another name."""
        rows = self.rows("SELECT cover FROM plays WHERE release_group = ? AND album = ? AND cover LIKE 'https://%' "
                         "ORDER BY id DESC LIMIT 1", (group_id, title))
        return rows[0][0] if rows else None

    # For the API.
    def list(self):
        keys = ("release_group", "title", "artist", "first_release", "cover", "saved")
        return [dict(zip(keys, row)) | {"tracks": len(songs := [t[0] for t in json.loads(row[6])[0]]), "songs": songs,
                                        "saved_cover": cover_path(row[0], row[4]) if row[7] else None}
                for row in self.rows("SELECT release_group, title, artist, first_release, art, saved, editions, "
                                     "cover IS NOT NULL FROM saved_albums ORDER BY saved DESC")]

    def heard(self):
        """{album id: when the last of its songs started}, without what was removed."""
        return dict(self.rows("SELECT release_group, max(started) FROM plays WHERE NOT coalesce(removed, 0) GROUP BY release_group"))

    def counts(self):
        """{album id: how many plays it has and the last one's id}, without what was removed: another value means other plays."""
        return {row[0]: row[1:] for row in self.rows("SELECT release_group, count(*), max(id) FROM plays WHERE NOT coalesce(removed, 0) GROUP BY release_group")}

    def cover(self, group_id):
        rows = self.rows("SELECT cover, cover_type FROM saved_albums WHERE release_group = ? AND cover IS NOT NULL",
                         (group_id,))
        return rows[0] if rows else None

    def discs(self):
        return dict(self.rows("SELECT release_group, disc FROM discs"))

    def set_disc(self, group_id, disc):
        """None: as if nobody ever chose what it is."""
        with self.open() as db:
            if disc:
                db.execute("INSERT OR REPLACE INTO discs VALUES (?, ?)", (group_id, disc))
            else:
                for table in ("discs", "copies", "before_copies"):
                    db.execute(f"DELETE FROM {table} WHERE release_group = ?", (group_id,))
        if not disc:
            self.copies.pop(group_id, None)

    def set_copies(self, group_id, copies, playing=0):
        """The album is shown as the copy that plays; without copies as it was before the first, unless someone chose since."""
        ticked, last = self.copies.get(group_id, (None, 0))
        with self.open() as db:
            shown = db.execute("SELECT disc FROM discs WHERE release_group = ?", (group_id,)).fetchone()
            if shown and not ticked:
                db.execute("INSERT OR REPLACE INTO before_copies VALUES (?, ?)", (group_id, shown[0]))
            db.execute("DELETE FROM copies WHERE release_group = ?", (group_id,))
            if copies:
                db.execute("INSERT INTO copies VALUES (?, ?, ?)", (group_id, json.dumps(copies), playing))
                db.execute("INSERT OR REPLACE INTO discs VALUES (?, ?)", (group_id, copies[playing]["kind"]))
            else:
                if shown and ticked and shown[0] == ticked[last]["kind"]:
                    db.execute("DELETE FROM discs WHERE release_group = ?", (group_id,))
                    db.execute("INSERT INTO discs SELECT * FROM before_copies WHERE release_group = ?", (group_id,))
                db.execute("DELETE FROM before_copies WHERE release_group = ?", (group_id,))
        self.copies.pop(group_id, None)
        if copies:
            self.copies[group_id] = copies, playing

    def known_copies(self, group_id):
        """(the copies its editions make likely, records first, the most common first; how many songs those have) of a saved album. Which
        CD it is comes from its songs, so there is one (a list of eight was confusing)."""
        editions, listing = self.sides(group_id) or [], self.get(group_id).listing
        counts = [[len(tracks) for _, tracks in sides] for sides in editions]
        totals = {len(tracks) for tracks in listing}
        records = [{"kind": "record", "sides": c} for i, c in enumerate(counts) if c not in counts[:i]]
        return records + [{"kind": "cd", "sides": []}], sorted({*totals, *map(sum, counts)})

    def released(self, group_id):
        """When a saved album first came out, "" when not known, None when it is not saved."""
        rows = self.rows("SELECT coalesce(first_release, '') FROM saved_albums WHERE release_group = ?", (group_id,))
        return rows[0][0] if rows else None

    def look_up_released(self, musicbrainz, group_id):
        first = musicbrainz.about(group_id).get("first-release-date")
        if first:
            with self.open() as db:
                db.execute("UPDATE saved_albums SET first_release = ? WHERE release_group = ?", (first, group_id))
        return bool(first)

    def sides(self, group_id):
        """A saved album's vinyl editions by side, [] without one or when it is not saved, None when not looked up yet."""
        rows = self.rows("SELECT sides.editions FROM saved_albums LEFT JOIN sides USING (release_group) WHERE release_group = ?", (group_id,))
        return [] if not rows else rows[0][0] and json.loads(rows[0][0])

    def pairs(self, group_id):
        """Plays of the album right after each other, oldest first, for the pauses between them."""
        keys = ("title", "isrc", "began")
        return [[dict(zip(keys, row[:3])), dict(zip(keys, row[3:]))] for row in self.rows(
            "SELECT a.title, a.isrc, a.began, b.title, b.isrc, b.began FROM plays a JOIN plays b ON b.id = (SELECT min(id) FROM plays "
            "WHERE id > a.id AND NOT coalesce(removed, 0)) WHERE a.release_group = ? AND b.release_group = a.release_group "
            "AND NOT coalesce(a.removed, 0) ORDER BY a.id", (group_id,))]

    def played(self, group_id):
        """All plays of the album, oldest first."""
        return [dict(zip(("title", "isrc", "began"), row)) for row in self.rows(
            "SELECT title, isrc, began FROM plays WHERE release_group = ? AND NOT coalesce(removed, 0) ORDER BY id", (group_id,))]

    def look_up_sides(self, musicbrainz, group_id):
        found = json.dumps(sides.look_up(musicbrainz, group_id), ensure_ascii=False, separators=(",", ":"))
        with self.open() as db:
            db.execute("INSERT OR REPLACE INTO sides VALUES (?, ?)", (group_id, found))

    def forget(self, group_id):
        kept = {}
        with self.open() as db:
            for table in ("sides", "saved_names", "saved_albums"):
                kept[table] = db.execute(f"SELECT * FROM {table} WHERE release_group = ?", (group_id,)).fetchall()
                db.execute(f"DELETE FROM {table} WHERE release_group = ?", (group_id,))
        if kept["saved_albums"]:
            self.forgotten = {group_id: kept}  # the last one only: it holds a cover
        return bool(kept["saved_albums"])

    def undo(self, group_id):
        """Put the album forgotten last back as it was: its cover and its place in the list. Returns it, or None when it is another."""
        kept = self.forgotten.get(group_id)
        if kept:
            with self.open() as db:
                for table, rows in kept.items():
                    for row in rows:
                        db.execute(f"INSERT OR IGNORE INTO {table} VALUES ({', '.join('?' * len(row))})", row)
            self.forgotten.pop(group_id, None)  # only now: it can be tried again when the file was busy
        return kept and self.get(group_id)

    # Saving: MusicBrainz for the track lists, then the cover. Slow; run in a worker thread.
    def save(self, musicbrainz, group_id, choice=None):
        """Save an album, or change a saved one's cover. choice: a release id (that edition's cover), "album"
        (MusicBrainz's pick) or None (the cover its last play showed). Returns the album, or None when unknown."""
        album = self.get(group_id)
        if album is None:
            album = musicbrainz.group(group_id)
            if not album.title:
                return None
            listing = editions(musicbrainz, group_id, album.artist)
            if not listing:
                return None
            # One recognized by its order, or put back after a restart, comes without its date.
            if not album.first_release:
                with contextlib.suppress(OSError, ValueError):  # looked up again when it plays
                    album.first_release = musicbrainz.about(group_id).get("first-release-date") or ""
        else:
            listing = album.listing
        art, source = self.choose(musicbrainz, album, choice)
        # Without an image the address still works for the display.
        image, kind = fetch_image((larger(art), art), musicbrainz.agent, self.urlopen) if art else (None, None)
        if image is None and album.local_cover:
            raise OSError("no cover to put in its place")  # the one it has is better than none
        with self.open() as db:
            db.execute("INSERT INTO saved_albums VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
                       "art = excluded.art, source = excluded.source, cover = excluded.cover, "
                       "cover_type = excluded.cover_type",
                       (group_id, album.title, album.artist, album.first_release, several(listing[0], album.artist),
                        json.dumps(listing, ensure_ascii=False, separators=(",", ":")), art, source, image, kind,
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
            db.executemany("INSERT OR IGNORE INTO saved_names VALUES (?, ?)",
                           {(name, group_id) for edition in listing for t in edition for name in titles(t[0])})
        self.stale.discard(group_id)
        return self.get(group_id)

    def choose(self, musicbrainz, album, choice):
        """(cover address, its place in the Cover Art Archive)."""
        source = f"release/{choice}" if choice and ID.fullmatch(choice) else f"release-group/{album.group_id}"
        if choice is None:
            shown = self.shown(album.group_id, album.title)
            if shown:
                # Its archive address names the edition: look that one up again later, not the album's current pick, so
                # the display and the page keep showing the same cover.
                edition = re.search(f"mbid-({ID.pattern})", shown)
                return shown, f"release/{edition[1]}" if edition else source
        return musicbrainz.front(source), source

    def renew(self, musicbrainz, group_id):
        """The Cover Art Archive moves files between servers; look a saved cover's address up again."""
        self.stale.discard(group_id)
        rows = self.rows("SELECT source FROM saved_albums WHERE release_group = ? AND art LIKE '%archive.org/%'", (group_id,))
        art = musicbrainz.front(rows[0][0]) if rows else ""
        if art:
            with self.open() as db:
                db.execute("UPDATE saved_albums SET art = ? WHERE release_group = ?", (art, group_id))


def editions(musicbrainz, group_id, artist):
    """Each different running order of the album's official editions, the most common first, as [title, artist, seconds]
    per track, from the edition that lacks the fewest lengths. For a record by several artists, only those that are
    mostly the same record: one edition of Phil Spector's Christmas album adds other labels' hits, which a playlist can
    play in that order."""
    every, found = track_lists(musicbrainz, group_id).get("releases", []), {}
    for r in [r for r in every if r.get("status") == "Official"] or every:
        listing = [[t.get("title") or "", credit(t) or credit(r), length(t)]
                   for medium in r.get("media", []) for t in medium.get("tracks", [])]
        if listing:
            found.setdefault(tuple(titles(t[0]) for t in listing), []).append(listing)
    if not found:
        return []
    orders = sorted(found, key=lambda order: -len(found[order]))
    main = frozenset().union(*orders[0])
    if several(found[orders[0]][0], artist):
        orders = [o for o in orders if sum(bool(names & main) for names in o) * 2 > len(o)]
    # Bossa Nova Soul Samba's 1966 edition comes first and has no lengths; the 1962 one has them all.
    unknown = lambda listing: sum(seconds is None for *_, seconds in listing)
    return [min(found[order], key=unknown) for order in orders[:MAX_EDITIONS]]


def several(listing, artist):
    """Whether most tracks are by other artists than the album's."""
    return sum(shares_artist(t[1], artist) for t in listing) * 2 < len(listing)


def choices(musicbrainz, group_id):
    """Covers to choose from: MusicBrainz's pick, then each edition that has its own."""
    releases = (musicbrainz.get("release", **{"release-group": group_id, "inc": "media", "limit": 100})
                or {}).get("releases", [])
    out = [{"id": "album", "cover": f"{ARCHIVE}/release-group/{group_id}/front-250"}]
    for r in sorted(releases, key=lambda r: r.get("date") or "9999"):
        if (r.get("cover-art-archive") or {}).get("front"):
            out.append({"id": r["id"], "cover": f"{ARCHIVE}/release/{r['id']}/front-250", "title": r.get("title"),
                        "date": r.get("date"), "country": r.get("country"),
                        "format": ", ".join(dict.fromkeys(m["format"] for m in r.get("media", []) if m.get("format")))})
    return out if len(out) > 1 else []
