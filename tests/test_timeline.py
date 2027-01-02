import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

from backend import login, timeline
from backend.albums import Album, titles
from backend.api import Api, Hub
from backend.history import History
from backend.receiver import Receiver
from backend.saved import SavedAlbums

NOW = ["Together Again", "As Long as You Love Me", "The Way", "Flagpole Sitta", "Say You'll Be There", "All My Life"]
SEEN = {"now": ("NOW", "Various Artists", (tuple(titles(t) for t in NOW),), True, [[[t, "By " + t, None] for t in NOW]])}


def gap(a, b):
    return b["started"] - a["heard"]


def plays(*songs):
    """(title, release group[, minutes of quiet before it]) in the order played, as history rows."""
    rows, t = [], 0
    for i, (title, group, *quiet) in enumerate(songs, 1):
        t += 240 + 60 * (quiet[0] if quiet else 0)
        rows.append(dict(id=i, started=t, heard=t + 200, title=title, artist="A" + str(group), release_group=group,
                         album={"now": "NOW"}.get(group, f"Album {group}"), cover=f"https://c.invalid/{group}"))
    return rows


def shape(*songs):
    """The timeline, oldest first: a title for a song on its own, else (title, [songs with their mark])."""
    items, _ = timeline.page(plays(*songs)[::-1], False, SEEN.get, {}, gap)
    return [i["title"] if i["type"] == "song" else (i["title"], [
        {"album": "", "own": "~", "other": "?", "unheard": "-"}[s["how"]] + s["title"] for s in reversed(i["songs"])]) for i in reversed(items)]


class Grouping(unittest.TestCase):
    def test_songs_before_the_album_was_recognized_join_it(self):
        self.assertEqual(shape(("Feliz Navidad", "jose"), (NOW[0], "velvet"), (NOW[1], "back"), (NOW[2], "now"), (NOW[3], "now")),
                         ["Feliz Navidad", ("NOW", ["~" + NOW[0], "~" + NOW[1], NOW[2], NOW[3]])])

    def test_starting_partway_and_recognized_with_the_last_song(self):
        self.assertEqual(shape((NOW[3], "own"), (NOW[4], "own2"), (NOW[5], "now")),
                         [("NOW", ["~" + NOW[3], "~" + NOW[4], NOW[5]])])

    def test_an_album_without_a_known_track_list(self):
        self.assertEqual(shape(("One", "x"), ("Two", "x"), ("Other", None)), [("Album x", ["One", "Two"]), "Other"])

    def test_an_artist_written_in_several_ways_is_always_shown_the_same(self):
        # A set decided, so it changed with a restart.
        ways = ["Nat King Cole", "Nat \"King\" Cole", "Nat King Cole", "Nat King Cole & His Trio"]
        rows = [p | {"artist": a} for p, a in zip(plays(*[(t, "x") for t in NOW]), ways)]
        items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap)
        self.assertEqual([i["artist"] for i in items], ["Nat King Cole"])

    def test_playlists_stay_on_the_main_line(self):
        self.assertEqual(shape(("One", "x"), ("Two", "y"), ("Three", None), (NOW[2], "now")), ["One", "Two", "Three", NOW[2]])

    def test_one_song_that_did_not_match_does_not_split_the_album(self):
        self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), ("Misheard", "z"), (NOW[3], "now"), (NOW[4], "own")),
                         [("NOW", [NOW[0], NOW[1], "?Misheard", "-" + NOW[2], NOW[3], "~" + NOW[4]])])

    def test_a_branch_of_the_wrong_album_joins_with_all_its_songs(self):
        # Seen live: a restart put a song back on another album, around one the right album had found.
        self.assertEqual(shape((NOW[0], None), (NOW[1], "x"), (NOW[2], "x"), (NOW[3], "now"), (NOW[4], "x"), (NOW[5], "now")),
                         [("NOW", ["~" + NOW[0], "~" + NOW[1], "~" + NOW[2], NOW[3], "~" + NOW[4], NOW[5]])])
        # A song in between that is on neither album stays marked.
        self.assertEqual(shape((NOW[0], "x"), (NOW[1], "x"), ("Misheard", "z"), (NOW[2], "x"), (NOW[3], "now")),
                         [("NOW", ["~" + NOW[0], "~" + NOW[1], "?Misheard", "~" + NOW[2], NOW[3]])])

    def test_a_misspelled_title_does_not_split_the_album(self):
        # Seen live: "Adeste Fidelis", then a choir's "Adeste Fideles" half a minute later, split A Jolly Christmas.
        misspelled = NOW[3].replace("pole", "pale")
        rows = plays((NOW[0], "now"), (NOW[1], "now"), (NOW[2], "now"), (NOW[3], None), (misspelled, "x"), (NOW[4], "y"), (NOW[5], "now"))
        rows[3]["heard"] = rows[4]["started"] - 5
        for swapped in (False, True):
            rows[3]["title"], rows[4]["title"] = (misspelled, NOW[3]) if swapped else (NOW[3], misspelled)
            items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap)
            self.assertEqual([(i["title"], [s["number"] for s in reversed(i["songs"])]) for i in items], [("NOW", [1, 2, 3, 4, 5, 6])])

    def test_one_wrong_song_between_two_halves_of_an_album_joins_them(self):
        # The song after the wrong one kept another cover too, so the second half starts a branch of its own.
        frank = SEEN | {"now": SEEN["now"][:3] + (False, SEEN["now"][4])}
        with mock.patch.dict(SEEN, frank):
            self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), ("Misheard", "z"), (NOW[3], "own"), (NOW[4], "now")),
                             [("NOW", [NOW[0], NOW[1], "?Misheard", "-" + NOW[2], "~" + NOW[3], NOW[4]])])
            # Started over after another song: two spins.
            self.assertEqual(len(shape((NOW[0], "now"), (NOW[1], "now"), ("Misheard", "z"), (NOW[0], "own"), (NOW[1], "now"))), 3)
            # Hours later: two spins.
            self.assertEqual(len(shape((NOW[0], "now"), (NOW[1], "now"), ("Misheard", "z"), (NOW[3], "own", 120), (NOW[4], "now"))), 3)

    def test_two_songs_in_one_recording(self):
        # Seen live on Ella's Cole Porter Song Book: Shazam has "I Get a Kick Out of You" and "Do I Love You?" as one, and named the second
        # for six seconds during the first. An edition with the whole album twice then had the second round of both.
        once = [[t, "Ella", 240] for t in ("Still", "Kick", "Do I", "Always", "Let's Do It", "Those Things", "Goodbye", "All of You", "Beguine", "Out of Town", "In Love", "This Moment")]
        seen = {"ella": ("Ella", "Ella", tuple(tuple(titles(t[0]) for t in e) for e in (once * 2, once)), False, [once * 2, once])}
        def row(i, title, began, start, end):
            return dict(id=i, started=start, heard=end, began=began, title=title, artist="Ella", release_group="ella", album="Ella", cover="c")
        rows = [row(1, "Still", 1, 0, 200), row(2, "Kick", 245, 245, 400), row(3, "Do I", 243, 429, 435), row(4, "Kick", 289, 465, 470),
                row(5, "Do I", 490, 500, 690), row(6, "Always", 735, 735, 900)]
        for over in (True, False):
            item = timeline.page(rows[::-1], False, seen.get, {}, gap, over=over)[0][0]
            self.assertEqual((item["tracks"], [(s["number"], s["title"]) for s in item["songs"] if s["id"]][::-1]), (12, [(1, "Still"), (2, "Kick"), (3, "Do I"), (4, "Always")]))
        # While that lasts, it is what plays.
        self.assertEqual([s["title"] for s in timeline.page(rows[2::-1], False, seen.get, {}, gap)[0][0]["songs"]][:2], ["Do I", "Kick"])
        # Someone who starts the song again does hear both.
        rows[3:] = [row(4, "Kick", 450, 450, 600)]
        self.assertEqual([s["title"] for s in timeline.page(rows[::-1], False, seen.get, {}, gap)[0][0]["songs"]][:3], ["Kick", "Do I", "Kick"])

    def test_a_moment_of_side_one_is_not_a_turned_record(self):
        # Started on side two; near its end Shazam names the first song for a moment.
        ten = [[str(i), "A", 200] for i in range(1, 11)]
        seen = {"x": ("X", "A", (tuple(titles(t[0]) for t in ten),), False, [ten])}
        rows = [dict(id=i, started=at, heard=end, began=at if began is None else began, title=title, artist="A", release_group="x", album="X", cover="c") for i, (title, at, end, began) in enumerate((
            ("6", 0, 190, None), ("7", 200, 390, None), ("8", 400, 590, None), ("9", 600, 790, None), ("10", 800, 880, None), ("1", 890, 895, None), ("10", 900, 990, 802)), 1)]
        songs = timeline.page(rows[::-1], False, seen.get, {}, gap, over=True)[0][0]["songs"]
        self.assertEqual([(s["number"], s["how"] == "unheard") for s in songs][::-1], [(n, n < 6) for n in range(1, 11)])

    def test_the_copy_someone_picked_decides(self):
        long, short = [[t, "A", 100] for t in ("One", "Two", "Three", "Four")], [[t, "A", 100] for t in ("One", "Three", "Two", "Four")]
        seen = {"x": ("X", "A", tuple(tuple(titles(t[0]) for t in e) for e in (long, short, long + [["Five", "A", 100]])), False, [long, short, long + [["Five", "A", 100]]])}
        for copy, tracks in ((None, 4), (tuple(titles(t[0]) for t in short), 4), (tuple(titles(t) for t in ("One", "Two", "Three", "Four", "Five")), 5)):
            saved = {"x": dict(title="X", cover="c", saved_cover=None, copy=copy)}
            for over in (True, False):
                item = timeline.page(plays(("One", "x"), ("Two", "x"))[::-1], False, seen.get, saved, gap, over=over)[0][0]
                self.assertEqual((item["tracks"], next(s["number"] for s in item["songs"] if s["title"] == "Two")), (tracks, 3 if copy and copy[1] == titles("Three") else 2))

    def test_a_song_stored_twice_shows_the_album_artist(self):
        seen = SEEN | {"now": ("NOW", "Frank", (tuple(titles(t) for t in NOW),), False, [])}
        rows = plays((NOW[0], "now"), (NOW[1], "now"), (NOW[1], None), (NOW[2], "now"))
        for row, artist in zip(rows, ("Frank", "Choir", "Frank", "Frank")):
            row["artist"] = artist
        rows[1]["heard"] = rows[2]["started"] - 5
        items, _ = timeline.page(rows[::-1], False, seen.get, {}, gap)
        self.assertEqual([(s["number"], s["artist"], s["started"]) for s in reversed(items[0]["songs"])],
                         [(1, "Frank", 240), (2, "Frank", 480), (3, "Frank", 960)])
        # Taking the album off takes both.
        self.assertEqual(items[0]["plays"], [r["id"] for r in rows])
        # Played again after a while, it is listed again.
        rows[1]["heard"] = rows[1]["started"] + 60
        items, _ = timeline.page(rows[::-1], False, seen.get, {}, gap)
        self.assertEqual(len(items[0]["songs"]), 4)

    def test_the_cover_shown_last_is_the_albums(self):
        # As on now playing: the first songs may have had another one while the archive was down.
        rows = plays((NOW[0], "now"), (NOW[1], "now"), (NOW[2], "now"))
        rows[0]["cover"] = rows[1]["cover"] = "https://c.invalid/borrowed"
        items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap)
        self.assertEqual(items[0]["cover"], "https://c.invalid/now")

    def test_a_new_record_takes_its_first_songs_from_the_one_before(self):
        # The record before has these songs too, so it kept them until the order told.
        old = ["Intro", "Middle", NOW[1], NOW[0]]
        seen = SEEN | {"old": ("Old", "Aold", (tuple(titles(t) for t in old),), False, [])}
        with mock.patch.dict(SEEN, seen):
            self.assertEqual(shape(("Intro", "old"), ("Middle", "old"), (NOW[0], "old"), (NOW[1], "old"), (NOW[2], "now"), (NOW[3], "now")),
                             [("Old", ["Intro", "Middle"]), ("NOW", ["~" + NOW[0], "~" + NOW[1], NOW[2], NOW[3]])])
            # One song left there is no album.
            self.assertEqual(shape(("Middle", "old"), (NOW[0], "old"), (NOW[1], "old"), (NOW[2], "now")),
                             ["Middle", ("NOW", ["~" + NOW[0], "~" + NOW[1], NOW[2]])])

    def test_another_spin_is_another_branch(self):
        rest = lambda *heard: ("NOW", [t if t in heard else "-" + t for t in NOW])  # over: its other tracks are listed too
        most = [(t, "now") for t in NOW[:5]]  # stopped before its last track, and started over
        self.assertEqual(shape(*most, *most[:2]), [rest(*NOW[:5]), ("NOW", NOW[:2])])
        self.assertEqual(shape(*[(t, "now") for t in NOW], (NOW[2], "now", 2), (NOW[3], "now")), [("NOW", NOW), ("NOW", NOW[2:4])])  # a side again
        # The next day, or hours later somewhere else on it.
        self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[2], "now", 13 * 60), (NOW[3], "now")), [rest(*NOW[:2]), ("NOW", NOW[2:4])])
        self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[5], "now", 90)), [rest(*NOW[:2]), NOW[5]])
        # Flipping the record after dinner is the same spin.
        self.assertEqual(len(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[2], "now", 40), (NOW[3], "now"))), 1)

    def test_an_album_goes_on_where_it_stopped_hours_later(self):
        # Seen live: Songs for Swingin' Lovers! stopped in its track 8 and went on with it 2.5 hours later; that song
        # and the next kept another album.
        self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[1], "hits", 150), (NOW[2], "hits"), (NOW[3], "now")),
                         [("NOW", [NOW[0], NOW[1], "~" + NOW[1], "~" + NOW[2], NOW[3]])])
        for first in range(1, 5):  # the same track, the next, one skipped; or a track back
            self.assertEqual(len(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[2], "now"), (NOW[first], "now", 150))), 1)
        # One song under another album may be a playlist's; with other music in between it is another entry.
        self.assertEqual(shape((NOW[0], "now"), (NOW[1], "now"), (NOW[1], "hits", 150), ("Other", None))[1:], [NOW[1], "Other"])
        for between in (1, 2):
            self.assertEqual(len(shape((NOW[0], "now"), (NOW[1], "now"), *[(f"TV {i}", None) for i in range(between)],
                                       (NOW[2], "now", 150), (NOW[3], "now"))), 2 + between)

    def test_a_record_played_again_hours_later_is_another_spin_though_an_edition_has_its_sides_swapped(self):
        # Rumours: on one edition side two comes first, so there its last song goes on with its first.
        orders = [NOW, NOW[3:] + NOW[:3]]
        seen = {"g": ("Album", "A", tuple(tuple(titles(t) for t in o) for o in orders), False, [[[t, "A", None] for t in o] for o in orders])}
        with mock.patch.dict(SEEN, seen):
            spin = [(t, "g") for t in NOW]
            self.assertEqual(shape(*spin, (NOW[0], "g", 63), *spin[1:]), [("Album", NOW)] * 2)
            self.assertEqual(shape(*spin[3:], (NOW[0], "g", 63), *spin[1:3]), [("Album", NOW[3:] + NOW[:3])])  # side two first, a long pause
            stopped = [*spin[:3], (NOW[2], "g", 150), *spin[3:]]  # in the middle of a song that ends an edition
            self.assertEqual(shape(*stopped), [("Album", NOW[:3] + NOW[2:])])

    def test_songs_played_again_stay_on_the_album(self):
        play = lambda *numbers: [(NOW[n - 1], "now") for n in numbers]
        for numbers in ((1, 2, 3, 2, 3, 4), (1, 2, 1, 2, 3), (1, 2, 3, 1, 2, 3, 4, 5, 6), (1, 2, 3, 4, 1, 5), (3, 4, 3, 4, 5)):
            rows = plays(*play(*numbers))
            items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap)
            self.assertEqual([[s["number"] for s in reversed(i["songs"])] for i in items], [list(numbers)], numbers)
        # Again right away looks like a pause, so it is listed once.
        self.assertEqual(shape(*play(1, 2, 2, 3)), [("NOW", NOW[:3])])
        # But not when it played to its end before it started over.
        listed = {"now": (*SEEN["now"][:4], [[[t, "By " + t, 230] for t in NOW]])}
        for later, expected in ((100, [1, 2, 3]), (240, [1, 2, 2, 3])):
            rows = [row | dict(began=row["started"] - 5) for row in plays(*play(1, 2, 2, 3))]
            rows[2]["began"] = rows[1]["began"] + later
            items, _ = timeline.page(rows[::-1], False, listed.get, {}, gap)
            self.assertEqual([s["number"] for s in reversed(items[0]["songs"]) if s["how"] != "unheard"], expected)
        # A track skipped twice is listed once.
        items, _ = timeline.page(plays(*play(1, 3, 1, 3))[::-1], False, SEEN.get, {}, gap)
        self.assertEqual([[s["number"] for s in reversed(i["songs"])] for i in items], [[1, 2, 3, 1, 3]])

    def test_track_numbers_and_the_cover_it_showed(self):
        rows = plays((NOW[2], "own"), (NOW[3], "now"), (NOW[4], "now"))
        album = timeline.page(rows[::-1], False, SEEN.get, {"now": dict(cover="https://c.invalid/mine", saved_cover="/x")}, gap)[0][0]
        self.assertEqual(([s["number"] for s in album["songs"]], album["tracks"], album["artist"]), ([5, 4, 3], 6, "Various Artists"))
        self.assertEqual((album["saved"], album["cover"], album["saved_cover"]), (True, "https://c.invalid/mine", "/x"))
        self.assertEqual(timeline.page(rows[::-1], False, SEEN.get, {}, gap)[0][0]["cover"], "https://c.invalid/now")

    def test_tracks_between_two_heard_songs_are_listed_as_not_heard(self):
        rows = plays((NOW[1], "now"), (NOW[4], "now"), (NOW[5], "now"))
        album = timeline.page(rows[::-1], False, SEEN.get, {}, gap)[0][0]
        self.assertEqual([(s["number"], s["how"]) for s in album["songs"]],
                         [(6, "album"), (5, "album"), (4, "unheard"), (3, "unheard"), (2, "album")])
        self.assertEqual((album["songs"][2]["title"], album["songs"][2]["artist"]), (NOW[3], "By " + NOW[3]))
        # Playing side B first leaves no gap for songs that come later; nor does an album whose titles are not known.
        rows = plays((NOW[4], "now"), (NOW[0], "now"), (NOW[5], "now"))
        self.assertEqual([s["number"] for s in timeline.page(rows[::-1], False, SEEN.get, {}, gap)[0][0]["songs"]],
                         [6, 4, 3, 2, 1, 5])
        old = lambda group: SEEN["now"][:4] + ([],)
        rows = plays((NOW[1], "now"), (NOW[4], "now"))
        self.assertEqual([s["number"] for s in timeline.page(rows[::-1], False, old, {}, gap)[0][0]["songs"]], [5, 2])

    def test_a_finished_album_lists_all_its_tracks(self):
        rows = plays((NOW[2], "now"), (NOW[3], "now"))
        numbers = lambda seen, over: [(s["number"], s["how"]) for s in reversed(
            timeline.page(rows[::-1], False, seen, {}, gap, over)[0][0]["songs"])]
        self.assertEqual(numbers(SEEN.get, False), [(3, "album"), (4, "album")])  # still playing
        self.assertEqual(numbers(SEEN.get, True), [(1, "unheard"), (2, "unheard"), (3, "album"), (4, "album"), (5, "unheard"), (6, "unheard")])
        # Not the hundreds on a box set, and none without titles.
        big = NOW + [f"Song {i}" for i in range(timeline.FULL)]
        box = ("NOW", "Various Artists", (tuple(titles(t) for t in big),), True, [[[t, "x", None] for t in big]])
        self.assertEqual(numbers(lambda group: box, True), [(3, "album"), (4, "album")])
        self.assertEqual(numbers(lambda group: SEEN["now"][:4] + ([],), True), [(3, "album"), (4, "album")])

    def test_when_the_album_that_plays_should_be_over(self):
        def ends(rows, lengths=(100, 200, 300, 400, 500, 600), over=False):
            seen = {"now": (*SEEN["now"][:4], [[[t, "x", s] for t, s in zip(NOW, lengths)]])}
            items, _ = timeline.page([row | {"began": row["started"] - 10} for row in rows][::-1], False, seen.get, {}, gap, over)
            return [(i["ends"], i["length"]) for i in items if i["type"] == "album"]
        rows = plays((NOW[0], "now"), (NOW[1], "now"), (NOW[3], "now"))
        self.assertEqual(ends(rows), [(rows[2]["started"] - 10 + 400 + 500 + 600, 2100)])  # a skipped track is not waited for
        self.assertEqual(ends(rows, over=True), [(None, None)])
        self.assertEqual(ends(rows, lengths=(100, 200, 300, 400, None, 600)), [(None, None)])
        self.assertEqual(ends(plays((NOW[0], "now"), (NOW[1], "now"), ("Another", None))), [(None, None)])  # something else plays

    def test_a_record_started_on_side_two_and_turned_over(self):
        # Such as A Christmas Gift for You From Phil Spector.
        one, two = [(t, "now") for t in NOW[:3]], [(t, "now") for t in NOW[3:]]
        self.assertEqual(shape(*two, *one), [("NOW", NOW[3:] + NOW[:3])])
        self.assertEqual(shape(*two, (NOW[0], None, 2), *one[1:]), [("NOW", NOW[3:] + ["~" + NOW[0]] + NOW[1:3])])
        self.assertEqual(shape(*one, *two, (NOW[0], "now", 2), *one[1:]), [("NOW", NOW), ("NOW", NOW[:3])])  # again: another spin

        def last(rows, over=False):
            seen = {"now": (*SEEN["now"][:4], [[[t, "x", s] for t, s in zip(NOW, (100, 200, 300, 400, 500, 600))]])}
            return timeline.page([row | {"began": row["started"] - 10} for row in rows][::-1], False, seen.get, {}, gap, over)[0][0]
        rows = plays(*two, *one[:2])
        self.assertEqual((last(rows)["ends"], last(rows)["length"]), (rows[4]["started"] - 10 + 200 + 300, 2100))  # not side two again
        self.assertEqual(last(rows)["upcoming"]["number"], 3)
        rows = plays(*two, *one)
        self.assertEqual((last(rows)["ends"], last(rows)["upcoming"]), (rows[5]["started"] - 10 + 300, None))
        rows = plays(*two)
        self.assertEqual(last(rows)["ends"], rows[2]["started"] - 10 + 600)
        numbers = lambda *songs: [(s["number"], s["how"] == "unheard") for s in reversed(last(plays(*songs), True)["songs"])]
        self.assertEqual(numbers(*two, one[1]), [(4, False), (5, False), (6, False), (1, True), (2, False), (3, True)])
        self.assertEqual(numbers(two[0], two[2], one[0]), [(4, False), (5, True), (6, False), (1, False), (2, True), (3, True)])

    def test_a_side_whose_start_is_taken_for_the_song_before(self):
        """Seen live: the fade-in of side three was named as the end of side two's last song, two minutes after it. It was listed twice."""
        listed = {"now": (*SEEN["now"][:4], [[[t, "By " + t, 230] for t in NOW]])}
        for began, expected in ((100, [1, 2, 3]), (330, [1, 2, 2, 3])):  # the second: put on again
            rows = [row | dict(began=row["started"] - 5) for row in plays((NOW[0], "now"), (NOW[1], "now"), (NOW[1], "now", 5), (NOW[2], "now"))]
            rows[2]["began"] = rows[1]["began"] + began
            items, _ = timeline.page(rows[::-1], False, listed.get, {}, gap)
            self.assertEqual([s["number"] for s in reversed(items[0]["songs"]) if s["how"] != "unheard"], expected)
        rows[2]["began"], rows[1]["artist"] = rows[1]["began"] + 100, "Choir"  # someone else's recording first: the album artist's stays
        with mock.patch.dict(listed, now=("NOW", rows[2]["artist"], *listed["now"][2:])):
            items, _ = timeline.page(rows[::-1], False, listed.get, {}, gap)
        self.assertEqual([(s["number"], s["artist"]) for s in items[0]["songs"] if s["number"] == 2], [(2, rows[2]["artist"])])

    def test_a_side_that_begins_with_the_end_of_yesterdays_song(self):
        """Seen live: side four of Sinatra at the Sands, ten hours after side three. The last song of side three was listed again."""
        listed = {"now": (*SEEN["now"][:4], [[[t, "By " + t, 230] for t in NOW]])}
        rows = plays((NOW[0], "now"), (NOW[1], "now"), (NOW[1], "now", 600), (NOW[2], "now"))
        for first, after, expected in ((226, 224, [1, 2, 3]), (226, 280, [1, 2, 2, 3]), (200, 224, [1, 2, 2, 3])):
            heard = [row | dict(began=row["started"] - 5, length=230) for row in rows]
            heard[2]["began"], heard[3]["began"] = heard[2]["started"] - first, heard[2]["started"] - first + after
            items, _ = timeline.page(heard[::-1], False, listed.get, {}, gap)
            self.assertEqual([s["number"] for s in reversed(items[0]["songs"]) if s["how"] != "unheard"], expected)
            self.assertEqual(items[0]["plays"], [row["id"] for row in rows])  # it goes where the album goes, when someone moves that
        # Its number does not count for the next song either: the album has that twice.
        lists = ["Intro", "Home", "Interlude", "Home (Reprise)"]
        seen = {"g": ("Album", "A", (tuple(titles(t) for t in lists),), False, [[[t, "A", 120] for t in lists]])}
        rows = plays(("Interlude", "g"), ("Home", "g"))
        rows = [rows[0] | dict(began=rows[0]["started"] - 118, length=120), rows[1] | dict(began=rows[0]["started"] + 2, length=120)]
        self.assertEqual([s["number"] for s in timeline.page(rows[::-1], False, seen.get, {}, gap)[0][0]["songs"]], [2])

    def test_bonus_tracks_and_a_song_that_is_on_the_album_twice(self):
        # Seen live: A Jolly Christmas on CD ends with two songs that open Ultimate Christmas, the second its track 5 again.
        lp = ["Bells", "Waltz", "Silent Night"]
        cd = lp + ["White Christmas", "Waltz", "Seals"]
        other = ["White Christmas", "Waltz", "Bells"]
        entry = lambda title, *lists: (title, "Frank", tuple(tuple(titles(t) for t in order) for order in lists), False,
                                       [[[t, "Frank", None] for t in order] for order in lists])
        seen = {"cd": entry("Jolly", lp, cd), "other": entry("Ultimate", other)}
        with mock.patch.dict(SEEN, seen):
            first = [(t, "cd") for t in lp]
            rows = plays(*first, ("White Christmas", "other"), ("Waltz", "other"))
            items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap, True)
            self.assertEqual([(i["title"], [(s["number"], s["how"]) for s in reversed(i["songs"])]) for i in items],
                             [("Jolly", [(1, "album"), (2, "album"), (3, "album"), (4, "own"), (5, "own"), (6, "unheard")])])
            # With time to change records, it is the other one; the record before was the LP, complete.
            self.assertEqual(shape(*first, ("White Christmas", "other", 2), ("Waltz", "other")),
                             [("Jolly", lp), ("Ultimate", ["White Christmas", "Waltz"])])

    def test_a_record_played_again_is_another_spin_though_an_edition_ends_with_a_remix(self):
        # Found by scripts/replay_albums.py: All Saints' first track is also the first bonus track of another edition, and
        # a CD of Songs for Swingin' Lovers! has the whole record twice, in mono and stereo.
        lists = [["One", "Two", "Three"], ["One", "Two", "Three", "One (Remix)"], ["One", "Two", "Three", "One", "Two", "Three"]]
        seen = {"g": ("Album", "A", tuple(tuple(titles(t) for t in order) for order in lists), False, [[[t, "A", None] for t in order] for order in lists])}
        with mock.patch.dict(SEEN, seen):
            again = [(t, "g") for t in lists[0]]
            self.assertEqual(shape(*again, ("One", "g", 2), *again[1:]), [("Album", lists[0])] * 2)
            self.assertEqual(shape(*again, ("One (Remix)", "g")), [("Album", lists[1])])
            self.assertEqual(shape(("One", "g"), *[(t, "g", 150 * (t == "One")) for t in lists[1]]), [("Album", ["One"] + lists[1])])
            self.assertEqual(shape(*again, *again), [("Album", lists[2])])  # no time to start it over: that CD

    def test_editions_with_another_order_and_remixes_in_a_row(self):
        # From the album replay: Jose Feliciano, and Monica's Anytime on CD.
        lists = [["One", "Two", "Three", "Four"], ["One", "Four", "Two", "Three"], ["One", "Two", "Three", "Three (Remix)", "Three (Club Mix)"]]
        seen = {"g": ("Album", "A", tuple(tuple(titles(t) for t in order) for order in lists), False, [[[t, "A", None] for t in order] for order in lists])}
        with mock.patch.dict(SEEN, seen):
            for order in lists:
                rows = plays(*[(t, "g") for t in order])
                items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap, True)
                self.assertEqual([[(s["number"], s["title"]) for s in reversed(i["songs"])] for i in items], [list(enumerate(order, 1))])

    def test_a_title_printed_with_its_words_in_another_order(self):
        # Seen live: with "White Christmas" heard, only the longer edition of Home Alone fits, but its first track has
        # another title than Shazam's, so the shorter one had as many songs and won.
        main = 'Main Title "Somewhere in My Memory" (From "Home Alone") [Voice]'
        long = ["Home Alone Main Title (Somewhere in My Memory)", "Holiday Flight", "The House", "White Christmas",
                "Making the Plane", "O Holy Night", "Somewhere in My Memory"]
        short = [main.replace("[Voice]", "(Voice)"), "Holiday Flight", "The House (Instrumental)", "Making the Plane (Instrumental)",
                 "O Holy Night", "Somewhere in My Memory (Chorus & Orchestra Version)"]
        seen = {"g": ("Home Alone", "John", tuple(tuple(titles(t) for t in order) for order in (long, short)), False,
                      [[[t, "John", None] for t in order] for order in (long, short)])}
        with mock.patch.dict(SEEN, seen):
            rows = plays(*[(t, "g") for t in (main, "The House (Instrumental)", "White Christmas", "Making the Plane (Instrumental)",
                                              "O Holy Night", "Somewhere in My Memory")])
            album = timeline.page(rows[::-1], False, SEEN.get, {}, gap)[0][0]
        self.assertEqual((album["tracks"], [s["number"] for s in reversed(album["songs"]) if s["how"] == "album"]), (7, [1, 3, 4, 5, 6, 7]))
        printed = [[t, "x"] for t in long + ["Main Title From \u201cHome Alone\u201d (\u201cSomewhere in My Memory\u201d)", "Suite No. 1 in G Major, Part 2"]]
        for title, tracks in ((main, [1, 8]), ("Somewhere in My Memory", [7]), ("The House", []), ("Suite No. 1 in G Major, Part 1", []),
                              ("Memory", []), ("", [])):
            self.assertEqual(timeline.reworded(title, printed), tracks, title)

    def test_track_lists_are_kept_with_their_printed_titles(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SavedAlbums(os.path.join(folder, "h.db"))
            store.note(Album("g", "Album", "A", editions=(tuple(map(titles, NOW)),), shown=(tuple(NOW),)))
            self.assertEqual(store.seen("g")[4][0][3], [NOW[3], "A", None])
            store.note(Album("g", "Album", "A", editions=(tuple(map(titles, NOW)),), shown=(tuple(NOW),), lengths=((1, 2, 3, 4, 5, None),)))
            title, artist, orders, various, listing = store.seen("g")
            self.assertEqual((title, artist, various, listing[0][3:]), ("Album", "A", False, [[NOW[3], "A", 4], [NOW[4], "A", 5], [NOW[5], "A", None]]))
            with store.open() as db:  # as kept before the lengths were
                db.execute("UPDATE seen_albums SET orders = ?", (json.dumps({"titles": [NOW]}),))
            self.assertEqual(store.seen("g")[4][0][3], [NOW[3], "A", None])
            self.assertEqual(orders, (tuple(map(titles, NOW)),))
            with store.open() as db:  # as an older version kept them
                db.execute("UPDATE seen_albums SET orders = ?", (json.dumps([[sorted(titles(t)) for t in NOW]]),))
            self.assertEqual(store.seen("g")[2:], (orders, False, []))

    def test_an_album_cut_off_by_the_page_waits_for_the_next(self):
        rows = plays((NOW[0], "own"), (NOW[1], "now"), (NOW[2], "now"), ("Other", None), ("Last", None))[::-1]
        items, following = timeline.page(rows[:3], True, SEEN.get, {}, gap)
        self.assertEqual(([i["title"] for i in items], following), (["Last", "Other"], 4))
        items, following = timeline.page([r for r in rows if r["id"] < following], False, SEEN.get, {}, gap)
        self.assertEqual(([len(i["songs"]) for i in items], following), ([3], None))


class ByHand(unittest.TestCase):
    def test_what_someone_chose_stays(self):
        def shape(*songs, chosen=()):
            rows = [row | dict(chosen=i in chosen) for i, row in enumerate(plays(*songs))]
            items, _ = timeline.page(rows[::-1], False, SEEN.get, {}, gap)
            return [(i["title"], len([s for s in i["songs"] if s["started"]])) if i["type"] == "album" else i["title"] for i in items[::-1]]
        songs = (NOW[0], None), (NOW[1], "x"), (NOW[2], "now"), (NOW[3], "now")
        self.assertEqual(shape(*songs), [("NOW", 4)])
        self.assertEqual(shape(*songs, chosen=[0]), [NOW[0], ("NOW", 3)])  # put on its own
        self.assertEqual(shape(*songs, chosen=[1]), [NOW[0], ("Album x", 1), ("NOW", 2)])  # on another album
        self.assertEqual(shape(*songs, chosen=[2, 3]), [NOW[0], NOW[1], ("NOW", 2)])  # without the songs before it
        self.assertEqual(shape(*songs[2:], (NOW[4], "x"), (NOW[5], "now")), [("NOW", 4)])
        self.assertEqual(shape(*songs[2:], (NOW[4], "x"), (NOW[5], "now"), chosen=[0, 1, 3]), [("NOW", 4)])  # one song in between
        self.assertEqual(shape(("Waltz", "now"), (NOW[5], "now"), (NOW[0], "now"), chosen=[0, 1, 2]), [("NOW", 3)])  # in any order


class OtherNames(unittest.TestCase):
    def test_a_song_goes_by_the_name_the_album_prints(self):
        # By the recording's ISRC (saved.names); without it the song is on its own between the album's.
        rows = plays((NOW[0], "now"), (NOW[1], "now"), ("Qwzx", None), (NOW[3], "now"))
        numbers = lambda rows: [s["number"] for s in reversed(timeline.page(rows[::-1], False, SEEN.get, {}, gap)[0][0]["songs"]) if s["how"] != "unheard"]
        self.assertEqual(numbers(rows), [1, 2, None, 4])
        rows[2]["also"] = titles(NOW[2])
        self.assertEqual(numbers(rows), [1, 2, 3, 4])


class SignIn(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        login.ROUNDS, rounds = 1000, login.ROUNDS
        self.addCleanup(setattr, login, "ROUNDS", rounds)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")
        self.login = login.Login(self.path)
        self.login.store(login.hashed("correct horse", rounds=1000))
        await self.serve()

    async def serve(self, **options):
        self.events = []
        hub = Hub(history=History(self.path))
        self.addCleanup(hub.history.close)
        for title in ("One", "Two"):
            hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist="A", album="Shazam's",
                            artwork="https://s.invalid/x", offset=None, isrc=None))
            hub.record(dict(event="display", outcome="cover", track_id=title, album="Album", cover="https://c.invalid/x", release_group="g"))
        api = self.api = Api(hub, None, lambda **e: self.events.append(e), fail_delay=0, login=self.login, **options)
        server = await asyncio.start_server(api.handle, "127.0.0.1", 0, limit=8192)
        self.port = server.sockets[0].getsockname()[1]
        self.addCleanup(server.close)

    async def request(self, method, path, body=None, **headers):
        host = f"127.0.0.1:{self.port}"
        headers = {"Host": host, "Origin": f"http://{host}"} | {k.capitalize(): v for k, v in headers.items()}
        body = json.dumps(body).encode() if body is not None else b""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
                      + f"Content-Length: {len(body)}\r\n\r\n").encode() + body)
        head, _, data = (await asyncio.wait_for(reader.read(), 5)).partition(b"\r\n\r\n")
        writer.close()
        return int(head.split()[1]), head.decode(), data.decode()

    async def sign_in(self):
        status, head, _ = await self.request("POST", "/page/login", {"password": "correct horse"})
        self.assertEqual(status, 200)
        line = next(l for l in head.split("\r\n") if l.startswith("Set-Cookie: "))
        for part in ("HttpOnly", "SameSite=Strict"):
            self.assertIn(part, line)
        return line.removeprefix("Set-Cookie: ").split(";")[0]

    async def test_sign_in_lasts_until_the_password_changes(self):
        cookie = await self.sign_in()
        state = lambda data: json.loads(data)["signed_in"]
        self.assertTrue(state((await self.request("GET", "/page/login", cookie=cookie))[2]))
        self.assertFalse(state((await self.request("GET", "/page/login"))[2]))
        self.assertFalse(state((await self.request("GET", "/page/login", cookie=cookie[:-1] + "x"))[2]))
        self.assertTrue(login.Login(self.path).signed_in({"cookie": "other=1; " + cookie}))  # after a restart
        late = login.Login(self.path, clock=lambda: 9e9)
        self.assertFalse(late.signed_in({"cookie": cookie}))
        self.login.store(login.hashed("another one", rounds=1000))
        self.assertFalse(self.login.signed_in({"cookie": cookie}))

    async def test_wrong_passwords_are_limited_and_never_logged(self):
        for body in ({"password": "wrong guess"}, {"password": 5}, {}, []):
            self.assertEqual((await self.request("POST", "/page/login", body))[0], 401)
        tries = await asyncio.gather(*(self.request("POST", "/page/login", {"password": f"guess {i}"}) for i in range(6)))
        self.assertEqual(sorted(t[0] for t in tries), [401] + [429] * 5)
        self.assertNotIn("guess", json.dumps(self.events))

    async def test_another_site_cannot_use_the_sign_in(self):
        cookie = await self.sign_in()
        path = "/api/albums/a0000000-0000-0000-0000-000000000000"
        for origin in ("http://evil.invalid", "null", ""):
            self.assertEqual((await self.request("POST", "/page/login", {"password": "correct horse"}, origin=origin))[0], 403)
        await self.serve(musicbrainz=type("M", (), {"saved": object()})())
        for origin in ("http://evil.invalid", "null", ""):
            self.assertEqual((await self.request("DELETE", path, cookie=cookie, origin=origin))[0], 403)
        self.assertEqual((await self.request("DELETE", path))[0], 401)

    async def test_a_song_is_taken_off_the_timeline_and_put_back(self):
        async def shown():
            items = json.loads((await self.request("GET", "/api/timeline"))[2])["items"]
            return [s["title"] for i in items for s in i.get("songs", [i])]
        cookie = await self.sign_in()
        everything = await shown()
        first = json.loads((await self.request("GET", "/api/history"))[2])["plays"][-1]
        path = f"/api/plays/{first['id']}"
        for method in ("DELETE", "POST"):
            self.assertEqual((await self.request(method, path))[0], 401)
            self.assertEqual((await self.request(method, path, cookie=cookie, origin="http://evil.invalid"))[0], 403)
        self.assertEqual((await self.request("GET", path, cookie=cookie))[0], 405)
        self.assertEqual((await self.request("DELETE", "/api/plays/999", cookie=cookie))[0], 404)
        self.assertEqual((await self.request("DELETE", "/api/plays/x", cookie=cookie))[0], 404)
        self.assertEqual(await shown(), everything)
        self.assertEqual((await self.request("DELETE", path, cookie=cookie))[0], 200)
        self.assertEqual(await shown(), [t for t in everything if t != first["title"]])
        self.assertTrue(json.loads((await self.request("GET", "/api/history"))[2])["plays"][-1]["removed"])
        self.assertEqual((await self.request("POST", path, cookie=cookie))[0], 200)
        self.assertEqual(await shown(), everything)

    async def test_an_album_is_taken_off_the_timeline_and_put_back(self):
        items = lambda data: json.loads(data)["items"]
        cookie = await self.sign_in()
        before = items((await self.request("GET", "/api/timeline"))[2])
        self.assertEqual([(i["type"], len(i["plays"])) for i in before], [("album", 2)])
        path = "/api/plays/" + ",".join(map(str, before[0]["plays"]))
        self.assertEqual((await self.request("DELETE", path))[0], 401)
        for wrong in (path + ",", path + ",x", "/api/plays/,1"):
            self.assertEqual((await self.request("DELETE", wrong, cookie=cookie))[0], 404)
        self.assertEqual(items((await self.request("GET", "/api/timeline"))[2]), before)
        self.assertEqual((await self.request("DELETE", path, cookie=cookie))[0], 200)
        self.assertEqual(items((await self.request("GET", "/api/timeline"))[2]), [])
        self.assertEqual([p["removed"] for p in json.loads((await self.request("GET", "/api/history"))[2])["plays"]], [True, True])
        self.assertEqual((await self.request("POST", path, cookie=cookie))[0], 200)
        self.assertEqual(items((await self.request("GET", "/api/timeline"))[2]), before)

    async def test_the_sign_in_cannot_mute_or_unmute(self):
        await self.serve(control_token="c" * 20)
        cookie = await self.sign_in()
        for command in ("mute", "unmute"):
            self.assertEqual((await self.request("POST", f"/api/{command}", cookie=cookie))[0], 401)

    async def test_the_page_and_a_receiver_that_asks_for_the_password_to_look(self):
        await self.serve()
        self.api.setting = lambda name, default: name == "ask_password" or default
        status, head, page = await self.request("GET", "/timeline")
        self.assertEqual((status, "frame-ancestors 'none'" in head, "Timeline" in page), (200, True, True))
        self.assertEqual((await self.request("GET", "/page/timeline"))[0], 401)
        status, _, data = await self.request("GET", "/page/timeline", cookie=await self.sign_in())
        data = json.loads(data)
        self.assertEqual((data["next"], data["can_save"], data["items"][0]["title"], len(data["items"][0]["songs"])),
                         (None, False, "Album", 2))

    async def test_password_command(self):
        receiver, ended = Receiver(), []
        receiver.signed_out = lambda: ended.append(1)
        path = os.path.join(os.path.dirname(self.path), "s")
        server = await asyncio.start_unix_server(receiver.local, path, limit=256)
        self.addCleanup(server.close)

        async def send(line):
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(line.encode() + b"\n")
            return json.loads(await reader.readline())
        self.assertFalse((await send("password " + login.hashed("a new one", rounds=1000)))["ok"])  # no web pages
        receiver.login = self.login
        self.assertTrue((await send("password " + login.hashed("a new one", rounds=600000)))["ok"])
        self.assertTrue(login.Login(self.path).check("a new one"))
        self.assertFalse((await send("password plain"))["ok"])
        self.assertEqual(ended, [1])  # live connections end with the sign-ins, only when it was stored
        self.assertEqual(login.Login(self.path, "from the environment").check("a new one"), False)


if __name__ == "__main__":
    unittest.main()
