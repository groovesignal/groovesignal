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
from .albums import DISCOGS, Album, MusicBrainz, album_id, alike, called, credit, length, live, norm, shares_artist, titles, track_lists
from .cache import fetch_image, larger
from .timeline import reworded

ARCHIVE = "https://coverartarchive.org"
ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_EDITIONS = 10  # different running orders kept per album
FIELDS = "release_group, title, artist, first_release, several, editions, art, cover IS NOT NULL, " \
         "(SELECT group_concat(sides, char(10)) FROM pressings WHERE pressings.release_group = saved_albums.release_group), " \
         "(SELECT group_concat(artist || char(9) || printed, char(10)) FROM sleeve_names WHERE sleeve_names.release_group = saved_albums.release_group)"

HEARD = ("title", "isrc", "began", "started", "heard", "length")  # what the sides need to know of a play


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


OWN = "own:"  # what the address of a cover begins with that someone took themselves: only the receiver has it
OWN_COVER = "?v=own"  # and how the path to the receiver's copy tells


def public(art):
    """A cover's address on the internet, or None."""
    return None if not art or art.startswith(OWN) else art


def songs_of(found):
    """The songs of a release on Discogs, one after the other."""
    return [track for _, tracks in found["sides"] for track in tracks]


def counted(sides):
    """How many songs are on each side."""
    return [len(tracks) for _, tracks in sides]


def placed(names, tracks):
    """For each of these song titles its track ([title, ...]), or None. Each track is given once, and to the same title first: a song and its
    reprise go by the same name in titles()."""
    out, left = [None] * len(names), dict(enumerate(tracks))
    known = {i: titles(track[0]) for i, track in left.items()}
    plain = lambda text: re.sub(r"\W+", "", text.casefold())
    for fits in (lambda name: lambda i: plain(name) == plain(left[i][0]), lambda name: lambda i, mine=titles(name): mine & known[i]):
        for at, name in enumerate(names):
            i = None if out[at] else next(filter(fits(name), left), None)
            if i is not None:
                out[at] = left.pop(i)
    return out


def not_on(names, tracks):
    """Those of these song titles that are on none of the tracks ([title, ...]). A track is one song, so another take of it is not on the
    record; a medley is all of its songs."""
    whole = lambda text: re.sub(r"^(?:an?|the) (?=.)", "", norm(text)).replace(" ", "")
    order = sorted(range(len(names)), key=lambda i: bool(re.search(r"[(\[]", names[i])))  # the song itself before its other takes
    given = placed([names[i] for i in order], tracks)
    left, out = [track for track in tracks if not any(track is one for one in given)], []
    for i, track in zip(order, given):
        if track:
            continue
        mine = titles(names[i])
        near = [n for n, (title, *_) in enumerate(left) if alike(mine, titles(title))] or [n - 1 for n in reworded(names[i], left)]
        if near:
            left.pop(near[0])
        elif not any(alike(mine, titles(title)) and whole(title) != whole(names[i]) for title, *_ in tracks):
            out.append(i)
    return [names[i] for i in sorted(out)]


def cover_path(group_id, art):
    """Where the receiver serves its copy; it changes with the cover, so a browser may keep each one."""
    own = "own" if (art or "").startswith(OWN) else ""
    return f"/api/albums/{group_id}/cover?v={own}{zlib.crc32((art or '').encode()):08x}"


def from_env(report):
    """Saved albums in the GROOVESIGNAL_HISTORY file, or None without one."""
    path = os.getenv("GROOVESIGNAL_HISTORY")
    try:
        return SavedAlbums(path, report) if path else None
    except (sqlite3.Error, OSError) as error:
        report(event="saved_album", outcome="error", error=f"{type(error).__name__}: {error}"[:120])
        return None

# In brackets after an album's name, these say which edition it is; any other word may make it another recording.
EDITION = frozenset("""the a an of from and in for to by music original motion picture film movie soundtrack score cast recording album lp ep vinyl record
    edition deluxe expanded extended special limited collector collectors s anniversary th st nd rd legacy bonus tracks track disc disk reissue remaster remastered
    remasters stereo mono version super sound broadway london television tv series mastered half speed gram colored coloured pressing import""".split())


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
            # Pressings someone found on Discogs (discogs.py), their sides as in the table above, with who each song is by. They stay apart
            # from the editions of MusicBrainz: only here is anything changed when Discogs changes, or when someone picks another.
            db.execute("CREATE TABLE IF NOT EXISTS pressings (release_group TEXT, number INTEGER, sides TEXT, PRIMARY KEY (release_group, number))")
            # What a release on Discogs prints for an artist, where that is not their own name. Songs are found by either.
            db.execute("CREATE TABLE IF NOT EXISTS sleeve_names (release_group TEXT, artist TEXT, printed TEXT, PRIMARY KEY (release_group, artist, printed)) WITHOUT ROWID")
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
        group_id, title, artist, first, several, editions, art, local, picked, sleeve = row
        editions = json.loads(editions)
        orders = [[titles(track[0]) for track in edition] for edition in editions]
        for sides in map(json.loads, (picked or "").split("\n") if picked else ()):
            listing = [[track[0], track[2] if len(track) > 2 else None if several else artist, track[1]] for _, tracks in sides for track in tracks]
            order = [titles(track[0]) for track in listing]
            # Not when nobody knows who sings one of the songs, on a record by several artists.
            if order not in orders and all(track[1] for track in listing):
                editions.append(listing)
                orders.append(order)
        album = Album(group_id, title, artist, first, art=art, saved=True, several=bool(several), local_cover=bool(local))
        for name, other in (line.split("\t") for line in (sleeve or "").split("\n") if line):
            album.printed.setdefault(name, []).append(other)
        album.by = ", ".join([artist or "", *album.printed.get(artist, ())])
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

    def concert(self, group_id, match):
        """Whether Shazam named this song as a live take when the album played, like at least half of what was heard from it."""
        heard = {title for title, in self.rows("SELECT DISTINCT title FROM plays WHERE release_group = ? AND NOT coalesce(removed, 0)", (group_id,))}
        takes = [title for title in heard if live(title)]
        return 2 * len(takes) >= len(heard) and any(titles(title) & called(match) for title in takes)

    def call(self, isrc, title):
        """Remember a title an album prints for a recording Shazam names differently. Whether it is new."""
        return bool(self.rows("INSERT OR IGNORE INTO printed VALUES (?, ?) RETURNING 1", (isrc, title)))

    def uncall(self, isrc, title):
        self.rows("DELETE FROM printed WHERE isrc = ? AND title = ?", (isrc, title))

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
        keys, picked = ("release_group", "title", "artist", "first_release", "cover", "saved"), {}
        for group_id, number in self.rows("SELECT release_group, number FROM pressings ORDER BY rowid DESC"):
            picked.setdefault(group_id, []).append(f"https://www.discogs.com/release/{number}")
        shown = {row[:2]: row[2] for row in self.rows(
            "SELECT release_group, album, cover, max(id) FROM plays WHERE cover LIKE 'https://%' AND release_group IN "
            "(SELECT release_group FROM saved_albums WHERE coalesce(art, '') = '' OR art LIKE ?) GROUP BY release_group, album", (OWN + "%",))}
        return [dict(zip(keys, row)) | {"tracks": len(songs := [t[0] for t in json.loads(row[6])[0]]), "songs": songs,
                                        "saved_cover": cover_path(row[0], row[4]) if row[7] else None}
                | ({} if public(row[4]) else {"cover": shown.get((row[0], row[1]))})  # one from Discogs, or with someone's own picture
                | ({"discogs": picked[row[0]]} if row[0] in picked else {})  # their terms want a link to where its data is from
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
            if copies != ticked:
                self.tidy(db, group_id, copies)
        self.copies.pop(group_id, None)
        if copies:
            self.copies[group_id] = copies, playing

    def set_changer(self, group_id, number, changer):
        """Whether this copy is a set for a record changer. What the timeline shows the album as stays."""
        copies, playing = self.copies[group_id]
        copies = [copy | {"changer": changer} if i == number else copy for i, copy in enumerate(copies)]
        with self.open() as db:
            db.execute("UPDATE copies SET copies = ? WHERE release_group = ?", (json.dumps(copies), group_id))
        self.copies[group_id] = copies, playing

    @staticmethod
    def tidy(db, group_id, copies):
        """A pressing whose sides are those of no copy someone has was picked by mistake. The one an album is made from stays."""
        wanted = [c["sides"] for c in copies or ()]
        for number, kept in db.execute("SELECT number, sides FROM pressings WHERE release_group = ?", (group_id,)).fetchall() if copies else ():
            if counted(json.loads(kept)) not in wanted and group_id != album_id(number):
                db.execute("DELETE FROM pressings WHERE release_group = ? AND number = ?", (group_id, number))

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

    def vinyl(self, group_id):
        """A saved album's vinyl editions on MusicBrainz by side; [] without one or when it is not saved, None when not looked up yet."""
        rows = self.rows("SELECT sides.editions FROM saved_albums LEFT JOIN sides USING (release_group) WHERE release_group = ?", (group_id,))
        return [] if not rows else rows[0][0] and json.loads(rows[0][0])

    def sides(self, group_id):
        """The same with those from Discogs, the last one added first. They come before the others once someone said which copy they have."""
        picked = [[[record, [track[:2] for track in tracks]] for record, tracks in json.loads(row[0])]
                  for row in self.rows("SELECT sides FROM pressings JOIN saved_albums USING (release_group) WHERE release_group = ? ORDER BY pressings.rowid DESC", (group_id,))]
        found = self.vinyl(group_id)
        if not picked or not found:
            return picked or found
        return picked + found if self.copies.get(group_id, ([], 0))[0] else found + picked

    @staticmethod
    def same(album, songs):
        """Whether songs from Discogs are this album's: at least half of them have to be on it."""
        return sum(bool(titles(title) & album.tracks) for title, *_ in songs) * 2 >= len(songs)

    def tells(self, group_id, found):
        """Whether a release nobody picked (Discogs.divided) is surely a record of this album: it has hardly any other songs, and most of the
        album's. Not all, as a CD can have more of them; but half are one record of a set that was sold apart."""
        album, songs = self.get(group_id), songs_of(found)
        names = {name for title, *_ in songs for name in titles(title)}
        return bool(album and songs) and 5 * sum(bool(titles(title) & album.tracks) for title, *_ in songs) >= 4 * len(songs) and any(
            5 * sum(bool(titles(title) & names) for title, *_ in listing) >= 3 * len(listing) for listing in album.listing)

    def lacks(self, group_id, found):
        """(songs it has, songs it should have) when a release leaves out the end of a side that is otherwise as on MusicBrainz's records of
        this album, else None: also when one of those has as many, as a reissue can have a bonus song at the end of a side. Seen live: the first pressing found of Ella's Cole Porter Song Book has only half of side one on Discogs."""
        names = lambda sides: [[titles(title) for title, *_ in tracks] for _, tracks in sides]
        mine, printed = names(found["sides"]), [names(sides) for sides in self.vinyl(group_id) or []]
        if any(list(map(len, edition)) == list(map(len, mine)) for edition in printed):
            return None
        for edition in printed:
            if len(edition) == len(mine) and sum(map(len, edition)) > sum(map(len, mine)) and all(
                    len(a) <= len(b) and 4 * sum(bool(x & y) for x, y in zip(a, b)) >= 3 * len(a) for a, b in zip(mine, edition)):  # some have typos
                return sum(map(len, mine)), sum(map(len, edition))
        return None

    def songs(self, group_id, counts):
        """The songs of the copy with this many on each side; of the most common edition when none has as many."""
        listing = self.get(group_id).listing
        found = next(([track for _, tracks in sides for track in tracks] for sides in self.sides(group_id) or []
                      if counted(sides) == counts), None)
        return [track[0] for track in found or next((e for e in listing if counts and len(e) == sum(counts)), listing[0])]

    def by_side(self, group_id, copy, plays):
        """(the songs on each side of this copy, the album's songs that are not on it, whether their order is from another version): of the
        edition with as many on each side, and of several the one that fits all plays of the album. The flip countdown goes by the songs
        of this listen first. None when no edition has as many, or nothing heard tells which CD it is."""
        listing, editions = self.get(group_id).listing, self.sides(group_id) or []
        found = sides.fitted(copy, editions, listing, plays, plays, sides.others_of(self.copies.get(group_id, ([], 0))[0], copy)) if copy["sides"] or plays else None
        if not found:
            return None
        songs = [[track[0] for track in tracks] for _, tracks in found]
        order = [titles(title) for side in songs for title in side]
        like = [[titles(track[0]) for track in tracks] for tracks in [*listing, *([track for _, tracks in edition for track in tracks] for edition in editions)]]
        return songs, not_on([track[0] for track in listing[0]], [[title] for side in songs for title in side if title]), found not in editions and order in like

    def unlisted(self, group_id):
        """The sides of someone's records that no known edition has: they were typed."""
        known = [counted(edition) for edition in self.sides(group_id) or []]
        return [copy["sides"] for copy in self.copies.get(group_id, ([], 0))[0] if copy["kind"] == "record" and copy["sides"] not in known]

    def add_pressing(self, group_id, *releases):
        """Keep the sides of a release (discogs.release) that someone picked for a saved album, or of several, all or none. Whether it is this album, as two records can
        have the same number on the sleeve. Its songs and their order then tell this album as those of MusicBrainz's editions do. It takes
        the place of one picked before with as many songs on each side: both would be the same copy."""
        album = self.get(group_id)
        releases = [found for found in releases if album and self.same(album, songs_of(found))]
        with self.open() as db:
            for found in releases:
                for number, kept in db.execute("SELECT number, sides FROM pressings WHERE release_group = ?", (group_id,)).fetchall():
                    if number == found["number"] or counted(json.loads(kept)) == counted(found["sides"]) and group_id != album_id(number):
                        db.execute("DELETE FROM pressings WHERE release_group = ? AND number = ?", (group_id, number))
                self.write_pressing(db, album, found)
        return bool(releases)

    @staticmethod
    def write_pressing(db, album, found):
        """With the lengths and artists MusicBrainz has, where it has them, and the lengths it had before. An album made from this release
        gets its songs."""
        group_id, number, own = album.group_id, found["number"], album.group_id == album_id(found["number"])
        row = db.execute("SELECT editions FROM saved_albums WHERE release_group = ?", (group_id,)).fetchone()
        before = db.execute("SELECT sides FROM pressings WHERE release_group = ? AND number = ?", (group_id, number)).fetchone()
        names = [title for title, *_ in songs_of(found)]
        known = [placed(names, edition) for edition in (json.loads(row[0]) if row else [])]
        last = placed(names, [track for _, tracks in json.loads(before[0]) for track in tracks]) if before else [None] * len(names)
        like = lambda i, what: next((songs[i][what] for songs in known if songs[i] and songs[i][what]), None)
        at = iter(range(len(names)))
        sides = [[record, [[title, seconds or last[i] and last[i][1] or like(i, 2), artist or found["artist"] if own else like(i, 1) or artist or (None if album.several else album.artist)]
                           for (title, artist, seconds), i in zip(tracks, at)]] for record, tracks in found["sides"]]
        if own:
            listing = [[title, artist, long] for _, tracks in sides for title, long, artist in tracks]
            db.execute("UPDATE saved_albums SET editions = ?, several = ? WHERE release_group = ?", (packed([listing]), several(listing, found["artist"]), group_id))
        db.executemany("INSERT OR IGNORE INTO saved_names VALUES (?, ?)", {(name, group_id) for title, *_ in songs_of(found) for name in titles(title)})
        db.executemany("INSERT OR IGNORE INTO sleeve_names VALUES (?, ?, ?)", [(group_id, *pair) for pair in found.get("printed", {}).items()])
        db.execute("INSERT INTO pressings VALUES (?, ?, ?) ON CONFLICT DO UPDATE SET sides = excluded.sides", (group_id, number, packed(sides)))  # keeps its place in sides()

    def from_discogs(self, group_id):
        """(the album, how many songs are on each side) for one saved from Discogs, else None."""
        album = group_id.startswith(DISCOGS) and self.get(group_id)
        rows = album and self.rows("SELECT sides FROM pressings WHERE release_group = ? AND number = ?", (group_id, int(group_id[len(DISCOGS):])))
        return (album, counted(json.loads(rows[0][0]))) if rows else None

    def bare(self, album):
        """Whether it has no cover at all: none saved, and none its plays showed."""
        return not album.art and not self.shown(album.group_id, album.title)

    def lacking(self, group_id):
        """from_discogs() for an album that has songs without a length, or no cover, else None."""
        found = self.from_discogs(group_id)
        return found if found and (not all(track[2] for track in found[0].listing[0]) or self.bare(found[0])) else None

    def measure(self, group_id, names, lengths):
        """Fill in the lengths found for these songs, where there is none yet. Whether that did anything: the album may have changed or be
        gone since they were looked up."""
        number = int(group_id[len(DISCOGS):])
        with self.open() as db:
            row = db.execute("SELECT editions, sides FROM saved_albums JOIN pressings USING (release_group) WHERE release_group = ? AND number = ?", (group_id, number)).fetchone()
            [listing], sides = map(json.loads, row) if row else ([[]], [])
            tracks = [track for _, side in sides for track in side]
            if [track[0] for track in listing] != names or [track[0] for track in tracks] != names or not any(long and not track[1] for long, track in zip(lengths, tracks)):
                return False
            for long, song, track in zip(lengths, listing, tracks):
                song[2] = track[1] = track[1] or long
            db.execute("UPDATE saved_albums SET editions = ? WHERE release_group = ?", (packed([listing]), group_id))
            db.execute("UPDATE pressings SET sides = ? WHERE release_group = ? AND number = ?", (packed(sides), group_id, number))
        return True

    def find_cover(self, musicbrainz, group_id, source):
        """Give an album without any cover the one at this place in the Cover Art Archive. Whether that worked. Slow; run in a worker thread."""
        art = musicbrainz.front(source)
        image, kind = fetch_image((larger(art), art), musicbrainz.agent, self.urlopen) if art else (None, None)
        # By now someone may have picked one, or a play has shown one.
        return bool(image and self.rows("UPDATE saved_albums SET art = ?, source = ?, cover = ?, cover_type = ? WHERE release_group = ? AND coalesce(art, '') = '' AND NOT EXISTS "
                                        "(SELECT 1 FROM plays WHERE plays.release_group = saved_albums.release_group AND album = saved_albums.title AND plays.cover LIKE 'https://%') RETURNING 1",
                                        (art, source, image, kind, group_id)))

    def pressings(self):
        """[(album id, number on Discogs)] of what someone picked there."""
        return self.rows("SELECT release_group, number FROM pressings")

    def update_pressing(self, group_id, found):
        """Bring a pressing up to date with its release on Discogs. Whether anything changed. What someone has stays as it is when the
        release has other sides by now, as anyone can edit it there."""
        read = lambda: self.rows("SELECT sides FROM pressings WHERE release_group = ? AND number = ?", (group_id, found["number"]))
        before, album = read(), self.get(group_id)
        if not album or not before or counted(json.loads(before[0][0])) != counted(found["sides"]) or not self.same(album, songs_of(found)):
            return False
        named = group_id == album_id(found["number"]) and (album.title, album.artist) != (found["title"], found["artist"])
        with self.open() as db:
            if named:
                db.execute("UPDATE saved_albums SET title = ?, artist = ? WHERE release_group = ?", (found["title"], found["artist"], group_id))
                db.execute("UPDATE plays SET album = ? WHERE release_group = ? AND album = ?", (found["title"], group_id, album.title))  # shown() looks for it
            self.write_pressing(db, album, found)
        return named or read() != before

    def saved_as(self, found, strict=False):
        """The saved album that a release on Discogs is a pressing of, or None. Not one whose name only differs by what makes it another recording
        (1989, and 1989 (Taylor's Version)). strict: only one of the same name, brackets and all."""
        songs, other = songs_of(found), lambda title: frozenset(re.findall(r"[^\W\d]+", " ".join(re.findall(r"[(\[]([^)\]]*)", title.casefold())))) - EDITION
        for album in map(self.album, self.rows(f"SELECT {FIELDS} FROM saved_albums")):
            if strict and re.findall(r"\w+", album.title.casefold()) != re.findall(r"\w+", found["title"].casefold()):
                continue
            if titles(album.title) & titles(found["title"]) and other(album.title) != other(found["title"]):
                continue
            # Its name may differ: "The Cole Porter Songbook" is "Ella Fitzgerald Sings the Cole Porter Song Book". Then it needs the same songs.
            alike = titles(album.title) & titles(found["title"]) or any(abs(len(songs) - len(order)) <= 1 and sum(
                any(titles(title) & names for names in order) for title, *_ in songs) >= .9 * len(songs) for order in album.editions)
            if alike and any(shares_artist(album.by, name) for name in (found["artist"], found.get("printed", {}).get(found["artist"], ""))) and self.same(album, songs):
                return album
        return None

    def add_release(self, musicbrainz, group_id, found, strict=False):
        """Save an album from Discogs (discogs.release), for one MusicBrainz lacks. When it is saved already (saved_as), that one gets this pressing."""
        songs, album = songs_of(found), self.saved_as(found, strict)
        if album:
            self.add_pressing(album.group_id, found)
            return self.get(album.group_id)
        album = Album(group_id, found["title"], found["artist"], found["first"])
        with self.open() as db:  # the album last: stopped before it, saving it again does all of this
            db.execute("INSERT OR REPLACE INTO sides VALUES (?, '[]')", (group_id,))
            self.write_pressing(db, album, found)
        return self.keep(musicbrainz, album, [[[title, artist or found["artist"], seconds] for title, artist, seconds in songs]], None)

    def pairs(self, group_id):
        """Plays of the album right after each other, oldest first, for the pauses between them; without what did not play (sides.once)."""
        runs, last = [], None
        for a, b, *row in self.rows(
            f"SELECT a.id, b.id, {', '.join(f'{one}.{name}' for one in 'ab' for name in HEARD)} FROM plays a JOIN plays b ON b.id = (SELECT min(id) FROM plays "
            "WHERE id > a.id AND NOT coalesce(removed, 0)) WHERE a.release_group = ? AND b.release_group = a.release_group "
            "AND NOT coalesce(a.removed, 0) ORDER BY a.id", (group_id,)):
            one, two = (dict(zip(HEARD, half)) for half in (row[:len(HEARD)], row[len(HEARD):]))
            if a != last:
                runs.append([one])
            runs[-1].append(two)
            last = b
        return [[one, two] for run in map(sides.once, runs) for one, two in zip(run, run[1:])]

    def played(self, group_id):
        """All plays of the album, oldest first, without what did not play (sides.once)."""
        return sides.once(dict(zip(HEARD, row)) for row in self.rows(
            f"SELECT {', '.join(HEARD)} FROM plays WHERE release_group = ? AND NOT coalesce(removed, 0) ORDER BY id", (group_id,)))

    def look_up_sides(self, musicbrainz, group_id, wanted=(), **more):
        """Whether it was kept. wanted: sides someone typed (unlisted). What is known stays then, and grows when an edition with some of
        those is found."""
        found = sides.look_up(musicbrainz, group_id, wanted, **more)
        if wanted:
            if not any(counted(edition) in wanted for edition in found):
                return False
            have = [counted(edition) for edition in found]
            found += [edition for edition in self.vinyl(group_id) or [] if counted(edition) not in have]
        with self.open() as db:
            db.execute("INSERT OR REPLACE INTO sides VALUES (?, ?)", (group_id, packed(found)))
        return True

    def forget(self, group_id):
        kept = {}
        with self.open() as db:
            for table in ("sides", "pressings", "sleeve_names", "saved_names", "saved_albums"):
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
            if choice is None and (album.art or "").startswith(OWN):
                return album  # someone's own picture stays until they pick another
            listing = album.listing
        return self.keep(musicbrainz, album, listing, choice)

    def keep(self, musicbrainz, album, listing, choice):
        group_id = album.group_id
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
                        packed(listing), art, source, image, kind,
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

    def set_picture(self, group_id, image):
        """Someone's own picture (a JPEG) as the cover of a saved album. Whether that worked."""
        return bool(self.rows("UPDATE saved_albums SET art = ?, source = '', cover = ?, cover_type = 'image/jpeg' WHERE release_group = ? RETURNING 1",
                              (f"{OWN}{zlib.crc32(image):08x}", image, group_id)))

    def renew(self, musicbrainz, group_id):
        """The Cover Art Archive moves files between servers; look a saved cover's address up again."""
        self.stale.discard(group_id)
        rows = self.rows("SELECT source FROM saved_albums WHERE release_group = ? AND art LIKE '%archive.org/%'", (group_id,))
        art = musicbrainz.front(rows[0][0]) if rows else ""
        if art:
            with self.open() as db:
                db.execute("UPDATE saved_albums SET art = ? WHERE release_group = ? AND art LIKE '%archive.org/%'", (art, group_id))  # someone's own picture came first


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
