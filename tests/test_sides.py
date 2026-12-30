import unittest
from unittest import mock

from backend import sides

YESSONGS = [(1, "I 1", "Opening (excerpt from “Firebird Suite”)", 225), (1, "I 2", "Siberian Khatru", 530), (1, "I 3", "Heart of the Sunrise", 686),
            (1, "II 1", "Perpetual Change", 848), (1, "II 2", "And You and I: a. Cord of Life / b. Eclipse / c. The Preacher the Teacher / d. The Apocalypse", 595),
            (2, "I 1", "Mood for a Day", 172), (2, "I 2", "Excerpts From “The Six Wives of Henry VIII”", 395), (2, "I 3", "Roundabout", 513),
            (2, "II 1", "Your Move / All Good People", 420), (2, "II 2", "Long Distance Runaround / The Fish (Schindleria Praematurus)", 825),
            (3, "I 1", "Close to the Edge: a. The Solid Time of Change / b. Total Mass Retain", 1121),
            (3, "II 1", "Yours Is No Disgrace", 861), (3, "II 2", "Starship Trooper: a. Life Seeker / b. Disillusion / c. Würm", 564)]
LETTERS = "A1 A2 A3 B1 B2 C1 C2 C3 D1 D2 E F1 F2".split()


def release(tracks, kind='12" Vinyl', status="Official"):
    """tracks: (record, number, title, seconds)."""
    return {"status": status, "media": [{"format": kind, "tracks": [
        {"number": n, "title": t, "length": s and s * 1000} for r, n, t, s in tracks if r == record]} for record in sorted({t[0] for t in tracks})]}


def answers(*releases):
    """MusicBrainz with these editions, 25 to a page."""
    return mock.Mock(get=lambda path, **q: {"release-count": len(releases), "releases": list(releases[q.get("offset", 0):][:q["limit"]])})


def look_up(*releases):
    return sides.look_up(answers(*releases), "x")


def spin(*titles, began=1000):
    return [{"title": t, "began": began + i} for i, t in enumerate(titles)]


class Sides(unittest.TestCase):
    def then(self, editions, *titles):
        found = sides.playing(editions, spin(*titles))
        return found and (found["ends"] - 1000 - len(titles) + 1, found["then"])

    def test_a_set_of_three_records(self):
        lettered = [(r, n, t, s) for (r, _, t, s), n in zip(YESSONGS, LETTERS)]
        for tracks in (YESSONGS, lettered):
            yes = look_up(release(tracks))
            self.assertEqual([(record, len(songs)) for record, songs in yes[0]], [(1, 3), (1, 2), (2, 3), (2, 2), (3, 1), (3, 2)])
            self.assertEqual(self.then(yes, "Siberian Khatru"), (530 + 686, "flip"))
            self.assertEqual(self.then(yes, "Siberian Khatru", "Perpetual Change"), (848 + 595, "change"))
            self.assertEqual(self.then(yes, "Mood for a Day"), (172 + 395 + 513, "flip"))
            self.assertEqual(self.then(yes, "Your Move"), (420 + 825, "change"))  # a medley, by its first song
            self.assertEqual(self.then(yes, "Siberian Khatru", "Close to the Edge", "Yours Is No Disgrace"), (861 + 564, "last"))

    def test_started_at_the_third_record(self):
        yes = look_up(release(YESSONGS))
        self.assertEqual(self.then(yes, "Close to the Edge"), (1121, "flip"))
        self.assertEqual(self.then(yes, "Close to the Edge", "Starship Trooper"), (564, "side"))  # the other records may still come
        self.assertEqual(self.then(yes, "Close to the Edge", "Starship Trooper", "Siberian Khatru"), (530 + 686, "flip"))
        self.assertEqual(self.then(yes, "Close to the Edge", "Starship Trooper", "Siberian Khatru", "Roundabout", "Your Move"), (420 + 825, "last"))

    def test_the_last_song_of_a_side(self):
        yes, last = look_up(release(YESSONGS)), lambda *titles: sides.playing(yes, spin(*titles))["last_song"]
        self.assertEqual([last(t) for t in ("Perpetual Change", "And You and I: a. Cord of Life / b. Eclipse / c. The Preacher the Teacher / d. The Apocalypse", "Close to the Edge", "Yours Is No Disgrace", "Starship Trooper")],
                         [False, True, True, False, True])
        self.assertEqual(sides.playing(yes, spin("Starship Trooper"))["length"], 861 + 564)  # the whole side, wherever it was started

    def test_the_side_and_the_track_on_it(self):
        yes, place = look_up(release(YESSONGS)), lambda *titles: sides.playing(yes, spin(*titles))["place"]
        self.assertEqual([place(t) for t in ("Mood for a Day", "Roundabout", "Your Move", "Starship Trooper")], [
            {"side": "C", "track": 1, "of": 3}, {"side": "C", "track": 3, "of": 3}, {"side": "D", "track": 1, "of": 2}, {"side": "F", "track": 2, "of": 2}])
        self.assertEqual(place("Close to the Edge", "Siberian Khatru")["side"], "A")  # in any order
        self.assertIsNone(place("Mood for a Day", "Noise"))  # that song is not on it, so not the last one's place either

    def test_what_the_plays_tell_about_the_copy(self):
        songs = [("One", 100), ("Two", 200), ("Three", 300), ("Four", 400)]
        lp = [[1, [list(s) for s in songs[:2]]], [1, [list(s) for s in songs[2:]]]]
        other = [[1, [list(s) for s in songs[:1]]], [1, [list(s) for s in songs[1:]]]]
        more = [lp[0], [1, [*lp[1][1], ["Five", 100]]]]
        listing = [[title, "Someone", seconds] for title, seconds in songs]

        def tell(editions, *pauses, plays=4, listings=(listing,)):
            """pauses: the seconds between one song and the next, for each listen"""
            all_plays, pairs, t = [], [], 0
            for listen in pauses:
                now = []
                for (title, seconds), pause in zip(songs[:plays], (*listen, 0)):
                    now.append({"title": title, "began": t})
                    t += seconds + pause
                all_plays += now
                pairs += [list(p) for p in zip(now, now[1:])]
                t += 100000
            return sides.detected(editions, all_plays, pairs, listings)
        guess = {"sides": [2, 2], "after": [], "learned": False, "sure": False, "straight": False}
        self.assertEqual(sides.detected([lp, other], [], [], [listing]), guess)  # never played: the most common one
        self.assertEqual(tell([lp, other], (0, 40, 0), plays=2), guess)  # not turned yet
        self.assertEqual(tell([lp, other], (0, 40, 0)), guess | {"after": [2], "sure": True})
        self.assertEqual(tell([lp, other], (40, 0, 0)), guess | {"sides": [1, 3], "after": [1], "sure": True})
        self.assertEqual(tell([lp, more], (0, 40, 0)), guess | {"after": [2]})  # both are turned there
        # A longer one streamed once, with a song the LP does not have: still the LP that was turned.
        turned, streamed = [{"title": t, "began": b} for t, b in (("One", 0), ("Two", 100), ("Three", 340), ("Four", 640))], [
            {"title": t, "began": 100000 + b} for t, b in (("One", 0), ("Two", 100), ("Three", 300), ("Four", 600), ("Five", 1000))]
        pairs = [list(p) for plays in (turned, streamed) for p in zip(plays, plays[1:])]
        self.assertEqual(sides.detected([lp, more], turned + streamed, pairs, [listing])["sides"], [2, 2])
        self.assertEqual(tell([lp], (0, 0, 0)), guess | {"straight": True})  # a CD or a stream
        self.assertEqual(tell([lp], (0, 40, 0), (0, 40, 0), (0, 0, 0))["sure"], True)  # one stream does not make it another copy
        # No vinyl edition has it: learned from the turns, for sure once every pause between two songs was heard.
        # and each turn twice: one alone may be the phone.
        self.assertEqual(tell([], (0, 0, 40)), guess | {"sides": [3, 1], "after": [3], "learned": True})
        self.assertEqual(tell([], (0, 0, 40), (0, 0, 40)), guess | {"sides": [3, 1], "after": [3], "learned": True, "sure": True})
        self.assertEqual(tell([lp], (40, 40, 0))["sure"], False)
        # An edition that is turned there too, but also where it played on.
        four = [[1 + i // 2, [list(song)]] for i, song in enumerate(songs)]
        self.assertEqual(tell([four], (0, 40, 0)), guess | {"sides": [1, 1, 1, 1], "after": [2]})
        self.assertEqual(tell([], (0, 40, 0), plays=3), guess | {"after": [2], "learned": True})
        self.assertIsNone(tell([], (0, 0, 0)))
        self.assertIsNone(sides.detected([], [], [], [listing]))

    def test_a_cd_is_the_one_whose_songs_play(self):
        short, long = ([[f"Song {w}", "Someone", 100] for w in "one two three four".split()[:n]] for n in (2, 4))
        cd = lambda *titles: len(sides.flat(sides.of({"kind": "cd", "sides": []}, [], [short, long], [{"title": f"Song {t}", "began": None} for t in titles])))
        self.assertEqual([cd(), cd("one"), cd("one", "two", "three")], [2, 2, 4])
        self.assertEqual(len(sides.flat(sides.of({"kind": "cd", "sides": []}, [], [long, short], []))), 2)  # as the timeline has it

    def test_a_side_played_again(self):
        yes = look_up(release(YESSONGS))
        self.assertEqual(self.then(yes, "Siberian Khatru", "Perpetual Change", "Siberian Khatru"), (530 + 686, "flip"))
        self.assertEqual(self.then(yes, "Siberian Khatru", "Perpetual Change", "Roundabout", "Perpetual Change"), (848 + 595, "change"))

    def test_side_two_first(self):
        one = look_up(release([(1, "A1", "One", 100), (1, "A2", "Two", 200), (1, "B1", "Three", 300), (1, "B2", "Four", 400)]))
        self.assertEqual([self.then(one, *t) for t in (["Three"], ["Three", "Four", "One"], ["One", "Two", "Three"], ["Two", "Noise"])],
                         [(700, "side"), (300, "last"), (700, "last"), (199, "flip")])  # goes by the last song it knows

    def test_a_set_for_a_record_changer(self):
        # Its first record has the sides 1 and 4.
        found = look_up(release([(1, "A", "One", 100), (1, "D", "Four", 400), (2, "B", "Two", 200), (2, "C", "Three", 300)]))
        self.assertEqual([self.then(found, *t) for t in (["One"], ["One", "Two"], ["One", "Two", "Three"], ["One", "Two", "Three", "Four"])],
                         [(100, "change"), (200, "flip"), (300, "change"), (400, "last")])

    def test_the_edition_with_the_songs_heard(self):
        short = [(1, f"{'AB'[i > 2]}{i}", f"Song {w}", 100) for i, w in enumerate(("one", "two", "three", "four", "five"))]
        long = [(1 + (i > 2), f"{'ABC'[i // 2]}{i}", f"Song {w}", 100) for i, w in enumerate(("one", "two", "three", "four", "five", "six"))]
        both = look_up(release(long), release(short), release(short))
        self.assertEqual(self.then(both, "Song one"), (300, "flip"))  # most have that one
        self.assertEqual(self.then(both, "Song one", "Song six"), (100, "last"))

    def test_without_sides_or_lengths_nothing_is_said(self):
        tracks = [(1, "A1", "One", None), (1, "B1", "Two", 200)]
        self.assertEqual(look_up(release(tracks, "CD"), release([(1, "1", "One", 100), (1, "2", "Two", 200)])), [])
        self.assertEqual(look_up(release([(1, "A1", "One", 100), (1, "A2", "Two", 200)])), [])  # one side
        found = look_up(release(tracks))
        self.assertEqual([self.then(found, t) for t in ("One", "Two", "Three")], [None, (200, "side"), None])
        self.assertIsNone(sides.playing(found, []))
        self.assertIsNone(sides.playing(found, [{"title": "Two", "began": None}]))
        self.assertEqual(self.then(look_up(release(tracks), release([(1, "1", "One", 123)], "CD")), "One"), (123, "flip"))  # from the CD

    def test_vinyl_editions_behind_many_others_and_with_a_cd(self):
        cd, bootleg = release([(1, "1", "One", 100)], "CD"), release([(1, "A", "Two", 1), (1, "B", "One", 1)], status="Bootleg")
        lp = release([(1, "A", "One", 100), (1, "B", "Two", 200)])
        lp["media"].append(cd["media"][0])
        self.assertEqual(look_up(bootleg, *[cd] * 30, lp), [[[1, [["One", 100]]], [1, [["Two", 200]]]]])

    def test_a_45_that_musicbrainz_does_not_have(self):
        # Julie Is Her Name: one record there, two at 45 rpm here.
        songs = [f"Song {w}" for w in "one two three four five six seven eight nine ten".split()]
        lp = look_up(release([(1, "AB"[i > 4] + str(i), t, 200) for i, t in enumerate(songs)]))
        times, t = [], 0
        for i in range(10):
            times.append(t)
            t += 200 + (60 if i + 1 in (3, 5, 8) else 2)
        spun = [{"title": s, "began": b} for s, b in zip(songs, times)]
        pairs = [list(p) for p in zip(spun, spun[1:])]
        listing = [[[s, "Julie London", 200] for s in songs]]

        def then(songs, pairs, editions=lp):
            found = sides.playing(editions, songs, pairs, listing)
            return found and (found["ends"] - songs[-1]["began"], found["then"])
        self.assertEqual(then(spun[:3], pairs[:2]), (600, "flip"))  # the first time as the 33
        self.assertEqual([then(spun[:n], pairs[:n - 1]) for n in (4, 5, 6, 9)], [None] * 4)  # turned after three: it is another copy
        expected = {1: (600, "flip"), 3: (200, "flip"), 4: (400, "change"), 6: (600, "flip"), 9: (400, "last")}
        for editions in (lp, []):  # the next spin; also when MusicBrainz has no vinyl at all
            self.assertEqual({n: then(spun[:n], pairs, editions) for n in expected}, expected)
        self.assertEqual(then(spun[8:9], pairs), (400, "side"))
        self.assertEqual(then(spun[:4] + spun[:1], pairs[:4]), (600, "flip"))  # side one again, right after side two began
        self.assertIsNone(then(spun[:3], pairs[:2], []))
        self.assertIsNone(sides.playing(lp, spun[:1], pairs[:3])["place"])  # when to turn, but not which side it is: a pause may be missing
        self.assertEqual(sides.playing(lp, spun[8:9], pairs * 2)["place"], {"side": "D", "track": 1, "of": 2})  # all of them were heard, and each turn twice
        # After a stream it is taken for one until it is turned again; then it is still the 45, as that was heard more often. One pause
        # for the phone is forgotten the next time.
        streamed = [[a, b | {"began": a["began"] + 200}] for a, b in pairs]
        self.assertEqual(then(spun[:1], pairs * 2 + streamed), (2000, "end"))
        self.assertEqual(then(spun[:4], pairs * 2 + streamed + pairs[:3]), (400, "change"))
        self.assertEqual(then(spun[:1], pairs[:3] + streamed), (2000, "end"))
        self.assertEqual(then(spun[:1], pairs[:3] + streamed[:4]), (1000, "flip"))

    def test_played_on_where_it_has_to_be_turned(self):
        lp = look_up(release([(1, "A1", "One", 100), (1, "A2", "Two", 200), (1, "B1", "Three", 300), (1, "B2", "Four", 400)]))
        one, two, three, four = ({"title": t, "began": b} for t, b in (("One", 0), ("Two", 100), ("Three", 302), ("Four", 602)))
        then = lambda plays, pairs, **more: {k: v for k, v in sides.playing(lp, plays, pairs, **more).items() if k not in ("last_song", "place")}
        self.assertEqual(then([one, two], [[one, two]]), {"ends": 300, "then": "flip", "length": 300})
        for known in (False, True):
            self.assertEqual(then([one, two, three], [[one, two], [two, three]], known=known), {"ends": 1002, "then": "end", "length": 1000})
        turned = three | {"began": 340}
        self.assertEqual(then([one, two, turned], [[two, three], [one, two], [two, turned]]), {"ends": 1040, "then": "last", "length": 700})
        self.assertTrue(sides.playing(lp, [four], [[two, three]])["last_song"])
        self.assertEqual(then([one, two], [[two, three | {"began": 40}]])["then"], "flip")  # a start heard wrong tells nothing
        self.assertEqual(then([one, two], [[two, three | {"began": 5000}]])["then"], "flip")  # and so does leaving it alone

    def test_a_copy_someone_said_they_have(self):
        songs = [["One", 100], ["Two", 200], ["Three", 300], ["Four", 400]]
        one, two, three = ({"title": t, "began": b} for t, b in (("One", 0), ("Two", 160), ("Three", 362)))
        cd, lp = [[1, songs]], [[1, songs[:2]], [1, songs[2:]]]
        # A pause after One, where this copy is not turned.
        self.assertEqual(sides.playing([cd], [one, two], known=True), {"ends": 1060, "then": "end", "last_song": False, "length": 1000,
                         "place": {"side": None, "track": 2, "of": 4}})
        self.assertEqual(sides.playing([lp], [one, two], known=True), {"ends": 360, "then": "flip", "last_song": True, "length": 300,
                         "place": {"side": "A", "track": 2, "of": 2}})
        self.assertEqual(sides.playing([lp], [one, two, three], [[three, one]], known=True)["then"], "end")

    def test_a_copy_has_the_songs_of_the_edition_that_plays(self):
        a, b = ([[1, [[t, 100] for t in half]] for half in halves] for halves in ((("One", "Two"), ("Three", "Four")), (("One", "Three"), ("Four", "Two"))))
        plays, lp = spin("One", "Three", "Four"), {"kind": "record", "sides": [2, 2]}
        self.assertEqual([sides.of(lp, [a, b], [], p) for p in (plays, plays[:1])], [b, a])
        listings = [[[t, "X", s] for _, half in e for t, s in half] for e in (a, b)]
        self.assertEqual(sides.of({"kind": "cd", "sides": [4]}, [], listings, plays), [[1, b[0][1] + b[1][1]]])
        self.assertEqual([r for r, _ in sides.of(lp | {"sides": [1, 1, 1, 1]}, [a, b], listings, plays)], [1, 1, 2, 2])
        self.assertIsNone(sides.of(lp | {"sides": [2, 3]}, [a, b], listings, plays))

    def test_a_song_twice_on_the_album(self):
        sides_ = [[1, [["One", 100], ["Two", 100], ["One", 100]]], [1, [["Three", 100], ["Four", 100]]]]
        play = lambda *began: [{"title": t, "began": b} for t, b in zip(("One", "Two", "One", "Three"), began)]
        self.assertEqual([sides.playing([sides_], play(0, 100, 200, at), known=True)["then"] for at in (300, 340)], ["end", "last"])

    def test_which_copy_plays(self):
        songs = [[f"Song {w}", 100] for w in "one two three four five six".split()]
        lp, cd, longer = [[1, songs[:2]], [1, songs[2:4]]], [[1, songs[:4]]], [[1, songs]]
        copies = [lp, cd, longer]
        play = lambda *began: [{"title": s, "began": b} for (s, _), b in zip(songs, began)]
        self.assertEqual([sides.choose(copies, play(0, 100), last) for last in range(3)], [0, 1, 2])  # nothing tells: as before
        self.assertEqual([sides.choose(copies, play(0, 100, 240), last) for last in range(3)], [0, 0, 0])  # turned
        self.assertEqual([sides.choose(copies, play(0, 100, 200), last) for last in range(3)], [1, 1, 2])  # played on
        self.assertEqual(sides.choose(copies, play(0, 100, 200, 300, 400), 0), 2)  # a song only that one has
        two = [[1 + i // 2, songs[i:i + 1]] for i in range(6)]
        self.assertEqual(sides.choose([two, longer], play(0, 100, 240), 1), 0)  # played on once, then turned

    def test_a_later_pressing_in_another_order(self):
        """Once Upon a Christmas: 5 + 4 songs, where MusicBrainz has the record of 1984 and this order on CD."""
        lp = look_up(release([(1, n, t, s) for n, t, s in (
            ("A1", "I Believe in Santa Claus", 198), ("A2", "Winter Wonderland / Sleigh Ride", 217), ("A3", "Christmas Without You", 232),
            ("A4", "The Christmas Song", 200), ("A5", "A Christmas to Remember", 240), ("B1", "With Bells On", 158), ("B2", "Silent Night", 195),
            ("B3", "The Greatest Gift of All", 222), ("B4", "White Christmas", 182), ("B5", "Once Upon a Christmas", 259))]))
        first = [[t, "", s] for _, songs in lp[0] for t, s in songs]
        cd = [[t, "", s] for t, s in (("I Believe in Santa Claus", 208), ("Winter Wonderland / Sleigh Ride", 221), ("With Bells On", 160),
              ("Christmas Without You", 231), ("White Christmas", 184), ("A Christmas to Remember", 219), ("Hard Candy Christmas", 218),
              ("The Greatest Gift of All", 224), ("Once Upon a Christmas", 261))]
        began, plays = 1000, []
        for i, (title, _, seconds) in enumerate(cd):
            plays.append({"title": title, "began": began})
            began += seconds + (94 if i == 4 else 2)
        pairs = lambda n: list(zip(plays[:n], plays[1:n]))
        says = lambda n, before=[]: (r := sides.playing(lp, plays[:n], before + pairs(n), [first, cd])) and (r["then"], round(r["ends"] - plays[n - 1]["began"]))
        self.assertEqual(says(2), ("flip", 217 + 232 + 200 + 240))  # it could still be the record of 1984
        self.assertEqual([says(n) for n in (4, 5, 6)], [None] * 3)  # nothing, rather than a flip four minutes late
        again = pairs(9)
        self.assertEqual([says(n, again) for n in (1, 5, 6, 9)], [("flip", 208 + 221 + 160 + 231 + 184), ("flip", 184), ("last", 219 + 218 + 224 + 261), ("last", 261)])
        old = spin("I Believe in Santa Claus", "Winter Wonderland / Sleigh Ride", "Christmas Without You", "The Christmas Song")
        self.assertEqual(sides.playing(lp, old, again + list(zip(old, old[1:])), [first, cd])["ends"], 1003 + 200 + 240)  # the one of 1984 after all
        short = [first[i] for i in (0, 1, 4, 5, 6, 7)]  # an edition without two of the songs is no other order: Shazam missed them
        missed = spin("Winter Wonderland / Sleigh Ride", "A Christmas to Remember")
        self.assertEqual(sides.playing(lp, missed, [], [short])["then"], "flip")

    def test_a_stream_of_a_longer_edition_does_not_silence_the_record(self):
        songs = [(1, f"{'AB'[i > 1]}{i % 2 + 1}", f"Song {w}", 200) for i, w in enumerate(("one", "two", "three", "four"))]
        lp, short = look_up(release(songs)), [[t, "", s] for *_, t, s in songs]
        deluxe = short + [["Song two", "", 200], ["Song one", "", 200]]  # its bonus tracks: other takes
        stream = [{"title": t, "began": 1000 + 202 * i} for i, (t, *_) in enumerate(deluxe)]
        record = [{"title": t, "began": 50000 + 202 * i + 60 * (i > 1)} for i, (t, *_) in enumerate(short)]
        plays = [{"title": "Song one", "began": 90000}, {"title": "Song two", "began": 90202}]
        before = [pair for spun in (stream, record, plays) for pair in zip(spun, spun[1:])]
        self.assertEqual(sides.playing(lp, plays, before, [short, deluxe])["then"], "flip")

    def test_the_pauses_tell_which_edition_it_is(self):
        songs = [(1, f"{'AB'[i > 3]}{i}", f"Song {w}", 100) for i, w in enumerate(("one", "two", "three", "four", "five", "six"))]
        slow, fast = release(songs), release([(1 + i // 4, f"{'ABC'[i // 2]}{i}", t, s) for i, (_, _, t, s) in enumerate(songs)])
        both = look_up(slow, slow, fast)
        turned = lambda pause: [[{"title": "Song two", "began": 0}, {"title": "Song three", "began": 100 + pause}]]
        one = spin("Song one")
        self.assertEqual([sides.playing(both, one, turned(pause))["ends"] for pause in (2, 40, 5000)], [1400, 1200, 1400])
        self.assertEqual(sides.playing(look_up(fast, fast, slow), one, turned(2))["ends"], 1400)  # it went on: not that 45
