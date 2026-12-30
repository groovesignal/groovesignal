"""Which side of a record plays, and when it is over: for "Flip the record in 11 min" on the now-playing page. MusicBrainz numbers
the tracks of most vinyl editions by side (A1, A2, B1; some "I 1, II 1"); the pauses heard tell the sides of other copies."""
import re
from collections import Counter

from .albums import length, titles, track_lists
from .timeline import fit, number

MOST = 100  # editions looked at
TURNED, LEFT = 20, 1200  # seconds between two songs in which a record was turned; after more it was left alone
LISTEN = 3600  # seconds between the starts of two songs, after which it is another listen
MARK = re.compile(r"([A-Za-z]+)(?:[ .-]?\d.*)?")


def split(release):
    """The sides of an edition in the order they play, as [record, [[title, seconds], ...]], or [] when it does not tell."""
    out, marks = [], []
    for record, medium in enumerate(release.get("media") or [], 1):
        if "vinyl" not in (medium.get("format") or "").lower():
            continue  # the CD that came with it
        before = None
        for track in medium.get("tracks") or []:
            mark = MARK.fullmatch(track.get("number") or "")
            if not mark:
                return []
            if mark[1] != before:
                before = mark[1]
                marks.append(before)
                out.append([record, []])
            out[-1][1].append([track.get("title") or "", length(track)])
    if len(set(marks)) == len(marks) and all(len(m) == 1 for m in marks):
        # Sets for a record changer have A and F on one record.
        out = [side for _, side in sorted(zip(marks, out), key=lambda pair: pair[0])]
    return out if len(out) > 1 else []


def look_up(musicbrainz, group_id):
    """The album's vinyl editions that differ in their sides, the most common first."""
    releases, offset, official = [], 0, lambda release: release.get("status") == "Official"
    while offset < MOST:
        answer = track_lists(musicbrainz, group_id, **({"offset": offset} if offset else {}))
        new = answer.get("releases", [])
        releases += new
        offset += len(new)
        if not new or any(split(r) for r in new if official(r)) or offset >= answer.get("release-count", 0):
            break
    seconds = {}  # an edition without lengths gets them from another one, also a CD
    for release in releases:
        for medium in release.get("media") or []:
            for track in medium.get("tracks") or []:
                for name in titles(track.get("title") or "") if length(track) else ():
                    seconds.setdefault(name, length(track))
    found, count = {}, Counter()
    for sides in filter(None, map(split, [r for r in releases if official(r)] or releases)):
        for _, tracks in sides:
            for track in tracks:
                track[1] = track[1] or next((seconds[name] for name in titles(track[0]) if name in seconds), None)
        key = tuple((record, tuple(titles(title) for title, _ in tracks)) for record, tracks in sides)
        found.setdefault(key, sides)
        count[key] += 1
    return [found[key] for key, _ in count.most_common(10)]


def numbering(tracks):
    """What gives the track number of each of some plays on these tracks (as flat() has them), or None."""
    order, printed = tuple(titles(title) for _, title, _ in tracks), [[title] for _, title, _ in tracks]
    return lambda plays: number(plays, order, printed)


def heard(tracks, pairs, found=None):
    """(track number, whether the record was turned after it, or it played on) for each of these pairs of plays that tells: two songs
    in a row on one side are within 8 seconds of the lengths MusicBrainz has, and turning a record over took 33 or more (measured
    on several records). found: the numbers, for the pairs of one listen: an album can hold a song twice."""
    out, numbers = [], numbering(tracks)
    for i, pair in enumerate(pairs):
        n, following = found[i:i + 2] if found else numbers(pair)
        if n and following == n + 1 and tracks[n - 1][2] and None not in (pair[0].get("began"), pair[1].get("began")):
            pause = pair[1]["began"] - pair[0]["began"] - tracks[n - 1][2]
            if -TURNED < pause <= LEFT:  # less is a start that was heard wrong
                out.append((n, pause >= TURNED))
    return out


def pauses(told):
    """{track number: whether the record is turned after it}. It has to be heard more often than playing on there, or one phone call
    would make a side of its own (Snowfall)."""
    count = Counter()
    for n, was in told:
        count[n] += 1 if was else -1
    return {n: more > 0 for n, more in count.items()}


def ends_of(sides):
    """The last track of each side but the last one."""
    return {sum(len(tracks) for _, tracks in sides[:i]) for i in range(1, len(sides))}


def flat(sides):
    return [(side, *track) for side, (_, tracks) in enumerate(sides) for track in tracks]


def whole(listing):
    """An album's track list ([title, artist, seconds] each) as one side."""
    return [[1, [[title, seconds] for title, _, seconds in listing]]]


def of(copy, editions, listings, plays):
    """The sides of a copy someone has ({kind, sides: songs on each}), with the songs of the edition that has as many and fits what
    plays; None when none has. A typed record has two sides on each. A CD without a number of songs is the edition that fits best."""
    counts = copy["sides"]
    if not counts:
        fits = sorted(map(whole, listings), key=lambda sides: len(sides[0][1]))  # as good as another: the shorter, as on the timeline
        return fits[choose(fits, plays)] if fits else None
    fits = [sides for sides in editions if copy["kind"] == "record" and [len(tracks) for _, tracks in sides] == counts] or [
        [[i // 2 + 1, songs[sum(counts[:i]):sum(counts[:i + 1])]] for i in range(len(counts))]
        for songs in [[track for _, tracks in sides for track in tracks] for sides in [*map(whole, listings), *editions]] if len(songs) == sum(counts)]
    return fits[choose(fits, plays)] if fits else None


def choose(copies, plays, last=0):
    """Which of these copies (each as its sides) plays, by the songs of this listen: the one that has the most of them, then the
    most in a row, then the one turned where it has to be, and not played on there, the last time that was heard. As good as another:
    the last one."""
    def score(i):
        tracks, ends = flat(copies[i]), ends_of(copies[i])
        found = numbering(tracks)(plays)
        told = heard(tracks, zip(plays, plays[1:]), found)
        return *fit(found), next((1 if was else -1 for n, was in reversed(told) if n in ends), 0), i == last
    return max(range(len(copies)), key=score)


def other_order(sides, listings, plays, pairs):
    """The track list whose order these songs have where this record's differs, or None: a later pressing with other songs, of which
    MusicBrainz has only the CD (Once Upon a Christmas: a side's end was foretold four minutes late). Only a jump
    back counts, not one from the end of a side to the start of one, where the record was turned over: a jump forward may be a song
    nobody recognized. Of earlier spins (pairs) only one where the record was turned: the others may have been a stream."""
    ends, record = ends_of(sides), flat(sides)
    starts, lasts, on_record = {1} | {n + 1 for n in ends}, ends | {len(record)}, numbering(record)
    back = lambda few: [pair for pair in few for a, b in [on_record(pair)] if a and b and b < a and not (a in lasts and b in starts)]
    row = lambda tracks, few: sum(bool(a) and b == a + 1 for a, b in map(numbering(tracks), few))
    now = list(zip(plays, plays[1:]))
    jumps, turned = back(now), back(pairs)
    if not listings or not jumps and not turned:
        return None

    def tells(listing):
        tracks = flat(whole(listing))
        return row(tracks, jumps) + sum(was for _, was in heard(tracks, turned)), row(tracks, now)
    best = max(listings, key=tells)
    told, in_a_row = tells(best)
    return best if told and in_a_row >= row(record, now) else None


def settled(told, total):
    """Whether sides learned from pauses can be relied on: every gap between two songs was heard, and each turn twice. One alone may
    have been the phone."""
    turned, times = pauses(told), Counter(n for n, was in told if was)
    return all(n in turned and (not turned[n] or times[n] > 1) for n in range(1, total))


def fitting(editions, plays, pairs, known=False):
    """The editions that have a song of these plays, the best first, each as (score, sides, tracks, found, told, turned, ends)."""
    out = []
    for sides in editions:
        tracks = flat(sides)
        found = numbering(tracks)(plays)
        told = heard(tracks, zip(plays, plays[1:]), found) if known else heard(tracks, pairs)
        turned, ends = pauses(told), ends_of(sides)
        score = (*fit(found), sum(turned.get(n, False) for n in ends), -sum(not turned.get(n, True) for n in ends))
        if score[0]:
            out.append((score, sides, tracks, found, told, turned, ends))
    return sorted(out, key=lambda one: one[0], reverse=True)


def detected(editions, plays, pairs, listings):
    """What all plays of an album (oldest first) say about the record someone has: {sides: songs on each, after: the songs it was
    turned after, learned: whether the sides come from that and not from an edition, sure: whether it can be no other one, straight:
    whether it played on where this one is turned, the last time}. Not turned yet it is the most common edition, a guess. None when
    nothing tells its sides."""
    editions, printed = editions or list(map(whole, listings)), bool(editions)
    first = [i for i, play in enumerate(plays) if not i or (play.get("began") or 0) - (plays[i - 1].get("began") or 0) > LISTEN]
    listens = [plays[a:b] for a, b in zip(first, [*first[1:], len(plays)])]
    # Only the listens in which it was turned, when there are: a longer edition streamed once has more of the songs.
    turns = {pair[0]["began"] for pair in pairs if any(was for sides in editions for _, was in heard(flat(sides), [pair]))}
    of_it = [play for listen in listens if any(play.get("began") in turns for play in listen) for play in listen]
    fits = fitting(editions, of_it or plays, pairs)
    if not fits:
        return {"sides": [len(tracks) for _, tracks in editions[0]], "after": [], "learned": False, "sure": False, "straight": False} if printed else None
    score, sides, tracks, _, told, turned, ends = fits[0]
    if printed and (listing := other_order(sides, listings, listens[-1], pairs)):
        return detected([], plays, pairs, [listing])
    after = sorted(n for n, was in turned.items() if was)
    learned = not ends.issuperset(after)
    cuts = [0, *sorted(ends.union(after)), len(tracks)]
    counts = [b - a for a, b in zip(cuts, cuts[1:])]
    if len(counts) < 2:
        return None
    alone = not any(other[0] == score and [len(songs) for _, songs in other[1]] != counts for other in fits[1:])
    return {"sides": counts, "after": after, "learned": learned,
            "sure": settled(told, len(tracks)) if learned else bool(after) and alone and all(turned.get(n, True) for n in ends),
            "straight": not after and not next((was for n, was in reversed(told) if n in ends), True)}


def playing(editions, plays, pairs=(), listings=(), known=False):
    """{ends: when the side that plays is over (epoch seconds), then: what comes next, last_song: whether it plays the side's
    last song, length: the side's, in seconds, place: {side: "A", track: the song's on that side, of: how many are on it}}, or None
    when not known. plays: the album's songs of this spin, oldest first. It goes by the song that plays, so one may start on any side
    or record. then: "flip", "change" (another record), "last" (all sides played), "side" (the set's last side, but it was not started
    at the first), or "end" (the album's, as nothing is turned over). place has no side then. It is None when the last song is not on
    the album, or when the sides were learned from pauses and are not settled: one more would make every letter after it wrong.

    A 45 rpm copy has the same songs on more sides, and MusicBrainz often has only the 33 (Julie Is Her Name). So
    the pauses heard, also in earlier spins (pairs), say which edition it is; when one fits none, the copy's own sides are learned
    from them, and nothing is said about a side until it was heard once. listings: the album's track lists as [title, artist,
    seconds], for one without a vinyl edition. known: this is the copy someone said they have, so there is nothing to
    learn, and only this listen's pauses count: the ones before may have been another copy, or a stream.

    Played on without a pause where it has to be turned, it is a stream or a CD, whatever it is shown as. Then it
    is taken for one until a turn is heard again."""
    fits = fitting(editions or map(whole, listings), plays, pairs, known)
    if not fits:
        return None
    _, sides, tracks, found, told, turned, ends = fits[0]
    if editions and not known and (listing := other_order(sides, listings, plays, pairs)):
        return playing([], plays, pairs, [listing])
    side_of, record_of = [side for side, *_ in tracks], [record for record, _ in sides]
    own = set() if known else {n for n, was in turned.items() if was} - ends  # turned where that edition is not
    if own:
        side_of = [sum(end < n for end in ends | own) for n in range(1, len(tracks) + 1)]
        record_of = [side // 2 for side in range(side_of[-1] + 1)]
    at, play = next((n, p) for n, p in zip(found[::-1], plays[::-1]) if n)
    if known and not ends or not next((was for n, was in reversed(told) if n in ends | own), True):
        then, side_of, stop = "end", [0] * len(tracks), len(tracks)
    else:
        here, count = side_of[at - 1], side_of[-1] + 1
        stop = max(n for n, side in enumerate(side_of, 1) if side == here)
        if count == 1 or own and any(n not in turned for n in range(at, min(stop + 1, len(tracks)))):
            return None
        first = side_of[next(n for n in found if n) - 1]  # the side it was started at; a side played again is no last one
        if here + 1 == count:
            then = "side" if first else "last"
        else:
            then = "last" if here + 1 == first else "flip" if record_of[here + 1] == record_of[here] else "change"
    rest = [seconds for *_, seconds in tracks[at - 1:stop]]
    if play.get("began") is None or None in rest:
        return None
    on = [n for n, side in enumerate(side_of, 1) if side == side_of[at - 1]]
    return {"ends": play["began"] + sum(rest), "then": then, "last_song": at == stop, "length": sum(tracks[n - 1][2] or 0 for n in on),
            "place": None if not found[-1] or own and not settled(told, len(tracks)) else {
                "side": None if then == "end" else chr(65 + side_of[at - 1]), "track": on.index(at) + 1, "of": len(on)}}
