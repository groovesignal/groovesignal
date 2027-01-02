"""Songs put on another album by hand on the timeline: loose ones, an album that was matched wrongly, or a
record that was split over several. Which albums hold them, and moving them there.

Songs together say much more than one by one: of 46 hard albums the matching never found, five songs put 37 first."""
import re
from collections import Counter
from difflib import get_close_matches

from . import saved, sides
from .albums import DISCOGS, Album, MusicBrainz, called, credit, length, norm, shares_artist, spaced, titles, track_lists
from .recognition import Match
from .timeline import number, same_song, song

LINK = re.compile(rf"\b(release-group|release)/({saved.ID.pattern})")
SONGS, ALBUMS = 8, 12  # songs looked up, and albums whose track lists are read
SLOWLY = 4, 6  # the same on the public service, which takes a request a second
OFFERED = 10  # albums offered for a search on the albums page
TO_SAVE = " AND status:official AND NOT primarytype:single"  # what that searches; a link and closest() find the others
# What people type about their copy, which is not in the album's name
COPY = frozenset("lp lps vinyl record records cd cds cassette tape album albums single ep remaster remastered deluxe edition expanded "
                 "anniversary mono stereo reissue pressing".split())
ROMAN = dict(zip("2345678", "ii iii iv v vi vii viii".split()))  # Led Zeppelin 4


def ordered(numbers):
    return all(a < b for a, b in zip(numbers, numbers[1:]))


def listing(library, group_id, plays, seen=None):
    """The album as the page needs it, on the edition with most of these songs, or None. plays: oldest first. seen: what the
    history file has of it (SavedAlbums.seen), which saves asking."""
    if seen and seen[4]:
        title, artist, _, _, editions = seen
        year = ""
    else:
        album = library.group(group_id)
        title, artist, year = album.title, album.artist, album.first_release[:4]
        editions = saved.editions(library, group_id, artist) if title else []
    best = None
    for tracks in editions:
        found = number(plays, tuple(titles(t[0]) for t in tracks), tracks)
        on = [n for n in found if n]
        score = len(on), ordered(on), sum(b == a + 1 for a, b in zip(on, on[1:])), -len(tracks)
        if best is None or score > best[0]:
            best = score, tracks, found
    if best is None:
        return None
    score, tracks, found = best
    return dict(release_group=group_id, title=title, artist=artist, year=year, score=score,
                tracks=[t[0] for t in tracks], songs={p["id"]: n for p, n in zip(plays, found) if n},
                cover=None if group_id.startswith(DISCOGS) else f"{saved.ARCHIVE}/release-group/{group_id}/front-250")


def searched(library, text, limit, only=""):
    """MusicBrainz's release groups for what someone typed: words of the title and the artist, or a link to one or a barcode, which
    may have nothing but its id. Those called just that come first, then those with the most editions: by its own score Kind of Blue is behind "Third Kind Of
    Blue", and The Wall, which has 97, is number 81. only: more for the query."""
    link = LINK.search(text.lower())
    if link and link[1] == "release-group":
        return [{"id": link[2]}]
    if link:
        group = (library.get(f"release/{link[2]}", inc="release-groups+artist-credits") or {}).get("release-group") or {}
        return [group] if group.get("id") else []
    if barcode(text):
        found = library.get("release", query=f"barcode:{barcode(text)}", limit=100) or {}
        return [{"id": i} for i in dict.fromkeys(r["release-group"]["id"] for r in found.get("releases", []) if r.get("release-group"))][:2]
    words = re.findall(r"\w+", text)[:10]
    if not words:
        return []
    found = library.get("release-group", query=" AND ".join(f'(releasegroup:"{w}" OR artist:"{w}")' for w in words) + only, limit=100) or {}
    typed = words_of(text)
    return sorted(found.get("release-groups", []), key=lambda g: (
        typed not in (words_of(g.get("title", "")), words_of(f"{g.get('title')} {credit(g)}")), -g.get("count", 0)))[:limit]


def barcode(text):
    digits = re.sub(r"[\s-]", "", text)
    return digits if re.fullmatch(r"\d{12,13}", digits, re.A) else None


def plain(text):
    return re.findall(r"\w+", norm(re.sub(r"[()\[\]]", " ", spaced(text))))  # norm() leaves out what is in brackets


def closest(library, text):
    """Release groups for text that has typing mistakes, or words about the copy; singles and bootlegs too. The ones with the most
    of its words come first, then those of a year in it, then those with the most editions."""
    typed = plain(text)[:10]
    words = [w for w in typed if w not in COPY and not re.fullmatch(r"\d+(st|nd|rd|th)", w)] or typed
    years = {w for w in words if re.fullmatch(r"(19|20)\d\d", w, re.A)}
    words = [w for w in words if w not in years] or words
    if not words:
        return []
    def either(w):
        like = f"{w}^3" + (f" {w}~{1 if len(w) < 6 else 2}" if len(w) > 2 else "") + (f" {ROMAN[w]}^3" if w in ROMAN else "")
        return f"(releasegroup:({like}) artist:({like}))"
    # Thousands have some of these words: those with all of them and the well-known ones must be in the first 100. Six words asked
    # for twice are more than MusicBrainz takes ("503"), and so many need it less.
    each = [either(w) for w in words]
    query = (f"+({' '.join(each)})" + (f" (+{' +'.join(each)})" if len(each) < 6 else "")
             + " primarytype:album^2 status:official^2 releases:[10 TO 999]^8")
    found = (library.get("release-group", query=query + "".join(f" releasegroup:{y}^4" for y in years), limit=100) or {}).get("release-groups", [])
    def fits(group):
        names = plain(group.get("title")) + plain(credit(group))
        return (sum(w in names or ROMAN.get(w) in names or len(w) > 2 and bool(get_close_matches(w, names, 1, .75)) for w in words),
                bool(years & {*names, (group.get("first-release-date") or "")[:4]}), group.get("count", 0))
    ranked = sorted(((fits(g), g) for g in found), key=lambda f: f[0], reverse=True)
    return [g for (n, *_), g in ranked if n == ranked[0][0][0] and 2 * n > len(words)]


def kind(group):
    """What it is, unless it is an ordinary album."""
    bootleg = {r.get("status") for r in group.get("releases") or ()} == {"Bootleg"}
    return ", ".join([*{"Single", "EP"} & {group.get("primary-type")}, *(group.get("secondary-types") or ()), *["Bootleg"] * bootleg])


def to_save(library, text, wanted=lambda: True, wide=False):
    """What the albums page shows for the text typed there: {albums, without their track lists as that takes more requests; loose:
    they are what comes near, as nothing has all its words or someone asked for that (wide); more: these are not all}. wanted: see
    MusicBrainz.aside. Slow; run in a worker thread."""
    store, library = library.saved, library.aside(wanted)
    exact = LINK.search(text.lower()) or barcode(text)
    found = [] if wide and not exact else searched(library, text, OFFERED + 1, TO_SAVE)
    loose = not found and not exact
    if loose:
        found = closest(library, text)
    out = []
    for group in found[:OFFERED]:
        group_id = group["id"]
        if "title" not in group:
            group = library.about(group_id)
        kept = store.get(group_id)
        cover = kept and (saved.cover_path(group_id, kept.art) if kept.local_cover else kept.art)
        if group.get("title"):
            out.append(dict(release_group=group_id, title=group["title"], artist=credit(group), year=(group.get("first-release-date") or "")[:4],
                            type=kind(group), saved=bool(kept),
                            cover=cover or f"{saved.ARCHIVE}/release-group/{group_id}/front-250"))
    return dict(albums=out, loose=loose, more=len(found) > OFFERED)


def twin(library, album, counts):
    """(the id MusicBrainz has for an album saved from Discogs, how long it says each of its songs is, or None), or (None, []) without
    it there. counts: how many are on each side; an edition with the same ones is preferred. Slow; run in a worker thread."""
    names, artist = [song[0] for song in album.listing[0]], " ".join(re.findall(r"\w+", album.artist.casefold())[:12])  # "NOT" is a command there
    title = (MusicBrainz.words(album.title) or album.title).replace('"', "").replace("\\", "")
    if not words_of(title) or not artist:
        return None, []
    groups = (library.get("release-group", query=f'releasegroup:"{title}" AND artist:({artist})', limit=25) or {}).get("release-groups", [])
    groups = [g for g in groups if titles(g.get("title")) & titles(album.title) and shares_artist(credit(g), album.by or album.artist)]
    # Peter Gabriel has four albums called that: the one of the same year first, then those with the most editions.
    same_year = lambda g: bool(album.first_release) and (g.get("first-release-date") or "")[:4] == album.first_release[:4]
    groups.sort(key=lambda g: (not same_year(g), -g.get("count", 0)))
    best, failed = (-1, False, None, []), None
    for group in groups[:5]:
        try:
            releases = track_lists(library, group["id"]).get("releases", [])
        except (OSError, ValueError) as error:  # busy: another may do, but not for the one it most likely is, as what is found stays
            if same_year(group):
                raise
            failed = error
            continue
        for release in releases:
            tracks = [[t.get("title") or "", length(t)] for medium in release.get("media") or [] for t in medium.get("tracks") or []]
            found = saved.placed(names, tracks)
            if 10 * sum(map(bool, found)) >= 9 * len(names) and 2 * len(tracks) <= 3 * len(names):  # not a box with everything they did
                long = [track and track[1] for track in found]
                best = max(best, (sum(map(bool, long)), saved.counted(sides.split(release)) == counts, group["id"], long), key=lambda one: one[:2])
        if best[0] == len(names) and (best[1] or same_year(group)):
            break
    if failed and not best[2]:
        raise failed
    return best[2:]


def covers(library, group_id):
    """The covers to choose from for a saved album (saved.choices), also for one from Discogs, whose id MusicBrainz does not know."""
    known = library.saved and library.saved.from_discogs(group_id)
    if not known:
        return saved.choices(library, group_id)
    other = twin(library, *known)[0]
    return [cover for cover in saved.choices(library, other) if cover["id"] != "album"] if other else []  # that is one of the others


def words_of(text):
    return frozenset(re.findall(r"\w+", text.casefold()))


def familiar(store, plays, text):
    """{album id: what the history file has of it} of the albums saved or recognized before that have one of these songs, or all
    words typed in their title and artist."""
    words, names = words_of(text), frozenset().union(*(called(song(p)) for p in plays))
    out = {}
    for group_id in store.ids() if store else ():
        seen = store.seen(group_id)
        if seen and seen[4] and (words and words <= words_of(f"{seen[0]} {seen[1]}") if text else any(
                names & track for order in seen[2] for track in order)):
            out[group_id] = seen
    return out


def find(library, plays, near=(), text="", known=False, wanted=lambda: True):
    """Albums for these plays, the best first; or for the text typed, those heard before and then those with the most editions.
    near: plays around them, which may belong to the same record. known: only albums saved or recognized before, without
    asking MusicBrainz, which can be busy for minutes. wanted: see MusicBrainz.aside. Slow; run in a
    worker thread."""
    store, library = library.saved, library.aside(wanted)
    songs, albums = SLOWLY if library.interval else (SONGS, ALBUMS)
    before, failed = familiar(store, plays, text), None
    look = lambda group_id, some: listing(library, group_id, some, before.get(group_id) or store and store.seen(group_id))
    if known:
        ids = []
    elif text:
        try:
            ids = [g["id"] for g in searched(library, text, albums)]
        except (OSError, ValueError) as error:
            ids, failed = [], error
    else:
        different = [p for i, p in enumerate(plays) if not any(same_song(p, q) for q in plays[:i])]
        step = max(1, (len(different) - 1) / (songs - 1))
        held = Counter()
        for i in range(min(songs, len(different))):
            p = different[round(i * step)]
            match = Match("history", p["track_id"], p["title"] or "", p["artist"] or "", isrc=p["isrc"])
            try:
                held.update({*library.albums_with(match), *library.collections(match)[0]})
            except (OSError, ValueError) as error:
                failed = error  # the other songs will do
        ids = [g for g, _ in held.most_common(albums)]
    out = []
    for group_id in dict.fromkeys([*before, *ids]):
        try:
            out.append(look(group_id, plays))
        except (OSError, ValueError) as error:
            failed = error  # the others will do
    out = [a for a in out if a]
    if failed and not (out and ids):
        raise failed  # the page shows those heard before already
    around, everything = {p["id"] for p in near}, sorted([*plays, *near], key=lambda p: p["id"])
    for album in out:
        album["near"] = {i: n for i, n in look(album["release_group"], everything)["songs"].items() if i in around} if near else {}
    if not text:  # with the same songs in the same order, the one that also has those around them
        out = sorted((a for a in out if a["songs"]), key=lambda a: (*a["score"][:2], len(a["near"]), *a["score"][2:]), reverse=True)[:ALBUMS]
    for album in out:
        on = list(album["songs"].values())
        album["ordered"], album["saved"] = len(on) > 1 and ordered(on), bool(store and store.get(album["release_group"]))
        del album["score"]
    return out


def pressing(store, plays, near, group_id, found):
    """A record on Discogs (discogs.release) as find() gives albums."""
    tracks = [[title, artist or found["artist"], seconds] for title, artist, seconds in saved.songs_of(found)]
    look = lambda some: listing(None, group_id, some, (found["title"], found["artist"], None, None, [tracks]))
    album, around = look(plays), {p["id"] for p in near}
    del album["score"]
    return album | dict(ordered=len(album["songs"]) > 1 and ordered(list(album["songs"].values())), saved=bool(store.get(group_id)), near={
        i: n for i, n in look(sorted([*plays, *near], key=lambda p: p["id"]))["songs"].items() if i in around})


def loosen(plays):
    """What to store so that these plays are on their own, with the covers Shazam gave them."""
    return {p["id"]: dict(release_group=None, album=p["album"], cover=p["artwork"] or p["cover"], chosen=1) for p in plays}


def misnamed(plays, album, chosen, ids=None):
    """[(ISRC, title)] of the plays put on this album whose name is not on it, where only one track can be meant: the one between the
    songs before and after, or the first or last; or, as for a song moved alone, the only one with its whole name in Shazam's.
    Shazam calls "Four" on Miles '54 "Four in One"."""
    tracks, numbers = chosen["tracks"], [0, *(chosen["songs"].get(p["id"]) for p in plays), len(chosen["tracks"]) + 1]
    out = []
    for p, before, n, after in zip(plays, numbers, numbers[1:], numbers[2:]):
        if n or ids is not None and p["id"] not in ids or not p["isrc"] or not shares_artist(p["artist"] or "", album.by or album.artist):
            continue
        within = [t for i, t in enumerate(tracks, 1) if i not in numbers[1:-1] and words_of(norm(t)) and words_of(norm(t)) < words_of(p["title"] or "")]
        if before is not None and after == before + 2:
            out.append((p["isrc"], tracks[before]))
        elif len(within) == 1:
            out.append((p["isrc"], within[0]))
    return out


def move(library, store, plays, group_id, save, everything, near=()):
    """What to store for these plays so that they are on this album: ({play id: fields}, whether it was saved just now, the names
    learned for recordings), or None when it is unknown. Songs that are not on it stay on their own, unless everything goes. near: plays
    that are on it already, which tell the track of one Shazam names wrong. Slow; run in a worker thread."""
    library, known, seen = library.aside(), store.get(group_id), store.seen(group_id)
    heard = seen and seen[4] and not known  # its track list is there, so this works while MusicBrainz is busy
    album = known or (Album(group_id, seen[0], seen[1], art=store.shown(group_id, seen[0])) if heard else library.group(group_id))
    ids, together = {p["id"] for p in plays}, sorted([*plays, *near], key=lambda p: p["id"])
    chosen = listing(library, group_id, together, seen) if album.title else None
    if chosen is None:
        return None
    if save and not known:
        try:
            album = store.save(library, group_id) or album
        except (OSError, ValueError):
            if not heard:
                raise
    elif not known and not heard:
        library.editions(album)
        store.note(album)
        try:
            album.art = library.front(f"release-group/{group_id}")
        except OSError:
            pass  # the songs' own cover will do
    on = [p for p in plays if everything or p["id"] in chosen["songs"]]
    cover = saved.public(album.art) or next((p["artwork"] or p["cover"] for p in on), None)
    fields = {p["id"]: dict(release_group=group_id, album=album.title, cover=cover, chosen=1) for p in on}
    for play_id, left in loosen(p for p in plays if p["id"] not in fields and p["release_group"]).items():
        fields[play_id] = left | dict(chosen=None)  # nobody said it is on no album: the timeline may still place it
    named = [pair for pair in misnamed(together, album, chosen, ids) if store.call(*pair)] if everything else []
    return fields, bool(save and not known and album.saved), named
