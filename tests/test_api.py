import asyncio
import io
import json
import os
import socket
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backend.api import PAGES, Api, Hub, load_control_token, parse_bind
from backend.api import iso as api_iso
from backend.firmware import Firmware
from backend.history import History

TOKEN = "t" * 32


class FakeReceiver:
    def __init__(self, mode="unmuted"):
        self.control = object()
        self.mode = mode
        self.active = object()
        self.microphone_address = self.own_address = None
        self.firmware = Firmware(lambda **event: None, Path("/nowhere"))
        self.commands = []

    async def command(self, name):
        self.commands.append(name)
        if name == "unmute" and self.mode == "hard_muted":
            return dict(ok=False, error="hard_muted", online=True, mode=self.mode, hint="Press the button")
        self.mode = "muted" if name == "mute" else "unmuted"
        return dict(ok=True, online=True, mode=self.mode)


def recognition(outcome, track, **extra):
    return dict(dict(event="recognition", outcome=outcome, track_id=track, title="T" + track, artist="A",
                     album="Shazam album", artwork=f"https://art/{track}", offset=10.0), **extra)


class Folding(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.hub = Hub(clock=lambda: self.t)

    def test_the_music_stops(self):
        """The song counts as playing for a while, but no longer as spinning once nothing is heard."""
        def level(rms, seconds):
            for _ in range(seconds):
                self.t += 1
                self.hub.record({"event": "level", "rms": rms})
        level(500, 5)
        self.hub.record(recognition("new", "1"))
        level(500, 30)
        level(20, 26)  # a pause between two songs
        self.assertEqual((self.hub.snapshot()["playing"], self.hub.snapshot()["quiet"]), (True, False))
        told = self.hub.subscribe(False)[0]
        level(20, 1)
        self.assertEqual((told.get_nowait()["quiet"], self.hub.snapshot()["playing"]), (True, True))
        level(500, 4)
        self.assertFalse(told.get_nowait()["quiet"])
        level(20, 12)
        self.hub.record(recognition("candidate", "2"))  # faint, from another room
        level(80, 10)
        level(400, 3)  # a door, steps
        level(80, 5)
        self.assertTrue(self.hub.snapshot()["quiet"])
        level(500, 5)
        level(60, 20)
        self.hub.record(recognition("same", "1"))  # soft, but music
        level(60, 35)
        self.assertFalse(self.hub.snapshot()["quiet"])

    def test_turning_the_record_stays_paused_until_music_plays(self):
        def level(rms, seconds):
            for _ in range(seconds):
                self.t += 1
                self.hub.record({"event": "level", "rms": rms})

        def shown():
            now = self.hub.snapshot()
            return now["playing"], now["quiet"], bool(now["flip"])
        self.hub.record(recognition("new", "1"))
        level(500, 30)
        over = self.t + 5
        self.hub.side = lambda: {"ends": over, "then": "flip", "last_song": True, "length": 900, "place": {"side": "A", "track": 4, "of": 4}}
        self.hub.record(recognition("same", "1"))
        told = self.hub.subscribe(False)[0]
        level(500, 7)  # the last notes
        self.assertEqual(shown(), (True, False, True))
        level(20, 12)
        self.assertEqual((shown(), told.get_nowait()["quiet"]), ((True, True, True), True))
        for _ in range(4):  # the needle, the record, steps
            level(400, 4)
            level(20, 11)
            self.assertTrue(self.hub.snapshot()["quiet"])
        level(20, 60)  # the song is no longer the one playing, but stays
        self.assertEqual((shown(), self.hub.snapshot()["title"], self.hub.snapshot()["place"]["track"]), ((False, True, True), "T1", 4))
        level(500, 25)  # music, not known yet
        self.assertEqual(shown(), (False, False, True))
        level(20, 120)
        self.assertEqual(shown(), (False, True, True))
        level(20, 60)  # nobody turned it
        self.assertEqual(shown(), (False, False, False))

    def test_the_end_of_a_song_is_told_once(self):
        self.hub.record(recognition("new", "1"))
        told = self.hub.subscribe(False)[0]
        for _ in range(200):  # the hold ends after 90, and nothing else happens
            self.t += 1
            self.hub.record({"event": "level", "rms": 500})
        now = told.get_nowait()
        self.assertEqual((now["event"], now["playing"], now["heard_ago"], told.empty()), ("now", False, 91, True))

    def test_shazam_not_answering_is_one_steady_message(self):
        for _ in range(200):  # asked again after up to two minutes
            self.t += 1
            self.hub.record({"event": "level", "rms": 500})
            if self.t in (1001, 1003):
                self.hub.record(recognition("error", "1"))
        now = self.hub.snapshot()
        self.assertEqual((now["listening"], now["unreachable"]), (True, True))

    def test_candidate_then_cover_then_confirmed_play(self):
        self.hub.record(recognition("candidate", "1"))
        now = self.hub.snapshot()
        self.assertEqual((now["state"], now["cover"], now["playing"]), ("candidate", "https://art/1", True))
        self.hub.record(dict(event="display", outcome="cover", track_id="1", album="Real Album",
                             cover="https://caa/1"))
        self.t += 5
        self.hub.record(recognition("new", "1", offset=15.0))
        now = self.hub.snapshot()
        # Confirming the same song keeps the cover and album the display resolved.
        self.assertEqual((now["state"], now["cover"], now["album"]), ("confirmed", "https://caa/1", "Real Album"))
        self.assertEqual([p["title"] for p in self.hub.plays(10)], ["T1"])
        self.t += 30
        self.assertEqual(self.hub.snapshot()["position"], 45.0)
        self.t += 100
        self.assertFalse(self.hub.snapshot()["playing"])  # nothing heard for longer than the hold
        self.assertFalse(self.hub.snapshot(streaming=False)["playing"])

    def test_stray_candidate_is_undone_and_never_in_history(self):
        self.hub.record(recognition("new", "1"))
        self.hub.record(recognition("candidate", "2"))
        self.assertEqual(self.hub.snapshot()["track_id"], "2")
        self.hub.record(dict(event="recognition", outcome="dropped", track_id="2"))
        self.hub.record(dict(event="recognition", outcome="same", track_id="1", offset=40.0))
        now = self.hub.snapshot()
        self.assertEqual((now["track_id"], now["offset"]), ("1", 40.0))
        self.assertEqual([p["track_id"] for p in self.hub.plays(10)], ["1"])

    def test_an_answer_in_the_middle_of_a_song_shows_when_a_second_one_agrees(self):
        self.hub.record(recognition("new", "1"))
        self.hub.record(recognition("candidate", "2", early=True))
        self.assertEqual(self.hub.snapshot()["track_id"], "1")
        self.hub.record(dict(event="recognition", outcome="dropped", track_id="2"))
        self.assertEqual(self.hub.snapshot()["track_id"], "1")
        self.hub.record(recognition("candidate", "2", early=True))
        self.hub.record(recognition("new", "2"))
        self.assertEqual([self.hub.snapshot()["track_id"], *(p["track_id"] for p in self.hub.plays(10))], ["2", "2", "1"])

    def test_a_likely_song_shows_at_once_and_counts_from_when_it_was_heard(self):
        self.hub.record(recognition("new", "1"))
        self.t += 100
        self.hub.record(recognition("candidate", "2", likely=True, offset=4.0))
        now = self.hub.snapshot()
        self.assertEqual((now["track_id"], now["state"], now["started"]), ("2", "confirmed", "1970-01-01T00:18:20Z"))
        self.assertEqual(len(self.hub.plays(10)), 1)  # not stored yet
        self.hub.record(dict(event="display", outcome="cover", track_id="2", album="Real", cover="https://caa/2", release_group="g"))
        self.t += 30
        lookups = self.hub.lookups()["last_hour"]
        self.hub.record(recognition("counted", "2", offset=4.0))
        play = self.hub.plays(10)[0]
        self.assertEqual((play["track_id"], play["started"], play["heard"], play["album"], play["release_group"]),
                         ("2", "1970-01-01T00:18:20Z", "1970-01-01T00:18:20Z", "Real", "g"))
        self.assertEqual(self.hub.history.plays(1)[0]["began"], 1096.0)
        self.assertEqual(self.hub.lookups()["last_hour"], lookups)  # counting is no lookup
        self.assertEqual(self.hub.lookups()["last_day_outcomes"]["plays"], 2)
        self.assertEqual(self.hub.snapshot()["position"], 34.0)

    def test_a_stray_answer_before_the_next_song_does_not_bring_the_last_one_back(self):
        shown = []
        self.hub.record(recognition("new", "1"))
        self.hub.record(recognition("candidate", "2", likely=True))
        self.hub.publish_now = lambda: shown.append(self.hub.now["track_id"])
        self.hub.record(dict(event="recognition", outcome="dropped", track_id="2"))
        self.hub.record(recognition("candidate", "3", likely=True))
        self.assertEqual(shown, ["3"])

    def test_listening_after_a_gap_or_the_expected_end_until_the_next_answer(self):
        self.hub.record(recognition("candidate", "1"))
        self.hub.record(recognition("new", "1"))
        self.hub.record(dict(event="length", track_id="1", seconds=83.0))
        now = self.hub.snapshot()
        self.assertEqual((now["listening"], now["length"]), (False, 83.0))
        for kind in ("track_end", "gap"):
            self.hub.record(dict(event=kind))
            self.assertTrue(self.hub.snapshot()["listening"])
            self.hub.record(recognition("same" if kind == "gap" else "new", "1" if kind == "gap" else "2"))
            self.assertFalse(self.hub.snapshot()["listening"])
        self.hub.record(dict(event="gap"))
        self.t += 91  # nothing answered: no longer playing, so not listening either
        self.assertEqual((self.hub.snapshot()["playing"], self.hub.snapshot()["listening"]), (False, False))
        self.assertNotIn("length", self.hub.plays(5)[0])

    def test_shazam_is_stumped_by_steady_sound_not_by_changing_a_record(self):
        def seconds(*levels):
            for rms in levels:
                self.t += 1
                self.hub.record(dict(event="level", rms=rms))
        def shown():
            now = self.hub.snapshot()
            return now["listening"], now["stumped"]
        # What followed "Dorham's Epitaph", looked up without an answer.
        change = (65, 34, 38, 55, 59, 618, 51, 63, 60, 326, 64, 64, 106, 99, 199, 265, 124, 50, 126, 304, 87, 272, 191, 44, 65, 381, 489, 57, 73, 152)
        for before in ((), (recognition("new", "1"),)):  # nothing heard yet, or a song that is over
            for event in before:
                self.hub.record(event)
                self.t += 91
            seconds(*change)
            self.hub.record(dict(event="recognition", outcome="no_match"))
            self.assertEqual(shown(), (True, False))
            seconds(*[300] * 21)
            self.assertEqual(shown(), (True, True))
            self.hub.record(dict(event="mode", mode="unmuted"))
            self.assertEqual(shown(), (True, False))
        seconds(*[300] * 30)
        self.hub.record(recognition("new", "2"))
        self.assertEqual(shown(), (False, False))  # playing

    def test_music_goes_on_over_songs_and_a_record_turned_over(self):
        def since(): return self.hub.snapshot()["music_since"]
        self.hub.record(recognition("new", "1"))
        began = since()
        for wait, outcome, track in ((200, "new", "2"), (500, "candidate", "3"), (30, "same", "2"), (599, "new", "4")):
            self.t += wait
            self.hub.record(recognition(outcome, track))
            self.assertEqual(since(), began)
        self.t += 601  # the music stopped
        self.hub.record(recognition("no_match", ""))
        self.assertEqual(since(), began)
        self.hub.record(recognition("new", "5"))
        self.assertGreater(since(), began)

    def test_quiet_passage_well_before_the_expected_end_is_not_listening(self):
        self.hub.record(recognition("new", "1"))  # 10 s in
        self.hub.record(dict(event="length", track_id="1", seconds=183.0))
        self.t += 60  # about 70 s in: a pause in the music
        self.hub.record(dict(event="gap"))
        self.assertFalse(self.hub.snapshot()["listening"])
        self.t += 95  # about 165 s in, under 20 s left: may be the next track
        self.hub.record(recognition("same", "1", offset=160.0))
        self.t += 5
        self.hub.record(dict(event="gap"))
        self.assertTrue(self.hub.snapshot()["listening"])

    def test_same_play_under_another_catalogue_entry_keeps_playing(self):
        self.hub.record(recognition("new", "5234760"))
        self.t += 61
        self.hub.record(dict(event="recognition", outcome="same", track_id="47404326", offset=71.0))
        self.t += 60
        self.hub.record(dict(event="recognition", outcome="same", track_id="47404326", offset=132.0))
        self.t += 60  # 181 s after the first answer, 60 s after the last
        now = self.hub.snapshot()
        self.assertEqual((now["playing"], now["track_id"], now["offset"]), (True, "5234760", 132.0))

    def test_stale_display_event_does_not_relabel_a_newer_song(self):
        self.hub.record(recognition("new", "1"))
        self.hub.record(recognition("new", "2"))
        self.hub.record(dict(event="display", outcome="cover", track_id="1", cover="https://old"))
        self.assertEqual(self.hub.snapshot()["cover"], "https://art/2")

    def test_album_run_keeps_the_cover_showing_until_the_display_reports(self):
        # Seen live: each new song of The Andy Williams Christmas Album flashed Shazam's cover (another
        # scan) for a few seconds before the display reported the album's cover again.
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        hub.record(recognition("new", "1"))
        hub.record(dict(event="display", outcome="cover", track_id="1", album="Real Album", cover="https://caa/1"))
        hub.record(recognition("candidate", "2"))
        now = hub.snapshot()
        self.assertEqual((now["title"], now["cover"], now["album"]), ("T2", "https://caa/1", "Real Album"))
        self.assertNotIn("held", now)
        hub.record(dict(event="display", outcome="cover", track_id="2", album="Other", cover="https://caa/2"))
        self.assertEqual((hub.snapshot()["cover"], hub.snapshot()["album"]), ("https://caa/2", "Other"))

    def test_held_cover_gives_way_when_the_display_fails(self):
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        hub.record(recognition("new", "1"))
        hub.record(dict(event="display", outcome="cover", track_id="1", album="Real Album", cover="https://caa/1"))
        hub.record(recognition("new", "2"))
        hub.record(dict(event="display", outcome="error", error="URLError"))
        now = hub.snapshot()
        self.assertEqual((now["cover"], now["album"]), ("https://art/2", "Shazam album"))
        self.assertNotIn("held", hub.plays(1)[0])

    def test_someones_own_picture_stays_between_the_songs_of_an_album(self):
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        own = dict(event="display", outcome="cover", album="Real Album", cover="https://caa/1", saved_cover="/cover/x?v=own1")
        hub.record(recognition("new", "1"))
        hub.record(own | dict(track_id="1"))
        hub.record(recognition("new", "2"))
        self.assertEqual(hub.snapshot()["saved_cover"], "/cover/x?v=own1")
        hub.record(dict(event="display", outcome="error", error="URLError"))  # then it is Shazam's cover, of Shazam's album
        self.assertEqual((hub.snapshot()["cover"], hub.snapshot()["saved_cover"]), ("https://art/2", None))
        hub.record(own | dict(track_id="2"))
        hub.record(recognition("new", "3", artist="Someone Else"))
        self.assertIsNone(hub.snapshot().get("saved_cover"))

    def test_a_new_song_has_no_cover_until_its_own_is_chosen(self):
        # Covers changing during a song are distracting.
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        hub.record(recognition("new", "1"))
        hub.record(dict(event="display", outcome="cover", track_id="1", album="Real Album", cover="https://caa/1"))
        hub.record(recognition("candidate", "2", artist="Someone Else"))
        hub.record(recognition("new", "2", artist="Someone Else"))
        self.assertIsNone(hub.snapshot()["cover"])
        self.assertEqual(hub.plays(1)[0]["cover"], "https://art/2")  # the history falls back on Shazam's
        hub.record(recognition("new", "1"))  # the first song again, its cover still up on the display
        hub.record(dict(event="display", outcome="kept", track_id="1", album="Real Album", cover="https://caa/1"))
        self.assertEqual(hub.snapshot()["cover"], "https://caa/1")
        self.assertNotIn("kept", [e["outcome"] for e in hub.log])

    def test_a_cover_reported_under_the_songs_other_track_id_shows(self):
        # Seen live: "Baby, It's Cold Outside" came as track 314450, then was confirmed as 10003261.
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        hub.record(recognition("candidate", "314450") | dict(isrc="USCA25900260"))
        hub.record(recognition("new", "10003261") | dict(isrc="USCA25900260"))
        self.assertIsNone(hub.snapshot()["cover"])
        cover = dict(event="display", outcome="cover", album="Real Album", cover="https://caa/1")
        hub.record(cover | dict(track_id="999", isrc=None))  # another song's cover is still ignored
        hub.record(cover | dict(track_id="998", isrc="OTHER"))
        self.assertIsNone(hub.snapshot()["cover"])
        hub.record(cover | dict(track_id="314450", isrc="USCA25900260"))
        self.assertEqual(hub.snapshot()["cover"], "https://caa/1")

    def test_a_cover_shown_before_the_id_changes_stays(self):
        hub = Hub(clock=lambda: self.t, covers_reported=True)
        hub.record(recognition("candidate", "1") | dict(isrc="X"))
        hub.record(dict(event="display", outcome="cover", track_id="1", isrc="X", album="Real Album", cover="https://caa/1"))
        hub.record(recognition("new", "2", artist="Someone Else") | dict(isrc="X"))
        self.assertEqual((hub.snapshot()["cover"], hub.snapshot()["track_id"]), ("https://caa/1", "2"))

    def test_shazams_cover_shows_at_once_when_nothing_picks_covers(self):
        self.hub.record(recognition("new", "1"))
        self.hub.record(recognition("new", "2"))
        self.assertEqual(self.hub.snapshot()["cover"], "https://art/2")

    def test_log_keeps_events_but_not_levels_and_counts_lookups(self):
        self.hub.record(dict(event="level", peak=10, rms=3.0, clipped=0, gaps=2))
        self.hub.record(recognition("candidate", "1"))
        self.hub.record(dict(event="recognition", outcome="quiet", rms=40))
        self.hub.record(dict(event="recognition", outcome="no_match"))
        self.assertEqual([e["event"] for e in self.hub.log], ["recognition"] * 3)
        self.assertEqual(self.hub.lookups()["last_hour"], 2)  # quiet clips are never sent
        self.assertEqual((self.hub.level["rms"], self.hub.network_gaps), (3.0, 2))
        self.t += 3601
        self.assertEqual(self.hub.lookups()["last_hour"], 0)

    def test_lookups_for_the_last_hour_and_day(self):
        start = self.t
        self.hub.record(recognition("candidate", "1"))
        self.hub.record(recognition("new", "1"))
        self.t += 7200  # two hours later
        self.hub.record(dict(event="recognition", outcome="no_match"))
        self.hub.record(dict(event="recognition", outcome="error", error="HTTP 429", retry_in=30))
        self.hub.record(dict(event="recognition", outcome="error", error="URLError", retry_in=60))
        self.hub.record(dict(event="recognition", outcome="quiet", rms=20))  # never sent
        counts = self.hub.lookups()
        self.assertEqual((counts["last_hour"], counts["last_day"]), (3, 5))
        self.assertEqual(counts["last_day_outcomes"],
                         dict(matched=2, no_match=1, errors=2, rate_limited=1, plays=1))
        self.assertEqual(counts["counting_since"], api_iso(start))  # restarted less than a day ago
        self.t += 23 * 3600  # 25 hours after the first two, which drop out; 23 hours after the rest
        counts = self.hub.lookups()
        self.assertEqual((counts["last_hour"], counts["last_day"]), (0, 3))
        self.assertEqual(counts["counting_since"], api_iso(self.t - 86400))

    def test_lookups_of_days_ago_are_not_kept(self):
        for _ in range(2000):  # nobody asks for the counts meanwhile
            self.t += 60
            self.hub.record(dict(event="recognition", outcome="no_match"))
        self.assertEqual(len(self.hub.minutes), 1440)
        self.assertEqual(self.hub.lookups()["last_day"], 1440)

    def test_record_never_raises(self):
        self.hub.record(dict(event="recognition", outcome="candidate"))  # no track fields at all
        self.hub.record(dict(event="display", outcome="cover"))
        self.hub.record({})

    def test_the_log_leaves_out_every_frame_of_a_groove(self):
        told = self.hub.subscribe()[0]
        self.hub.record(dict(event="runoff", outcome="heard", level=40, loud=[40.0] * 2000, sharp=[9.0] * 2000))
        for event in (self.hub.log[0], told.get_nowait()):
            self.assertEqual({k: v for k, v in event.items() if k not in ("id", "time")}, dict(event="runoff", outcome="heard", level=40))

    def test_a_bug_is_told_once(self):
        with mock.patch.object(self.hub, "publish", side_effect=KeyError("a secret")), mock.patch("sys.stderr", io.StringIO()) as told:
            for kind in ("gap", "gap", "mode"):
                self.hub.record(dict(event=kind))
            self.hub.record(None)
        self.assertEqual(told.getvalue().splitlines(), ["could not handle gap: KeyError", "could not handle mode: KeyError", "could not handle None: AttributeError"])


class Stored(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")
        self.start()

    def start(self):
        self.hub = Hub(clock=lambda: self.t, covers_reported=True, history=History(self.path))
        self.addCleanup(self.hub.history.close)

    def restart(self):
        self.hub.save_heard()
        self.hub.history.close()
        self.start()

    def play(self, track, **extra):
        self.hub.record(recognition("new", track, **extra))

    def cover(self, track, group, outcome="cover"):
        self.hub.record(dict(event="display", outcome=outcome, track_id=track, album="Real Album",
                             cover=f"https://caa/{group}", release_group=group))

    def test_plays_survive_a_restart(self):
        self.play("1")
        self.cover("1", "rg-1")
        self.t += 200
        self.hub.record(recognition("same", "1", offset=210.0))
        self.restart()
        self.t += 100
        self.play("2")
        second, first = self.hub.plays(10)
        self.assertEqual((first["title"], first["album"], first["cover"], first["release_group"]),
                         ("T1", "Real Album", "https://caa/rg-1", "rg-1"))
        self.assertEqual((first["started"], first["heard"]), (api_iso(1000), api_iso(1200)))
        self.assertEqual((second["title"], second["release_group"]), ("T2", None))
        self.assertEqual(self.hub.plays(10, before=second["id"]), [first])
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_the_next_song_says_which_album_the_cover_still_showing_is_of(self):
        self.play("1", artist="A")
        self.cover("1", "rg-1")
        for outcome in ("candidate", "new"):
            self.hub.record(recognition(outcome, "2", artist="A"))
            now = self.hub.snapshot()
            self.assertEqual((now["cover"], now.get("release_group"), now["cover_group"]), ("https://caa/rg-1", None, "rg-1"))
        self.assertIsNone(self.hub.plays(1)[0]["release_group"])  # not stored as this song's
        self.cover("2", "rg-2")
        now = self.hub.snapshot()
        self.assertEqual((now["cover"], now["release_group"], now.get("cover_group")), ("https://caa/rg-2", "rg-2", None))

    def test_a_removed_song_is_kept_and_can_come_back(self):
        for track in "123":
            self.play(track)
            self.t += 200
        history, two = self.hub.history, self.hub.plays(3)[1]["id"]
        self.assertTrue(history.remove(two))
        self.restart()
        shown = lambda **kw: [p["title"] for p in self.hub.history.plays(10, **kw)]
        self.assertEqual((shown(removed=False), shown()), (["T3", "T1"], ["T3", "T2", "T1"]))
        self.assertEqual([p["removed"] for p in self.hub.plays(10)], [False, True, False])
        self.assertTrue(self.hub.history.remove(two, removed=False))
        self.assertEqual(shown(removed=False), ["T3", "T2", "T1"])
        self.assertIs(self.hub.history.remove(99), False)

    def test_a_history_from_before_songs_could_be_removed(self):
        self.play("1")
        self.hub.history.run("ALTER TABLE plays DROP COLUMN removed")
        self.restart()
        self.play("2")
        self.assertEqual([p["removed"] for p in self.hub.plays(10)], [False, False])
        self.assertTrue(self.hub.history.remove(1))
        self.restart()  # the column is there now
        self.assertEqual([p["title"] for p in self.hub.history.plays(10, removed=False)], ["T2"])

    def test_a_song_going_on_after_a_restart_is_one_play(self):
        self.play("1", offset=10.0)
        self.cover("1", "rg-1")
        self.t += 60
        self.restart()
        self.play("1", offset=71.0)
        self.assertEqual([p["release_group"] for p in self.hub.plays(10)], ["rg-1"])
        self.t += 200
        self.play("1", offset=5.0)  # played again from the start
        self.assertEqual(len(self.hub.plays(10)), 2)

    def test_a_song_going_on_under_another_entry_after_a_restart_is_one_play(self):
        """Seen live: "Blue in Green", with a restart in the middle of it, was stored twice."""
        entry = lambda track, title, offset, artist="Miles Davis": self.hub.record(
            recognition("new", track, offset=offset, artist=artist) | dict(title=title, isrc="ISRC" + track))
        entry("1", "Blue in Green", 10.0)
        self.cover("1", "rg-1")
        self.t += 215
        self.restart()
        entry("2", "Blue In Green (Remastered)", 227.3)
        play, = self.hub.plays(10)
        self.assertEqual((play["title"], play["release_group"], play["heard"]), ("Blue in Green", "rg-1", api_iso(self.t)))
        self.t += 60
        self.restart()  # and once more
        entry("3", "Blue in Green", 285.0)
        self.assertEqual(len(self.hub.plays(10)), 1)
        self.t += 20
        entry("4", "Blue in Green", 5.0)  # another take of it, or the song again
        self.assertEqual(len(self.hub.plays(10)), 2)
        for title, artist in (("All Blues", "Miles Davis"), ("Blue in Green", "Bill Evans Trio")):
            self.t += 5
            entry("5" + title, title, 10.0, artist)  # began just then as well, but it is something else
        self.assertEqual([p["title"] for p in self.hub.plays(10)], ["Blue in Green", "All Blues", "Blue in Green", "Blue in Green"])

    def test_a_song_played_again_has_its_own_start(self):
        hub = self.hub
        hub.record(recognition("candidate", "1", offset=5.0))
        self.t += 5
        hub.record(recognition("new", "1", offset=10.0))
        self.t += 200
        hub.record(recognition("same", "1", offset=210.0))
        self.t += 60
        hub.record(recognition("new", "1", offset=40.0))
        again, first = hub.plays(10)
        self.assertEqual([first["started"], again["started"]], [api_iso(1000), api_iso(1225)])
        for seconds, offset, back in ((100, 55.0, 55), (264, 260.0, 0), (40, 38.0, 0)):  # in its last seconds nobody heard it start
            hub.record(dict(event="length", track_id="1", seconds=seconds))
            self.t += 36000
            hub.record(recognition("new", "1", offset=offset))
            self.assertEqual(hub.plays(1)[0]["started"], api_iso(self.t - back))

    def test_a_paused_song_is_one_play(self):
        self.play("1", offset=9.0)
        self.cover("1", "rg-1")
        self.t += 89
        self.play("1", offset=17.0)  # seen live
        self.t += 30
        self.hub.record(recognition("same", "1", offset=47.0))
        self.t += 600
        self.play("1", offset=50.0)  # paused again
        self.assertEqual([p["heard"] for p in self.hub.plays(10)], [api_iso(self.t)])
        self.t += 60
        self.play("1", offset=8.0)  # started over
        self.assertEqual(len(self.hub.plays(10)), 2)
        self.t += 2 * 3600
        self.play("1", offset=90.0)  # much later
        self.assertEqual(len(self.hub.plays(10)), 3)

    def test_an_album_found_late_is_stored(self):
        self.play("1")
        self.cover("1", None)
        self.cover("1", "rg-1", outcome="kept")
        self.assertEqual(self.hub.plays(1)[0]["release_group"], "rg-1")

    def test_a_candidates_album_is_stored_once_confirmed(self):
        self.hub.record(recognition("candidate", "1"))
        self.cover("1", "rg-1")
        self.assertEqual(self.hub.plays(10), [])
        self.play("1")
        self.assertEqual(self.hub.plays(1)[0]["release_group"], "rg-1")

    def test_a_storage_problem_does_not_stop_the_hub(self):
        errors = []
        history = History(self.path + "/missing/history.db", lambda **fields: errors.append(fields))
        self.assertEqual((errors[0]["outcome"], history.path), ("error", None))
        self.hub.history.close()
        self.play("1")
        self.assertEqual(self.hub.snapshot()["title"], "T1")
        with open(self.path, "wb") as f:
            f.write(b"not a database" * 100)
        self.assertIsNone(History(self.path, lambda **fields: None).path)

    def test_memory_keeps_only_recent_plays(self):
        hub = Hub(clock=lambda: self.t)
        for i in range(205):
            hub.record(recognition("new", str(i)))
        self.assertEqual((hub.history.count(), hub.plays(1)[0]["title"]), (200, "T204"))


class File(unittest.TestCase):
    def test_a_file_that_cannot_be_used_is_told_from_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "history.db")
            self.assertEqual((History().state, History(path).state), ("none", "ok"))
            with open(path, "wb") as file:
                file.write(b"junk" * 5000)
            found = History(path)
            found.add({"title": "One"})
            self.assertEqual((found.state, found.count()), ("broken", 1))  # it goes on in memory
            with open(path, "rb") as file:
                self.assertEqual(file.read(), b"junk" * 5000)  # and leaves the file alone

    def test_a_full_disk_shows_until_there_is_room(self):
        with tempfile.TemporaryDirectory() as folder:
            history = History(os.path.join(folder, "history.db"))
            history.db.execute("PRAGMA query_only=ON")
            history.add({"title": "One"})
            self.assertEqual(history.state, "broken")
            history.db.execute("PRAGMA query_only=OFF")
            history.add({"title": "Two"})
            self.assertEqual(history.state, "ok")


class Http(unittest.IsolatedAsyncioTestCase):
    async def start(self, **kw):
        self.receiver = kw.pop("receiver", FakeReceiver())
        self.events = []
        self.hub = Hub()
        self.api = Api(self.hub, self.receiver, lambda **e: self.events.append(e), fail_delay=0,
                       keepalive=0.2, info=dict(recognition="songrec", revision="abc"), **kw)
        self.server = await asyncio.start_server(self.api.handle, "127.0.0.1", 0, limit=8192)
        self.port = self.server.sockets[0].getsockname()[1]
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def request(self, method, path, token=None, origin=None, accept=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        auth = f"Authorization: Bearer {token}\r\n" if token else ""
        auth += f"Origin: {origin}\r\n" if origin else ""
        auth += f"Accept: {accept}\r\n" if accept else ""
        writer.write(f"{method} {path} HTTP/1.1\r\nHost: x\r\n{auth}Content-Length: 0\r\n\r\n".encode())
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        head, _, body = raw.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        headers = {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
        if headers.get("content-type", "").startswith("text/"):
            return int(lines[0].split()[1]), headers, body.decode()
        if headers.get("content-type", "").startswith("image/"):
            return int(lines[0].split()[1]), headers, body
        return int(lines[0].split()[1]), headers, json.loads(body) if body else None

    async def test_every_page_names_the_branch_under_development(self):
        await self.start()
        for branch in (None, "dev:<new>"):
            with mock.patch("backend.api.BRANCH", branch):
                for path in ("/watch", "/timeline", "/albums", "/settings", "/nowhere"):
                    self.assertEqual("dev:&lt;new&gt;</div>" in (await self.request("GET", path, accept="text/html"))[2], branch is not None, path)
                self.assertNotIn("dev:", (await self.request("GET", "/pages.js"))[2])

    async def test_read_endpoints(self):
        await self.start()
        status, headers, body = await self.request("GET", "/api/now")
        self.assertEqual((status, body), (200, {"playing": False, "listening": False, "probably": None, "stumped": False, "unreachable": False, "seasonal": False, "lockscreen": True,
                                                  "quiet": False, "spinning": None, "microphone": "unmuted", "muted_after": None, "pages": PAGES}))
        self.assertNotIn("access-control-allow-origin", headers)  # other sites' pages cannot read it by default
        self.hub.record(recognition("new", "1"))
        self.assertEqual((await self.request("GET", "/api/now"))[2]["title"], "T1")
        self.assertEqual(len((await self.request("GET", "/api/history?limit=5"))[2]["plays"]), 1)
        _, _, status_body = await self.request("GET", "/api/status")
        self.assertEqual((status_body["microphone"]["mode"], status_body["revision"], status_body["control"]),
                         ("unmuted", "abc", False))
        self.assertEqual((await self.request("GET", "/api/log?limit=0"))[2]["events"], [])
        log = (await self.request("GET", "/api/log?since=0&limit=1"))[2]["events"]
        self.assertEqual(log[0]["outcome"], "new")
        self.assertEqual((await self.request("GET", f"/api/log?since={log[0]['id']}"))[2]["events"], [])
        for ahead in (self.hub.next_id, 99999):  # an id from before the receiver restarted
            self.assertEqual((await self.request("GET", f"/api/log?since={ahead}"))[2]["events"], log)
        index = (await self.request("GET", "/"))[2]
        self.assertIn("/api/now", index["endpoints"])
        self.assertEqual(index["control"], [])
        self.assertEqual((await self.request("GET", "/api/nope"))[0], 404)
        # Someone who types the address gets a page, not the API.
        found = await self.request("GET", "/", accept="text/html,*/*")
        self.assertEqual((found[0], found[1]["location"]), (302, "/timeline"))
        lost = await self.request("GET", "/wach", accept="text/html")
        self.assertEqual((lost[0], "/watch" in lost[2]), (404, True))
        self.assertEqual((await self.request("GET", "/api/nope", accept="text/html"))[2], {"error": "not found"})

    async def test_the_pages_are_told_of_the_microphone(self):
        await self.start()
        shown = lambda: self.hub.snapshot(self.receiver.active is not None)["microphone"]
        self.receiver.mode = "hard_muted"
        self.assertEqual(shown(), "hard_muted")
        self.receiver.control = None
        self.assertEqual(shown(), None)  # sound without a control link: the synthetic sender
        self.receiver.active = None
        self.assertEqual(shown(), "offline")
        heard = self.hub.subscribe(False)[0]
        self.hub.record({"event": "control_disconnected"})
        self.assertEqual([heard.get_nowait()["event"] for _ in range(2)], ["control_disconnected", "now"])

    async def test_the_pages_are_told_when_the_microphone_stays_away(self):
        await self.start()
        self.hub.record(recognition("new", "1"))
        told = self.hub.subscribe(False)[0]

        def gone(there=None):
            self.receiver.active = there
            self.hub.record({"event": "connected" if there else "disconnected"})
        playing = lambda: [e["playing"] for e in (told.get_nowait() for _ in range(told.qsize())) if e["event"] == "now"]
        with mock.patch("backend.hub.GONE", .1):
            gone()
            self.hub.record(dict(event="display", outcome="cover", track_id="1", cover="https://caa/1"))
            self.hub.record({"event": "control_disconnected"})
            self.hub.record({"event": "control_connected"})  # often back before the sound is
            self.assertEqual(playing(), [])  # a short dropout: nobody has to know
            gone(object())
            await asyncio.sleep(.2)
            self.assertEqual(playing(), [True])
            gone()
            await asyncio.sleep(.2)
            self.assertEqual(playing(), [False])
            self.assertFalse((await self.request("GET", "/api/now"))[2]["playing"])
            self.receiver.control = None
            self.hub.record({"event": "control_disconnected"})  # it has no power, say
            self.assertEqual(playing(), [False])

    async def test_watch_page_reads_the_api_from_its_own_origin(self):
        await self.start()
        status, headers, body = await self.request("GET", "/watch")
        self.assertEqual(status, 200)
        self.assertIn('new EventSource("/page/events")', body)
        self.assertIn('href="/timeline"', body)
        self.assertRegex(body, 'href="/settings"[^>]* hidden>')  # until the page knows someone signed in
        self.assertIn("connect-src 'self'", headers["content-security-policy"])
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertEqual((await self.request("POST", "/watch"))[0], 405)
        self.assertIn('src="/discs.js"', body)
        self.assertNotIn('id="lock"', body)  # the lock screen's switch is in the settings
        for script in ("/season.js", "/lockscreen.js", "/fresh.js", "/labels.js"):
            self.assertIn(f'src="{script}"', body)
            self.assertEqual((await self.request("GET", script))[0], 200)
        self.assertEqual((await self.request("GET", "/icon-muted.png"))[1]["content-type"], "image/png")
        status, headers, body = await self.request("GET", "/discs.js")
        self.assertEqual((status, headers["content-type"]), (200, "text/javascript; charset=utf-8"))

    async def test_open_pages_can_tell_that_the_receiver_has_other_ones(self):
        await self.start()
        self.assertRegex((await self.request("GET", "/api/now"))[2]["pages"], "^[0-9a-f]{12}$")
        for page in ("/watch", "/timeline", "/albums", "/settings"):
            body = (await self.request("GET", page))[2]
            self.assertIn('src="/fresh.js"', body)
            self.assertIn('src="/lockscreen.js"', body)  # the app has the song on the lock screen whatever page is open
            self.assertEqual("lockscreen.follow();" in body, page != "/watch")

    async def test_what_an_alert_is_about(self):
        await self.start()
        self.assertEqual((await self.request("GET", "/page/alert"))[0], 404)  # none are sent
        self.api.push, self.hub.spinning = SimpleNamespace(about=lambda: False), lambda: 10
        self.assertEqual((await self.request("GET", "/page/alert"))[2], {"test": False, "minutes": 10})
        self.assertEqual((await self.request("GET", "/sw.js"))[1]["content-type"], "text/javascript; charset=utf-8")

    async def test_the_pages_can_be_installed_as_an_app(self):
        await self.start()
        self.assertEqual((await self.request("GET", "/", accept="text/html"))[0], 302)
        status, headers, app = await self.request("GET", "/app.webmanifest")
        self.assertEqual((status, headers["content-type"], app["display"]), (200, "application/manifest+json", "standalone"))
        self.assertEqual((app["start_url"], app["id"]), ("/watch", "/"))  # the id stays, or phones take it for another app
        for icon in app["icons"]:
            status, headers, body = await self.request("GET", icon["src"])
            self.assertEqual((status, headers["content-type"]), (200, icon["type"]))
            size = "x".join(str(int.from_bytes(body[at:at + 4], "big")) for at in (16, 20))  # from the PNG's header
            self.assertEqual(size, icon["sizes"])
        for page in (app["start_url"], "/settings"):
            status, headers, body = await self.request("GET", page)
            self.assertIn('rel="manifest" href="/app.webmanifest"', body)
            self.assertIn('rel="icon" href="/icon.svg"', body)
            self.assertIn("manifest-src 'self'", headers["content-security-policy"])
            self.assertEqual("api.github.com" in headers["content-security-policy"], page == "/settings")  # for the newest version
        self.assertEqual((await self.request("GET", "/icon.svg"))[0], 200)

    async def test_cross_site_reads_are_opt_in(self):
        await self.start(cors=["http://pi.local:3000"])
        _, headers, _ = await self.request("GET", "/api/now", origin="http://pi.local:3000")
        self.assertEqual(headers["access-control-allow-origin"], "http://pi.local:3000")
        _, headers, _ = await self.request("GET", "/api/now", origin="http://evil.example")
        self.assertNotIn("access-control-allow-origin", headers)
        status, headers, _ = await self.request("OPTIONS", "/api/now", origin="http://evil.example")
        self.assertEqual(status, 204)
        self.assertNotIn("access-control-allow-origin", headers)
        await self.stop()
        await self.start(cors=["*"], control_token=TOKEN)
        _, headers, _ = await self.request("GET", "/api/status", origin="http://anything.example")
        self.assertEqual(headers["access-control-allow-origin"], "*")
        # Control never allows cross-site browsers, whatever the setting.
        _, headers, _ = await self.request("POST", "/api/mute", TOKEN, origin="http://anything.example")
        self.assertNotIn("access-control-allow-origin", headers)

    async def test_read_side_changes_nothing_and_control_is_off_by_default(self):
        await self.start()
        self.assertEqual((await self.request("POST", "/api/now"))[0], 405)
        self.assertEqual((await self.request("DELETE", "/api/history"))[0], 405)
        for path in ("/api/mute", "/api/unmute"):
            self.assertEqual((await self.request("POST", path, TOKEN))[0], 404)
        self.assertEqual(self.receiver.commands, [])

    async def test_control_needs_the_token_and_post(self):
        await self.start(control_token=TOKEN)
        self.assertEqual((await self.request("GET", "/api/mute", TOKEN))[0], 405)
        status, headers, _ = await self.request("POST", "/api/mute")
        self.assertEqual(status, 401)
        self.assertNotIn("access-control-allow-origin", headers)  # browsers refuse cross-site control
        self.assertEqual((await self.request("POST", "/api/mute", "nope"))[0], 401)
        self.assertEqual((await self.request("POST", "/api/mute", "r" * 20))[0], 401)
        self.assertEqual(self.receiver.commands, [])
        status, headers, body = await self.request("POST", "/api/mute", TOKEN)
        self.assertEqual((status, body["mode"]), (200, "muted"))
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertEqual(self.receiver.commands, ["mute"])
        logged = [e for e in self.events if e["event"] == "api_command"]
        self.assertEqual([(e["ok"], e.get("error")) for e in logged], [(False, "unauthorized")] * 2 + [(True, None)])
        self.assertNotIn(TOKEN, json.dumps(self.events))

    async def test_hard_mute_wins_over_the_api(self):
        await self.start(control_token=TOKEN, receiver=FakeReceiver("hard_muted"))
        status, _, body = await self.request("POST", "/api/unmute", TOKEN)
        self.assertEqual((status, body["error"], body["mode"]), (409, "hard_muted", "hard_muted"))
        self.assertIn("button", body["hint"])

    async def test_guessing_is_cut_off(self):
        await self.start(control_token=TOKEN)
        for _ in range(5):
            self.assertEqual((await self.request("POST", "/api/unmute", "guess"))[0], 401)
        self.assertEqual((await self.request("POST", "/api/unmute", TOKEN))[0], 429)
        now = self.api.clock()  # and tries from many other addresses do not end the wait
        self.api.failures.update({(f"192.0.2.{n}", True): (1, now) for n in range(300)})
        with mock.patch.object(self.api, "send", mock.AsyncMock()):
            await self.api.refuse(SimpleNamespace(names={"pi"}, client="198.51.100.1", writer=None), "unmute", "no")
        self.assertLess(len(self.api.failures), 260)
        self.assertEqual((await self.request("POST", "/api/unmute", TOKEN))[0], 429)
        self.assertEqual(self.receiver.commands, [])

    async def test_bad_requests(self):
        await self.start()
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(b"GET /api/now HTTP/1.1\r\n" + b"X: " + b"a" * 9000 + b"\r\n\r\n")
        await writer.drain()
        self.assertTrue((await asyncio.wait_for(reader.read(), 5)).startswith(b"HTTP/1.1 400"))
        writer.close()

    async def test_idle_preconnect_gets_no_answer(self):
        # Chrome opens a connection before the user presses Enter. Answering an idle one with an error made
        # the first page load show "bad request": it must be closed without a word.
        await self.start(idle_timeout=0.2)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.assertEqual(await asyncio.wait_for(reader.read(), 5), b"")
        writer.close()
        self.assertEqual((await self.request("GET", "/api/status"))[0], 200)  # still serving

    async def test_live_events(self):
        await self.start()
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(b"GET /api/events HTTP/1.1\r\n\r\n")
        await writer.drain()

        async def next_event():
            while True:
                block = await asyncio.wait_for(reader.readuntil(b"\n\n"), 5)
                data = [l for l in block.decode().split("\n") if l.startswith("data: ")]
                if data:
                    return json.loads(data[0][6:])

        self.assertEqual((await next_event())["playing"], False)  # the current state first
        self.hub.record(dict(event="level", peak=1, rms=1, clipped=0, gaps=0))  # not asked for
        self.hub.record(recognition("candidate", "1"))
        event = await next_event()
        self.assertEqual((event["event"], event["outcome"]), ("recognition", "candidate"))
        event = await next_event()
        self.assertEqual((event["event"], event["title"]), ("now", "T1"))
        self.assertEqual(len(self.hub.subscribers), 1)
        writer.close()

    async def test_a_page_that_was_left_frees_its_place_at_once(self):
        # Seen live: going back and forth between the timeline and the settings used up all places until the next
        # keepalive, and the next page got a 503.
        await self.start()
        self.api.keepalive = 60
        for _ in range(3 * self.hub.max_subscribers):
            reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
            writer.write(b"GET /api/events HTTP/1.1\r\n\r\n")
            self.assertIn(b"200 OK", await asyncio.wait_for(reader.readline(), 5))
            writer.close()
            for _ in range(50):
                if not self.hub.subscribers:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(self.hub.subscribers, set())

    async def test_a_listener_that_reads_nothing_is_cut_off(self):
        await self.start()
        before = asyncio.all_tasks()
        with mock.patch("backend.api.STUCK", .3):
            client = socket.create_connection(("127.0.0.1", self.port))
            self.addCleanup(client.close)
            client.sendall(b"GET /api/events HTTP/1.1\r\n\r\n")
            while not self.hub.subscribers:
                await asyncio.sleep(.01)
            (queue, _), = self.hub.subscribers
            while self.hub.subscribers:  # until its place is free, as what waits for it is too much
                self.hub.publish(self.hub.stamp({"event": "gap", "text": "x" * 20_000}))
                await asyncio.sleep(0)
            for _ in range(200):
                if asyncio.all_tasks() <= before:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(asyncio.all_tasks() - before, set())

    async def test_a_slow_listener_is_not(self):
        await self.start()
        with mock.patch("backend.api.STUCK", .3):
            reader, writer = await asyncio.open_connection("127.0.0.1", self.port, limit=4096)
            writer.write(b"GET /api/events HTTP/1.1\r\n\r\n")
            await reader.readuntil(b"event: now")
            for _ in range(100):
                self.hub.publish(self.hub.stamp({"event": "gap", "text": "x" * 20_000}))
                await asyncio.sleep(.001)
            got = 0
            while got < 2_000_000:
                got += len(await asyncio.wait_for(reader.read(65536), 2))
                await asyncio.sleep(.02)
            self.assertEqual(len(self.hub.subscribers), 1)
            writer.close()


class Setup(unittest.TestCase):
    def test_control_token_is_created_once_and_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "control-token")
            first = load_control_token(path)
            self.assertGreaterEqual(len(first), 40)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(load_control_token(path), first)

    def test_bind(self):
        self.assertEqual(parse_bind("8080"), ("0.0.0.0", 8080))
        self.assertEqual(parse_bind("127.0.0.1:9000"), ("127.0.0.1", 9000))


if __name__ == "__main__":
    unittest.main()
