"""Turns the play history into the timeline: songs on their own, and albums as branches with their songs.

An album is two or more songs in a row that matched it. The songs just before it that its track list puts there belong
to it too: they played before it was recognized. Songs put on an album by hand, or taken off one (chosen, see
regroup.py), stay as they were put. Its other tracks are listed as unheard: at once when it skips them between
two songs that were heard, and before the first and after the last one when the record is over."""
import re
from collections import Counter
from types import SimpleNamespace

from .albums import REACH, RESUMES, alike, called, near, nearly_in_order, norm, same_artist, shares_artist, titles, turns

BREAK = 3600  # seconds of quiet after which the same album is another spin, unless it goes on where it stopped
ONCE = 120  # seconds within which a song stored twice in a row was played once
CHANGE = 60  # seconds from when a song was last heard to the next one's first match, too short to change records
THROUGH = 30  # seconds by which the tracks between two songs may be longer or shorter, to say that they played
FULL = 30  # tracks up to which an album is listed whole: a box set would bury the few that were heard


def song(play):
    return SimpleNamespace(title=play["title"] or "", also=play.get("also", frozenset()))


def same_song(a, b):
    return alike(called(song(a)), called(song(b)))


class Branch:
    def __init__(self, group_id, seen):
        self.group_id = group_id
        self.title, self.artist, self.orders, self.several, self.listing = seen or ("", "", (), False, [])
        self.plays = []  # (play, how): "album", "own" (it kept another cover) or "other" (a song in between)

    def songs(self):
        return [p for p, how in self.plays if how != "other"]

    def follows(self, before, after, reach=None):
        """Whether the track list has after soon behind before: the very next track on a record by several artists."""
        reach = reach or (1 if self.several else REACH)
        return any(nearly_in_order(order, song(before), song(after), reach) for order in self.orders)

    def turned(self, last, play):
        """Whether it was turned over from its last side to its first one."""
        return any(turns(order, song(last), song(play)) for order in self.orders)

    def near(self, a, b):
        return any(near(order, song(a), song(b)) for order in self.orders)

    def again(self, last, play):
        """Whether a song heard before starts another spin: after an edition's last track, or from the first one once most of
        the album was over. Else someone went back to it, or plays a side twice."""
        before, names = called(song(last)), called(song(play))
        opens = any(order and alike(names, order[0]) for order in self.orders) or same_song(self.songs()[0], play)
        return not self.orders or any(alike(before, track) and (i == len(order) or opens and 3 * i > 2 * len(order))
                                      for order in self.orders for i, track in enumerate(order, 1))

    def fits(self, play, gap, after=None):
        """Whether the album goes on with this song; after: the one that follows it, if any."""
        songs, names = self.songs(), called(song(play))
        last, quiet = songs[-1], gap(songs[-1], play)
        ours, same = play["release_group"] == self.group_id, same_song(last, play)
        heard = sum(alike(called(song(p)), names) for p in songs)
        if play.get("chosen"):
            return ours and quiet <= BREAK and not (heard and not same and self.again(last, play))
        if last.get("chosen") and play["release_group"] and not ours:
            return False
        if quiet > BREAK:
            # Hours later it goes on where it stopped. Songs that kept another cover take two: a playlist can hold one.
            # One edition of Rumours has its sides swapped, so there its last song is followed by the first.
            return quiet <= RESUMES and self.near(last, play) and (ours or bool(after) and self.near(play, after)) and not (
                heard and not same and self.again(last, play))
        if same:
            return True
        if heard and not self.follows(last, play) and heard >= max((sum(alike(names, track) for track in order) for order in self.orders), default=0):
            return not self.again(last, play) and (ours or self.near(last, play))
        if ours and not heard:
            return True
        before = called(song(last))
        if (heard or play["release_group"] not in (None, self.group_id)) and quiet > CHANGE and any(
                order and alike(before, order[-1]) for order in self.orders):
            # Time for another record, or this one again, after the last track of an edition; a longer one may go on with
            # this song.
            return False
        return self.follows(last, play) or not heard and self.turned(last, play)


def take_start(items, new, gap):
    """Give the new record its first songs back when the record before it kept them, as both have them: the last songs
    there that lead up to the new one, from where its own order breaks or the new record's first track plays."""
    old = items[-1]
    if not old.orders or gap(old.plays[-1][0], new.plays[0][0]) > BREAK:
        return
    for i in range(1, len(old.plays)):
        tail = [p for p, _ in old.plays[i:]]
        if any(p.get("chosen") for p in tail):
            continue
        opens = any(order and order[0] & called(song(tail[0])) for order in new.orders)
        if (opens or not old.follows(old.plays[i - 1][0], tail[0])) and all(
                new.follows(a, b) for a, b in zip(tail, tail[1:] + [new.plays[0][0]])):
            new.plays[:0] = [(p, "own") for p in tail]
            del old.plays[i:]
            if len(old.songs()) < 2:
                items[-1:] = [p for p, _ in old.plays]
            return


def rejoin(items, gap):
    """Two branches of one album with a single song between them are one spin when the album goes on after that song."""
    if len(items) < 3:
        return
    old, between, new = items[-3:]
    if isinstance(old, Branch) and isinstance(new, Branch) and not isinstance(between, Branch) and old.group_id == new.group_id \
            and gap(old.songs()[-1], new.songs()[0]) <= BREAK and old.follows(old.songs()[-1], new.songs()[0], REACH) \
            and not any(same_song(a, b) for a in old.songs() for b in new.songs()):
        old.plays += [(between, "other")] + new.plays
        del items[-2:]


def group(plays, seen, gap, saved=()):
    """Items, oldest first: a play, or a Branch. plays: oldest first. seen(release group id) gives (title, artist, running
    orders, by several artists) or None; gap(a, b) the seconds between two plays; saved: the ids of the saved albums. A song that
    showed a saved album doesn't join one before it that is not saved; a record's first songs do go to the one they lead into."""
    items = []
    branch = None
    for i, play in enumerate(plays):
        after = plays[i + 1] if i + 1 < len(plays) else None
        mine = play["release_group"] in saved and not (branch and branch.group_id in saved)
        if branch and not mine and branch.fits(play, gap, after):
            branch.plays.append((play, "album" if play["release_group"] == branch.group_id else "own"))
            continue
        group_id, chosen = play["release_group"], play.get("chosen")
        starts = after and group_id and after["release_group"] == group_id and not same_song(play, after)
        if branch and after and not starts and not chosen and branch.plays[-1][1] != "other" and after["release_group"] == branch.group_id \
                and gap(branch.songs()[-1], after) <= BREAK and branch.fits(after, gap):
            branch.plays.append((play, "other"))  # one song it did not match: the album goes on
            continue
        branch = None
        if not group_id:
            items.append(play)
            continue
        new = Branch(group_id, seen(group_id))
        new.plays = [(play, "album")]
        while items and new.orders and not chosen:
            last, first = items[-1], new.plays[0][0]
            if isinstance(last, Branch) and last.group_id == group_id:
                break  # this song did not go on with it: another spin, though some CDs have the whole album twice
            before = last.plays if isinstance(last, Branch) else [(last, "own")]
            if any(p.get("chosen") for p, _ in before):
                break
            # Stopped in its first song, the album goes on later too.
            chain = lambda songs: gap(songs[-1], first) <= (RESUMES if songs[-1]["release_group"] == group_id else BREAK) and all(
                same_song(a, b) or new.follows(a, b) for a, b in zip(songs, songs[1:] + [first]))
            if chain([p for p, _ in before]):
                before = [(p, "own") for p, _ in before]  # a song that did not match the other album is on this one
            elif not chain([p for p, how in before if how != "other"]):
                break
            items.pop()
            new.plays[:0] = [(p, how if how == "other" else "album" if p["release_group"] == group_id else "own")
                             for p, how in before]
        if not chosen and items and isinstance(items[-1], Branch) and items[-1].group_id != group_id:
            take_start(items, new, gap)
        if starts or chosen or len(new.plays) > 1:
            items.append(new)
            rejoin(items, gap)
            branch = items[-1]
        else:
            items.append(play)
    return items


def words(title):
    return frozenset(norm(re.sub(r"[()\[\]]", " ", title or "")).split())


def reworded(title, listing):
    """The tracks printed with the same words in another order, give or take a few that only one of the two has: Shazam's
    'Main Title "Somewhere in My Memory" (From "Home Alone") [Voice]' is also printed as "Home Alone Main Title (Somewhere
    in My Memory)". A shorter title says too little: "Somewhere in My Memory" is another track there.
    Numbers have to be the same ("Part 1", "Part 2")."""
    heard, digits = words(title), lambda text: sorted(re.findall(r"\d+", text or ""))
    if len(heard) < 4:
        return []
    numbers = digits(title)
    return [n for n, (printed, *_) in enumerate(listing, 1)
            if digits(printed) == numbers and len(both := heard & (track := words(printed))) >= 4
            and both in (heard, track) and 4 * len(both) >= 3 * len(heard | track)]


def number(songs, order, listing=()):
    """The track number of each song in a running order, or None: the next track with that title, as an album can hold a
    song twice (A Jolly Christmas on CD ends with another take of its track 5). listing: its printed
    titles, when known."""
    out = []
    for i, play in enumerate(songs):
        names, last = called(song(play)), next((n for n in reversed(out) if n), 0)
        if i and out[-1] and same_song(songs[i - 1], play):
            # The next track when that has the same name (remixes in a row), else one song stored twice.
            out.append(last + (last < len(order) and alike(names, order[last])))
            continue
        found = [n for n, track in enumerate(order, 1) if names & track] or [
            n for n, track in enumerate(order, 1) if alike(names, track)] or reworded(play["title"], listing)
        out.append(next((n for n in found if n > last), found[0] if found else None))
    return out


def fit(found):
    """How well an edition fits, from the numbers its running order gives the songs heard: (how many of its tracks, how many right
    behind the one before)."""
    return len(set(found) - {None}), sum(a is not None and b == a + 1 for a, b in zip(found, found[1:]))


def side_two(found, total):
    """The track it was started at, when it was turned over from its last side to its first one; else None. found: the numbers of the
    songs heard, in the order they played."""
    heard = [n for n in found if n]
    return next((heard[0] for a, b in zip(heard, heard[1:]) if b < heard[0] and b <= REACH and a + 2 > total), None)


def describe(branch, saved, gap, over):
    """The branch as JSON for the page, songs newest first. over: the record is no longer playing."""
    songs = branch.songs()
    numbered = [number(songs, order, branch.listing[i] if branch.listing else ()) for i, order in enumerate(branch.orders)]
    # The running order most of its songs are on, then the one with most of them in a row; then the one of the copy that plays, or
    # the shorter one when a longer edition holds just as many.
    def score(i):
        size = len(branch.orders[i])
        return *fit(numbered[i]), not over and saved is not None and size == saved.get("copy"), -size
    best = max(range(len(numbered)), default=None, key=score)
    order, found = (branch.orders[best], numbered[best]) if best is not None else ((), [None] * len(songs))
    numbers = iter(found)
    title = branch.title or Counter(p["album"] for p in songs if p["release_group"] == branch.group_id).most_common(1)[0][0]
    listing = branch.listing[best] if branch.listing and best is not None else []
    heard = set(found)
    skipped = lambda first, end: [dict(how="unheard", number=i, id=None, started=None, heard=None, title=listing[i - 1][0],
                                       artist=listing[i - 1][1], album=title, cover=None) for i in range(first, end) if i not in heard]
    whole = over and listing and len(order) <= FULL and heard != {None}
    began_at = side_two(found, len(order))  # then the record is over before that track
    rows, last, before = skipped(1, min(heard - {None})) if whole and not began_at else [], None, None
    for p, how in branch.plays:
        n = next(numbers) if how != "other" else None
        length = listing[n - 1][2] if n and listing else None
        again = length and p.get("began") and before and before.get("began") and p["began"] - before["began"] > length - 5
        if n and n == last and before and gap(before, p) <= ONCE and not again:  # again: played to its end, then once more
            # One song stored twice: paused, or Shazam named someone else's recording halfway. The album artist's stays.
            if branch.artist and not shares_artist(before["artist"], branch.artist) and shares_artist(p["artist"], branch.artist):
                rows[-1] = brief(p) | dict(how=how, number=n, started=before["started"])
            before = p
            continue
        earlier, before = before, p
        if n and last and listing:
            if began_at and n < began_at <= last:
                last = 0  # turned over
            missed, took = [r for r in skipped(last + 1, n) if r not in rows], [t[2] for t in listing[max(last - 1, 0):n - 1]]  # once, also when it went back
            if last and missed and all(took) and p.get("began") and earlier.get("began") and abs(p["began"] - earlier["began"] - sum(took)) <= THROUGH:
                missed = [r | {"played": True} for r in missed]  # the record played on, but Shazam did not name them
            rows += missed
        rows.append(brief(p) | dict(how=how, number=n))
        last = n or last
    if whole:
        rows += skipped(last + 1, began_at) if began_at else skipped(max(heard - {None}) + 1, len(order) + 1)
    lengths = [t[2] for t in listing] if not over and len(order) <= FULL else []
    newest, at, ends, upcoming = branch.plays[-1][0], rows[-1]["number"], None, None
    if at and newest.get("began") and lengths and all(lengths):
        stop = began_at - 1 if began_at and at < began_at else len(lengths)
        ends = newest["began"] + sum(lengths[at - 1:stop])  # played to the end from here, without a break
        if at < stop:
            starts = newest["began"] + lengths[at - 1]
            upcoming = dict(number=at + 1, title=listing[at][0], artist=listing[at][1] or branch.artist, starts=starts, ends=starts + lengths[at])
    artists = Counter(p["artist"] for p in songs)
    artist = branch.artist or (artists.most_common(1)[0][0] if len(artists) == 1 or all(  # one of the ways it is written, always the same one
        same_artist(a, songs[-1]["artist"]) for a in artists) else "Various artists")
    # The cover it showed last, as now playing does. A song matched too late kept Shazam's, under another album's name.
    cover = next((p["cover"] for p in reversed(songs) if p["album"] == title and p["cover"] and p["release_group"] == branch.group_id), None)
    return dict(type="album", release_group=branch.group_id, title=title, artist=artist,
                cover=saved["cover"] if saved else cover or
                f"https://coverartarchive.org/release-group/{branch.group_id}/front-250",
                chosen=any(p.get("chosen") for p in songs), saved=saved is not None,
                saved_cover=saved["saved_cover"] if saved else None, tracks=len(order) or None,
                ends=ends, length=sum(lengths) if ends else None, upcoming=upcoming,
                plays=[p["id"] for p, _ in branch.plays],  # all of them, also a song stored twice that is shown once
                songs=rows[::-1])


def brief(play):
    return {k: play[k] for k in ("id", "started", "heard", "title", "artist", "album", "cover")}


def page(plays, more, seen, saved, gap, over=False):
    """(items newest first, id to continue before or None). plays: newest first. more: older plays exist, so the oldest
    item may be cut off and is left for the next page. over: the newest play is no longer playing."""
    items = group(plays[::-1], seen, gap, saved)
    if more and len(items) > 1:
        items = items[1:]
    first = lambda item: item.plays[0][0] if isinstance(item, Branch) else item
    out = [describe(item, saved.get(item.group_id), gap, over or item is not items[-1]) if isinstance(item, Branch) else dict(type="song", **brief(item))
           for item in reversed(items)]
    return out, first(items[0])["id"] if more and items else None
