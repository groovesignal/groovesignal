import unittest
from datetime import datetime, timezone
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
        straight = [{"title": t, "began": 1000 + 100 * i, "length": 100} for i, t in enumerate(("One", "Three", "Four", "Two"))]
        self.assertIsNone(sides.of(lp | {"sides": [2, 3]}, [a, b], listings, straight))

    def test_a_set_for_a_record_changer(self):
        songs = [[w, "X", 100] for w in "One Two Three Four Five Six".split()]
        def then(count, copy, *editions):
            copy = {"kind": "record", "sides": [1] * count} | copy
            heard = [dict(title=t, began=1000 + 160 * i) for i, (t, *_) in enumerate(songs[:count])]
            edition = [[[r, [[t, 100]]] for r, (t, *_) in zip(records, songs)] for records in editions]
            return [sides.playing([sides.of(copy, edition, [songs[:count]], heard[:n])], heard[:n], known=True)["then"] for n in range(1, count + 1)]
        usual, changer = ["flip", "change", "flip", "last"], ["change", "flip", "change", "last"]
        for editions in ((), ((1, 1, 2, 2),), ((1, 2, 2, 1),), ((1, 1, 2, 2), (1, 2, 2, 1))):  # typed, and as listed
            self.assertEqual((then(4, {"changer": True}, *editions), then(4, {"changer": False}, *editions)), (changer, usual))
            self.assertEqual(then(4, {}, *editions), changer if editions[:1] == ((1, 2, 2, 1),) else usual)
        lp = {"kind": "record", "sides": [1] * 4}
        self.assertEqual([sides.is_paired(lp | said, [[[r, [["One", 100]]] for r in edition] for edition in editions]) for said, *editions in (
            ({}, (1, 2, 2, 1)), ({}, (2, 3, 3, 2)), ({}, (1, 1, 2, 2)), ({}, (1, 1, 1, 1)), ({},), ({"changer": True},), ({"changer": False}, (1, 2, 2, 1)))], [True, True, False, False, False, True, False])
        self.assertEqual(then(6, {"changer": True}), ["change", "change", "flip", "change", "change", "last"])
        self.assertEqual([sides.can_pair({"kind": k, "sides": [1] * n}) for k, n in (("record", 2), ("record", 4), ("record", 5), ("record", 6), ("cd", 4))], [False, True, False, True, False])

    def test_a_copy_whose_songs_come_in_another_order(self):
        """Seen live: Songs for Swingin' Lovers! on a record of 6+6 songs (SM-653), picked as the one of 8+7. Its first side was over after
        "Too Marvelous for Words", and the page said "Flip the record in 9 min"."""
        a = (("You Make Me Feel So Young", 176), ("It Happened in Monterey", 155), ("You're Getting to Be a Habit With Me", 138), ("You Brought a New Kind of Love to Me", 168),
             ("Too Marvelous for Words", 148), ("Old Devil Moon", 236), ("Pennies From Heaven", 162), ("Love Is Here to Stay", 160))
        b = (("I've Got You Under My Skin", 222), ("I Thought About You", 150), ("We'll Be Together Again", 264), ("Makin' Whoopee", 186), ("Swingin' Down the Lane", 173),
             ("Anything Goes", 162), ("How About You?", 166))
        long = dict(a + b)
        usual, theirs = ([[1, [[t, long[t]] for t in side]] for side in two] for two in ((dict(a), dict(b)), (
            [a[i][0] for i in (0, 2, 1, 3, 5, 4)], [b[i][0] for i in (0, 2, 4, 3, 5, 6)])))

        def listen(*titles, pause=1, began=1000):
            out = []
            for title in titles:
                out.append({"title": title, "began": began})
                began += long[title] + pause
            return out
        first = [title for title, _ in theirs[0][1]]
        for known in (True, False):
            then = lambda copy, plays: (lambda found: found and (found["then"], found["place"]["side"], found["place"]["track"], found["place"]["of"]))(sides.playing([copy], plays, known=known))
            self.assertEqual([then(usual, listen(*first[:n])) for n in range(1, 7)], [("flip", "A", 1, 8), ("flip", "A", 3, 8), None, None, None, None])
            self.assertEqual([then(theirs, listen(*first[:n])) for n in range(1, 7)], [("flip", "A", n, 6) for n in range(1, 7)])
            # One song heard wrong is not enough, once more of them fit.
            self.assertEqual(then(usual, listen(a[0][0], a[1][0], a[2][0], b[3][0], a[4][0], a[5][0], a[6][0])), ("flip", "A", 7, 8))
            # Songs skipped, or a side put on again, leave a gap.
            self.assertEqual(then(usual, listen(*first, pause=60)), ("flip", "A", 5, 8))
        self.assertTrue(sides.another(usual, listen(*first)))
        self.assertFalse(sides.another(theirs, listen(*first)))
        self.assertFalse(sides.another(usual, []))
        self.assertFalse(sides.another(usual, listen(*first) + listen(*[title for title, _ in a], began=90000)))  # only the last listen counts

    def test_a_record_that_is_in_no_database(self):
        """Seen live: Songs for Swingin' Lovers! with 6+6 songs, typed in, where the only one listed has 8+7. The sleeve says what is on it."""
        listed = [["You Make Me Feel So Young", 176], ["It Happened in Monterey", 155], ["You're Getting to Be a Habit With Me", 138], ["You Brought a New Kind of Love to Me", 168],
                  ["Too Marvelous for Words", 148], ["Old Devil Moon", 236], ["Pennies From Heaven", 162], ["Love Is Here to Stay", 160], ["I've Got You Under My Skin", 222],
                  ["I Thought About You", 150], ["We'll Be Together Again", 264], ["Makin' Whoopee", 186], ["Swingin' Down the Lane", 173], ["Anything Goes", 162], ["How About You?", 166]]
        long, a, b = dict(listed), [listed[i][0] for i in (0, 2, 1, 3, 5, 4)], [listed[i][0] for i in (8, 10, 12, 9, 14, 13)]
        listing, editions, typed = [[t, None, n] for t, n in listed], [[[1, listed[:8]], [1, listed[8:]]]], {"kind": "record", "sides": [6, 6]}

        def side(titles_, began, **more):
            out = []
            for title in titles_:
                out.append({"title": title, "began": began, "length": long.get(title, 200)} | more)
                began += long.get(title, 200) + 1
            return out, began

        def spin_(began, *parts, pause=45):
            out = []
            for part in parts:
                plays, began = side(part, began)
                out, began = out + plays, began + pause
            return out
        names = lambda copy: copy and [[title for title, _ in tracks] for _, tracks in copy]
        copy = lambda plays, now=None, copy=typed: sides.of(copy, editions, [listing], plays if now is None else now, plays)

        def says(before, now):
            """What the countdown says after each song of a listen."""
            out = []
            for n in range(1, len(now) + 1):
                found = copy(before + now[:n], now[:n])
                found = found and sides.playing([found], now[:n], listings=[listing], known=True)
                out.append(found and (("about " if "about" in found else "") + found["then"], found["place"]["side"], found["place"]["track"], round(found["ends"])))
            return out
        first, again = spin_(1000, a, b), spin_(200000, a, b)
        self.assertIsNone(copy([]))
        ends = lambda plays: (plays[5]["began"] + long[a[-1]], plays[11]["began"] + long[b[-1]])
        # The first time it is a guess up to a side's last song, never what another version has.
        told = says([], first)
        self.assertEqual([one[:3] for one in told], [("about flip", "A", n) for n in range(1, 6)] + [("flip", "A", 6)] + [("about last", "B", n) for n in range(1, 6)] + [("last", "B", 6)])
        self.assertEqual((told[5][3], told[11][3]), ends(first))
        self.assertTrue(all(abs(one[3] - ends(first)[i > 5]) < 90 for i, one in enumerate(told)))
        self.assertEqual(names(copy(first)), [a, b])
        again_ = says(first, again)
        self.assertEqual([one[:3] for one in again_], [("flip", "A", n) for n in range(1, 7)] + [("last", "B", n) for n in range(1, 7)])
        self.assertTrue(all(abs(one[3] - ends(again)[i > 5]) <= 6 for i, one in enumerate(again_)))
        # Side B another day, and started there. A stream plays on, so it teaches nothing.
        self.assertEqual(names(copy(spin_(1000, a) + spin_(90000, b))), [a, b])
        stream = spin_(1000, [t for t, _ in listed])
        self.assertIsNone(copy(stream))
        self.assertEqual(names(copy(stream + spin_(90000, a))), [a, [""] * 6])
        self.assertEqual(says(first, spin_(90000, [t for t, _ in listed]))[5:], [None] * 10)
        # Of the side that plays the songs so far; sides.unsure: the next one may be any.
        half = copy(first[:3])
        self.assertEqual(names(half), [a[:3] + [""] * 3, [""] * 6])
        self.assertTrue(sides.unknown(half) and sides.unsure(half, first[:3] + first[6:7]))
        self.assertFalse(sides.unknown(copy(first)) or sides.unsure(half, first[:3]))
        # A song that Shazam never names is known by its length once the record was turned after it; a phone call on the first listen is none.
        gap = [play for play in first if play["title"] != a[2]]
        found = copy(gap + again[:1], again[:1])
        self.assertEqual((names(found), found[0][1][2][1], sides.unknown(found)), ([a[:2] + [""] + a[3:], b], 157, False))
        self.assertEqual(says(gap, [play for play in again if play["title"] != a[2]])[0][:2], ("flip", "A"))
        self.assertEqual([one and one[0] for one in says([], gap[:5])], ["about flip"] * 2 + [None] * 3)
        # Started at side B, or in the middle, nothing says which side it is. Nor does the end of a stream.
        self.assertEqual(says([], spin_(1000, b)), [None] * 6)
        self.assertEqual(says(spin_(1000, [t for t, _ in listed[9:]]), first), told)
        # A version that begins with another song is learned once it was turned.
        self.assertEqual(names(copy(spin_(1000, a[1:] + a[:1], b) + spin_(90000, b))), [a[1:] + a[:1], b])
        # One heard wrong once doesn't stay; the last word is what was heard more often.
        wrong = spin_(400000, a[:4] + ["Makin' Whoopee"] + a[5:], b)
        for play in wrong[5:]:
            play["began"] += long[a[4]] - long["Makin' Whoopee"]
        self.assertEqual(names(copy(first + again + wrong)), [a, b])
        # Skipped songs, and a song only this version has.
        self.assertIsNone(copy([play | {"began": 1000 + 60 * i} for i, play in enumerate(first)][1:]))
        self.assertEqual(names(copy(spin_(1000, a[:5] + ["Bonus"], b))), [a[:5] + ["Bonus"], b])
        # A listed version with as many on each side, in another order: what is heard wins.
        other = {"kind": "record", "sides": [8, 7]}
        mixed = [listed[i][0] for i in (0, 2, 1, 4, 3, 6, 5, 7)]
        self.assertEqual(names(copy(spin_(1000, mixed, [t for t, _ in listed[8:]]), copy=other)), [mixed, [t for t, _ in listed[8:]]])
        self.assertEqual(copy(first, copy=other), editions[0])

    def test_a_listed_song_that_was_shorter(self):
        """Seen live: side two of Sinatra at the Sands has the Tea Break, 708 seconds long, which was over after 543. So the listen seemed to
        begin anew with You Make Me Feel So Young, and that with five songs of side three as side one."""
        long = [225, 162, 223, 151, 136, 280, 170, 53, 708, 201, 176, 177, 141, 241, 198, 264]
        began = [0, 226, 389, 615, 767, 904, 1235, 1408, 1463, 2006, 2333, 2508, 2685, 2831, 3067, 3289]
        songs = [["Song " + name, seconds] for name, seconds in zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen".split(), long)]
        edition = [[1, songs[:6]], [1, songs[6:10]], [2, songs[10:]]]
        plays = [{"title": title, "began": 1000 + at, "length": seconds} for (title, seconds), at in zip(songs, began)]
        self.assertEqual(sides.of({"kind": "record", "sides": [6, 4, 6]}, [edition], [[[t, None, s] for t, s in songs]], plays, plays), edition)

    def test_two_songs_of_one_name(self):
        """A Charlie Brown Christmas has Christmas Time Is Here twice, of 6 and of 3 minutes: which one tells its recording's length."""
        self.assertEqual([sides.lasts([365, 167], {"length": n}) for n in (364, 165, 240, None)], [365, 167, 240, None])
        self.assertEqual([sides.lasts([200, 203], {"length": 90}), sides.lasts([], {"length": 90}), sides.lasts([], {})], [200, 90, None])

    def test_a_song_too_many_typed(self):
        """Love Actually: 4+4+4+6 typed for 17 songs, and an edition in another order has 18. White Christmas was on side C then."""
        words = "one two three four five six seven eight nine".split()
        record = [[f"Song {w}", "X", 100] for w in words[:7]]
        other = [record[i] for i in (4, 0, 6, 1, 3, 5, 2)] + [[f"Song {words[7]}", "X", 100]]
        typed, plays = {"kind": "record", "sides": [3, 5]}, spin(*(t for t, *_ in record))
        songs = lambda of_it: [[t for t, _ in side] for _, side in of_it]
        titles_ = [t for t, *_ in record]
        for heard, before in ((plays[:3], ()), (plays[:1], plays)):  # this listen tells, or the ones before
            self.assertEqual(songs(sides.of(typed, [], [record, other], heard, before)), [titles_[:3], titles_[3:]])
            two = sides.of(typed | {"sides": [2, 1, 2, 3], "changer": True}, [], [record, other], heard, before)
            self.assertEqual([r for r, _ in two], [1, 2, 2, 1])
        same = [t for t, *_ in other]
        self.assertEqual(songs(sides.of(typed, [], [record, other], spin(*same[:4]), plays)), [same[:3], same[3:]])  # the other one plays
        self.assertEqual(songs(sides.of(typed, [], [record, other], plays[:1])), [same[:3], same[3:]])  # nothing tells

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

    def test_one_flip_tells_the_sides_when_no_edition_does(self):
        """Alexandria the Great: saved, flipped once after 5 of 10 songs, and nothing was said on side two."""
        lengths = [245, 141, 168, 271, 239, 243, 166, 247, 144, 325]
        listing = [[f"Song {chr(65 + i)}", "x", long] for i, long in enumerate(lengths)]

        def says(*flips, upto, editions=(), lengths=lengths):
            began, plays = 1000, []
            for i, long in enumerate(lengths[:upto]):
                plays.append({"title": listing[i][0], "began": began})
                began += long + 119 * (i + 1 in flips)
            found = sides.playing(editions, plays, list(zip(plays, plays[1:])), [[[*song[:2], long] for song, long in zip(listing, lengths)]])
            return found and (found["ends"] - plays[-1]["began"], found["then"], found.get("about"), found["place"])
        self.assertIsNone(says(5, upto=5))  # not flipped yet
        self.assertEqual(says(5, upto=6), (1125, "last", True, None))
        self.assertEqual(says(5, upto=9), (469, "last", True, None))
        self.assertIsNone(says(2, upto=3))  # a phone call: 31 minutes would be left
        self.assertIsNone(says(3, upto=4))  # 27, three times side one
        self.assertIsNone(says(8, upto=9))  # a side of 8 minutes after one of 29
        self.assertEqual(says(4, 5, upto=6)[:3], (1125, "last", True))  # the phone, and then the flip
        self.assertIsNone(says(5, upto=6, lengths=[2 * long for long in lengths]))  # no side is that long
        self.assertIsNone(says(5, upto=6, editions=[[(1, [(song[0], song[2]) for song in listing[:6]]), (1, [(song[0], song[2]) for song in listing[6:]])]]))  # MusicBrainz says 6 + 4

    def test_editions_nobody_picked_are_a_guess_while_others_fit_too(self):
        """Discogs has Songs for Swingin' Lovers! with 8+7 and with 8+8 songs, and another album can have 3+1 and 2+2."""
        songs = [("One", 100), ("Two", 100), ("Three", 100), ("Four", 100)]
        editions = [[(1, songs[:n]), (1, songs[n:])] for n in (3, 2)]

        def says(*began, **more):
            plays = [{"title": songs[i][0], "began": at} for i, at in enumerate(began)]
            found = sides.playing(editions, plays, list(zip(plays, plays[1:])), **more)
            return found["ends"], found.get("about")
        self.assertEqual((says(1000), says(1000, guess=True)), ((1300, None), (1300, True)))
        self.assertEqual(says(1000, 1100, 1240, guess=True), (1440, None))  # turned after two: it is the other one
        self.assertEqual(says(1000, 1100, 1200, guess=True), (1300, None))  # played on there: it is the first one
        editions = [[(1, songs[:2]), (1, songs[2:])], [(1, songs[:2]), (1, songs[2:3]), (2, songs[3:])]]
        self.assertEqual(says(1000, guess=True), (1200, None))  # all of them turn this side here

    def test_a_flip_counts_more_than_editions_nobody_picked(self):
        """Discogs says 6 + 4 songs, and this record has 5 + 5."""
        listing = [[f"Song {chr(65 + i)}", "x", long] for i, long in enumerate([245, 141, 168, 271, 239, 243, 166, 247, 144, 325])]
        guess = lambda *cuts: [(1 + i // 2, [(title, long) for title, _, long in listing[a:b]]) for i, (a, b) in enumerate(zip((0, *cuts), (*cuts, 10)))]

        def spin(at, *flips):
            plays = []
            for i, (title, _, long) in enumerate(listing):
                plays.append({"title": title, "began": at})
                at += long + 119 * (i + 1 in flips)
            return plays
        couples = lambda plays: list(zip(plays, plays[1:]))
        for editions in ([guess(6)], [guess(6), guess(4)]):
            now = spin(1000, 5)
            says = lambda n, before=(): (r := sides.playing(editions, now[:n], [*before, *couples(now[:n])], [listing], guess=True)) and (r["ends"] - now[n - 1]["began"], r["then"], r.get("about"))
            self.assertEqual(says(6), (1125, "last", True))
            before = couples(spin(-90000, 5))
            self.assertEqual((says(1, before), says(6, before)), ((1064, "flip", None), (1125, "last", None)))
            heard = sides.detected(editions, spin(-90000, 5), before, [listing], guess=True)
            self.assertEqual((heard["sides"], heard["learned"]), ([5, 5], True))
            self.assertEqual([sides.refuted(editions, spin(0, *flips), couples(spin(0, *flips))) for flips in ((6,), (2, 6), (5,))], [False, True, True])  # 2: the phone
            phone = couples(spin(-180000, 2, 6)) + couples(spin(-90000, 6))
            self.assertFalse(sides.refuted(editions, spin(0, 6), phone))  # played on there the next time

    def test_a_record_divided_another_way_than_the_edition(self):
        songs = [[f"Song {chr(65 + i)}", "x", 200] for i in range(14)]
        part = lambda listing, *cuts: [(1 + i // 2, [(title, long) for title, _, long in listing[a:b]]) for i, (a, b) in enumerate(zip((0, *cuts), (*cuts, len(listing))))]
        couples = lambda *spins: [pair for plays in spins for pair in zip(plays, plays[1:])]

        def spin(at, which, *flips, pause=60):
            plays = []
            for i in which:
                plays.append({"title": songs[i][0], "began": at, "length": 200})
                at += 201 + pause * (i + 1 in flips)
            return plays

        def says(edition, listing, now, n, *before, **more):
            found = sides.playing([edition], now[:n], couples(*before, now[:n]), [listing], **more)
            return found and (round((found["ends"] - now[n - 1]["began"]) / 200), found["then"], found.get("about"))
        ten = songs[:10]
        with self.subTest("MusicBrainz has 5+5, the record 6+4"):
            first, now = spin(0, range(10), 6), spin(90000, range(10), 6)
            self.assertEqual([says(part(ten, 5), ten, now, n, first) for n in (1, 5, 6, 7)], [(6, "flip", None), (2, "flip", None), (1, "flip", None), (4, "last", None)])
            self.assertEqual(sides.detected([part(ten, 5)], first + now, couples(first, now), [ten])["sides"], [6, 4])
            self.assertEqual(says(part(ten, 5), ten, spin(90000, range(10), 5), 1, spin(0, range(10), 5)), (5, "flip", None))
        with self.subTest("a 45 of 3+3+3+3, where MusicBrainz has 6+6, streamed once"):
            twelve = songs[:12]
            heard = [spin(0, range(12)), spin(90000, range(12), 3, 6, 9)]
            self.assertEqual([says(part(twelve, 6), twelve, spin(180000, range(12), 3, 6, 9), n, *heard)[:2] for n in (4, 6)], [(3, "change"), (1, "change")])
        with self.subTest("the phone in the first listen"):
            first, now = spin(0, range(10), 3, 5, pause=120), spin(90000, range(10), 5)
            for guess in (False, True):
                edition = part(ten, 4) if guess else part(ten, 5)
                self.assertEqual(says(edition, ten, now, 1, first, guess=guess), (3, "flip", True))
            self.assertEqual(says(part(ten, 5), ten, now, 4, first), (2, "flip", None))  # played on after the third: that was no flip
        with self.subTest("Discogs has 7+7, the record 8+6, and nobody heard it turned"):
            evening = spin(90000, range(8))
            self.assertEqual(says(part(songs, 7), songs, evening, 8, guess=True), (7, "end", True))
            stream, record = spin(0, range(14)), spin(90000, range(14), 7)
            self.assertEqual(says(part(songs, 7), songs, record, 7, stream, guess=True), (8, "end", None))  # all of it was heard to play on: a stream
            self.assertEqual(says(part(songs, 7), songs, record, 8, stream, guess=True), (7, "last", None))
        with self.subTest("Discogs leaves out two songs"):
            short = [song for i, song in enumerate(ten) if i not in (4, 9)]
            first, cd = spin(0, range(10), 5), spin(-90000, range(12))
            self.assertFalse(sides.refuted([part(short, 4)], [], [], [ten]))
            self.assertTrue(sides.refuted([part(short, 4)], first, couples(first), [ten]))
            self.assertEqual(says(part(short, 4), ten, spin(90000, range(10), 5), 4, first, guess=True), (2, "flip", None))
            named = [["Another name", *song[1:]] if i == 4 else song for i, song in enumerate(ten)]
            self.assertFalse(sides.refuted([part(named, 5)], first, couples(first), [ten]))  # it lacks nothing
            without = ten[:5] + ten[6:]  # it leaves out the first song of side two
            self.assertTrue(sides.refuted([part(without, 4)], first, couples(first), [ten]))
            self.assertEqual(says(part(without, 4), ten, spin(90000, range(10), 5), 1, first, guess=True), (5, "flip", None))
            self.assertFalse(sides.refuted([part(ten, 5)], first, couples(cd, first), [ten, songs[:12]]))  # the CD has more songs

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
        found = sides.playing(lp, plays[:6], pairs(6), [first, cd], guess=True)  # nobody picked that record: the flip just heard tells
        self.assertEqual((found["then"], round(found["ends"] - plays[5]["began"]), found["about"]), ("last", 219 + 218 + 224 + 261, True))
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

    def test_a_side_whose_start_is_taken_for_the_song_before(self):
        """Seen live, with these times: side three of Sinatra at the Sands fades in. It was taken for a stream, with one side of 21 songs."""
        at = lambda n: datetime.fromtimestamp(154 + n, timezone.utc).isoformat().replace("+00:00", "Z")
        play = lambda title, began, heard, first=5: {"title": title, "isrc": None, "began": 154 + began, "started": at(began + first), "heard": at(heard)}
        copy = [[1, [["Tea Break", 708], ["You Make Me Feel So Young", 201]]], [2, [["All Of Me", 176], ["The September Of My Years", 177]]], [2, [["Angel Eyes", 206]]], [1, [["My Kind Of Town", 184]]]]
        young, again = play("You Make Me Feel So Young (Live At The Sands Hotel And Casino/1966)", 0, 188), play("You Make Me Feel So Young", 117, 327, first=200)
        plays = [play("Tea Break", -543, -28), young, again, play("All Of Me", 327, 425)]
        self.assertEqual(sides.once(plays), [plays[0], young, plays[3]])
        found = sides.playing([copy], sides.once(plays), known=True)
        self.assertEqual((found["then"], found["place"], found["ends"]), ("flip", {"side": "B", "track": 1, "of": 2}, 154 + 327 + 176 + 177))
        self.assertEqual(sides.playing([copy], plays, known=True)["then"], "end")  # with it
        # Put on again from its start, it is a play like any other, also when the receiver noticed a little late; so is another take of it,
        # and one nobody knows the times of.
        for other in (play("You Make Me Feel So Young", 189, 300), play("You Make Me Feel So Young", 170, 300), play("You Make Me Feel So Young (Take 2)", 187, 380, first=6), {"title": "You Make Me Feel So Young", "began": None}, play("All Of Me", 100, 300)):
            self.assertEqual(sides.once([young, other]), [young, other])
        # Side one was turned in this listen, so it is still the record after one such mistake.
        copy.insert(0, [1, [["One For My Baby", 280]]])
        found = sides.playing([copy], [play("One For My Baby", -900, -630), *plays], known=True)
        self.assertEqual((found["then"], found["place"]["side"]), ("flip", "C"))

    def test_a_side_that_begins_with_the_end_of_yesterdays_song(self):
        """Seen live, with these times: side four fades in too, ten hours after side three. Only that side played, and it had no side then."""
        at = lambda n: datetime.fromtimestamp(1000 + n, timezone.utc).isoformat().replace("+00:00", "Z")
        play = lambda title, began, first, heard, long: {"title": title, "isrc": None, "began": 1000 + began, "started": at(first), "heard": at(heard), "length": long}
        copy = [[1, [["Tea Break", 708]]], [2, [["You Make Me Feel So Young", 201]]], [2, [["Don't Worry 'Bout Me", 198], ["Makin' Whoopee! (Instrumental)", 264]]],
                [1, [["Where Or When", 166], ["Angel Eyes", 206]]]]
        whoopee, where = play("Makin' Whoopee!", 0, 260, 265, 264), play("Where Or When (Live At The Sands Hotel And Casino/1966)", 258, 270, 426, 166)
        self.assertEqual(sides.once([whoopee]), [whoopee])  # nobody can know yet
        self.assertEqual(sides.once([whoopee, where]), [where])
        found = sides.playing([copy], sides.once([whoopee, where]), known=True)
        self.assertEqual((found["then"], found["place"], found["ends"]), ("side", {"side": "D", "track": 1, "of": 2}, 1000 + 258 + 166 + 206))
        self.assertEqual(sides.playing([copy], [whoopee, where], known=True)["then"], "end")  # with it
        # Side three the same way, where the next song began ten seconds later.
        young, all_of_me = play("You Make Me Feel So Young", 0, 200, 210, 201), play("All Of Me", 209, 240, 365, 176)
        self.assertEqual(sides.once([young, all_of_me]), [all_of_me])
        # A song that did play: heard from further before its end, or with the record turned after it, or of a length nobody knows; a
        # short one; and one longer than its album says, before a song whose place Shazam got wrong.
        for real, after in ((play("Goin' Home", 0, 330, 330, 343), 345), (play("Makin' Whoopee!", 0, 260, 265, 264), 310), (play("Makin' Whoopee!", 0, 260, 265, None), 258),
                            (play("Interlude", 0, 9, 14, 16), 17), (play("Caroline, No", 0, 190, 280, 180), 40)):
            plays = [real, play("Where Or When", after, after + 5, after + 100, 166)]
            self.assertEqual(sides.once(plays), plays)

    def test_a_pause_on_a_stream_of_a_record_someone_has(self):
        """A pause right at a side's end looks like a turn. Played on at the next two, it is taken for the stream it is. Of a record and a
        CD with the same songs, the same rule says which one plays."""
        songs = [[f"Song {n}", 200] for n in range(1, 9)]
        lp, cd = [[1 + i // 4, songs[i:i + 2]] for i in range(0, 8, 2)], [[1, songs]]
        listen = lambda *pauses: [{"title": t, "began": 1000 + 200 * i + sum(pauses[:i])} for i, (t, _) in enumerate(songs)]
        for pauses, then in (((0, 45, 0, 0, 0, 0, 0), ["flip", "flip", "change", "change", "flip", "flip", "end", "end"]),
                             ((0, 45, 0, 0, 0, 45, 0), ["flip", "flip", "change", "change", "flip", "flip", "last", "last"])):
            plays = listen(*pauses)
            self.assertEqual([sides.playing([lp], plays[:n], known=True)["then"] for n in range(1, 9)], then)
            self.assertEqual([sides.choose([lp, cd], plays[:n], last=0) for n in (3, 5, 7)], [0, 0, int(then[-1] == "end")])

    def test_a_medley_is_one_track(self):
        """Love Actually, US: "Sweetest Goodbye / Sunday Morning" is one track, and the second song's start was taken for the track's."""
        listing = [[t, "", s] for t, s in (("One", 200), ("Sweetest Goodbye / Sunday Morning", 346), ("Two", 150), ("Three", 250), ("Four", 220))]

        def listen(began):
            times = [("One", 0), ("Sweetest Goodbye", 201), ("Sunday Morning", 305), ("Two", 548), ("Three", 760), ("Four", 1011)]  # turned after Two
            return [{"title": title, "began": began + after} for title, after in times]
        first, now = listen(1000), listen(90000)
        before = list(zip(first, first[1:]))
        over = lambda n: (r := sides.playing([], now[:n], before + list(zip(now[:n], now[1:n])), [listing])) and round(r["ends"] - 90000)
        self.assertEqual([over(n) for n in (1, 2, 3, 4)], [696, 697, 697, 698])
        copy = [[1, [[t, s] for t, _, s in listing[:3]]], [1, [[t, s] for t, _, s in listing[3:]]]]
        self.assertEqual([round(sides.playing([copy], now[:n], known=True)["ends"] - 90000) for n in (2, 3)], [697, 697])
        again = [{"title": "Sweetest Goodbye", "began": 0}, {"title": "Sunday Morning", "began": 900}]  # played once more: no medley
        self.assertEqual(sides.playing([copy], again, known=True)["ends"], 900 + 346 + 150)

    def test_the_pauses_tell_which_edition_it_is(self):
        songs = [(1, f"{'AB'[i > 3]}{i}", f"Song {w}", 100) for i, w in enumerate(("one", "two", "three", "four", "five", "six"))]
        slow, fast = release(songs), release([(1 + i // 4, f"{'ABC'[i // 2]}{i}", t, s) for i, (_, _, t, s) in enumerate(songs)])
        both = look_up(slow, slow, fast)
        turned = lambda pause: [[{"title": "Song two", "began": 0}, {"title": "Song three", "began": 100 + pause}]]
        one = spin("Song one")
        self.assertEqual([sides.playing(both, one, turned(pause))["ends"] for pause in (2, 40, 5000)], [1400, 1200, 1400])
        self.assertEqual(sides.playing(look_up(fast, fast, slow), one, turned(2))["ends"], 1400)  # it went on: not that 45
