"""Records that are in no database, made up and listened to in the ways people do: what sides.py learns from it, and what the countdown says
in one ordinary listen after."""
import random
import unittest
from unittest import mock

from backend import sides

NAMES = "Alpha Bravo Charlie Delta Echo Foxtrot Golf Hotel India Juliet Kilo Lima Mike November Oscar Papa Quebec Romeo Sierra Tango Uniform Victor Whiskey Xray Yankee Zulu Amber Birch Cedar Daisy Elder Fern Gorse Hazel Iris Jade Kelp Lotus Maple Nettle Olive Pine".split()
SEEDS = 8  # of each kind
DAY = 100_000


class Record:
    """A record with these songs on its sides, and the only track list there is: other songs (more), the same ones elsewhere (swap, shuffle),
    or the record's own (same)."""
    def __init__(self, r, counts, listed="more"):
        self.r, names = r, r.sample(NAMES, sum(counts))
        self.long = {name: r.randint(130, 330) for name in names} | {"One More": 200, "Another": 210, "Bonus": 190}
        self.sides = [names[sum(counts[:i]):sum(counts[:i + 1])] for i in range(len(counts))]
        first, *rest = names
        if listed == "swap":
            a, b = r.sample(range(len(rest)), 2)
            rest[a], rest[b] = rest[b], rest[a]
        elif listed != "same":
            r.shuffle(rest)
        self.listing = [[name, None, self.long[name]] for name in [first, *rest, *(["One More", "Another", "Bonus"] if listed == "more" else [])]]

    def listen(self, day, some=None, turn=(33, 90), pause=(None, None, 0), missed=(), lengths=True):
        """Plays of these sides, one after the other. pause: (side, song, seconds) of one that is no turn."""
        out, at, r = [], day * DAY + 1000, self.r
        for i, side in enumerate(self.sides if some is None else some):
            for k, name in enumerate(side):
                if name not in missed:
                    out.append({"title": name, "began": at, "length": self.long[name] if lengths else None})
                at += self.long[name] + r.randint(0, 3) + (pause[2] if (i, k) == pause[:2] else 0)
            at += r.randint(*turn)
        return out


def heard(kind, r):
    """(a record, what was played of it, the songs that Shazam never names)"""
    records = r.choice([2, 2, 3] if kind in ("apart", "second", "record two") else [1, 1, 2, 3])
    it = Record(r, [r.randint(3, 7) for _ in range(2 * records)], kind if kind in ("swap", "shuffle") else "same" if kind.endswith(", right list") else "more")
    s = r.randrange(2 * records)
    side, listen, stream = it.sides[s], it.listen, [name for name, *_ in it.listing]
    k, inside, two = r.randrange(len(side) - 1), r.choice(side[1:-1]), lambda n, day: it.listen(day, it.sides[2 * n:2 * n + 2])
    never = {"a song": {inside}, "the first song": {side[0]}, "the last song": {side[-1]}}.get(kind, set())
    if never:
        return it, listen(0, missed=never) + listen(1, missed=never), never
    straight = [[name for side in it.sides for name in side]]
    if kind == "mixed":
        every = [name for side in it.sides for name in side]
        return it, [play for day in range(4) for play in listen(day, r.choice([it.sides, it.sides[:2], it.sides[-2:], it.sides[1:2]]), pause=r.choice([(None, None, 0), (r.randrange(2), 1, r.randint(20, 400))]),
                                                               missed=r.choice([(), (), {r.choice(every)}]))] + listen(4), never
    return it, {
        "plain": lambda: listen(0), "swap": lambda: listen(0), "shuffle": lambda: listen(0), "longer elsewhere": lambda: listen(0),
        "short pause": lambda: listen(0, pause=(s, k, r.randint(20, 58))), "phone call": lambda: listen(0, pause=(s, k, r.randint(61, 500))),
        "apart": lambda: [play for n in range(records) for play in two(n, n)], "second": lambda: two(1, 0) + two(1, 1) + listen(2),
        "record two": lambda: two(0, 0) + two(1, 1) + two(1, 2) + two(1, 3) + [play for n in range(2, records) for play in two(n, n + 4)],
        "one side a day": lambda: listen(0, it.sides[:1]) + listen(1, it.sides[1:2]) if records == 1 else listen(0),
        "missed once": lambda: listen(0, missed={inside}) + listen(1), "streamed first": lambda: listen(0, [stream]) + listen(1),
        "stream cut short": lambda: listen(0) + listen(1, [stream[:len(it.sides[0])]]), "side B first": lambda: listen(0, [it.sides[1], it.sides[0]]) + listen(1),
        "side B alone": lambda: listen(0) + [play for day in (1, 2, 3) for play in listen(day, it.sides[1:2])],
        "heard wrong once": lambda: [play | ({"title": "Bonus"} if play["title"] == inside else {}) for play in listen(0)] + listen(1),
        "slow turns": lambda: listen(0, turn=(100, 900)), "given up": lambda: listen(0)[:len(it.sides[0]) - 1] + listen(1), "no lengths": lambda: listen(0, lengths=False),
        "other lengths listed": lambda: listen(0), "a stream with a pause": lambda: listen(0, straight, pause=(0, k + 1, 120)) + listen(1),
        "a stream with a pause, right list": lambda: listen(0, straight, pause=(0, k + 1, 120)), "a stream that lacks a song, right list": lambda: listen(0, straight, missed={inside}),
        "side B twice, right list": lambda: listen(0, [it.sides[1]] * 2), "side B lacks a song, right list": lambda: listen(0, it.sides[1:2], missed={it.sides[1][1]}),
        "last record, right list": lambda: listen(0, it.sides[-2:]), "a song put on again": lambda: listen(0) + listen(1, [it.sides[0][:2] + it.sides[0], *it.sides[1:]]),
    }[kind](), never


KINDS = ("plain", "swap", "shuffle", "longer elsewhere", "short pause", "phone call", "apart", "second", "record two", "one side a day", "a song", "the first song", "the last song",
         "missed once", "streamed first", "stream cut short", "side B first", "side B alone", "heard wrong once", "slow turns", "given up", "no lengths", "mixed",
         "other lengths listed", "a stream with a pause", "a stream with a pause, right list", "a stream that lacks a song, right list", "side B twice, right list",
         "side B lacks a song, right list", "last record, right list", "a song put on again")


class MadeUpRecords(unittest.TestCase):
    def test_what_is_learned_and_what_the_countdown_says_then(self):
        for kind in KINDS:
            for seed in range(SEEDS):
                with self.subTest(kind=kind, seed=seed):
                    it, plays, never = heard(kind, random.Random(f"{kind} {seed}"))
                    typed, listings = {"kind": "record", "sides": [len(side) for side in it.sides]}, [it.listing]
                    if kind == "longer elsewhere":
                        listings = [it.listing, [[name, None, long + it.r.randint(25, 60)] for name, _, long in it.listing]]
                    if kind == "other lengths listed":
                        listings = [[[name, None, long + it.r.choice([0, -45, -25, 30, 60])] for name, _, long in it.listing]]
                    now = it.listen(50, missed=never)  # a pause can have been the turn as long as that listen may go on
                    found = sides.of(typed, [], listings, now[:1], plays + now[:1])
                    self.assertEqual([[name for name, _ in songs] for _, songs in found or ()], [["" if name in never else name for name in side] for side in it.sides])
                    self.assertFalse(sides.to_learn(found) or sides.misfit(typed, [], listings, plays))
                    for n in range(1, len(now) + 1):
                        copy = sides.of(typed, [], listings, now[:n], plays + now[:n])
                        said = sides.playing([copy], now[:n], listings=listings, known=True)
                        side = next(side for side in it.sides if now[n - 1]["title"] in side)
                        over = now[n - 1]["began"] + sum(it.long[name] for name in side[side.index(now[n - 1]["title"]):])
                        self.assertTrue(said and abs(said["ends"] - over) < (240 if "about" in said else 100 if kind == "other lengths listed" else 40), (n, said, over))
                        self.assertEqual(said["place"]["side"], chr(65 + it.sides.index(side)))

    def test_one_song_heard_wrong_changes_no_listed_version(self):
        for seed in range(60):
            r = random.Random(seed)
            it, plays = Record(r, [r.randint(4, 7), r.randint(4, 7)]), []
            listed = [name for side in it.sides for name in side]
            for day in range(3):
                now = it.listen(day)
                wrong = r.choice(now)
                wrong["title"] = r.choice([name for name in listed if name != wrong["title"]] + ["Nowhere"] * 4)
                plays += now
                editions = [[[1, [[name, it.long[name]] for name in side]] for side in it.sides]]
                found = sides.of({"kind": "record", "sides": [len(side) for side in it.sides]}, editions if seed % 2 else [], [[[name, None, it.long[name]] for name in listed]], plays, plays)
                self.assertEqual([[name for name, _ in songs] for _, songs in found], it.sides)

    def test_a_guess_is_marked_as_one(self):
        """The first listen of a record nobody lists: what is said about a side with a song that was not recognized is a guess, until that
        song or the whole side was heard."""
        for seed in range(SEEDS):
            it = Record(random.Random(seed), [6, 6])
            typed, first = {"kind": "record", "sides": [6, 6]}, it.listen(0, missed={it.sides[0][-1]})
            now = it.listen(1)
            for n in range(1, 6):
                said = sides.playing([sides.of(typed, [], [it.listing], now[:n], first + now[:n])], now[:n], listings=[it.listing], known=True)
                self.assertTrue(said is None or "about" in said, (seed, n, said))

    def test_wrong_numbers_typed(self):
        """5+7 for a record of 6+6: no countdown that is a song too short, and Albums says that the numbers don't fit."""
        for real, typed in (([6, 6], [5, 7]), ([6, 6], [7, 5]), ([6, 6], [4, 8]), ([6, 6], [7, 6]), ([6, 6], [5, 6]), ([5, 7], [7, 5]), ([7, 5], [5, 7]), ([3, 4, 3, 4], [4, 3, 3, 4]),
                            ([3, 4, 3, 4], [3, 4, 4, 3])):
            for seed in range(SEEDS):
                for listed in ("more", "same", "swap"):
                    with self.subTest(real=real, typed=typed, seed=seed, listed=listed):
                        it = Record(random.Random(seed), real, listed)
                        copy, before, now = {"kind": "record", "sides": typed}, it.listen(0) + it.listen(1), it.listen(2)
                        self.assertTrue(sides.misfit(copy, [], [it.listing], before))
                        self.assertEqual([sides.of(copy, [], [it.listing], now[:n], before + now[:n]) for n in range(1, len(now) + 1)], [None] * len(now))
        it = Record(random.Random(1), [6, 6], "same")  # one song too many on the last side shows only once every known song was played
        self.assertTrue(sides.misfit({"kind": "record", "sides": [6, 7]}, [], [it.listing], [play for day in range(3) for play in it.listen(day)]))
        it = Record(random.Random(1), [6, 6])
        self.assertFalse(sides.misfit({"kind": "record", "sides": [6, 6]}, [], [it.listing], it.listen(0)))
        self.assertFalse(sides.misfit({"kind": "record", "sides": [5, 7]}, [], [it.listing], it.listen(0, [[name for name, *_ in it.listing]])))  # a stream tells nothing

    def test_right_numbers_typed(self):
        """A side left out, or a song that is never recognized, is no sign of wrong numbers."""
        for real, order, never in (([5, 4, 5, 4], [0, 2, 3], ()), ([5, 4, 5, 4], [0, 2], ()), ([5, 4, 5, 4], [1, 0, 2, 3], ()), ([5, 4, 5, 4], [2, 3], ()), ([5, 4, 5, 4], [0, 1, 0, 1], ()),
                                   ([6, 6], [0, 1], (2, 3)), ([6, 6], [0, 1], (5, 6)), ([6, 6], [0, 1], (11,)), ([5, 6, 4, 6], [0, 1, 2, 3], (7, 8))):
            for seed in range(SEEDS):
                for listed in ("more", "same", "swap"):
                    with self.subTest(real=real, order=order, never=never, seed=seed, listed=listed):
                        it, plays = Record(random.Random(seed), real, listed), []
                        missed = {[name for side in it.sides for name in side][n] for n in never}
                        for day in range(4):
                            plays += it.listen(day, [it.sides[n] for n in order], missed=missed)
                            self.assertFalse(sides.misfit({"kind": "record", "sides": real}, [], [it.listing], plays))

    def test_a_short_song_that_is_never_recognized(self):
        for n in (1, 5):  # inside side A, or its last one
            for seed in range(SEEDS):
                it = Record(random.Random(seed), [6, 6], "same")
                short = it.sides[0][n]
                it.long[short] = 45
                next(track for track in it.listing if track[0] == short)[2] = 45
                plays = [play for day in range(3) for play in it.listen(day, turn=(33, 45), missed={short})]
                self.assertFalse(sides.misfit({"kind": "record", "sides": [6, 6]}, [], [it.listing], plays))
                stream = it.listen(-1, [[name for side in it.sides for name in side]])  # once it was recognized, on a stream
                self.assertFalse(sides.misfit({"kind": "record", "sides": [6, 6]}, [], [it.listing], stream + plays))

    def test_plays_of_another_copy(self):
        it = Record(random.Random(1), [5, 5], "same")
        plays, copy = [play for day in range(3) for play in it.listen(day)], {"kind": "record", "sides": [3, 2, 3, 2]}
        self.assertTrue(sides.misfit(copy, [], [it.listing], plays))
        self.assertFalse(sides.misfit(copy, [], [it.listing], plays, others=[[5, 5]]))
        self.assertTrue(sides.misfit({"kind": "record", "sides": [6, 5]}, [], [it.listing], plays))
        self.assertFalse(sides.misfit({"kind": "record", "sides": [6, 5]}, [], [it.listing], plays, others=[[5, 5]]))

    def test_sides_and_songs_they_leave_out(self):
        for seed, (counts, order) in enumerate((([4, 5, 3, 6], [0, 1, 3]), ([5, 3, 6, 4], [0, 3]), ([4, 6, 3, 5, 6, 3], [0, 3, 5]))):
            it = Record(random.Random(seed), counts, "same")
            plays = [play for day in range(4) for play in it.listen(day, [it.sides[i] for i in order])]
            with self.subTest(counts=counts, order=order):
                self.assertFalse(sides.misfit({"kind": "record", "sides": counts}, [], [it.listing], plays))
        it = Record(random.Random(9), [6, 5], "same")  # never the third song: the needle goes to the next one
        plays = []
        for day in range(4):
            whole, long = it.listen(day), it.long[it.sides[0][2]]
            plays += [play | {"began": play["began"] - (long if i > 2 else 0)} for i, play in enumerate(whole) if i != 2]
        self.assertFalse(sides.misfit({"kind": "record", "sides": [6, 5]}, [], [it.listing], plays))
        self.assertTrue(sides.misfit({"kind": "record", "sides": [5, 6]}, [], [it.listing], [play for day in range(3) for play in it.listen(day)]))

    def test_songs_typed_for_each_record(self):
        """10+9 for 4+6+6+3: said after two listens, and never for right numbers."""
        hint = lambda counts, it, plays, others=(): sides.halved({"kind": "record", "sides": counts}, [], sides.learned(counts, [it.listing], [], plays, others, True))
        for seed in range(12):
            r = random.Random(f"halved {seed}")
            it = Record(r, real := [r.randint(2, 6) for _ in range(r.choice([4, 4, 6]))], r.choice(["same", "swap", "more"]))
            typed = [a + b for a, b in zip(real[::2], real[1::2])]
            with self.subTest(seed=seed, sides=real):
                self.assertFalse(hint(typed, it, it.listen(0)))
                plays = it.listen(0) + it.listen(1)
                self.assertTrue(hint(typed, it, plays))
                self.assertTrue(sides.halved({"kind": "record", "sides": typed}, [], sides.learned(typed, [it.listing, it.listing * 2], [], plays, (), True)))  # a list has all songs twice
                self.assertFalse(hint(typed, it, plays, [real]))  # they have it as both
                self.assertFalse(hint(real, it, plays))
                evenings = [play for day in range(len(real)) for play in it.listen(day, it.sides[day % len(typed) * 2:][:2])]
                self.assertTrue(hint(typed, it, evenings))
                short = Record(r, [7, 8], "same")  # right, but two songs are short and never recognized, which looks like a turn
                for name in (gone := {short.sides[0][4], short.sides[1][2]}):
                    short.long[name] = 45
                self.assertFalse(hint([7, 8], short, [play for day in range(3) for play in short.listen(day, missed=gone)]))
                live = Record(r, [3, 3], "same")  # right, but listed without the applause
                live.listing = [[name, None, long - 45] for name, _, long in live.listing]
                self.assertFalse(hint([3, 3], live, [play for day in range(3) for play in live.listen(day, lengths=False)]))
                one = Record(r, typed, "same")  # right, with a phone call at the same place each time
                self.assertFalse(hint(typed, one, one.listen(0, pause=(0, 1, 90)) + one.listen(1, pause=(0, 1, 90))))

    def test_a_pause_that_is_always_the_same_is_no_turn(self):
        """Right numbers, and one song on every side that lasts longer than anyone says: each listen stops there for as long."""
        for seed in range(20):
            r = random.Random(f"longer {seed}")
            for counts in ([6, 6], [5, 5, 5, 5], [2, 2], [2, 2, 2, 2]):
                it = Record(r, counts, "same")
                place = r.randrange(counts[0] - 1)
                it.listing = [[name, None, long - (r.randint(35, 90) if name in [side[place] for side in it.sides] else 0)] for name, _, long in it.listing]
                plays = [play for day in range(3) for play in it.listen(day, lengths=False)]
                with self.subTest(seed=seed, sides=counts):
                    self.assertFalse(sides.halved({"kind": "record", "sides": counts}, [], sides.learned(counts, [it.listing], [], plays, (), True)))

    def test_streams_do_not_hide_songs_typed_for_each_record(self):
        for seed in range(20):
            it = Record(random.Random(f"streamed {seed}"), [4, 6, 6, 3], "same")
            stream = [[name for side in it.sides for name in side]]
            plays = it.listen(0, stream) + it.listen(1, stream) + it.listen(2, stream) + it.listen(3) + it.listen(4) + it.listen(5)
            with self.subTest(seed=seed):
                self.assertTrue(sides.halved({"kind": "record", "sides": [10, 9]}, [], sides.learned([10, 9], [it.listing], [], plays, (), True)))

    def test_a_stream_tells_no_order(self):
        """A list's order, streamed: the record may have another."""
        listing = [["Alpha", None, 200], ["Bravo", None, 300], ["Charlie", None, 120], ["Delta", None, 200]]
        stream = [{"title": name, "began": at, "length": long} for (name, _, long), at in zip(listing, (1000, 1200, 1500, 1620))]
        now = [{"title": "Alpha", "began": 2 * DAY, "length": 200}]
        copy = sides.of({"kind": "record", "sides": [2, 2]}, [], [listing], now, stream + now)
        self.assertIn("about", sides.playing([copy], now, listings=[listing], known=True, before=stream + now))

    def test_an_order_that_only_a_list_tells(self):
        """The first listen, with a list of the same songs in another order: a time that may be wrong says so. Afterwards it is known."""
        wrong = 0
        for seed in range(40):
            it, before = Record(random.Random(seed), [6, 6], "swap"), []
            for day in range(3):
                now = it.listen(day)
                for n in range(1, 13):
                    plays = before + now[:n]
                    copy = sides.of({"kind": "record", "sides": [6, 6]}, [], [it.listing], now[:n], plays)
                    said, side = sides.playing([copy], now[:n], listings=[it.listing], known=True, before=plays), it.sides[n > 6]
                    off = said and abs(said["ends"] - now[n - 1]["began"] - sum(it.long[name] for name in side[side.index(now[n - 1]["title"]):])) > 60
                    wrong += bool(off)
                    self.assertFalse(off and (day or "about" not in said), (seed, day, n, said))
                    self.assertFalse(day and "about" in said, (seed, day, n, said))
                before += now
        self.assertGreater(wrong, 50)

    def test_side_b_first_without_the_lists_first_song(self):
        """What most listens begin with is side A then."""
        for seed in range(SEEDS):
            it = Record(random.Random(seed), [6, 6])
            it.listing[0] = ["Nowhere", None, 200]
            plays = it.listen(0, it.sides[::-1]) + it.listen(1) + it.listen(2) + it.listen(3)
            found = sides.of({"kind": "record", "sides": [6, 6]}, [], [it.listing], plays, plays)
            self.assertEqual([[name for name, _ in songs] for _, songs in found], it.sides)

    def test_a_song_put_on_again_right_away(self):
        for after in (35, None):  # in the middle of it, or once it was over
            for seed in range(SEEDS):
                it = Record(random.Random(seed), [6, 6], "more")
                now = it.listen(0)
                later = after or it.long[now[0]["title"]] + 5
                now = [now[0], *({**play, "began": play["began"] + later} for play in now)]
                for n in range(2, len(now) + 1):
                    copy = sides.of({"kind": "record", "sides": [6, 6]}, [], [it.listing], now[:n], now[:n])
                    self.assertTrue(copy and sides.playing([copy], now[:n], listings=[it.listing], known=True), (seed, after, n))

    def test_a_song_skipped_that_no_list_has_a_length_of(self):
        it = Record(random.Random(1), [6, 6], "more")
        now = it.listen(0, lengths=False)
        for seconds in (10, -5):
            plays = [play | ({"began": play["began"] - it.long[now[0]["title"]] + seconds} if n else {}) for n, play in enumerate(now)]
            it.listing[0][2] = None
            found = sides.of({"kind": "record", "sides": [6, 6]}, [], [it.listing], plays, plays)
            self.assertIsNone(found[0][1][0][1])

    def test_an_evening_that_is_over(self):
        """Nothing plays any more, so a pause on the last side was no turn."""
        it = Record(random.Random(1), [6, 6])
        plays, copy = it.listen(0, pause=(1, 2, 30)), {"kind": "record", "sides": [6, 6]}
        self.assertTrue(sides.to_learn(sides.of(copy, [], [it.listing], plays, plays)))
        told = sides.learned([6, 6], [it.listing], [], plays, over=True)
        self.assertFalse(sides.to_learn(sides.of(copy, [], [it.listing], plays, plays, told=told)))

    def test_a_long_evening_with_many_pauses(self):
        """Each pause can have been a turn, a song or neither."""
        it = Record(random.Random(1), [5] * 8)
        plays = []
        for name in [name for side in it.sides for name in side] * 3:
            plays.append({"title": name, "began": plays[-1]["began"] + it.long[plays[-1]["title"]] + 200 if plays else 0, "length": it.long[name]})
        with mock.patch.object(sides, "alike_sides", side_effect=sides.alike_sides) as asked:
            sides.of({"kind": "record", "sides": [5] * 8}, [], [it.listing], plays, plays)
        self.assertLess(asked.call_count, 200_000)
