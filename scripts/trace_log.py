#!/usr/bin/env python3
"""Shows why a receiver chose an album, from the log file somebody sends (Settings, Download log). It plays the songs in the log
through today's album matching again and lists, song by song, what Shazam said, what they saw and what would show today.

    python3 scripts/trace_log.py groovesignal-log.txt
    python3 scripts/trace_log.py groovesignal-log.txt --album https://musicbrainz.org/release-group/...
                                      the album they really played: which of the songs MusicBrainz has on it, and where
                                      It ends with a verdict, one of VERDICTS below, to sort reports by.
    --saved ID        also an album they had saved (the log only shows those that came up)
    --musicbrainz URL a copy of MusicBrainz; the public one is asked once a second, so a record takes about a minute

The log needs its songs: with them left out, there is nothing to trace. Nothing here changes a receiver."""
import argparse
import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import saved  # noqa: E402
from backend.albums import PUBLIC, MusicBrainz, called  # noqa: E402
from backend.display import Tuneshine  # noqa: E402
from backend.recognition import Match  # noqa: E402

LINE = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) (\w+)(?: \[([^\]]*)\])?(?: (.*))?$")
ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
SHOWN = 6  # albums listed per song
ENOUGH = 3  # songs of an album that should do, as the guide says
VERDICTS = {
    "right": "It showed their album, at least from some song on.",
    "fixed": "They saw another album, and today it shows theirs.",
    "musicbrainz": "MusicBrainz doesn't have most of these songs on that album. They're missing there, or other music was playing.",
    "few-songs": "Fewer than three songs of their album were heard.",
    "matching": "MusicBrainz has the songs on their album, and enough were heard, but another album shows. Worth a look."}


def fields(text):
    """The k=json pairs at the end of a line."""
    found, at, decoder = {}, 0, json.JSONDecoder()
    while (name := re.compile(r"\s*(\w+)=").match(text, at)) is not None:
        try:
            found[name[1]], at = decoder.raw_decode(text, name.end())
        except ValueError:
            break  # cut off
    return found


def events(text):
    for line in text.splitlines():
        if (m := LINE.match(line.strip())) is not None:
            at = datetime.fromisoformat(f"{m[1]}T{m[2]}").replace(tzinfo=timezone.utc).timestamp()
            yield {**fields(m[5] or ""), "at": at, "event": m[3], "outcome": m[4]}


def songs(found):
    """The answers that reached the cover, as [(when, Match)], and per track id what the pages showed: (album, its id, why)."""
    heard, known, seen, why = [], {}, {}, {}
    for e in found:
        kind, outcome, track = e["event"], e["outcome"], e.get("track_id")
        if kind == "recognition" and track:
            if e.get("title"):
                known[track] = e
            if track in known and (outcome in ("new", "same") or outcome == "candidate" and not e.get("early")):
                song = known[track]
                heard.append((e["at"], Match("shazam", track, song["title"], song["artist"], song.get("album"), song.get("isrc"),
                                             artwork="https://cover.invalid/shazam", offset=e.get("offset"))))
        elif kind == "album" and e.get("release_group"):
            why[e["release_group"]] = outcome
        elif kind == "display" and track:
            seen[track] = (e.get("album"), e.get("release_group"), why.get(e.get("release_group")))
    return heard, seen


def group_id(mb, link):
    """The id of an album from its MusicBrainz link: of the album (release group), or of one edition (release)."""
    found = ID.search(link)
    if not found:
        sys.exit(f"No MusicBrainz ID in {link}")
    if "/release/" in link:
        return mb.get(f"release/{found[0]}", inc="release-groups")["release-group"]["id"]
    return found[0]


def place(mb, album, match):
    """Where the album has the song: "track 3", "track 3 as another recording", or that it doesn't."""
    number = next((i for order in mb.editions(album) or album.orders for i, names in enumerate(order, 1) if names & called(match)), None)
    known = album.group_id in mb.albums_with(match)
    if number is None:
        return "under another title" if known else "not on it in MusicBrainz"
    return f"track {number}" + ("" if known else ", but as another recording")


def name(mb, group):
    album = mb.group(group)
    return f"{album.title} ({album.first_release[:4] or 'no year'})"


def verdict(played, rows):
    """One of VERDICTS. rows: (the album they saw, the one today, whether their album has the song) per song."""
    theirs = [(was, today) for was, today, has in rows if has]
    if any(was == played for was, _ in theirs[ENOUGH - 1:] or theirs[-1:]):
        return "right"
    if any(today == played for _, today in theirs[ENOUGH - 1:] or theirs[-1:]):
        return "fixed"
    if len(theirs) * 2 < len(rows):
        return "musicbrainz"
    return "few-songs" if len(theirs) < ENOUGH else "matching"


def trace(text, mb, played=None):
    """The report, line by line."""
    heard, seen = songs(events(text))
    if not heard:
        yield "No songs in this log. They may have been left out, or none was recognized since the receiver started."
        return
    now, said, apart, rows = [0], [], 0, []
    mb.clock = lambda: now[0]
    covers = Tuneshine("", lambda **e: said.append(e), albums=mb, clock=lambda: now[0])
    chosen = {}  # track id -> (Match, when, what shows today)
    for at, match in heard:
        now[0] = at
        said.clear()
        covers.apply(match)
        errors = [e for e in said if e["event"] == "album" and e["outcome"] == "error"]
        album = covers.album
        first = chosen[match.track_id][1] if match.track_id in chosen else at
        chosen.pop(match.track_id, None)
        chosen[match.track_id] = (match, first, "MusicBrainz didn't answer" if errors else f"{name(mb, album.group_id)}: {album.reason}" if album else "Shazam's cover",
                                  album.group_id if album else None)
    target = mb.group(played) if played else None  # only now: what it looks up could change the choices above
    if target:
        yield f"They played: {name(mb, played)} by {target.artist}, {len(mb.editions(target) or ())} running orders in MusicBrainz\n"
    for track, (match, at, today, group) in chosen.items():
        yield f"{datetime.fromtimestamp(at, timezone.utc):%H:%M}  {match.title} by {match.artist}  [{match.isrc or 'no code'}]"
        yield f"       Shazam says  {match.album or 'no album'}"
        title, was, why = seen.get(track, (None, None, None))
        same = was == group
        yield f"       They saw     {name(mb, was) if was else title or 'no cover'}{f': {why}' if why else ''}"
        yield f"       Today        {'the same' if same else today}"
        apart += not same
        holding = mb.albums_with(match)
        originals = [g for g, (_, original, _) in holding.items() if original]
        rest = len(holding) - len(originals)
        yield f"       Albums       {', '.join(name(mb, g) for g in originals[:SHOWN]) or 'none of its own'}" + (
            f", {len(originals) - SHOWN} more" if len(originals) > SHOWN else "") + (f", and {rest} more as a collection or later edition" if rest else "")
        if target:
            where = place(mb, target, match)
            rows.append((was, group, not where.startswith("not on it")))
            yield f"       Theirs       {where}"
        yield ""
    yield f"{len(chosen)} songs. Today {apart or 'none'} would show another album than they saw."
    if target:
        found = verdict(played, rows)
        yield f"Their album has {sum(has for *_, has in rows)} of them in MusicBrainz. Seen with {sum(was == played for was, *_ in rows)}, today with {sum(g == played for _, g, _ in rows)}."
        yield f"Verdict: {found}. {VERDICTS[found]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", type=Path)
    parser.add_argument("--album", help="link or ID of the album they really played")
    parser.add_argument("--saved", action="append", default=[], help="link or ID of an album they had saved")
    parser.add_argument("--musicbrainz", default=PUBLIC)
    args = parser.parse_args()
    text = args.log.read_text(encoding="utf-8", errors="replace")
    saved.fetch_image = lambda *a, **more: (None, None)  # no covers are needed
    MusicBrainz.front = lambda self, source: "https://cover.invalid/" + source
    with tempfile.TemporaryDirectory() as folder:
        store = saved.SavedAlbums(str(Path(folder) / "history.db"))
        mb = MusicBrainz(args.musicbrainz, saved=store)
        theirs = {e["release_group"] for e in events(text) if e["event"] == "album" and e["outcome"] == "saved album" and e.get("release_group")}
        for group in sorted(theirs | {group_id(mb, s) for s in args.saved}):
            store.save(mb, group)
        for line in trace(text, mb, group_id(mb, args.album) if args.album else None):
            print(line, flush=True)


if __name__ == "__main__":
    main()
