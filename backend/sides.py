"""Which side of a record plays, and when it is over: for "Flip the record in 11 min" on the now-playing page. MusicBrainz numbers
the tracks of most vinyl editions by side (A1, A2, B1; some "I 1, II 1"); the pauses heard tell the sides of other copies."""
import re
import statistics
from collections import Counter

from .albums import length, titles, track_lists
from .timeline import echo, false_start, fit, number

MOST = 100  # editions looked at
SONG = 60  # seconds of a pause in which a song may have played that nobody recognized
TURNED, LEFT = 20, 1200  # seconds between two songs in which a record was turned; after more it was left alone
MISSED = 100, 150  # seconds between two songs long enough for a turn and one that nobody recognized: a side's last, or the next one's first
MORE, HALVED = "more", "halved"
WAYS = 6  # of dividing a listen into sides that are followed at a time; an evening with many pauses has thousands
LISTEN = 3600  # seconds between the starts of two songs, after which it is another listen
LONGEST, UNEVEN = 30 * 60, 1.5  # a side no flip has ended yet is believed up to this many seconds, when neither it nor the longest other one is this many times as long
LISTENS = 60  # of an album, the last ones, that tell what is on its sides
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


def look_up(musicbrainz, group_id, wanted=(), **more):
    """The album's vinyl editions that differ in their sides, the most common first. wanted: songs on each side of the ones someone
    has, which are looked for among all editions."""
    counts = lambda sides: [len(tracks) for _, tracks in sides]
    enough = lambda sides: counts(sides) in wanted if wanted else sides
    releases, offset, official = [], 0, lambda release: release.get("status") == "Official"
    while offset < MOST:
        answer = track_lists(musicbrainz, group_id, **({"offset": offset} if offset else {}), **more)
        new = answer.get("releases", [])
        releases += new
        offset += len(new)
        if not new or any(enough(split(r)) for r in new if official(r)) or offset >= answer.get("release-count", 0):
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
    ranked = [found[key] for key, _ in count.most_common()]
    return ranked[:10] + [sides for sides in ranked[10:] if counts(sides) in wanted]


def once(plays):
    """These plays, oldest first, without the echoes and the false starts: songs that did not play."""
    plays, out = list(plays), []
    for play, after in zip(plays, [*plays[1:], None]):
        if not (out and echo(out[-1], play) or after and false_start(play, after)):
            out.append(play)
    return out


def numbering(tracks):
    """What gives the track number of each of some plays on these tracks (as flat() has them), or None."""
    order, printed = tuple(titles(title) if title else frozenset() for _, title, _ in tracks), [[title] for _, title, _ in tracks]
    return lambda plays: number(plays, order, printed)


def medley(tracks, n, following, start, pair):
    """Whether the second of these songs is on the same track as the first, which started then: a medley is one track."""
    long, after = n and tracks[n - 1][2], pair[1].get("began")
    return bool(long and n == following and None not in (start, after) and start < after < start + long
                and not set(titles(pair[0]["title"])) & set(titles(pair[1]["title"])))


def heard(tracks, pairs, found=None, ends=()):
    """(track number, whether the record was turned after it, or it played on) for each of these pairs of plays that tells: two songs
    in a row on one side are within 8 seconds of the lengths MusicBrainz has, and turning a record over took 33 or more (measured
    on several records). found: the numbers, for the pairs of one listen: an album can hold a song twice.
    ends: the last songs of the sides. One that is listed too long would hide the turn, so the shorter of its two lengths counts."""
    out, numbers, track = [], numbering(tracks), (None, None)  # when a medley's last song started, and when its first
    for i, pair in enumerate(pairs):
        n, following = found[i:i + 2] if found else numbers(pair)
        start = pair[0].get("began")
        start = track[1] if start is not None and start == track[0] else start
        track = (pair[1].get("began"), start) if medley(tracks, n, following, start, pair) else (None, None)
        if n and following == n + 1 and tracks[n - 1][2] and None not in (start, pair[1].get("began")):
            pause = pair[1]["began"] - start - (min(tracks[n - 1][2], pair[0].get("length") or LISTEN) if n in ends else tracks[n - 1][2])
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


def played_on(told):
    """The track numbers after which the record played on more often than it was turned. As often, it may have been a stream once."""
    return {n for n in {n for n, _ in told} if 2 * sum(was for at, was in told if at == n) < sum(at == n for at, _ in told)}


def ends_of(sides):
    """The last track of each side but the last one."""
    return {sum(len(tracks) for _, tracks in sides[:i]) for i in range(1, len(sides))}


def flat(sides):
    return [(side, *track) for side, (_, tracks) in enumerate(sides) for track in tracks]


def whole(listing):
    """An album's track list ([title, artist, seconds] each) as one side."""
    return [[1, [[title, seconds] for title, _, seconds in listing]]]


def paired(count):
    """The record each side is on in a set for a record changer: the first and the last side share one, and so on inwards."""
    return [min(i, count - 1 - i) + 1 for i in range(count)]


def records(copy, editions):
    """The record each side of a copy is on: as someone said (changer), else as the first edition with these sides has it."""
    counts = copy["sides"]
    if copy.get("changer"):
        return paired(len(counts))
    told = [[record for record, _ in sides] for sides in editions if [len(tracks) for _, tracks in sides] == counts]
    return told[0] if told and "changer" not in copy else [i // 2 + 1 for i in range(len(counts))]


def is_paired(copy, editions):
    """Whether its records are those of a set for a record changer. With a CD in front, they begin at 2."""
    found = records(copy, editions)
    return found == found[::-1] and 2 * len(set(found)) == len(found)


def can_pair(copy):
    """Whether it can be a set for a record changer."""
    return copy["kind"] == "record" and len(copy["sides"]) > 3 and len(copy["sides"]) % 2 == 0


def of(copy, editions, listings, plays, before=(), others=(), told=None):
    """The sides of a copy someone has, as fitted() finds them, each on the record it is on."""
    sides = fitted(copy, editions, listings, plays, before, others, told)
    return [[record, tracks] for record, (_, tracks) in zip(records(copy, editions), sides)] if sides and copy["kind"] == "record" else sides


def others_of(copies, copy):
    """How many songs are on the sides of their other records of an album: a listen may be one of those."""
    return [one["sides"] for one in copies if one != copy and one["kind"] == "record" and one["sides"]]


def is_printed(copy, editions):
    """Whether an edition has as many songs on each side. Otherwise someone typed the numbers."""
    return any([len(tracks) for _, tracks in sides] == copy["sides"] for sides in editions)


def fitted(copy, editions, listings, plays, before, others=(), told=None):
    """The sides of a copy someone has ({kind, sides: songs on each}), with the songs of the edition that has as many and fits what
    plays, or with those its plays tell (learned); None when neither is known. A CD without a number of songs is the edition that fits best.
    before: all plays of the album. others, told: see learned(), and what it gave when that was asked already."""
    counts = copy["sides"]
    if not counts:
        fits = sorted(map(whole, listings), key=lambda sides: len(sides[0][1]))  # as good as another: the shorter, as on the timeline
        return fits[choose(fits, plays)] if fits else None
    fits = [sides for sides in editions if copy["kind"] == "record" and [len(tracks) for _, tracks in sides] == counts] or [
        [[i // 2 + 1, songs[sum(counts[:i]):sum(counts[:i + 1])]] for i in range(len(counts))]
        for songs in [[track for _, tracks in sides for track in tracks] for sides in [*map(whole, listings), *editions]] if len(songs) == sum(counts)]
    told, agrees = told or learned(counts, listings, editions, before or plays, others) if copy["kind"] == "record" else (None, None)
    printed = is_printed(copy, editions)  # else only a list has as many songs in all
    if not fits or agrees is False and not printed:
        return told and told(None)
    best = fits[choose(fits, plays)]
    if told and (other := told(best, printed)):
        return other
    # One song too many was typed (Amazon counts "Bonus Songs:" as one), and another edition has that many, in another order: what is
    # heard tells the order, this listen before all others, and the last side has the songs that are left.
    shorter = [songs for [(_, songs)] in map(whole, listings) if sum(counts[:-1]) < len(songs) < sum(counts)]
    in_a_row = lambda sides, heard: fit(numbering(flat(sides))(heard))[1]
    for heard in (plays, before) if shorter else ():
        songs = max(shorter, key=lambda songs: in_a_row([[1, songs]], heard))
        more = in_a_row([[1, songs]], heard) - in_a_row(best, heard)
        if more > 1:
            return [[i // 2 + 1, songs[sum(counts[:i]):sum(counts[:i + 1])]] for i in range(len(counts))]
        if more < -1:
            break
    return best


def lasts(lengths, play):
    """How long a song is. An album can have two of one name: then the length of the recording heard tells which one it was."""
    if lengths and max(lengths) - min(lengths) < TURNED:
        return lengths[0]
    return next((long for long in lengths if abs(long - (play.get("length") or 0)) < TURNED), play.get("length"))


def stretches(plays, tracks, seconds):
    """The songs of one listen, cut at its pauses: [[[track, seconds, play], ...], seconds of the pause after them: 0 at the end, None
    when the last one was not heard to its end, how long that song is if it was no pause at all: it is longer on another edition, or
    nobody knows its length]."""
    out, start = [], None
    for play, n in zip(plays, numbering(tracks)(plays)):
        began = play.get("began")
        if not n or out and out[-1][0][-1][0] == n:
            if n and set(titles(play["title"])) & set(titles(out[-1][0][-1][2]["title"])):
                start = began  # put on again: it lasts from here. Otherwise it is the next part of a medley
            continue
        if out:
            last = out[-1][0][-1]
            took = None if None in (start, began) else began - start
            lengths = [long for long in (last[2].get("length"), last[1], *seconds[last[0] - 1]) if long]
            long = took and next((long for long in lengths if abs(took - long) < TURNED), None)
            if took and not long and lengths and 0 < min(lengths) - took < SONG and took >= SONG:
                long = round(took)  # it fades out earlier here, or its last part was skipped: the next song is the next one all the same
            if long and not (last[2].get("length") and took - last[2]["length"] >= TURNED):
                last[1] = long
                out[-1][0].append([n, lasts(seconds[n - 1], play), play])
                start = began
                continue
            shorter = [long for long in lengths if took and long < took]
            out[-1][1:] = (took - shorter[0], long and round(took)) if shorter else (TURNED, round(took)) if took and not lengths else (None, None)
        out.append([[[n, lasts(seconds[n - 1], play), play]], 0, None])
        start = began
    return out


def parted(listen, counts, side, late, known, playing):
    """How this listen (stretches) falls on sides with this many songs, when it began on this one, after so many of its songs. A turn is
    where a side is full. Any other pause is only a pause, or in a longer one played a song that nobody recognized. known: the songs of the
    sides that are known. playing: whether it may go on; one that is over had its last side to the end rather than not. Gives (what speaks
    against it, [[side, its songs, whether it was turned before or after, whether there was a pause on it], ...], the side that was not
    full yet at the end and its songs, or None), or None when it can't be."""
    nobody = [None, None, None]
    # The best way to each point: {(side, songs on it so far, whether there was no pause on it): (against, full, songs, turned)}
    ways = {(side, late, True): (late and min(late, 2) + 1, [], [nobody] * late, False)}
    for i, (run, pause, none) in enumerate(listen):
        pause, mine, last, after = pause or 0, {n for n, *_ in run}, i + 1 == len(listen), {}

        def go(side, songs, sure, against, full, turned):
            key = side, len(songs), sure
            if key not in after or (against, -len(full)) < (after[key][0], -len(after[key][1])):
                after[key] = against, full, songs, turned
        for (side, _, sure), (against, full, songs, turned) in ways.items():
            songs = songs + run
            if len(songs) > counts[side]:
                continue
            against += sum(-1 if one == side else 4 for one, others in known.items() if alike_sides(mine, others)) + 4 * (side in known and not mine & known[side])
            if len(songs) < counts[side]:
                here = songs[:-1] + [[songs[-1][0], none if none >= SONG else None, songs[-1][2]]] if none else songs  # less: it was skipped
                go(side, here, sure and (last or bool(none)), against + (pause > 0 and not none), full, turned)
                if SONG <= pause <= LEFT / 2 and len(songs) + 1 < counts[side]:
                    go(side, songs + [[None, round(pause), None]], False, against + 1, full, turned)
            over = last and not playing  # it was heard to the end, or its last song was the one not recognized
            for songs, more in ((songs, 0), (songs + [nobody], 1)):
                if len(songs) != counts[side] or more and pause < MISSED[0] and not over:
                    continue
                filled = full + [[side, songs, turned or not last and not none, not sure]]
                again = last or alike_sides({n for n, *_ in songs}, {n for n, *_ in listen[i + 1][0]})
                to_next, back = (side + 1) % len(counts), side - 1  # or back to the first side of this record
                for to, unusual in [(side, 0)] if again else [(to_next, 0), (back, 1)] if side % 2 and back != to_next else [(to_next, 0)]:
                    go(to, [], True, against + more * (1.5 if last else 1) + unusual, filled, not last and not none)
                    if pause >= MISSED[1] and not more:  # the first song after the turn was the one not recognized
                        go(to, [nobody], True, against + 1 + unusual, filled, not none)
        ways = dict(sorted(after.items(), key=lambda way: way[1][0])[:WAYS])
    found = [(against + 2 * (bool(songs) and not playing), full, (side, songs) if songs and sure else None) for (side, _, sure), (against, full, songs, _) in ways.items()]
    return min(found, key=lambda way: (way[0], -len(way[1])), default=None)


def by_record(counts, listens):
    """Whether someone typed the songs of each record, not of each side (10+9 for 4+6+6+3): all of these sides were turned in the middle, at the same
    place in two listens, and seldom played on there (a stream of it all tells nothing). Two sides with the right numbers have more songs together
    than the shorter one, so they never look like that. Only exact numbers count: a live album or a short song nobody recognizes has pauses at the
    same places too. Those last as long each time, to a few seconds; a turn by hand doesn't."""
    often = {}
    through = Counter(n for listen in listens for run, *_ in listen if len(run) <= max(counts) for n, *_ in run[:-1])
    for listen in listens:
        if len(listen) % 2 or len(listen) > 2 * len(counts):
            continue
        for (first, pause, _), (second, *_) in zip(listen[::2], listen[1::2]):
            if pause >= 30 and (songs := len(first) + len(second)) in counts:  # no song that is listed a bit too short
                often.setdefault((first[-1][0], songs), []).append(pause)
    turns = {at: pauses for at, pauses in often.items() if len(pauses) > max(1, through[at[0]])}
    return not Counter(counts) - Counter(songs for _, songs in turns) and any(max(pauses) - min(pauses) > 5 for pauses in turns.values())


def possible(listen, counts, home=False, hidden=0, shortest=LEFT):
    """Whether this listen can fall on sides with this many songs at all, whatever is likely (parted). Someone may leave sides out: the next
    one is then on a later record. home: it begins with side A. hidden: how many songs of the record were never recognized, so
    that a pause of that many seconds (shortest) can hold them."""
    room = sum(counts) - len({n for run, *_ in listen for n, *_ in run})  # songs they did not play: enough for a side left out?
    ways = {(0, 0, 0)} if home else {(side, late, 0) for side, count in enumerate(counts) for late in range(count)}
    for i, (run, pause) in enumerate(listen):
        after, most = set(), hidden if (pause or 0) >= shortest else 0
        again = i + 1 < len(listen) and any(alike_sides({n for n, *_ in listen[i + 1][0]}, {n for n, *_ in one}) for one, *_ in listen[:i + 1])
        for side, songs, came in ways:  # 1: from the other side of this record, -1: from its second side to its first
            songs += len(run)
            for unheard in range(most + 1):
                if songs + unheard > counts[side]:
                    break
                after.add((side, songs + unheard, came))  # only a pause, or it is over
                if songs + unheard == counts[side]:
                    later = side + 2 - side % 2  # the next record
                    left_out = [to for to in range(later, len(counts)) if sum(counts[side + 1 + (came < 0):to]) <= room]
                    for to in {(side + 1) % len(counts), *([side - 1] if side % 2 and (not came or again) else []), *left_out, *([side] if again else [])}:
                        after.update((to, first, to - side if to // 2 == side // 2 else 0) for first in range(most - unheard + 1) if first < counts[to])
        ways = after
    return bool(ways)


def alike_sides(some, others):
    """Whether these are the same songs, mostly."""
    some, others = {n for n in some if n}, {n for n in others if n}
    return 2 * len(some & others) > min(len(some), len(others))


def learned(counts, listings, editions, plays, others=(), over=False):
    """For a record with this many songs on each side: what its own plays say about which songs those are, as many versions are in no
    database (Songs for Swingin' Lovers! with 6+6 songs, typed in, where MusicBrainz has 8+7). The numbers tell which of a listen's
    pauses were turns (parted). The listen with the most sides tells which is which, and the others are laid on that; a stream plays
    on, so it falls on no side.
    Gives a function: told(None) are the sides, with "" for the songs nobody knows yet, or None when none is known; told(best) are they
    when they have other songs or another order than on this edition, else None. printed: whether it is one with these sides, so more has to
    speak against it (strays). A list with as many songs in all is right as long as they are heard in its order, wherever there was a
    pause: the numbers alone make its sides. And whether listens fit these numbers: None when none could tell. others: the numbers of
    their other copies of this album, as a listen may be one of those. MORE when they may be too high: the countdown says around then. HALVED: by_record. over: whether nothing plays any more."""
    pool = {}
    for songs in [[[title, seconds] for title, _, seconds in listing] for listing in listings] + [[track for _, tracks in sides for track in tracks] for sides in editions]:
        for title, seconds in songs:
            known = next((pool[name] for name in titles(title) if name in pool), [title, []])
            known[1] += [seconds] if seconds else []
            pool.update((name, known) for name in titles(title) if name not in pool)
    first = set().union(*(titles(songs[0][0]) for songs in (listings[0] if listings else (), editions[0][0][1] if editions else ()) if songs))
    tracks, plays = [(0, *track) for track in {id(track): track for track in pool.values()}.values()], list(plays)
    listed, more = len(tracks), set()  # only this version may have it
    for play, n in zip(plays, numbering(tracks)(plays)):
        if not n and not more & set(titles(play["title"])):
            more.update(titles(play["title"]))
            tracks.append((0, play["title"], [play["length"]] if play.get("length") else []))
    twice = {n for songs in listings for n, often in Counter(numbering(tracks)([{"title": title} for title, *_ in songs])).items() if often > 1}  # two songs of one name
    seconds, opens = [track[2] for track in tracks], {n for n, track in enumerate(tracks, 1) if titles(track[1]) & first}
    starts = [i for i, play in enumerate(plays) if not i or (play.get("began") or 0) - (plays[i - 1].get("began") or 0) > LISTEN][-LISTENS:]
    listens = []  # [its stretches, whether it is the one that plays]: a new one begins where a song was not heard to its end
    for a, b in zip(starts, [*starts[1:], len(plays)]):
        parts = [[]]
        for stretch in stretches(plays[a:b], tracks, seconds):
            parts[-1].append(stretch)
            if stretch[1] is None:
                parts.append([])
        listens += [[part, False] for part in parts if part]
    if listens and listens[-1][0][-1][1] is not None and not over:
        listens[-1][1] = True
    names = lambda run: tuple(n for n, *_ in run)
    every = range(len(counts))

    def ways(listen, playing, known, begins=every):
        """Every way it falls on the sides, the best first, as (what speaks against it, late, side, ...): see parted()."""
        heard, out = [sum(len(run) for run, *_ in listen[:i + 1]) for i in range(len(listen))], []
        for side in begins:
            for late in {0, 1, *(counts[side] - n for n in heard)}:  # begun later than that, its first side has to be full at a pause
                if 0 <= late < counts[side] and not (late and listen[0][0][0][0] in opens) and (way := parted(listen, counts, side, late, known, playing)):
                    out.append((way[0], late, side, *way[1:]))
        return sorted(out, key=lambda way: way[:3])

    def lay(order, anchor):
        """The sides, when the first of these listens began on this one: ({side: {its tracks: [how often, when last, the run]}}, the side that
        plays now and its songs so far, how many listens began at side A)."""
        heard_of, now, at_a, known = {}, None, 0, {}
        for when in order:
            listen, playing = listens[when]
            opener = listen[0][0][0][0] in opens
            found = ways(listen, playing, known, every if known else [anchor])
            if known and not any(alike_sides({n for n, *_ in run}, there) for run, *_ in listen for there in known.values()):  # none of its songs is on a side that is known
                left = [side for side in every if side not in known]
                next_ = left[:1] if len(left) == 1 or left and left[0] % 2 == 0 and left == list(range(left[0], len(counts))) else []
                found = [way for way in found if way[1] == 0 and way[2] in ([0] if opener and 0 in left else next_)]
            if not found or not known and when != order[0] and not opener:
                continue
            _, late, side, full, rest = found[0]
            at_a += side == 0 and not late
            for number, (side, run, turned, paused) in enumerate(full):
                goes_on = playing and not rest and number + 1 == len(full)  # it may be a stream, so it counts only while nothing else is known
                if late > 1 and not number or goes_on and (paused or None in names(run)):
                    continue  # it was not heard from its beginning, or the pause can have been the turn, or a song nobody recognized
                here = heard_of.setdefault(side, {}).setdefault(names(run), [0, 0, run, []])
                here[0] += 1 if turned else 0 if goes_on else .5
                here[1] = max(here[1], when)
                here[3].append([long for _, long, _ in run])
            if playing and rest and None not in names(rest[1]):
                now = rest
            known = {side: {n for n in names(usual(heard_of, side)) if n} for side in heard_of}
        return heard_of, now, at_a

    def usual(heard_of, side):
        """What was heard most often of this side. A listen that missed a song speaks for the same songs, and gets it from the others."""
        runs, fits = heard_of.get(side, {}), lambda a, b: all(None in pair or pair[0] == pair[1] for pair in zip(a, b))
        best = max(runs, key=lambda one: (sum(runs[other][0] for other in runs if fits(one, other)), -one.count(None), runs[one][1]), default=None)
        others = sorted((runs[one] for one in runs if best and fits(one, best)), key=lambda here: here[:2], reverse=True)

        def long(i, own):
            """How long it was most of the time: once, its last part may have been skipped."""
            all_of_it = [lengths[i] for here in others if here[2][i][0] for lengths in here[3] if lengths[i]]
            return statistics.median_high(all_of_it) if all_of_it else own
        return [[song[0], long(i, song[1]), song[2]] for i, own in enumerate(runs[best][2])
                for song in [own if own[0] else next((run[i] for _, _, run, _ in others if run[i][0]), own)]] if best else None

    # Those that tell which side is which: the most sides, then one that starts with the album's first song. A single side only then.
    sizes = {}  # (how many sides it has, -1 when it falls on none, whether it starts with that song, the best way from each side)
    for when, (listen, playing) in enumerate(listens):
        best = {way[2]: way for way in ways(listen, playing, {})[::-1]}
        sizes[when] = next((len(way[3]) - (way[1] > 1) for way in sorted(best.values(), key=lambda way: way[:3])), -1), listen[0][0][0][0] in opens, best
    ranked = sorted((when for when in sizes if sizes[when][0] >= 0), key=lambda when: (-sizes[when][0], -sizes[when][1], when))
    heard_of, now = {}, None
    for anchor in (when for when in ranked if sizes[when][1] or len(listens[when][0]) > 1):
        order = [anchor, *(when for when in ranked if when != anchor)]
        # It began at side A, or where that puts the album's first song at the start of side A: what the other listens fit better.
        opened = {side: any(on == 0 and run[0][0] in opens for on, run, *_ in [*way[3], *filter(None, [way[4]])]) for side, way in sizes[anchor][2].items() if way[1] < 2}
        nobody_knows = not any(n in opens for listen, _ in listens for run, *_ in listen for n, *_ in run)  # that song is not on this version: where most listens began
        laid = {side: lay(order, side) for side in opened if side == 0 or opened[side] or nobody_knows}
        if laid:
            heard_of, now, _ = laid[max(laid, key=lambda side: (laid[side][2] + 1.5 * opened[side], -side))]
            break  # else nothing says where it began
    agrees = judged(counts, listens, seconds, listed, opens, others) if not twice else None
    played = [{n for run, *_ in listen for n in names(run)} for listen, _ in listens if len(listen) >= len(counts) and not any(possible([one[:2] for one in listen], other) for other in others)]
    if not twice and 0 < sum(counts) - len(tracks) <= 2 and played.count(set(range(1, len(tracks) + 1))) > 2:
        agrees = MORE  # all of it was played three times, and more songs were typed than anyone knows of
    if agrees is not False and by_record(counts, [listen for listen, playing in listens if not playing and not any(possible([one[:2] for one in listen], other) for other in others)]):
        agrees = HALVED

    def told(best, printed=False):
        if agrees is False:
            return None
        out = [usual(heard_of, side) for side in every]
        if best:
            on_it = [[next((n for n, track in enumerate(tracks, 1) if titles(track[1]) & titles(title)), None) for title, _ in songs] for _, songs in best]
            count = Counter(n for run in out if run for n in names(run) if n)
            # A song heard wrong is there twice then, or it is one that no list has. Another version has its songs once each.
            out = [run if run and all(count[n] < 2 for n in names(run) if n) else None for run in out]
            strange = {side: sum(n not in there and n <= listed for n in names(run) if n) for side, (run, there) in enumerate(zip(out, on_it)) if run}
            moved, again = sum(strange.values()), any(n and max(here[0] for here in heard_of[side].values()) > 1 for side, n in strange.items())
            turned_round = any(run and set(names(run)) == set(there) and list(names(run)) != there for run, there in zip(out, on_it))
            order, own = flat(best), [[play for *_, play in run or () if play] for run in out]
            at = {n: i for i, n in enumerate(n for there in on_it for n in there) if n}
            odd = {(when, a, b) for when, (listen, _) in enumerate(listens) for run, *_ in listen for a, b in zip(names(run), names(run)[1:]) if a in at and b in at and at[b] != at[a] + 1}
            if len(odd) < 2 or moved < 2 and not turned_round and not again or printed and not any(strays(order, some, numbering(order)(some)) for some in own):
                return None
        else:
            for side, run in enumerate(out):
                if run and any(other and alike_sides(names(run), names(other)) for other in out[:side]):
                    out[side] = None
            if now:
                side, run = now
                sure = out[side] and max(heard_of[side].values(), key=lambda here: here[0])[0] >= 1
                if not out[side] or not sure and names(run) != names(out[side])[:len(run)]:
                    out[side] = run
            seen = Counter()  # a song is on a record once, if the album has it once: where it was heard less often it was another one
            for side in sorted((side for side in every if out[side]), key=lambda side: -max((here[0] for here in heard_of.get(side, {}).values()), default=0)):
                seen.update({n for n in names(out[side]) if n})
                out[side] = [song if not song[0] or song[0] in twice or seen[song[0]] == 1 and song[0] not in names(out[side][:i]) else [None, None, None] for i, song in enumerate(out[side])]
        if not any(out):
            return None
        songs = lambda run: [[tracks[n - 1][1] if n else "", long] for n, long, _ in run]
        return [[side // 2 + 1, songs(run) + [["", None]] * (counts[side] - len(run)) if run else
                 best[side][1] if best and not moved else [["", None]] * counts[side]] for side, run in enumerate(out)]
    return told, agrees


def judged(counts, listens, seconds, listed, opens, others):
    """Whether the listens in which the record was turned fit these numbers: True when one that is over does, False when more of them were
    turned at one and the same place and can't, else None. Once may have been a stream that was paused."""
    def cut(listen):
        """Its songs up to each pause, and also up to each song that is shorter by one of its lengths: a turn after it did not show then."""
        for run, pause, _ in listen:
            part = []
            for n, long, play in run:
                part.append((n, long, play))
                if len(part) < len(run) and long and min([play.get("length") or long, *seconds[n - 1]]) <= long - TURNED:
                    yield part, TURNED
                    part = []
            if part:
                yield part, pause
    names = [[n for run, *_ in listen for n, *_ in run] for listen, _ in listens]
    turns = []  # of each listen, the songs it was turned after
    for listen, _ in listens:
        turns.append({run[-1][0] for (run, pause, none), (following, *_) in zip(listen, listen[1:]) if pause and not none and not (
            following[0][0] == run[-1][0] + 2 <= listed and any(abs(pause - long) < TURNED for long in seconds[run[-1][0]]))})  # the song between them on the list was not recognized
    turned = [when for when, some in enumerate(turns) if some]
    begun = sum(names[when][0] in opens for when in turned)
    home = begun > 1 and 2 * begun > len(turned)  # they put on side A first, and it starts with the album's first song
    skipped = listed - len({n for one in names for n in one if n <= listed}) if sum(counts) == listed else 0  # songs they never play, which leaves no pause
    wrong, fits = Counter(), 0
    for when in turned:
        listen, at_a, hidden = [*cut(listens[when][0])], home and names[when][0] in opens, min(3, max(0, sum(counts) - len(set(names[when]))))
        shortest = min([MISSED[0], *(long for n in range(1, listed + 1) if n not in names[when] for long in seconds[n - 1])]) - 8
        if possible(listen, counts, at_a):
            fits += not listens[when][1] and any(len(run) == counts[side] for side in ([0] if at_a else range(len(counts))) for run, *_ in listen[:-1])
        elif not possible(listen, counts, at_a, hidden, shortest) and not (0 < skipped < 3 and possible(listen, counts, at_a, skipped, 0)) and not any(possible(listen, other) for other in others):
            wrong.update(turns[when])
    return False if max(wrong.values(), default=0) > 1 + 3 * fits else True if fits else None


def unknown(copy):
    """Whether a copy (as its sides) has songs that nobody knows yet (learned). One that is never recognized is known by its length."""
    return any(not title and not long for _, tracks in copy for title, long in tracks)


def to_learn(copy):
    """Whether playing it can still tell songs of a copy (as its sides). The one song of a side that is missing may never be recognized."""
    lacks = [(sum(not title and not long for title, long in tracks), len(tracks)) for _, tracks in copy or ()]
    return not copy or any(n > 1 or n == of_it for n, of_it in lacks)


def misfit(copy, editions, listings, plays, others=(), told=None):
    """Whether no listen in which the record was turned fits the songs someone typed for each side: 5+7, where it has 6+6."""
    return copy["kind"] == "record" and not is_printed(copy, editions) and (told or learned(copy["sides"], listings, editions, plays, others))[1] in (False, MORE)


def halved(copy, editions, told):
    """Whether the songs someone typed look like those of each record (by_record). told: what learned() gave."""
    return copy["kind"] == "record" and not is_printed(copy, editions) and told[1] == HALVED


def unsure(copy, plays):
    """Whether one of these songs may be one of those."""
    return unknown(copy) and None in numbering(flat(copy))(plays)


def was_turned(told, ends):
    """Whether a copy someone has was turned at its sides' ends (True) or played on there (False) in this listen; None when no end was
    heard. One of each is a record: a song heard wrong makes it seem to play on more easily than a pause falls on a side's end."""
    turns = [was for n, was in told if n in ends]
    return 2 * sum(turns) >= len(turns) if turns else None


def choose(copies, plays, last=0):
    """Which of these copies (each as its sides) plays, by the songs of this listen: the one that has the most of them, then the
    most in a row, then the one turned where it has to be, and not played on there. As good as another: the last one."""
    def score(i):
        tracks, ends = flat(copies[i]), ends_of(copies[i])
        found = numbering(tracks)(plays)
        told = heard(tracks, zip(plays, plays[1:]), found)
        return *fit(found), {True: 1, False: -1}.get(was_turned(told, ends), 0), i == last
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


def learning(plays, pairs, listings):
    """Whether the sides of an album without a vinyl edition are still being learned: not once every pause is known, so also not
    for one that always played straight through, as a stream does."""
    fits = fitting(map(whole, listings), plays, pairs)
    return bool(fits) and not settled(fits[0][4], len(fits[0][2]))


def fitting(editions, plays, pairs, known=False):
    """The editions that have a song of these plays, the best first, each as (score, sides, tracks, found, told, turned, ends)."""
    out = []
    for sides in editions:
        tracks = flat(sides)
        found = numbering(tracks)(plays)
        ends = ends_of(sides)
        told = heard(tracks, zip(plays, plays[1:]), found, ends) if known else heard(tracks, pairs)
        turned = pauses(told)
        score = (*fit(found), sum(turned.get(n, False) for n in ends), -sum(not turned.get(n, True) for n in ends))
        if score[0]:
            out.append((score, sides, tracks, found, told, turned, ends))
    return sorted(out, key=lambda one: one[0], reverse=True)


def detected(editions, plays, pairs, listings, guess=False):
    """What all plays of an album (oldest first) say about the record someone has: {sides: songs on each, after: the songs it was
    turned after, learned: whether the sides come from that and not from an edition, sure: whether it can be no other one, straight:
    whether it played on where this one is turned, the last time}. Not turned yet it is the most common edition, a guess. None when
    nothing tells its sides. guess: as in playing()."""
    if guess and refuted(editions, plays, pairs, listings):
        editions = []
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
    if learned:  # where it played on, this record has no end, whatever the edition says
        ends = ends - played_on(told)
    cuts = [0, *sorted(ends.union(after)), len(tracks)]
    counts = [b - a for a, b in zip(cuts, cuts[1:])]
    if len(counts) < 2:
        return None
    alone = not any(other[0] == score and [len(songs) for _, songs in other[1]] != counts for other in fits[1:])
    return {"sides": counts, "after": after, "learned": learned,
            "sure": settled(told, len(tracks)) if learned else bool(after) and alone and all(turned.get(n, True) for n in ends),
            "straight": not after and not next((was for n, was in reversed(told) if n in ends), True)}


def strays(tracks, plays, found):
    """Whether songs right after each other come in another order than on these tracks: another version of the album, or a shuffled
    stream. Its sides end elsewhere then (Songs for Swingin' Lovers!, 6+6 songs, picked as the one of 8+7: "Flip the record in 9 min" when
    its side was over). One song heard wrong makes two such steps, so there have to be more of them than of the others."""
    steps = [following == n + 1 for a, b, n, following in zip(plays, plays[1:], found, found[1:])
             if n and following and n != following and tracks[n - 1][2] and None not in (a.get("began"), b.get("began"))
             and abs(b["began"] - a["began"] - tracks[n - 1][2]) < TURNED]
    return steps.count(False) > max(1, steps.count(True))


def another(copy, plays):
    """Whether the last listen of all plays of an album, oldest first, says that this copy (as its sides) is another one (strays)."""
    first = max((i for i in range(1, len(plays)) if (plays[i].get("began") or 0) - (plays[i - 1].get("began") or 0) > LISTEN), default=0)
    return strays(flat(copy), plays[first:], numbering(flat(copy))(plays[first:]))


def untried(tracks, at, stop, plays):
    """Whether two songs in a row, from the one before this to the side's end, were never heard in a row, without a turn: then only a list says that they are.
    A stream that played on where the record is turned says nothing of a record."""
    ends, heard_so = {n for n in range(1, len(tracks)) if tracks[n - 1][0] != tracks[n][0]}, set()
    starts = [i for i, play in enumerate(plays) if not i or (play.get("began") or 0) - (plays[i - 1].get("began") or 0) > LISTEN]
    for a, b in zip(starts, [*starts[1:], len(plays)]):
        found = numbering(tracks)(plays[a:b])
        told = heard(tracks, zip(plays[a:b], plays[a + 1:b]), found, ends)
        if was_turned(told, ends) is not False:
            heard_so.update({*zip(found, found[1:])} - {(n, n + 1) for n, was in told if was})
    return not {(n, n + 1) for n in range(max(at - 1, 1), stop) if n not in ends} <= heard_so


def refuted(editions, plays, pairs, listings=()):
    """Whether someone turned their record where the one of these editions that fits best ends no side: then theirs is another one. Love
    Actually is 5+5+5+5 on Discogs, and one with 4+4+4+5 would never get a countdown. One phone call is taken back by the next listen (pauses).
    So it is when they turned it after or before a song that one lacks: Discogs lists some records with songs missing."""
    for _, _, tracks, _, _, turned, ends in fitting(editions, plays, pairs)[:1]:
        numbers = numbering(tracks)
        missing = [pair for pair in pairs if None in numbers(pair)]
        return any(was and n not in ends for n, was in turned.items()) or any(
            any(pauses(heard(flat(whole(listing)), missing)).values()) for listing in listings if len(listing) > len(tracks))  # as many: it only has another name there
    return False


def playing(editions, plays, pairs=(), listings=(), known=False, before=None, printed=False, guess=False):
    """{ends: when the side that plays is over (epoch seconds), about: only there when that is a guess, then: what comes next, last_song: whether it plays the side's
    last song, length: the side's, in seconds, place: {side: "A", track: the song's on that side, of: how many are on it}}, or None
    when not known. plays: the album's songs of this spin, oldest first. It goes by the song that plays, so one may start on any side
    or record. then: "flip", "change" (another record), "last" (all sides played), "side" (the set's last side, but it was not started
    at the first), or "end" (the album's, as nothing is turned over). place has no side then. It is None when the last song is not on
    the album, or when the songs come in another order (strays), or when the sides were learned from pauses and are not settled: one more would make every letter after it wrong.

    A 45 rpm copy has the same songs on more sides, and MusicBrainz often has only the 33 (Julie Is Her Name). So
    the pauses heard, also in earlier spins (pairs), say which edition it is; when one fits none, the copy's own sides are learned
    from them. Nothing is said about a side until it was heard once, or only about, when no edition tells the sides and this one is as
    long as a side can be (Alexandria the Great, flipped once after 5 of 10 songs). listings: the album's track lists as [title, artist,
    seconds], for one without a vinyl edition. known: this is the copy someone said they have, so there is nothing to
    learn, and only this listen's pauses count: the ones before may have been another copy, or a stream. before: all plays of the album, for a
    copy whose sides someone typed: which songs come next is a guess until they were heard in that order (untried). printed: an edition has sides, though in another order.
    guess: nobody picked these editions (Api.ask_sides): while others fit as well and turn this side elsewhere, it is only about, and
    what was heard of the record counts more (refuted).

    Played on without a pause where it has to be turned, it is a stream or a CD, whatever it is shown as. Then it
    is taken for one until a turn is heard again. A copy someone has goes by all of this listen (was_turned)."""
    if guess and refuted(editions, plays, pairs, listings):
        editions, guess = [], False
    fits = fitting(editions or map(whole, listings), plays, pairs, known)
    if not fits:
        return None
    _, sides, tracks, found, told, turned, ends = fits[0]
    if editions and not known and (listing := other_order(sides, listings, plays, pairs)):
        return playing([], plays, pairs, [listing], printed=not guess)
    if strays(tracks, plays, found) or None in (found[0], *found[-2:]) and unknown(sides):  # a song nobody knows can have the name of one on another side
        return None
    side_of, record_of = [side for side, *_ in tracks], [record for record, _ in sides]
    own = set() if known else {n for n, was in turned.items() if was} - ends  # turned where that edition is not
    if own:
        ends = ends - played_on(told)  # where it played on, this record has no end, whatever the edition says
        side_of = [sum(end < n for end in ends | own) for n in range(1, len(tracks) + 1)]
        record_of = [side // 2 for side in range(side_of[-1] + 1)]
    i = max(i for i, n in enumerate(found) if n)
    at, began = found[i], plays[i].get("began")
    while i and medley(tracks, found[i - 1], at, plays[i - 1].get("began"), plays[i - 1:i + 1]):
        i, began = i - 1, plays[i - 1]["began"]
    if (not ends or was_turned(told, ends) is False) if known else not next((was for n, was in reversed(told) if n in ends | own), True):
        then, side_of, stop, early = "end", [0] * len(tracks), len(tracks), False
    else:
        here, count = side_of[at - 1], side_of[-1] + 1
        stop = max(n for n, side in enumerate(side_of, 1) if side == here)
        early = own and any(n not in turned for n in range(at, min(stop + 1, len(tracks))))
        if count == 1 or early and (editions or printed):
            return None
        if early:
            long = [sum(seconds or 0 for side, (*_, seconds) in zip(side_of, tracks) if side == one) for one in range(count)]
            other = max(long[:here] + long[here + 1:])
            if not other / UNEVEN <= long[here] <= min(LONGEST, other * UNEVEN):
                return None
        first = side_of[next(n for n in found if n) - 1]  # the side it was started at; a side played again is no last one
        if here + 1 == count:
            then = "side" if first else "last"
        else:
            then = "last" if here + 1 == first else "flip" if record_of[here + 1] == record_of[here] else "change"
    if then == "end":  # one that played on may be turned where nobody heard it yet
        doubt = guess and any(n not in turned for n in range(1, len(tracks)))
    else:  # turned there only once, and that makes an odd number of sides: one of the turns was the phone
        doubt = stop in own and side_of[-1] % 2 == 0 and sum(was for n, was in told if n == stop) == 1
    if guess and then != "end":
        ends_at = lambda sides, n: min(end for end in ends_of(sides) | {len(flat(sides))} if end >= n)
        early = early or any(one[0] == fits[0][0] and (n := one[3][i]) and ends_at(one[1], n) - n != stop - at for one in fits[1:])
    # A guess when a song of this side is not known: the others may be one place further then.
    about = None in [seconds for side, (*_, seconds) in zip(side_of, tracks) if side == side_of[at - 1]] and unknown(sides)
    if about:  # the songs still to come are not known yet, only how many: as long as those of the album that were not heard are on average
        names = {name for _, title, _ in tracks if title for name in titles(title)}
        others = [seconds for listing in listings for title, _, seconds in listing if seconds and not names & titles(title)]
        tracks = [(*track[:2], track[2] or others and round(sum(others) / len(others)) or None) for track in tracks]
    rest = [seconds for *_, seconds in tracks[at - 1:stop]]
    if began is None or None in rest:
        return None
    on = [n for n, side in enumerate(side_of, 1) if side == side_of[at - 1]]
    return {"ends": began + sum(rest), "then": then, "last_song": at == stop, "length": sum(tracks[n - 1][2] or 0 for n in on),
            "place": None if not found[-1] or own and not settled(told, len(tracks)) else {
                "side": None if then == "end" else chr(65 + side_of[at - 1]), "track": on.index(at) + 1, "of": len(on)}} | (
                {"about": True} if about or early or doubt or before is not None and (then != "end" or any(was for _, was in told)) and untried(tracks, at, stop, before) else {})
