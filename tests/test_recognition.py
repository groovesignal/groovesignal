import asyncio
from collections import deque
import io
import json
import os
import threading
import unittest
from unittest import mock
import urllib.error
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from backend import recognition, sides
from backend.hub import Hub
from backend.protocol import ANSWER, LEVEL_UNIT, LEVELS, LISTENING, QUESTION, SAMPLES, WINDOW_FRAMES, tls_context
from backend.receiver import Receiver
from backend.recognition import Clip, Match, ProviderError, Recognizer, Scheduler, SongRecProvider
from scripts.songrec.signature_format import DecodedMessage


async def ask(last, frames):
    return b"fingerprint of %d" % frames


def clip(seconds, loudness=2800.0, ask=ask):
    return Clip(1000, [loudness] * int(seconds * recognition.FPS), ask)


LOUD = clip(1)
QUIET = clip(1, 0.0)
SHAZAM_MATCH = {
    "matches": [{"id": "1", "offset": 42.5}],
    "track": {
        "key": "12345", "title": "Winter Wonderland", "subtitle": "Louis Armstrong", "isrc": "USAB10000001",
        "images": {"coverart": "https://example.invalid/small.jpg", "coverarthq": "https://example.invalid/big.jpg"},
        "sections": [{"type": "SONG", "metadata": [{"title": "Album", "text": "Louis Wishes You a Cool Yule"},
                                                   {"title": "Released", "text": "1999"}]}],
        "hub": {"actions": [{"type": "applemusicplay", "id": "777"}, {"type": "uri"}]},
    },
}


def match(track_id, offset=None):
    return Match(provider="fake", track_id=track_id, title=f"t{track_id}", artist="a", offset=offset)


class Parse(unittest.TestCase):
    def test_match(self):
        m = SongRecProvider.parse(SHAZAM_MATCH)
        self.assertEqual((m.track_id, m.title, m.artist, m.album, m.isrc, m.offset),
                         ("12345", "Winter Wonderland", "Louis Armstrong", "Louis Wishes You a Cool Yule",
                          "USAB10000001", 42.5))
        self.assertEqual(m.artwork, "https://example.invalid/big.jpg")
        self.assertEqual(m.provider_ids, {"shazam": "12345", "apple_music": "777"})

    def test_no_match(self):
        self.assertIsNone(SongRecProvider.parse({"matches": [], "tagid": "x"}))
        self.assertIsNone(SongRecProvider.parse({"matches": [{"id": "1"}]}))
        self.assertIsNone(SongRecProvider.parse([]))

    def test_rejects_non_https_artwork(self):
        data = json.loads(json.dumps(SHAZAM_MATCH))
        data["track"]["images"] = {"coverarthq": "http://example.invalid/a.jpg"}
        self.assertIsNone(SongRecProvider.parse(data).artwork)


class Lookup(unittest.TestCase):
    def test_lookup_failures_become_provider_errors(self):
        def refuse(request, timeout):
            raise urllib.error.URLError("unreachable")

        def garbage(request, timeout):
            return io.BytesIO(b"<html>")

        for opener in (refuse, garbage):
            with self.assertRaises(ProviderError):
                SongRecProvider(urlopen=opener).lookup("data:x", 12000)

    def test_lookup_sends_only_the_fingerprint(self):
        sent = {}

        def capture(request, timeout):
            sent.update(json.loads(request.data))
            return io.BytesIO(json.dumps(SHAZAM_MATCH).encode())

        provider = SongRecProvider(urlopen=capture)
        self.assertEqual(provider.recognize(b"\x80%\xfe\xca", 11.96).title, "Winter Wonderland")
        self.assertEqual(sorted(sent), ["geolocation", "signature", "timestamp", "timezone"])
        self.assertEqual(sorted(sent["signature"]), ["samplems", "timestamp", "uri"])
        self.assertEqual((sent["signature"]["samplems"], sent["signature"]["uri"]), (11960, "data:audio/vnd.shazam.sig;base64,gCX+yg=="))


class FakeProvider:
    name = "fake"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0
        self.gate = None

    def recognize(self, fingerprint, seconds):
        self.calls += 1
        self.asked = fingerprint, seconds
        if self.gate:
            self.gate.wait(5)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Plays(unittest.IsolatedAsyncioTestCase):
    def make(self, *answers):
        self.now = 1000.0
        self.events = []
        self.provider = FakeProvider(*answers)
        return Recognizer(self.provider, lambda **e: self.events.append(e), clock=lambda: self.now)

    async def offer(self, r, heard=LOUD, alive=lambda: True):
        r.offer(heard, alive)
        if r.task:
            await r.task
        return self.events[-1]["outcome"]

    async def test_a_side_that_fades_in_after_a_break(self):
        """The next side's fade-in is named as the end of the song before (Sinatra at the Sands): after hours, or minutes, or a restart."""
        lengths = {"A": 264, "B": 166}
        for rest, restart in ((36000, False), (36000, True), (400, False), (1500, False), (1500, True), (120, False), (45, False)):
            with self.subTest(rest=rest, restart=restart):
                self.make(match("A", 3), match("A", 8), match("A", 253), match("A", 258), match("A", 263), match("B", 9), match("B", 14))
                hub = Hub(clock=lambda: self.now)
                start = lambda: Recognizer(self.provider, lambda **e: (self.events.append(e), hub.record(e)), clock=lambda: self.now, lengths=lambda m: lengths[m.track_id])
                r = start()
                for step in (0, 5, 245, rest, 5, 5, 5):
                    self.now += step
                    if step == rest and restart:
                        r, hub = start(), Hub(clock=lambda: self.now, history=hub.history)
                    r.offer(LOUD, lambda: True)
                    await r.task
                plays = sides.once(hub.history.plays(10)[::-1])
                self.assertEqual([(p["track_id"], p["length"]) for p in plays], [("A", 264), ("B", 166)])
                pause = plays[1]["began"] - plays[0]["began"] - 264
                self.assertAlmostEqual(pause, rest + 5 + 5 - 9 + 253 - 264, delta=1)
        self.assertEqual(len(hub.history.plays(10)), 2)

    async def test_quiet_window_is_not_sent(self):
        r = self.make()
        self.assertEqual(await self.offer(r, QUIET), "quiet")
        self.assertEqual(self.provider.calls, 0)
        # Silence is rechecked every 5 s; only the start of a quiet stretch is logged.
        self.assertEqual(await self.offer(r, QUIET), "quiet")
        self.assertEqual([e.get("outcome") for e in self.events].count("quiet"), 1)

    async def test_repeats_track_changes_and_replays(self):
        r = self.make(match("A", 10), match("A", 25), match("B", 3), match("B", 18), match("A", 1), match("A", 16),
                      match("A", 5), match("A", 20))
        outcomes = []
        for step in range(8):
            self.now += 15 if step != 4 else 200  # a long silence before the fifth answer
            outcomes.append(await self.offer(r))
        # The first answer is a candidate and the second makes it a play: B is a change, A after B a replay, and an offset
        # that jumps back to the start twice means the record restarted the track.
        self.assertEqual(outcomes, ["candidate", "new"] * 3 + ["same", "new"])
        first = next(e for e in self.events if e["outcome"] == "new")
        self.assertEqual((first["title"], first["provider"], first["offset"]), ("tA", "fake", 26))

    async def test_duplicate_catalog_keys_are_one_play(self):
        # Shazam returned two keys for one recording on a real record; the ISRC is the same.
        first = Match(provider="songrec", track_id="60141263", title="Out of Joe's Bag", artist="Hank Mobley",
                      isrc="USBN20600156", offset=-4.8, provider_ids={"apple_music": "715900973"})
        second = Match(provider="songrec", track_id="47543940", title="Out of Joe's Bag", artist="Hank Mobley",
                       isrc="usbn20600156", offset=10.9, provider_ids={"apple_music": "715900973"})
        by_apple = Match(provider="songrec", track_id="1", title="x", artist="y", provider_ids={"apple_music": "9"})
        by_apple_again = Match(provider="songrec", track_id="2", title="x", artist="y", provider_ids={"apple_music": "9"})
        r = self.make(first, second, by_apple, by_apple_again)
        outcomes = []
        for _ in range(4):
            self.now += 15
            outcomes.append(await self.offer(r))
        self.assertEqual(outcomes, ["candidate", "new", "candidate", "new"])

    async def test_cover_version_with_the_same_title_stays_one_play(self):
        # Live: Mariah Carey's "All I Want for Christmas Is You", then one answer for a cover version
        # (other artist, no ISRC or album), then Mariah again.
        mariah = Match(provider="songrec", track_id="293540878", title="All I Want for Christmas Is You",
                       artist="Mariah Carey", album="Merry Christmas", isrc="USSM19400325", offset=117.4)
        cover = Match(provider="songrec", track_id="686108320", title="All I Want For Christmas Is You",
                      artist="BlackBounce", offset=137.3)
        again = replace(mariah, track_id="5919920", offset=147.5)
        remaster = replace(mariah, track_id="1", isrc="X", title="Silent Night (2006 Remaster)", offset=1)
        r = self.make(mariah, cover, again, remaster)
        seen = []
        r.listeners.append(type("L", (), {"play": lambda _, m: seen.append((m.artist, m.offset))})())
        outcomes = []
        for _ in range(4):
            self.now += 15
            outcomes.append(await self.offer(r))
        self.assertEqual(outcomes, ["candidate", "new", "same", "candidate"])
        # Offsets are reported at the clip's end: one second (LOUD) after where the clip starts.
        self.assertEqual(seen[:3], [("Mariah Carey", 118.4), ("Mariah Carey", 138.3), ("Mariah Carey", 148.5)])
        self.assertEqual(recognition.base_title("Out of Joe's Bag (2006 Remaster) [Live]"), "out of joe's bag")

    async def test_a_misspelled_cover_version_stays_one_play(self):
        # Seen live: Frank Sinatra's "Adeste Fidelis", then a choir's "Adeste Fideles" at the matching position.
        frank = Match(provider="songrec", track_id="54175343", title="Adeste Fidelis (O Come All Ye Faithful)",
                      artist="Frank Sinatra", offset=2.9)
        choir = Match(provider="songrec", track_id="158519354", title="Adeste Fideles", artist="Julesanger", offset=33.3)
        r = self.make(frank, replace(frank, offset=17.9), choir)
        outcomes = []
        for wait in (0, 15, 15):
            self.now += wait
            outcomes.append(await self.offer(r))
        self.assertEqual(outcomes, ["candidate", "new", "same"])
        self.assertEqual(r.current.artist, "Frank Sinatra")

    async def test_two_titles_for_the_same_music_are_one_play(self):
        # Seen live: "Home Alone" uses the same music in two tracks and Shazam took turns between them. Both titles
        # say the music began at the same second, which a next song cannot do.
        main = Match(provider="songrec", track_id="1", title='Main Title "Somewhere in My Memory"', artist="John Williams",
                     isrc="USSM19909870")
        house = Match(provider="songrec", track_id="2", title="The House (Instrumental)", artist="John Williams",
                      isrc="USSM19912805")

        async def hear(*heard):
            """heard: seconds since the answer before, the title, and the place at the end of the clip (1 s)."""
            r = self.make(*(replace(m, offset=at - 1) for _, m, at in heard))
            outcomes = []
            for wait, _, _ in heard:
                self.now += wait
                outcomes.append(await self.offer(r))
            return outcomes, r

        # The first time through, a title heard once is still open: the second one is confirmed and stays.
        outcomes, r = await hear((0, main, 29.95), (5, house, 34.2), (5, house, 41.04), (33, main, 72.05), (5, main, 77.07))
        self.assertEqual(outcomes, ["candidate", "candidate", "new", "same", "same"])
        self.assertEqual((r.current.isrc, r.current.offset), ("USSM19912805", 77.07))
        outcomes, r = await hear((0, main, 30.03), (5, main, 35.04), (12, main, 48.98), (23, house, 71.28),
                                 (6, house, 76.28), (30, house, 106.3), (30, main, 136.3))
        self.assertEqual(outcomes, ["candidate", "new", "same", "same", "same", "same", "same"])
        self.assertEqual((r.current.isrc, r.current.offset), ("USSM19909870", 136.3))
        self.assertEqual([e.get("heard_as") for e in self.events if e.get("outcome") == "same"],
                         [None] + ["The House (Instrumental)"] * 3 + [None])

    async def test_a_song_that_began_later_is_a_new_play(self):
        # The next song by the same artist, a skip soon after the start, and no place to compare.
        for wait, at in ((30, 5), (5, 9), (30, 40), (30, 54), (30, None)):
            r = self.make(match("A", 10), match("A", 15), match("B", at))
            outcomes = []
            for step in (0, 5, wait):
                self.now += step
                outcomes.append(await self.offer(r))
            self.assertEqual(outcomes, ["candidate", "new", "candidate"], (wait, at))
            self.assertTrue(r.likely)

    async def test_long_miss_run_with_a_steady_offset_is_one_play(self):
        # Live: Andy Williams, matched 2.6 s in, then seven misses, then 108.3 s in, 105 s later.
        r = self.make(match("A", 2.6), None, match("A", 108.3), match("A", 30), match("A", 60), match("A", 400))
        outcomes = []
        for wait in (0, 15, 90, 60, 30, 15):
            self.now += wait
            outcomes.append(await self.offer(r))
        # Steady offset: same. Offset back to 30 s after 60 s, and on from there: a restart. Offset 340 s ahead after
        # 15 s and within the play gap: the needle was moved forward, still the same play.
        self.assertEqual(outcomes, ["candidate", "no_match", "new", "same", "new", "same"])

    async def went_back(self, *answers):
        """Outcomes and positions for (seconds since the last answer, position) of one song."""
        r = self.make(*(match("A", at) for _, at in answers))
        outcomes = []
        for wait, _ in answers:
            self.now += wait
            outcomes.append(await self.offer(r))
        return outcomes, r

    async def test_a_part_that_repeats_is_not_another_play(self):
        # Seen live: Sia's "Snowman" at 131.6 s, then at 86.2 s half a minute later: its chorus repeats exactly.
        start = ((0, 97), (5, 102), (30, 131.6))
        for more, expected in (
                (((30, 86.2), (30, 192)), ["same", "same"]),
                (((30, 86.2), (30, 116.2), (30, 251)), ["same", "same", "same"]),  # a verse and a chorus
                (((30, 20), (30, 192)), ["same", "same"]),  # early enough to have started over, but it did not
                (((30, 20), (30, 86), (30, 222)), ["same", "same", "same"])):  # two different early parts
            outcomes, r = await self.went_back(*start, *more)
            self.assertEqual(outcomes, ["candidate", "new", "same"] + expected)
        # The clock goes on meanwhile, so the end of the song is still expected at the right time.
        outcomes, r = await self.went_back(*start, (30, 86.2))
        self.assertAlmostEqual(r.current.offset, 131.6 + 1 + 30)
        self.assertEqual((self.events[-1]["offset"], self.events[-1]["heard_at"]), (162.6, 87.2))

    async def test_a_song_played_again_is_another_play(self):
        start = ((0, 10), (5, 15), (30, 45))
        for more, expected in (
                (((30, 12), (30, 42), (30, 72)), ["same", "new", "same"]),  # started over: sure with the next answer
                (((120, 60), (30, 90)), ["new", "same"]),  # after a long miss: at once
                (((30, 40), (30, 70)), ["same", "same"])):  # only a little behind: a slow answer
            outcomes, r = await self.went_back(*start, *more)
            self.assertEqual(outcomes, ["candidate", "new", "same"] + expected)

    async def test_the_needle_moved_back_is_the_same_play_at_its_new_place(self):
        outcomes, r = await self.went_back((0, 197), (5, 202), (30, 100), (30, 130), (30, 160))
        self.assertEqual(outcomes, ["candidate", "new", "same", "same", "same"])
        self.assertEqual((r.current.offset, r.jump), (161, None))

    async def test_an_answer_that_jumps_past_the_end_of_the_song_is_no_answer(self):
        # Seen live: all through "Soul Lament" Shazam named a longer "Mule", from 467 s on. Of 419 s, last heard at 401.
        def song(offset, track="A", title="Mule"):
            return Match(provider="fake", track_id=track, title=title, artist="Kenny Burrell", offset=offset)

        async def told(*steps, length=419.0):
            self.now, self.events = 1000.0, []
            self.provider = FakeProvider(song(371), song(401), *(answer for _, answer in steps))
            r = Recognizer(self.provider, lambda **e: self.events.append(e), clock=lambda: self.now, lengths=lambda m: length)
            for wait in (30, 30, *(wait for wait, _ in steps)):
                self.now += wait
                r.offer(LOUD, lambda: True)
                await r.task
            return [e["outcome"] for e in self.events if e["event"] == "recognition"][2:]
        longer = (31, song(467, "B")), (35, song(502, "B")), (91, song(593, "B")), (32, song(2, "C", "Midnight Blue"))
        self.assertEqual(await told(*longer), ["no_match"] * 3 + ["candidate"])
        self.assertEqual(await told((30, song(431, "B")), (30, song(461))), ["same"] * 2)  # only longer than its length says
        self.assertEqual(await told((30, song(431)), (30, song(520)), (30, song(550))), ["same"] * 3)  # and moved on in it
        self.assertEqual(await told((30, song(1))), ["same"])  # back to the start: sure with the next answer
        self.assertEqual(await told(*longer[:1], length=None), ["same"])

    async def test_another_song_whose_place_fits_by_chance_is_not_the_one_that_is_over(self):
        # Seen live: "Midnight Blue" (243 s) last heard at 221 s, and 287 s later "Mule" at 510 s.
        def song(title, offset):
            return Match(provider="fake", track_id=title, title=title, artist="Kenny Burrell", offset=offset)
        self.now, self.events = 1000.0, []
        r = Recognizer(FakeProvider(song("Midnight Blue", 191), song("Midnight Blue", 221), song("Mule", 510), song("Mule", 515)),
                       lambda **e: self.events.append(e), clock=lambda: self.now, lengths=lambda m: 243.0)
        for wait in (30, 30, 287, 5):
            self.now += wait
            r.offer(LOUD, lambda: True)
            await r.task
        self.assertEqual([(e["outcome"], e["track_id"]) for e in self.events if e["event"] == "recognition"],
                         [("candidate", "Midnight Blue"), ("new", "Midnight Blue"), ("candidate", "Mule"), ("new", "Mule")])

    async def test_a_length_that_comes_late_still_tells_an_answer_past_the_end(self):
        # Seen live: the needle came down near the end of "Mule", and its length was known only after the next answer.
        def song(offset, track="A"):
            return Match(provider="fake", track_id=track, title="Mule", artist="Kenny Burrell", isrc="M", offset=offset)
        self.now, self.events, late = 1000.0, [], threading.Event()
        r = Recognizer(FakeProvider(song(405), song(410), song(476, "B"), song(481, "B")), lambda **e: self.events.append(e),
                       clock=lambda: self.now, lengths=lambda m: late.wait(5) and 419.0)
        with mock.patch("backend.recognition.LENGTH_WAIT", 0.01):
            for wait in (5, 5, 31, 5):
                self.now += wait
                r.offer(LOUD, lambda: True)
                await r.task
                if wait == 5 and r.current:
                    late.set()
                    await r.measuring
        self.assertEqual([e["outcome"] for e in self.events if e["event"] == "recognition"], ["candidate", "new", "no_match", "no_match"])

    async def test_no_match_and_backoff(self):
        r = self.make(None, ProviderError("HTTP 429"), RuntimeError("bug"), match("A"))
        self.assertEqual(await self.offer(r), "no_match")
        self.assertEqual(await self.offer(r), "error")
        self.assertEqual(self.events[-1]["retry_in"], 30)
        self.now += 10
        self.assertEqual(await self.offer(r), "backoff")
        self.now += 25
        self.assertEqual(await self.offer(r), "error")
        self.assertEqual(self.events[-1]["retry_in"], 60)
        self.assertEqual(self.events[-1]["error"], "RuntimeError")
        self.now += 61
        self.assertEqual(await self.offer(r), "candidate")
        self.assertEqual(r.failures, 0)
        self.assertEqual(self.provider.calls, 4)

    async def test_pauses_after_errors_grow_to_two_minutes(self):
        r = self.make(*[ProviderError("HTTP 429")] * 5)
        for pause in (30, 60, 120, 120, 120):
            self.assertEqual(await self.offer(r), "error")
            self.assertEqual(self.events[-1]["retry_in"], pause)
            self.now += pause + 1

    async def test_no_overlapping_lookups(self):
        r = self.make(match("A"))
        self.provider.gate = threading.Event()
        r.offer(LOUD, lambda: True)
        r.offer(LOUD, lambda: True)
        self.assertEqual(self.events[-1]["outcome"], "busy")
        self.provider.gate.set()
        await r.task
        self.assertEqual(self.provider.calls, 1)

    async def test_length_gives_the_time_left_and_is_reported_once_per_play(self):
        self.now = 1000.0
        self.events = []
        self.provider = FakeProvider(match("A", 10), match("A", 25), match("A", 40))
        asked = []
        r = Recognizer(self.provider, lambda **e: self.events.append(e), clock=lambda: self.now,
                       lengths=lambda m: asked.append(m.track_id) or 83.0)
        outcomes = []
        for _ in range(3):
            self.now += 15
            r.offer(LOUD, lambda: True)
            await r.task
            outcomes.append([e for e in self.events if e["event"] == "recognition"][-1]["outcome"])
            outcomes.append(r.left)
        clip = LOUD.seconds  # offsets are taken at the clip's end
        self.assertEqual(outcomes, ["candidate", None, "new", 83.0 - 25 - clip, "same", 83.0 - 40 - clip])
        self.assertEqual([(e["track_id"], e["seconds"]) for e in self.events if e["event"] == "length"],
                         [("A", 83.0)])

    async def test_another_artist_in_the_middle_of_a_song_waits_for_a_second_answer(self):
        # Seen live: a dance single, once, 100 s into "Halloween" (271 s), had its cover up for 45 s.
        def song(name, artist, offset):
            return Match(provider="fake", track_id=name, title="t" + name, artist=artist, offset=offset)

        async def told(*steps, length=271.0, before=lambda r: None):
            """What the cover display is told after each step: (seconds since the last one, answer)."""
            self.now, self.events, shown, seen = 1000.0, [], [], []
            r = Recognizer(FakeProvider(song("A", "Phoebe", 10), song("A", "Phoebe", 25), *(answer for _, answer in steps)),
                           lambda **e: self.events.append(e), clock=lambda: self.now, lengths=lambda m: length,
                           listeners=[SimpleNamespace(play=lambda m: shown.append(m.track_id))])
            for number, wait in enumerate((15, 15, *(wait for wait, _ in steps))):
                if number == 2:
                    before(r)
                self.now += wait
                r.offer(LOUD, lambda: True)
                await r.task
                seen.append(shown[-1])
            return seen[2:]
        stray, goes_on = (30, song("B", "Lisa", 120)), (45, song("A", "Phoebe", 100))
        self.assertEqual(await told(stray, goes_on), ["A", "A"])
        self.assertEqual([e.get("early") for e in self.events if e.get("outcome") == "candidate"], [None, True])
        self.assertEqual(await told(stray, (5, song("B", "Lisa", 125))), ["A", "B"])  # skipped to: 5 s later
        self.assertEqual(await told(stray, (5, song("C", "Someone", 9)), (5, song("C", "Someone", 14))), ["A", "A", "C"])
        self.assertEqual(await told((30, song("B", "Phoebe", 7))), ["B"])  # the same artist
        self.assertEqual(await told((250, song("B", "Lisa", 3))), ["B"])  # the song was over
        self.assertEqual(await told(stray, length=None), ["B"])
        self.assertEqual(await told(stray, before=lambda r: r.stream_ended()), ["B"])

    async def test_a_slow_length_lookup_does_not_hold_up_listening(self):
        self.now, self.events = 1000.0, []
        self.provider = FakeProvider(match("A", 10), match("A", 25), match("A", 40))
        gate = threading.Event()
        r = Recognizer(self.provider, lambda **e: self.events.append(e), clock=lambda: self.now,
                       lengths=lambda m: gate.wait(5) and 83.0)
        with mock.patch.object(recognition, "LENGTH_WAIT", 0.02):
            for _ in range(2):
                self.now += 15
                r.offer(LOUD, lambda: True)
                await r.task
            self.assertEqual((r.busy, r.left), (False, None))
            gate.set()
            await r.measuring
        self.now += 15  # with the usual wait again: a busy computer needs more than 0.02 seconds
        r.offer(LOUD, lambda: True)
        await r.task
        self.assertEqual(r.left, 83.0 - 40 - LOUD.seconds)

    async def test_length_lookup_failure_only_skips_the_end_check(self):
        self.now, self.events = 1000.0, []
        self.provider = FakeProvider(match("A", 10), match("A", 25))

        def broken(m):
            raise OSError("mirror down")
        r = Recognizer(self.provider, lambda **e: self.events.append(e), clock=lambda: self.now, lengths=broken)
        await self.offer(r)
        self.now += 15
        r.offer(LOUD, lambda: True)
        await r.task
        self.assertEqual([e.get("outcome") for e in self.events], ["candidate", "new", "error"])
        self.assertIsNone(r.left)

    async def test_answer_after_mute_is_discarded(self):
        r = self.make(match("A"))
        self.assertEqual(await self.offer(r, alive=lambda: False), "discarded")
        self.assertIsNone(r.current)

    async def test_no_fingerprint_is_no_lookup_and_no_error(self):
        async def none(last, frames):
            return None
        r = self.make()
        self.assertEqual(await self.offer(r, clip(5, ask=none)), "no_fingerprint")
        self.assertEqual((self.provider.calls, r.busy, r.failures, r.not_before), (0, False, 0, 0))

    async def test_a_mute_before_the_lookup_sends_nothing(self):
        muted = []

        async def slow(last, frames):
            muted.append(True)
            return b"fingerprint"
        r = self.make()
        self.assertEqual(await self.offer(r, clip(5, ask=slow), alive=lambda: not muted), "discarded")
        self.assertEqual(self.provider.calls, 0)

    async def test_clip_loudness_counts_lost_frames_as_silence(self):
        self.assertEqual(Clip(9, [100.0, 0.0, 0.0, 0.0], ask).rms, 50)
        r = self.make(match("A"))
        await self.offer(r, Clip(9, [130.0] + [0.0] * 3, ask))
        self.assertEqual(self.provider.asked, (b"fingerprint of 4", 0.16))
        self.assertEqual(await self.offer(r, Clip(9, [119.0] + [0.0] * 3, ask)), "quiet")


class Confirmation(unittest.IsolatedAsyncioTestCase):
    def make(self, *answers):
        self.now = 1000.0
        self.events = []
        self.seen = []
        provider = FakeProvider(*answers)
        listener = type("L", (), {"play": lambda _, m: self.seen.append(m.title)})()
        return Recognizer(provider, lambda **e: self.events.append(e), clock=lambda: self.now,
                          listeners=[listener])

    async def run_all(self, r, count):
        outcomes = []
        for _ in range(count):
            self.now += 5
            r.offer(LOUD, lambda: True)
            await r.task
            outcomes.append(self.events[-1]["outcome"])
        return outcomes

    async def test_stray_answer_at_a_track_change_is_never_a_play(self):
        # Live: Coast Arcade "Cycles", then one check across the track change named STRUM "My Immersion",
        # then Coast Arcade "Acetone".
        def song(title, artist, offset):
            return Match(provider="songrec", track_id=title, title=title, artist=artist, offset=offset)
        r = self.make(song("Cycles", "Coast Arcade", 10), song("Cycles", "Coast Arcade", 15),
                      song("My Immersion", "STRUM", 4), song("Acetone", "Coast Arcade", 9))
        self.assertEqual(await self.run_all(r, 4), ["candidate", "new", "candidate", "candidate"])
        r.stream_ended()
        self.assertEqual(self.plays(), ["Cycles", "Acetone"])
        # The cover still followed every answer, the stray one included.
        self.assertEqual(self.seen, ["Cycles", "Cycles", "My Immersion", "Acetone"])

    def plays(self):
        return [e["title"] for e in self.events if e["outcome"] in ("new", "counted")]

    async def heard(self, *answers, end=False):
        """What counts after "A" was confirmed; answers: (seconds since the last one, title, place, artist), or None for a miss."""
        song = lambda title, at, artist="a": Match(provider="fake", track_id=title, title=title, artist=artist, offset=at - 1)
        r = self.make(song("A", 10), song("A", 15), *(a and song(*a[1:]) for a in answers))
        for wait in (5, 5, *(a[0] if a else 5 for a in answers)):
            self.now += wait
            r.offer(LOUD, lambda: True)
            await r.task
        if end:
            r.stream_ended()
        return self.plays(), r

    async def test_a_stray_answer_by_the_same_artist_is_no_play(self):
        # Seen live: Louis Armstrong read "A Visit from St. Nicholas", and Shazam once named his other recording of it.
        # That was three plays.
        plays, r = await self.heard((9, "Another", 73), (21, "A", 45), end=True)
        self.assertEqual((plays, r.current.title, r.current.offset), (["A"], "A", 45))
        self.assertEqual([e["title"] for e in self.events if e["outcome"] == "dropped"], ["Another"])
        # At a track change: the next song had already begun when the stray one was "heard".
        plays, r = await self.heard((9, "Stray", 73), (5, "B", 9), (5, "B", 14), end=True)
        self.assertEqual(plays, ["A", "B"])

    async def test_a_song_heard_only_once_counts(self):
        # Shazam misses quiet songs for minutes, and knows some only once in their whole length.
        misses = [None] * 6
        for then, plays in ((misses, ["A", "B"]),  # nothing for half a minute
                            ([(9, "C", 4)], ["A", "B"]),  # the next song began after it; that one is still open
                            ([(9, "X", 100, "someone else")], ["A", "B"]),  # maybe a stray itself, so it tells nothing
                            ([(60, "A", 5)], ["A", "B", "A"]),  # the first one again, from the start
                            (misses[:5], ["A"])):  # not yet
            self.assertEqual((await self.heard((30, "B", 4), *then))[0], plays, then)
        self.assertEqual((await self.heard((30, "B", 4), end=True))[0], ["A", "B"])  # muted, or the connection was lost
        plays, r = await self.heard((30, "B", 4), *misses, (30, "B", 64), end=True)
        self.assertEqual((plays, r.current.offset), (["A", "B"], 64))  # goes on: still one play

    async def test_a_likely_song_counts_in_silence_too(self):
        plays, r = await self.heard((30, "B", 4))
        for _ in range(6):
            self.now += 5
            r.offer(QUIET, lambda: True)
        self.assertEqual(self.plays(), ["A", "B"])
        self.assertEqual(r.matched_at, self.now - 30)

    async def test_a_likely_song_counts_while_shazam_is_down(self):
        plays, r = await self.heard((30, "B", 4))
        r.not_before = self.now + 3600
        for _ in range(7):
            self.now += 5
            r.offer(QUIET, lambda: True)
        self.assertEqual(self.plays(), ["A", "B"])

    async def test_a_slow_answer_does_not_move_the_song(self):
        # The place is that of the end of the clip, however long the answer took.
        r = self.make()
        song = lambda title, at: Match(provider="fake", track_id=title, title=title, artist="a", offset=at)
        for wait, took, answer in ((0, 1, song("A", 10)), (5, 1, song("A", 15)), (40, 14, song("B", 20)), (3, 1, song("C", 4))):
            self.now += wait
            r.handle(answer, took)
        r.stream_ended()
        self.assertEqual(self.plays(), ["A", "B", "C"])

    async def test_stray_answer_mid_song_is_dropped(self):
        def song(title, artist, offset):
            return Match(provider="songrec", track_id=title, title=title, artist=artist, offset=offset)
        r = self.make(song("Cycles", "Coast Arcade", 10), song("Cycles", "Coast Arcade", 15),
                      song("My Immersion", "STRUM", 4), song("Cycles", "Coast Arcade", 25))
        self.assertEqual(await self.run_all(r, 4), ["candidate", "new", "candidate", "same"])
        self.assertIn("dropped", [e["outcome"] for e in self.events])
        self.assertIsNone(r.pending)

    async def test_clips_anchored_at_a_gap_still_confirm(self):
        # After a gap every clip starts at the gap, so Shazam reports the same start offset each time;
        # live, Buddy Rich "Time Check" answered 74.47 s twice. Positions at the clip's end advance.
        events = []
        now = [0.0]
        provider = FakeProvider(match("A", 74.47), match("A", 74.47))
        r = Recognizer(provider, lambda **e: events.append(e), clock=lambda: now[0])
        for seconds in (5, 30):  # the second clip is 25 s longer and answered 25 s later
            now[0] += 25 if seconds == 30 else 0
            r.offer(clip(seconds), lambda: True)
            await r.task
        self.assertEqual([(e["outcome"], e.get("offset")) for e in events], [("candidate", 79.47), ("new", 104.47)])

    async def test_probe_logs_whether_a_short_clip_agrees(self):
        events = []
        provider = FakeProvider(match("A", 10), match("A", 15))
        r = Recognizer(provider, lambda **e: events.append(e), probe_seconds=6)
        r.offer(clip(12), lambda: True)
        await r.task
        self.assertEqual((provider.calls, provider.asked), (2, (b"fingerprint of 150", 6)))
        self.assertEqual([(e["event"], e["outcome"]) for e in events],
                         [("recognition", "candidate"), ("probe", "agree")])


class FakeRecognizer:
    """Stands in for Recognizer in scheduler tests: records each clip and answers at once, or `delay` frames later."""

    def __init__(self, answers, delay=0, track_end=None):
        self.answers = list(answers)
        self.delay = delay
        self.track_end = track_end  # second at which the first song ends, if its length is known; the next unknown
        self.left = None
        self.plays = 0
        self.pending = None  # (due sequence, done)
        self.clips = []  # (sequence, seconds of audio)
        self.busy = False
        self.sequence = None

    def offer(self, clip, alive, done):
        assert clip.last == self.sequence
        self.clips.append((self.sequence, clip.seconds))
        if self.delay:
            self.pending, self.busy = (self.sequence + self.delay, done), True
        else:
            self.answer(done)

    def answer(self, done):
        outcome = self.answers.pop(0) if self.answers else "same"
        self.plays += outcome == "new"
        known = self.track_end is not None and outcome in ("new", "same") and self.plays == 1
        self.left = self.track_end - self.sequence / recognition.FPS if known else None
        done(outcome)

    def tick(self, sequence):
        if self.pending and sequence >= self.pending[0]:
            done, self.pending, self.busy = self.pending[1], None, False
            self.answer(done)


class Timing(unittest.TestCase):
    """Synthetic records: music is a loud frame, a track gap a silent one, 25 frames a second."""
    def play(self, answers, pattern, delay=0, track_end=None):
        rec = FakeRecognizer(answers, delay, track_end)
        sched = Scheduler(rec, lambda **e: self.events.append(e), ask)
        self.events = []
        frames = deque(maxlen=WINDOW_FRAMES)
        seq = 0
        for kind, seconds in pattern:
            for _ in range(int(seconds * recognition.FPS)):
                loudness = 4243.0 if kind == "music" else 0.0
                frames.append(loudness)
                rec.sequence = seq
                rec.tick(seq)
                sched.frame(seq, loudness, frames, lambda: True)
                seq += 1
        return [(round(s / recognition.FPS, 2), d) for s, d in rec.clips]

    def test_first_check_after_warmup_and_five_seconds(self):
        clips = self.play(["candidate", "new"], [("music", 20)])
        # 1 s warm-up, then 5 s of music; confirmed 5 s later; then every 30 s.
        self.assertEqual(clips, [(6.0, 5.04), (11.0, 10.04)])

    def test_track_gap_starts_a_fresh_search_with_only_new_audio(self):
        clips = self.play(["candidate", "new", "candidate", "new"],
                          [("music", 30), ("silence", 3), ("music", 12)])
        # The new track starts at 33 s: checked 5 s in, with no audio from before the gap.
        self.assertEqual(clips[2:], [(38.0, 5.04), (43.0, 10.04)])
        self.assertEqual([e["event"] for e in self.events], ["gap"])

    def test_steady_song_is_checked_every_30_seconds(self):
        # Seen live: songs skipped to with no gap to hear waited for a once-a-minute check, 49 and 54 s in.
        clips = self.play(["candidate", "new"], [("music", 140)])
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 41.0, 71.0, 101.0, 131.0])
        self.assertEqual(clips[-1][1], 12.0)  # never more than the 12-second window

    def test_searching_slows_after_fast_misses(self):
        clips = self.play(["no_match"] * 14, [("music", 240)])
        # Six checks 5 s apart, six 15 s apart, then once a minute.
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 16.0, 21.0, 26.0, 31.0, 46.0, 61.0, 76.0, 91.0,
                                                 106.0, 121.0, 181.0])

    def test_noises_in_a_quiet_room_are_not_looked_up_for_long(self):
        # Seen live: a click every half minute, hours without music, and Shazam refused more and more.
        room = [("music", 1), ("silence", 29)] * 40
        clips = self.play(["no_match"] * 200, room)
        self.assertEqual(len(clips), recognition.IDLE_MISSES)
        # A record put on then is found as fast as ever: 5 s after it starts, and confirmed 5 s later.
        clips = self.play(["no_match"] * recognition.IDLE_MISSES + ["candidate", "new"], room + [("music", 12)])
        self.assertEqual(clips[-2:], [(1205.0, 5.04), (1210.0, 10.04)])

    def test_talk_is_looked_up_less_after_many_misses(self):
        # Talk with a pause every half minute, or every 21 s: never more than a lookup every 30 s.
        for talk in ([("music", 27), ("silence", 3)] * 20, [("music", 18), ("silence", 3)] * 30):
            clips = [t for t, _ in self.play(["no_match"] * 200, talk)][recognition.IDLE_MISSES - 1:]
            self.assertGreater(len(clips), 10)
            self.assertGreaterEqual(min(b - a for a, b in zip(clips, clips[1:])), 30)

    def test_a_record_after_talk_waits_30_seconds_at_most(self):
        # The last lookup of the talk was up to 30 s ago; then the record is found, and confirmed 5 s later.
        for seconds in range(20, 60, 5):
            talk = [("music", 18), ("silence", 3)] * 20 + [("music", seconds), ("silence", 3)]
            starts = sum(s for _, s in talk)
            misses = sum(t < starts + 5 for t, _ in self.play(["no_match"] * 200, talk + [("music", 6)]))
            clips = [t for t, _ in self.play(["no_match"] * misses + ["candidate", "new"], talk + [("music", 45)])]
            self.assertLessEqual(clips[misses] - starts, 30.1)
            self.assertEqual(clips[misses + 1] - clips[misses], 5)

    def test_the_song_after_an_unknown_one_does_not_wait(self):
        # Two songs, one Shazam does not know (12 misses and more) between them: the next one is checked 5 s in.
        record = [("music", 30), ("silence", 3), ("music", 18), ("silence", 3), ("music", 180), ("silence", 3)]
        answers = ["candidate", "new"] + ["no_match"] * 40
        clips = [t for t, _ in self.play(answers, record + [("music", 30)])]
        self.assertGreater(sum(33 < t < 237 for t in clips), recognition.IDLE_MISSES)
        self.assertEqual([t for t in clips if t > 237], [242.0, 257.0])

    def test_a_match_brings_the_fast_search_back(self):
        answers = ["no_match"] * recognition.IDLE_MISSES + ["candidate", "new"] + ["no_match"] * 20
        clips = self.play(answers, [("music", 200), ("silence", 3), ("music", 20)])
        self.assertEqual([t for t, _ in clips if t > 203], [208.0, 213.0, 218.0])

    def test_silence_is_checked_for_free_until_music_starts(self):
        clips = self.play(["quiet"] * 7 + ["candidate", "new"], [("silence", 40), ("music", 12)])
        # Quiet checks every 5 s (never sent to the provider), then the music after the gap at 40 s.
        self.assertEqual([s for s, _ in clips[:7]], [6.0, 11.0, 16.0, 21.0, 26.0, 31.0, 36.0])
        self.assertEqual(clips[7:], [(45.0, 5.04), (50.0, 10.04)])

    def test_music_soon_after_a_quiet_clip_is_checked_within_seconds(self):
        # Seen live: a record change left a quiet clip 5 s after the last gap; the next record started
        # within 20 s of that gap, so no new gap counted, and the next check waited a minute (53 s into the song).
        clips = self.play(["candidate", "new", "quiet", "candidate", "new"],
                          [("music", 30), ("silence", 3), ("music", 15)])
        self.assertEqual(clips[2:], [(38.0, 5.04), (43.0, 10.04)])

    def test_answer_from_before_a_gap_does_not_delay_the_next_track(self):
        # Seen live: the once-a-minute check went out as a track ended; the gap came while it was out, and
        # its "same" answer (about the old track) pushed the new track's first check a minute out.
        clips = self.play(["candidate", "new", "same", "same", "candidate", "new"],
                          [("music", 70), ("silence", 2.5), ("music", 15)], delay=3 * recognition.FPS)
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 41.0, 71.0, 77.48, 82.48])
        self.assertEqual(clips[4][1], 5.04)  # only the new track's audio

    def test_song_with_a_known_length_is_checked_just_after_it_ends(self):
        # Seen live: "Joy to the World" ran straight into "The First Noel" with no gap to hear; the minute
        # check found the new song 46 s in. Its length says when to look: 2 s after the end, with only new audio.
        clips = self.play(["candidate", "new", "same", "same", "candidate", "new"], [("music", 110)], track_end=84)
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 41.0, 71.0, 91.0, 96.0])
        self.assertEqual(clips[4][1], 5.04)
        self.assertEqual([e["event"] for e in self.events], ["track_end"])

    def test_song_playing_past_its_expected_end_gets_one_more_look_then_the_steady_pace(self):
        # A longer edition than MusicBrainz lists: still the same song at the end check.
        clips = self.play(["candidate", "new"], [("music", 170)], track_end=84)
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 41.0, 71.0, 91.0, 96.0, 126.0, 156.0])

    def test_heard_gap_before_the_expected_end_replaces_the_end_check(self):
        clips = self.play(["candidate", "new", "same", "same", "candidate", "new"],
                          [("music", 82), ("silence", 2.5), ("music", 15)], track_end=84)
        self.assertEqual([t for t, _ in clips], [6.0, 11.0, 41.0, 71.0, 89.48, 94.48])
        self.assertEqual([e["event"] for e in self.events], ["gap"])

    def test_after_a_gap_the_last_song_may_be_over(self):
        rec = FakeRecognizer([])
        rec.ends = 5000.0
        sched, frames = Scheduler(rec, lambda **e: None, ask), deque(maxlen=WINDOW_FRAMES)
        for seq in range(40 * recognition.FPS):
            frames.append(loudness := 0.0 if 30 <= seq / recognition.FPS < 32 else 4243.0)
            rec.sequence = seq
            rec.tick(seq)
            sched.frame(seq, loudness, frames, lambda: True)
            if seq == 29 * recognition.FPS:
                self.assertEqual(rec.ends, 5000.0)
        self.assertIsNone(rec.ends)

    def test_short_quiet_passage_is_not_a_gap(self):
        self.play(["candidate", "new"], [("music", 10), ("silence", 1.5), ("music", 10)])
        self.assertEqual(self.events, [])

    def test_quiet_passage_cannot_retrigger_within_20_seconds(self):
        pattern = [("music", 10), ("silence", 2.5), ("music", 3), ("silence", 2.5), ("music", 10)]
        self.play(["candidate", "new"] * 4, pattern)
        self.assertEqual([e["event"] for e in self.events], ["gap"])


class Receiving(unittest.IsolatedAsyncioTestCase):
    async def test_stream_feeds_recognition_after_warmup(self):
        quiet = patch("backend.receiver.report")
        quiet.start()
        self.addCleanup(quiet.stop)
        events = []
        provider = FakeProvider(*[match("A")] * 3)
        receiver = Receiver(recognizer=Recognizer(provider, lambda **e: events.append(e)))
        key = os.urandom(32)
        server = await asyncio.start_server(receiver.accept, "127.0.0.1", 0, ssl=tls_context(True, key))
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=tls_context(False, key))
        writer.write(LISTENING)
        self.assertEqual(await reader.readline(), b"ok\n")
        asked = []

        async def answer():
            while question := await reader.read(QUESTION.size):
                last, frames = QUESTION.unpack(question)
                asked.append((last, frames))
                made = DecodedMessage()
                made.sample_rate_hz, made.number_samples, made.frequency_band_to_sound_peaks = 16000, frames * SAMPLES, {}
                made = made.encode_to_binary()
                writer.write(b"F" + ANSWER.pack(last, frames, len(made)) + made)
        answering = asyncio.create_task(answer())
        first = recognition.WARMUP_FRAMES + recognition.MIN_CLIP  # sequence of the first lookup
        sent = 0
        for upto, calls in ((first, 0), (first + 1, 1), (first + recognition.FAST, 1),
                            (first + recognition.FAST + 1, 2)):
            for seq in range(sent, upto):
                writer.write(b"L" + LEVELS.pack(seq, 2800 * LEVEL_UNIT, 500 * LEVEL_UNIT, 4000, 0))
            sent = upto
            await writer.drain()
            for _ in range(300):
                if provider.calls >= calls and receiver.recognizer.task is None and receiver.active:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(provider.calls, calls, f"after {upto} frames")
        writer.close()
        await answering
        server.close()
        await server.wait_closed()
        self.assertEqual(asked, [(first, recognition.MIN_CLIP + 1), (first + recognition.FAST, 2 * recognition.FAST + 1)])
        # Heard once (the cover moves), then confirmed 5 s of audio later.
        self.assertEqual([e["outcome"] for e in events], ["candidate", "new"])


if __name__ == "__main__":
    unittest.main()
