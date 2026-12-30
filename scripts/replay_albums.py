#!/usr/bin/env python3
"""Plays every edition of the albums in tests/replay_albums.json through the album matching and the timeline, and reports
what got worse since the last accepted result. No audio and no receiver: only track lists from MusicBrainz.

    python3 scripts/replay_albums.py                               test; ends with 1 when something got worse
    python3 scripts/replay_albums.py --add http://receiver:8080    add the albums in that receiver's history
                                                                  (GROOVESIGNAL_API_KEY: its API key, unless it needs none)
    python3 scripts/replay_albums.py --few                         reads as few track lists per song as on the public MusicBrainz,
                                                                  as most receivers do; without it as many as from a mirror
    python3 scripts/replay_albums.py --accept                      keep today's result as the one to compare with (of --few with it)

Each edition plays whole and without breaks, with nothing saved, with the album saved, and with each other album in the
list saved that is by the same artist and shares a song. It also plays with both saved right after the end of that other
album, and saved twice in a row, with a pause to change records; and with nothing saved it stops in its middle track and goes on
with that one hours later, it plays with two stray answers of Shazam's in the pause after its fourth-last song, and it plays its
second half first and is then turned over. The first run looks everything up (minutes on the public service,
one request a second) and keeps the answers in .replay-cache/; later runs take seconds."""
import argparse
import json
import multiprocessing
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "tests" / "replay_albums.json"
CACHE = ROOT / ".replay-cache" / "musicbrainz.json"
PAUSE = 90  # seconds to change records
REST = 9000  # seconds an album rests when it stops halfway
EDITIONS, SHORTEST, LONGEST = 6, 4, 30  # editions played per album, and their number of tracks
HALFWAY, STRAY, TURNED = "stopped halfway, on with it later", "stray answers between two songs", "side two first"  # ways to play
WORSE = ("songs that lost the cover", "split on the timeline", "wrong track numbers", "timeline and now playing apart")

state = {}  # per process: answers, those that are new, the albums, the lookup


def setup(code, url, few, answers, albums):
    sys.path.insert(0, code)
    from backend import saved
    from backend.albums import MusicBrainz
    lookup = MusicBrainz(url)  # paced for the public service
    fetch = MusicBrainz.fetch
    state.update(answers=answers, new={}, albums=albums, interval=int(few))

    def cached(self, path, query):
        key = path + json.dumps(query, sort_keys=True)
        if key not in answers:
            answers[key] = state["new"][key] = fetch(lookup, path, query)
        return answers[key]
    MusicBrainz.fetch = cached
    MusicBrainz.front = lambda self, source: "https://cover.invalid/" + source
    saved.fetch_image = lambda *a, **more: (None, None)  # no covers from the internet


def client(store=None):
    from backend.albums import MusicBrainz
    return MusicBrainz("http://replay.invalid/ws/2", interval=state["interval"], saved=store)  # nothing waits: the answers are at hand


def look_up(group_id):
    from backend import saved
    mb = client()
    album = mb.group(group_id)
    lists = saved.editions(mb, group_id, album.artist)
    return album.title, album.artist, [e for e in lists if SHORTEST <= len(e) <= LONGEST][:EDITIONS]


def names(group_id):
    from backend.albums import titles
    return set().union(*(titles(t[0]) for e in state["albums"][group_id][2] for t in e))


def play(group_id, tracks, way, keep, after, folder):
    """[first song with the right album, songs that lost it later, 1 if split, wrong track numbers, times the timeline and the display had two albums]. keep: albums saved;
    after: the album whose last songs play first, or None; the album itself plays whole. The ways that differ: HALFWAY; STRAY: two
    wrong answers between two songs, as seen live; TURNED: side two first, then side one."""
    from backend import saved, timeline
    from backend.display import Tuneshine
    from backend.recognition import Match
    path = os.path.join(folder, "history.db")
    if os.path.exists(path):
        os.remove(path)
    store = saved.SavedAlbums(path)
    mb = client(store)
    for other in keep:
        store.save(mb, other)
    start = [] if after is None else tracks if after == group_id else state["albums"][after][2][0][-3:]
    now, events, rows, apart = [0], [], [], 0  # apart: how often the timeline and the display had a song on two albums, one of them saved
    albums = {a["release_group"]: a for a in store.list()}
    mb.clock = lambda: now[0]
    numbers = list(range(1, len(tracks) + 1))
    half = len(tracks) // 2
    if way == HALFWAY:
        numbers[half:half] = [half + 1]  # its middle track plays twice
        tracks = tracks[:half + 1] + tracks[half:]
    if way == TURNED:
        tracks, numbers = tracks[half:] + tracks[:half], numbers[half:] + numbers[:half]
    covers = Tuneshine("", lambda **e: events.append(e), albums=mb, clock=lambda: now[0])  # without one, as most people have
    for i, (title, artist, _) in enumerate(start + tracks, -len(start)):
        if start and i == 0 or way == TURNED and i == len(tracks) - half:
            now[0] += PAUSE
        elif way == HALFWAY and i == half + 1:
            now[0] += REST
        elif way == STRAY and i == len(tracks) - 3:
            for title2, artist2 in ("Intro (Blooming)", "J. Lynn"), ("Que Mundo Tan Maravilloso", "Sounds Unlimited Singers"):
                now[0] += 5
                covers.apply(Match("replay", title2, title2, artist2, None, None, offset=20, artwork="https://cover.invalid/stray"))
        for offset in (10, 170):  # heard near its start and near its end
            now[0] += 10 if offset == 10 else 160
            events.clear()
            covers.apply(Match("replay", str(i), title, artist, "Another Album", None, offset=offset, artwork="https://cover.invalid/x"))
            if offset == 10:
                shown = [e for e in events if e["event"] == "display"][-1]
                rows.append(dict(id=i, started=now[0], title=title, artist=artist, album=shown.get("album"), heard=now[0],
                                 release_group=shown.get("release_group"), cover=shown["cover"]))
            rows[-1]["heard"] = now[0]
            gap = lambda a, b: b["started"] - a["heard"]
            item = timeline.page(rows[::-1], False, store.seen, albums, gap)[0][0]
            if offset == 10 and item["type"] == "album" and item["saved"] and item["release_group"] != rows[-1]["release_group"]:
                rows[-1].update(release_group=item["release_group"], album=item["title"], cover=item["cover"])  # Api.settle
                covers.adopt([dict(r, track_id="", isrc=None) for r in rows[:-6:-1]], lambda p: now[0] - p["heard"])
            showing = covers.album.group_id if covers.album else None
            placed = item["release_group"] if item["type"] == "album" else rows[-1]["release_group"]
            apart += showing != placed and bool({showing, placed} & set(albums))
        now[0] += 10
    right = [r["release_group"] == group_id for r in rows[len(start):]]
    if True not in right:
        return [0, 0, 0, 0, apart]
    first = right.index(True)
    items, _ = timeline.page(rows[::-1], False, store.seen, albums, lambda a, b: b["started"] - a["heard"])
    # One branch with these songs and no others.
    branches = [[s for s in i["songs"] if s["id"] is not None] for i in items if i["type"] == "album" and i["release_group"] == group_id]
    songs = next((b for b in branches if sorted(s["id"] for s in b) == list(range(len(tracks)))), [])
    split = int(not songs)
    return [first + 1, right[first:].count(False), split, 0 if split else sum(s["number"] != numbers[s["id"]] for s in songs), apart]


def replay(group_id):
    """{"edition/situation": result} for one album, and the answers it had to look up."""
    title, artist, editions = state["albums"][group_id]
    mine = names(group_id) if editions else set()
    others = [g for g, (_, by, lists) in sorted(state["albums"].items()) if g != group_id and by == artist and lists and mine & names(g)]
    state["new"].clear()
    ways = {"nothing saved": ([], None), "saved": ([group_id], None), "saved, after itself": ([group_id], group_id)}
    for other in others:
        label = state["albums"][other][0]
        ways[f"{label} saved"] = [other], None
        ways[f"both saved, after {label}"] = [other, group_id], other
    ways |= {way: ([], None) for way in (HALFWAY, STRAY, TURNED)}
    with tempfile.TemporaryDirectory() as folder:
        out = {f"{n + 1}/{way}": play(group_id, tracks, way, keep, after, folder)
               for n, tracks in enumerate(editions) for way, (keep, after) in ways.items()}
    return group_id, out, sum(len(e) for e in editions) * len(ways), dict(state["new"])  # songs judged, without those before


def write(path, data, **style):
    path.parent.mkdir(exist_ok=True)
    fresh = path.with_suffix(f".{os.getpid()}.new")  # two runs at once must not mix
    fresh.write_text(json.dumps(data, ensure_ascii=False, **style) + "\n")
    fresh.replace(path)


def add(data, receiver):
    before = 0
    while True:
        key = os.getenv("GROOVESIGNAL_API_KEY")
        request = urllib.request.Request(f"{receiver.rstrip('/')}/api/history?limit=200&before={before}",
                                         headers={"Authorization": f"Bearer {key}"} if key else {})
        with urllib.request.urlopen(request, timeout=10) as response:
            plays = json.load(response)["plays"]
        for p in plays:
            if p["release_group"] and p["release_group"] not in data["albums"]:
                data["albums"][p["release_group"]] = p["album"]
                print("added:", p["album"])
        if len(plays) < 200:
            break
        before = plays[-1]["id"]
    write(LIST, data, indent=1, sort_keys=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--add", metavar="RECEIVER", help="add the albums in this receiver's history first")
    parser.add_argument("--accept", action="store_true", help="keep this result as the one to compare with")
    parser.add_argument("--few", action="store_true", help="read as few track lists as on the public MusicBrainz")
    parser.add_argument("--code", default=str(ROOT), help="folder of the version to test")
    parser.add_argument("--musicbrainz", default=os.getenv("GROOVESIGNAL_MUSICBRAINZ") or "https://musicbrainz.org/ws/2")
    args = parser.parse_args()
    data, kept = json.loads(LIST.read_text()), "known, few" if args.few else "known"
    if args.add:
        add(data, args.add)
    answers = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    setup(args.code, args.musicbrainz, args.few, answers, {})
    try:
        albums = {g: look_up(g) for g in sorted(data["albums"])}
        found = dict(state["new"])
        public = "musicbrainz.org" in args.musicbrainz  # one process, so it stays at one request a second
        with multiprocessing.get_context("spawn").Pool(1 if public else min(4, os.cpu_count() or 1), setup, (args.code, args.musicbrainz, args.few, answers, albums)) as pool:
            results, songs = {}, 0
            for group_id, out, count, new in pool.imap_unordered(replay, albums):
                results[group_id] = out
                songs += count
                found.update(new)
    except OSError as error:
        raise SystemExit(f"MusicBrainz did not answer: {error}")
    if found:
        write(CACHE, answers | found)

    known, worse, better = data.get(kept, {}), [], 0
    for g in sorted(results):
        for run, now in results[g].items():
            # Not listed: right from the first song to the last.
            then = known.get(g, {}).get(run, [1, 0, 0, 0, 0])
            late = lambda r: r[0] or 99  # 0: never
            better += late(now) < late(then) or any(a < b for a, b in zip(now[1:], then[1:]))
            what = [f"{name}: {b} -> {a}" for name, a, b in zip(WORSE, now[1:], then[1:]) if a > b]
            if late(now) > late(then):
                what.insert(0, f"first right song: {then[0] or 'never'} -> {now[0] or 'never'}")
            if what:
                n, way = run.split("/", 1)
                worse.append(f"  {albums[g][0]} (edition {n}, {len(albums[g][2][int(n) - 1])} tracks, {way}): {', '.join(what)}")
    runs = [r for out in results.values() for r in out.values()]
    print(f"{len(albums)} albums, {len(runs)} runs, {songs} songs. Right from the first song on: {sum(r == [1, 0, 0, 0, 0] for r in runs)} runs. "
          f"Album never found: {sum(not r[0] for r in runs)}. Songs that lost the cover: {sum(r[1] for r in runs)}. "
          f"Split on the timeline: {sum(r[2] for r in runs)}. With wrong track numbers: {sum(r[3] > 0 for r in runs)}. "
          f"Timeline and now playing on two albums: {sum(r[4] for r in runs)} times.")
    print(f"Better than accepted: {better} runs. Worse: {len(worse)}" + (":" if worse else "."))
    print(*worse, sep="\n", end="\n" if worse else "")
    if args.accept:
        data[kept] = {g: odd for g, out in results.items() if (odd := {k: r for k, r in out.items() if r != [1, 0, 0, 0, 0]})}
        write(LIST, data, indent=1, sort_keys=True)
        print("Accepted.")
    elif worse:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
