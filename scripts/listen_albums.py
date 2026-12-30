#!/usr/bin/env python3
"""Listens to many random albums without audio or Shazam: each is played in 29 ways (from its start, from the middle, with
skips, missed songs, wrong answers, after a lookalike ...) through the album matching and the timeline.

    python3 scripts/listen_albums.py --musicbrainz http://mirror:5000/ws/2                     the 1,000 albums to improve on
    python3 scripts/listen_albums.py --musicbrainz ... --set check                             the 500 kept apart as a check
    python3 scripts/listen_albums.py --musicbrainz ... --set hard --kinds classics             700 hard ones ("hard check": 300 more)
    python3 scripts/listen_albums.py ... --out new.json --against old.json                     what changed since another run

Use a mirror: it takes hundreds of thousands of lookups the first time. The answers stay in .replay-cache/listen.db.

For each run it also works out from which song on the songs heard fit no other album ("could know"). A cover that is wrong
before that is no mistake; one that is wrong after it is. Albums with the same songs in the same order (twins) both count."""
import argparse
import collections
import json
import multiprocessing
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "tests" / "listen_albums.json"
STORE = ROOT / ".replay-cache" / "listen.db"
UNUSED = {"aliases", "sort-name", "text-representation", "release-events", "packaging", "packaging-id", "barcode", "asin", "quality",
          "type-id", "status-id", "format-id", "primary-type-id", "secondary-type-ids", "tags", "genres", "annotation"}
SLOW = 15  # seconds for one lookup, after which the run stops to spare the mirror
CROWD = 30  # more albums than this with all songs so far: too many to read their track lists, so still undecided
LONGEST, PART = 24, 9  # songs played of an album from its start, and in the other ways
state = {}


def slim(x):
    if isinstance(x, dict):
        return {k: slim(v) for k, v in x.items() if k not in UNUSED}
    return [slim(v) for v in x] if isinstance(x, list) else x


def setup(code, url, albums, gate, halt, ways=None):
    sys.path.insert(0, code)
    from backend import saved
    from backend.albums import MusicBrainz
    STORE.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(STORE, timeout=120, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=OFF")
    db.execute("CREATE TABLE IF NOT EXISTS answers (name TEXT PRIMARY KEY, answer BLOB) WITHOUT ROWID")
    lookup, fetch, memo = MusicBrainz(url, interval=0, timeout=60), MusicBrainz.fetch, {}
    state.update(memo=memo, albums=albums, asked=0, ways=ways)

    def cached(self, path, query):
        name = path + json.dumps(query, sort_keys=True)
        if name not in memo:
            row = db.execute("SELECT answer FROM answers WHERE name = ?", (name,)).fetchone()
            if row:
                memo[name] = json.loads(zlib.decompress(row[0]))
            else:
                state["asked"] += 1
                # A mirror's search server has little memory: many or deep searches at once took one down. So few at
                # a time, and the whole run stops when it fails or gets slow.
                with gate:
                    if halt.is_set():
                        raise InterruptedError("stopped")
                    began = time.time()
                    try:
                        memo[name] = slim(fetch(lookup, path, query))
                    except OSError:
                        halt.set()
                        raise
                    if time.time() - began > SLOW:
                        halt.set()
                db.execute("INSERT OR REPLACE INTO answers VALUES (?, ?)", (name, zlib.compress(json.dumps(memo[name]).encode(), 3)))
        return memo[name]
    MusicBrainz.fetch = cached
    MusicBrainz.front = lambda self, source: "https://cover.invalid/" + source
    saved.fetch_image = lambda *a, **more: (None, None)  # no covers from the internet


def client(store=None):
    from backend.albums import MusicBrainz
    return MusicBrainz("http://listen.invalid/ws/2", interval=0, saved=store)


def tracks_of(answer):
    """[(title, artist, ISRC or None, the recording's own title)] of a release as MusicBrainz answers it."""
    by = lambda credit: "".join(c["name"] + c.get("joinphrase", "") for c in credit or [])
    return [(t["title"], by(t.get("artist-credit")), (t["recording"].get("isrcs") or [None])[0], t["recording"].get("title") or t["title"])
            for medium in answer.get("media", []) for t in medium.get("tracks", [])]


def songs_of(release):
    return tracks_of(client().get(f"release/{release}", inc="recordings+isrcs+artist-credits+release-groups+media") or {})


def spelled(rnd, song):
    """A song as Shazam may write it, one time in three without a code and now and then with a wrong letter."""
    title = song[3]
    kind = rnd.randrange(10)
    if kind < 3:
        title += rnd.choice([" (Remastered)", " (Live)", " (feat. Another Singer)", " (Album Version)", ' (From "The Movie")', " (Bonus Track)", " [2011 Remaster]"])
    elif kind == 3:
        title = title.replace(" & ", " and ") if " & " in title else title.replace(" and ", " & ")
    elif kind == 4:
        title = re.split(r": | - | / ", title)[0]
    elif kind == 5:
        title = re.sub(r"\bPt\.?\s", "Part ", title) if "Pt" in title else re.sub(r"\bPart ", "Pt. ", title)
    elif kind == 6 and len(title) > 8:
        i = rnd.randrange(2, len(title) - 2)
        title = title[:i] + title[i + 1:]
    return title, song[1], None if rnd.random() < .33 else song[2], song[3]


def another(song):
    """Another recording of the song with its own code (a single, a remaster), as Shazam often names, or the song itself."""
    from backend.albums import MusicBrainz, titles
    words, artist = MusicBrainz.words(song[0]), song[1].replace('"', "")
    found = client().get("recording", query=f'recording:"{words}" AND artist:"{artist}" AND isrc:*', limit=25) or {} if words and artist else {}
    for rec in found.get("recordings", []):
        if rec.get("isrcs") and song[2] not in rec["isrcs"] and titles(rec.get("title")) & titles(song[0]):
            return rec["title"], song[1], rec["isrcs"][0], rec["title"]
    return song


def original(song):
    from backend.recognition import Match
    mb = client()
    known = mb.albums_with(Match("x", "x", song[0], song[1], None, song[2]))
    return next((mb.titles.get(g) for g, (_, first, _) in known.items() if first), None)


class Oracle:
    """Which albums the songs heard so far could be from: those with all of them right behind each other."""

    def __init__(self, group_id, songs):
        from backend.albums import Album, in_order
        from backend.recognition import Match
        self.mb, self.group_id, self.in_order, self.album = client(), group_id, in_order, Album
        self.songs = [Match("x", str(i), s[0], s[1], None, s[2]) for i, s in enumerate(songs)]
        self.holders, self.orders = {}, {}

    def on(self, i):
        if i not in self.holders:
            self.holders[i] = set(self.mb.albums_with(self.songs[i])) | set(self.mb.collections(self.songs[i])[0])
        return self.holders[i]

    def editions(self, g):
        if g not in self.orders:
            self.orders[g] = self.mb.editions(self.album(g, "", ""))
        return self.orders[g]

    def spread(self, picks):
        """[how many other albums fit after each song], and those that fit to the end."""
        out, fits = [], set(self.on(picks[0])) - {self.group_id}
        out.append(len(fits))
        for a, b in zip(picks, picks[1:]):
            # An album that holds a song under another recording may be missing here, which makes "could know" too early for a few.
            some = fits & self.on(b)
            fits = some if len(some) > CROWD else {g for g in some if any(self.in_order(order, self.songs[a], self.songs[b], max(1, b - a)) for order in self.editions(g))} \
                if b > a and b != a else fits
            out.append(len(fits))
        return out, fits

    def lookalike(self):
        """The other album by the same artist, or any, with the most of these songs, and not a twin."""
        count = collections.Counter(g for i in range(min(8, len(self.songs))) for g in self.on(i) if g != self.group_id)
        best = None
        for g, n in sorted(count.items(), key=lambda c: (-c[1], c[0]))[:6]:  # equal ones in a fixed order, so every run is the same
            if n < 2:
                break
            for r in (self.mb.get("release", **{"release-group": g, "inc": "recordings+artist-credits+isrcs", "limit": 25}) or {}).get("releases", [])[:1]:
                tracks = [(title, artist, isrc, title) for title, artist, isrc, _ in tracks_of(r)]
                if 5 <= len(tracks) <= 60 and [t[0] for t in tracks[:4]] != [s.title for s in self.songs[:4]]:
                    best = best or (g, tracks)
        return best


def ways_for(rnd, songs, other, strangers):
    """{way: (steps, albums saved)}. A step: (song number or None, song as heard, pause before it, second answer or None)."""
    n = len(songs)
    play = lambda picks, pause=5: [(i, songs[i], pause, None) for i in picks]
    whole, part = range(min(n, LONGEST)), lambda start, count=PART: range(start, min(n, start + count))
    middle = rnd.randrange(2, max(3, n - 3))
    ways = {
        "from the start": (play(whole), ""),
        "from song 2": (play(part(1)), ""),
        "from the middle": (play(part(middle)), ""),
        "the last 3 songs": (play(range(n - 3, n)), ""),
        "one song skipped": (play([i for i in part(0) if i != 3]), ""),
        "three songs skipped": (play([i for i in part(0, PART + 3) if i not in (3, 4, 5)]), ""),
        "every other song": (play(range(0, min(n, 2 * PART), 2)), ""),
        "back three songs": (play([*range(min(n, 5)), *part(2)]), ""),
        "a song twice": (play([0, 1, 2, 2, *part(3)]), ""),
        "two songs not recognized": (play(part(0, 3)) + [(i, songs[i], 420 if i == 5 else 5, None) for i in part(5)], ""),
        "no codes": ([(i, (*songs[i][:2], None, songs[i][3]), 5, None) for i in part(0)], ""),
        "names as Shazam writes them": ([(i, spelled(rnd, songs[i]), 5, None) for i in part(0)], ""),
        "other recordings": ([(i, another(songs[i]) if i < 6 else songs[i], 5, None) for i in part(0)], ""),
        "answers take turns": ([(i, songs[i], 5, another(songs[i]) if i < 6 else songs[i]) for i in part(0)], ""),
        "Shazam names the album": (play(part(0)), "named"),
        "stopped halfway, on with it later": (play(part(0, 5)) + [(i, songs[i], 9000 if i == 4 else 5, None) for i in part(4)], ""),
        "second half first": (play([*range(n // 2, min(n, n // 2 + 7)), *range(min(n // 2, 7))], 5), ""),
        "restart in the middle": (play(part(0)), "restart"),
        "shuffled": (play(rnd.sample(list(whole), min(len(whole), PART))), ""),
        "saved": (play(part(0)), "me"),
        "saved, from the middle": (play(part(middle)), "me"),
    }
    ways["a playlist"] = [(None, s, 5, None) for s in strangers], ""
    ways["Shazam names the album, from the middle"] = play(part(middle)), "named"
    ways["Shazam names the originals"] = play(part(0)), "originals"
    if n > 5:
        cover = (songs[3][0], strangers[0][1], None, songs[3][0])
        ways["one wrong song"] = [(i, songs[i], 5, None) if i != 3 else (None, strangers[0], 5, None) for i in part(0)], ""
        ways["one song as a cover version"] = [(i, songs[i] if i != 3 else cover, 5, None) for i in part(0)], ""
    if other:
        end = [(None, s, 5, None) for s in other[1][-3:]]
        begin = [(None, s, 5, None) for s in other[1][:4]]
        change = lambda steps, pause: [(steps[0][0], steps[0][1], pause, None)] + steps[1:]
        ways |= {
            "after a lookalike": (end + change(play(part(0)), 90), ""),
            "after a lookalike, without a pause": (end + play(part(0)), ""),
            "after a lookalike, that one saved": (end + change(play(part(0)), 90), "other"),
            "after a lookalike, both saved": (end + change(play(part(0)), 90), "me other"),
            "lookalike in between": (play(part(0, 4)) + change(begin, 90) + change(play(part(4)) or play([0]), 90), ""),
        }
    return ways


def listen(group_id, steps, how, other, folder):
    """The album shown for each step: [(group id, reason)], and the timeline's items."""
    from backend import saved, timeline
    from backend.display import Covers
    from backend.recognition import Match
    path = os.path.join(folder, "history.db")
    for name in (path, path + "-wal", path + "-shm"):
        if os.path.exists(name):
            os.remove(name)
    store = saved.SavedAlbums(path)
    now, events, rows, seen = [0], [], [], []

    def start():
        mb = client(store)
        mb.clock = lambda: now[0]
        return mb, Covers(lambda **e: events.append(e), mb, clock=lambda: now[0])
    mb, covers = start()
    for word, g in (("me", group_id), ("other", other and other[0])):
        if word in how.split():
            store.save(mb, g)
    title = state["albums"][group_id]["title"] if how == "named" else "Another Album"
    for n, (_, song, pause, second) in enumerate(steps):
        now[0] += pause
        if how == "originals":  # the artist's first album with the song, whichever record plays
            title = original(song) or "Another Album"
        if how == "restart" and n == 5:
            _, covers = start()
            covers.restore(rows[::-1][:5], lambda play: now[0] - play["heard"])
        for offset, heard in ((10, song), (90, second or song), (170, song)):
            now[0] += 10 if offset == 10 else 80
            events.clear()
            covers.apply(Match("listen", f"{heard[0]}{heard[2]}", heard[0], heard[1], title, heard[2], offset=offset, artwork="https://cover.invalid/x"))
            if offset != 170:
                last = [e for e in events if e["event"] == "display"]
                if offset == 10:
                    rows.append(dict(id=n, started=now[0] - 10, title=song[0], artist=song[1], isrc=song[2], track_id=str(n),
                                     album=None, release_group=None, cover=""))
                if last:
                    rows[-1].update(album=last[-1].get("album"), release_group=last[-1].get("release_group"), cover=last[-1]["cover"])
        rows[-1]["heard"] = now[0]
        seen.append((rows[-1]["release_group"], covers.album.reason if covers.album else None))
    names = store.names() if hasattr(store, "names") else {}
    plays = [row | {"also": names[row["isrc"]]} if row["isrc"] in names else row for row in rows]
    items, _ = timeline.page(plays[::-1], False, store.seen, {a["release_group"]: a for a in store.list()}, lambda a, b: b["started"] - a["heard"])
    return seen, items


def judge(group_id):
    """One album in every way: {way: [songs, first right song or 0, could know from, wrong later, not on its album on the timeline,
    wrong numbers, the shown albums]}."""
    rnd = random.Random(group_id)
    state["memo"].clear()
    asked = state["asked"]
    about = state["albums"][group_id]
    songs = songs_of(about["release"])
    pool = [a for a in state["albums"].values() if a["kind"] == about["kind"] and a["id"] != group_id]
    strangers = [rnd.choice(songs_of(a["release"])) for a in rnd.sample(pool, 10)]
    oracle = Oracle(group_id, songs)
    other = oracle.lookalike()
    with tempfile.TemporaryDirectory() as folder:
        out = {}
        for way, (steps, how) in ways_for(rnd, songs, other, strangers).items():
            if state["ways"] and not re.search(state["ways"], way):
                continue
            seen, items = listen(group_id, steps, how, other, folder)
            if way == "a playlist":  # songs of ten albums: none of them make an album together
                joined = [sum(s["id"] is not None for s in i["songs"]) for i in items if i["type"] == "album"]
                out[way] = [len(steps), 1, 1, 0, sum(n for n in joined if n > 1), 0, seen]
                continue
            mine = [k for k, step in enumerate(steps) if step[0] is not None]
            picks = [steps[k][0] for k in mine]
            ahead = [b for a, b in zip([-1] + picks, picks) if b > a]
            fits, twins = oracle.spread(ahead) if way != "shuffled" else ([0], set())
            fine = {group_id} | (twins if len(ahead) == len(picks) and len(ahead) > 2 else set())
            right = [seen[k][0] in fine for k in mine]
            first = right.index(True) + 1 if True in right else 0
            could = next((n for n, count in enumerate(fits, 1) if count == fits[-1]), 1)
            number = {}
            for item in items:
                if item["type"] == "album" and item["release_group"] in fine:
                    number |= {s["id"]: s["number"] for s in item["songs"] if s["id"] is not None}
            twin = any(seen[k][0] in twins for k in mine)
            out[way] = [len(mine), first, could, right[first:].count(False) if first else 0, sum(k not in number for k in mine),
                        0 if twin else sum(k in number and number[k] != steps[k][0] + 1 for k in mine), [seen[k] for k in range(len(steps))]]
    return group_id, out, state["asked"] - asked


def table(results, albums, by, key=lambda r: r):
    """Per way or kind: how the runs went."""
    lines = collections.defaultdict(list)
    for g, ways in results.items():
        for way, r in ways.items():
            lines[way if by == "way" else albums[g]["kind"]].append(r)
    print(f"{by:36} {'runs':>6} {'song 1':>7} {'by 3':>6} {'never':>6} | {'late':>6} {'lost':>6} | {'covers right':>12} {'timeline right':>14} {'numbers off':>11}")
    for name, rs in [*lines.items(), ("ALL", [r for rs in lines.values() for r in rs])]:
        songs = sum(r[0] for r in rs)
        share = lambda n, of=len(rs): f"{100 * n / max(1, of):.1f}%"
        wrong = sum(r[0] if not r[1] else r[1] - 1 + r[3] for r in rs)
        print(f"{name:36} {len(rs):6} {share(sum(r[1] == 1 for r in rs)):>7} {share(sum(0 < r[1] <= 3 for r in rs)):>6} {share(sum(not r[1] for r in rs)):>6} | "
              f"{share(sum(not r[1] or r[1] > r[2] for r in rs)):>6} {share(sum(r[3] > 0 for r in rs)):>6} | {share(songs - wrong, songs):>12} "
              f"{share(songs - sum(r[4] for r in rs), songs):>14} {share(sum(r[5] for r in rs), songs):>11}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", choices=("tune", "check", "hard", "hard check"), default="tune",
                        help="hard: greatest hits, classical, two albums on one, the fifties, jazz, Christmas; the checks were kept apart")
    parser.add_argument("--kinds", help="only the kinds of album that match this expression")
    parser.add_argument("--limit", type=int, help="only this many albums, of every kind")
    parser.add_argument("--ways", help="only the ways that match this expression")
    parser.add_argument("--code", default=str(ROOT), help="folder of the version to test")
    parser.add_argument("--musicbrainz", default=os.getenv("GROOVESIGNAL_MUSICBRAINZ"), required=not os.getenv("GROOVESIGNAL_MUSICBRAINZ"))
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--lookups", type=int, default=2, help="at the same time, for all workers together")
    parser.add_argument("--out", help="keep the results here")
    parser.add_argument("--against", help="compare with these results")
    args = parser.parse_args()
    albums = {a["id"]: a for a in json.loads(LIST.read_text())}
    chosen = sorted((g for g, a in albums.items() if a["set"] == args.set and re.search(args.kinds or "", a["kind"])), key=lambda g: zlib.crc32(g.encode()))[:args.limit]
    results, failed, asked, began = {}, [], 0, time.time()
    context = multiprocessing.get_context("spawn")
    gate, halt = context.BoundedSemaphore(args.lookups), context.Event()
    with context.Pool(args.workers, setup, (args.code, args.musicbrainz, albums, gate, halt, args.ways)) as pool:
        for n, (g, out, count) in enumerate(pool.imap_unordered(safely, chosen), 1):
            asked += count
            if isinstance(out, str):
                failed.append(f"{albums[g]['title']}: {out}")
            else:
                results[g] = out
            if args.out and n % 20 == 0:
                Path(args.out).write_text(json.dumps(results))
            if n % 20 == 0:
                print(f"{n} of {len(chosen)} albums, {time.time() - began:.0f} s, {asked} lookups", file=sys.stderr, flush=True)
    if halt.is_set():
        print("STOPPED: the mirror failed or was too slow. Run it again later; the answers so far are kept.")
    if args.out:
        Path(args.out).write_text(json.dumps(results))
    print(f"{len(results)} albums, {sum(len(w) for w in results.values())} runs, {time.time() - began:.0f} s, {asked} new lookups. Failed: {len(failed)}", *failed[:5], sep="\n  ")
    table(results, albums, "way")
    print()
    table(results, albums, "kind")
    if args.against:
        before = json.loads(Path(args.against).read_text())
        both = [g for g in results if g in before]
        score = lambda r: (r[0] if not r[1] else r[1] - 1 + r[3], r[4], r[5])
        change = collections.Counter()
        for g in both:
            for way in results[g].keys() & before[g].keys():
                new, old = score(results[g][way]), score(before[g][way])
                change["better" if new < old else "worse" if new > old else "same"] += 1
        print("\nAgainst the other run:", dict(change))


def safely(group_id):
    try:
        return judge(group_id)
    except Exception as error:
        import traceback
        return group_id, f"{type(error).__name__}: {error} {traceback.format_exc().splitlines()[-3:]}"[:400], 0


if __name__ == "__main__":
    main()
