import asyncio
import io
import json
import os
import threading
import unittest
import urllib.error
from unittest import mock

from backend import display, recognition
from backend.albums import PUBLIC, Album
from backend.api import Hub
from backend.display import PREFIX, Covers, Tuneshine
from backend.recognition import Match, Recognizer


def track(title, album="Now He Sings, Now He Sobs", isrc=None, artwork="https://art.invalid/a.jpg",
          artist="Chick Corea"):
    return Match(provider="songrec", track_id=title, title=title, artist=artist, album=album, isrc=isrc,
                 artwork=artwork)


class FakeDevice:
    """Answers like the Tuneshine API: GET /state, POST and DELETE /image."""

    def __init__(self):
        self.local = None
        self.calls = []
        self.fail = None

    def __call__(self, request, timeout):
        body = json.loads(request.data) if request.data else None
        path = request.full_url.split("192.0.2.9", 1)[1]
        self.calls.append((request.get_method(), path, body))
        if self.fail:
            raise self.fail
        if request.get_method() == "GET":
            return io.BytesIO(json.dumps({"localMetadata": self.local}).encode())
        if request.get_method() == "POST":
            self.local = {k: v for k, v in body.items() if k != "expiresIn"}
        else:
            self.local = None
        return io.BytesIO(b'{"status":"ok"}')

    def posts(self):
        return [body for method, _, body in self.calls if method == "POST"]


class FakeAlbums:
    def __init__(self, album):
        self.album = album

    def expected(self, match):
        return None

    def resolve(self, match, current, previous, alone=True, quiet=None):
        if isinstance(self.album, Exception):
            raise self.album
        return self.album


class WithoutTuneshine(unittest.TestCase):
    """The now-playing page gets the corrected album and cover with no display attached."""

    def show(self, albums):
        hub = Hub(clock=lambda: 1000.0, covers_reported=True)
        covers = Covers(lambda **e: hub.record(e), FakeAlbums(albums))
        song = track("Matrix", album="Some Compilation", isrc="USBN1")
        hub.record(dict(event="recognition", outcome="new", track_id=song.track_id, title=song.title,
                        artist=song.artist, album=song.album, artwork=song.artwork, offset=5.0))
        covers.apply(song)
        now = hub.snapshot()
        return now["album"], now["cover"]

    def test_musicbrainz_album_reaches_the_page(self):
        album = Album("g1", "Now He Sings, Now He Sobs", "Chick Corea", art="https://art.invalid/real.jpg",
                      reason="original album")
        self.assertEqual(self.show(album), ("Now He Sings, Now He Sobs", "https://art.invalid/real.jpg"))

    def test_shazams_album_stays_when_musicbrainz_is_down(self):
        self.assertEqual(self.show(urllib.error.URLError("down")), ("Some Compilation", "https://art.invalid/a.jpg"))


class SlowAlbums:
    """A MusicBrainz that answers each song when told to."""

    def __init__(self, answers):
        self.answers = answers  # title -> Album, None or an exception
        self.gates = {title: threading.Event() for title in answers}
        self.next = {}  # title -> the album it is expected on

    def expected(self, match):
        return self.next.get(match.title)

    def resolve(self, match, current, previous, alone=True, quiet=None):
        self.gates[match.title].wait(5)
        answer = self.answers[match.title]
        if isinstance(answer, Exception):
            raise answer
        return answer


class SlowMusicBrainz(unittest.IsolatedAsyncioTestCase):
    """Seen live: public MusicBrainz took 55 s for one song; the cover must not wait for it."""
    REAL = Album("g1", "Now He Sings, Now He Sobs", "Chick Corea", art="https://art.invalid/real.jpg", reason="r")

    def setUp(self):
        self.device = FakeDevice()
        wait = mock.patch.object(display, "COVER_WAIT", 0.02)
        wait.start()
        self.addCleanup(wait.stop)

    def make(self, **answers):
        self.events = []
        self.albums = SlowAlbums(answers)
        self.addCleanup(lambda: [g.set() for g in self.albums.gates.values()])
        return Tuneshine("http://192.0.2.9/", lambda **e: self.events.append(e), urlopen=self.device,
                         albums=self.albums)

    def covers(self):
        return [(b["trackName"], b["imageUrl"], b["albumName"]) for b in self.device.posts()]

    async def until(self, count):
        for _ in range(300):
            if len(self.device.posts()) >= count:
                return
            await asyncio.sleep(0.01)
        self.fail(f"only {self.covers()}")

    async def test_a_late_album_waits_for_the_next_song(self):
        t = self.make(Matrix=self.REAL, Steps=self.REAL)
        t.play(track("Matrix", album="Compilation"))
        await self.until(1)
        self.albums.gates["Matrix"].set()
        self.albums.gates["Steps"].set()
        await t.task
        t.play(track("Matrix", album="Compilation"))
        await t.task
        self.assertEqual({c for c in self.covers()}, {("Matrix", "https://art.invalid/a.jpg", "Compilation")})
        t.play(track("Steps", album="Compilation"))
        await t.task
        self.assertEqual(self.covers()[-1], ("Steps", "https://art.invalid/real.jpg", "Now He Sings, Now He Sobs"))

    async def test_a_held_cover_is_corrected_once_when_the_song_is_on_another_album(self):
        other = Album("g2", "Other Album", "Chick Corea", art="https://art.invalid/other.jpg", reason="r")
        t = self.make(Matrix=self.REAL, Spain=other)
        self.albums.gates["Matrix"].set()
        t.play(track("Matrix"))
        await t.task
        t.play(track("Spain"))
        await self.until(2)
        self.albums.gates["Spain"].set()
        await t.task
        self.assertEqual([url[20:] for _, url, _ in self.covers()], ["real.jpg", "real.jpg", "other.jpg"])

    async def test_an_album_run_keeps_its_cover_while_waiting(self):
        t = self.make(Matrix=self.REAL, Steps=self.REAL)
        self.albums.gates["Matrix"].set()
        t.play(track("Matrix"))
        await t.task
        t.play(track("Steps", album="Compilation", artwork="https://art.invalid/other.jpg"))
        await self.until(2)
        self.albums.gates["Steps"].set()
        await t.task
        self.assertEqual({url for _, url, _ in self.covers()}, {"https://art.invalid/real.jpg"})

    async def test_a_newer_song_does_not_wait_for_the_last_lookup(self):
        t = self.make(Matrix=self.REAL, Carolyn=None)
        t.play(track("Matrix"))
        await self.until(1)
        self.albums.gates["Carolyn"].set()
        t.play(track("Carolyn", album="No Room for Squares", artist="Hank Mobley", artwork="https://art.invalid/b.jpg"))
        await t.task  # Matrix's lookup never finished
        self.assertEqual(self.covers()[-1][:2], ("Carolyn", "https://art.invalid/b.jpg"))

    async def test_the_expected_song_has_its_cover_before_any_lookup(self):
        t = self.make(Steps=None)
        self.albums.next["Steps"] = self.REAL
        with mock.patch.object(display, "COVER_WAIT", 5):
            t.play(track("Steps", album="Single"))
            await self.until(1)  # Steps's lookup has not answered
            self.assertEqual(self.covers(), [("Steps", "https://art.invalid/real.jpg", "Now He Sings, Now He Sobs")])
            self.albums.gates["Steps"].set()
            await t.task
        self.assertEqual({url for _, url, _ in self.covers()}, {"https://art.invalid/real.jpg"})  # whatever it says then

    async def test_an_album_found_late_serves_the_next_song_even_before_its_lookup(self):
        t = self.make(Matrix=self.REAL, Steps=self.REAL)
        t.play(track("Matrix", album="Single"))
        await self.until(1)
        self.albums.gates["Matrix"].set()
        await t.task
        t.play(track("Steps", album="Single"))
        await self.until(3)
        self.assertEqual(self.covers()[-1], ("Steps", "https://art.invalid/real.jpg", "Now He Sings, Now He Sobs"))
        shown = [e for e in self.events if e["event"] == "display"][-1]
        self.assertEqual((shown["outcome"], shown["release_group"]), ("cover", "g1"))
        self.albums.gates["Steps"].set()
        await t.task
        self.assertEqual([url[20:] for _, url, _ in self.covers()], ["a.jpg", "a.jpg", "real.jpg", "real.jpg"])

    async def test_a_stray_answer_between_two_songs_never_shows_its_cover(self):
        """Seen live: two of them held up "What a Wonderful World", which then took its single's cover."""
        t = self.make(Matrix=self.REAL, Intro=None, Steps=self.REAL)
        self.albums.gates["Matrix"].set()
        t.play(track("Matrix"))
        await t.task
        with mock.patch.object(display, "COVER_WAIT", 1):
            t.play(track("Intro", album=None, artist="J. Lynn", artwork="https://art.invalid/stray.jpg"))
            await asyncio.sleep(0.05)
            t.play(track("Steps", album="Single", artwork="https://art.invalid/single.jpg"))
            await self.until(2)  # nothing known yet: the album's cover stays
            self.albums.gates["Steps"].set()
            await t.task
        self.assertEqual({url for _, url, _ in self.covers()}, {"https://art.invalid/real.jpg"})
        self.assertNotIn("Intro", [name for name, _, _ in self.covers()])

    @mock.patch.object(display, "COVER_WAIT", 5)  # every lookup answers at once here; on a busy computer 0.02 s can be too short
    async def test_a_song_keeps_its_cover_whatever_later_lookups_say(self):
        for first, kept in ((urllib.error.URLError("busy"), "https://art.invalid/a.jpg"),
                            (self.REAL, "https://art.invalid/real.jpg")):
            self.device = FakeDevice()
            t = self.make(Matrix=first)
            self.albums.gates["Matrix"].set()
            for answer in (first, self.REAL, urllib.error.URLError("busy")):
                self.albums.answers["Matrix"] = answer
                t.play(track("Matrix", album="Compilation"))
                await t.task
            self.assertEqual([url for _, url, _ in self.covers()], [kept] * 3)


class Defaults(unittest.TestCase):
    def display(self, **env):
        with mock.patch.dict(os.environ, env, clear=True):
            return display.from_env(lambda **e: None)

    def test_public_musicbrainz_is_on_without_any_settings(self):
        covers = self.display()
        self.assertEqual((covers.name, covers.albums.base, covers.albums.interval), ("off", PUBLIC, 1.0))

    def test_albums_can_be_turned_off_or_come_from_a_mirror(self):
        songs = self.display(GROOVESIGNAL_MODE="songs", GROOVESIGNAL_TUNESHINE="http://192.0.2.9")
        self.assertEqual((songs.name, songs.albums, songs.length(track("Matrix"))), ("tuneshine", None, None))
        mirror = self.display(GROOVESIGNAL_MUSICBRAINZ="http://mirror.invalid/ws/2").albums
        self.assertEqual((mirror.base, mirror.interval), ("http://mirror.invalid/ws/2", 0.0))
        for wrong in (dict(GROOVESIGNAL_MODE="fast"), dict(GROOVESIGNAL_MUSICBRAINZ="ftp://mirror"), dict(GROOVESIGNAL_TUNESHINE_HOLD="soon")):
            with self.assertRaises(SystemExit):
                self.display(**wrong)

    def test_recognition_is_on_unless_turned_off(self):
        for value, on in ((None, True), ("songrec", True), ("off", False)):
            with mock.patch.dict(os.environ, {"GROOVESIGNAL_RECOGNITION": value} if value else {}, clear=True):
                self.assertEqual(recognition.from_env(lambda **e: None) is not None, on)
        with mock.patch.dict(os.environ, {"GROOVESIGNAL_RECOGNITION": "other"}), self.assertRaises(SystemExit):
            recognition.from_env(lambda **e: None)


class Display(unittest.TestCase):
    def setUp(self):
        self.device = FakeDevice()
        self.events = []
        self.tuneshine = Tuneshine("http://192.0.2.9/", lambda **e: self.events.append(e), urlopen=self.device)

    def outcomes(self):
        return [e["outcome"] for e in self.events]

    def test_cover_then_refresh_with_self_clear_timer(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        first, second = self.device.posts()
        self.assertEqual((first["imageUrl"], first["trackName"], first["expiresIn"], first["itemId"]),
                         ("https://art.invalid/a.jpg", "Matrix", 90, PREFIX + "isrc:USBN1"))
        self.assertEqual(second, first)  # each match re-arms the device's 90 s timer
        self.assertEqual(self.outcomes(), ["cover", "kept"])

    def test_same_album_keeps_cover_and_updates_track(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.apply(track("Steps", isrc="USBN2", artwork="https://art.invalid/other-edition.jpg"))
        second = self.device.posts()[1]
        self.assertEqual((second["imageUrl"], second["trackName"]), ("https://art.invalid/a.jpg", "Steps"))
        self.assertEqual(self.outcomes(), ["cover", "track"])

    def test_new_album_changes_cover(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.apply(track("Carolyn", album="No Room for Squares", artist="Hank Mobley", isrc="X",
                                   artwork="https://art.invalid/b.jpg"))
        self.assertEqual(self.device.posts()[1]["imageUrl"], "https://art.invalid/b.jpg")
        self.assertEqual(self.outcomes(), ["cover", "cover"])

    def test_new_song_without_cover_clears_ours(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.apply(track("Unknown", album="Other", artwork=None))
        self.assertEqual(self.device.calls[-1], ("DELETE", "/image", {"preserveImage": False}))
        self.assertIsNone(self.device.local)
        self.assertEqual(self.outcomes(), ["cover", "no_cover"])

    def test_bare_answer_from_the_same_artist_keeps_the_cover(self):
        # Seen live: Shazam answered "Santa Claus Is Coming To Town" with no album and no art, mid-record.
        self.tuneshine.apply(track("Snowfall", album="Snowfall", artist="Tony Bennett", isrc="US1"))
        self.tuneshine.apply(track("Santa Claus Is Coming To Town", album=None, artist="Tony Bennett", artwork=None))
        second = self.device.posts()[1]
        self.assertEqual((second["imageUrl"], second["albumName"], second["trackName"]),
                         ("https://art.invalid/a.jpg", "Snowfall", "Santa Claus Is Coming To Town"))
        self.assertEqual(self.outcomes(), ["cover", "track"])
        # The proper answer for the same record still keeps the cover.
        self.tuneshine.apply(track("Santa Claus Is Comin' To Town", album="Snowfall", artist="Tony Bennett"))
        self.assertEqual(self.outcomes(), ["cover", "track", "track"])

    def test_bare_answer_from_another_artist_clears_ours(self):
        self.tuneshine.apply(track("Snowfall", album="Snowfall", artist="Tony Bennett", isrc="US1"))
        self.tuneshine.apply(track("Carol", album=None, artist="Someone Else", artwork=None))
        self.assertIsNone(self.device.local)
        self.assertEqual(self.outcomes(), ["cover", "no_cover"])

    def test_leaves_another_senders_image_alone(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.device.local = {"itemId": "spotify:123"}
        for _ in range(3):  # not only once
            self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.apply(track("Carol", album="Other", artist="Someone Else", artwork=None))
        self.tuneshine.apply(track("Steps", isrc="USBN2"))
        self.tuneshine.release()
        self.assertEqual(len(self.device.posts()), 1)
        self.assertNotIn("DELETE", [m for m, _, _ in self.device.calls])
        self.assertEqual(self.device.local, {"itemId": "spotify:123"})
        # The pages go on with their covers, and the log says it once.
        self.assertEqual(self.outcomes(), ["cover", "kept", "yielded", "kept", "kept", "no_cover", "cover"])
        self.device.local = None  # it is free again
        self.tuneshine.apply(track("Steps", isrc="USBN2"))
        self.assertEqual(self.device.local["trackName"], "Steps")

    def test_another_senders_image_is_safe_from_the_first_song_too(self):
        self.device.local = {"itemId": "spotify:123"}
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.assertEqual((self.device.posts(), self.outcomes()), ([], ["cover", "yielded"]))

    def test_failure_is_reported_and_retried(self):
        self.device.fail = urllib.error.URLError("unreachable")
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.device.fail = None
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.assertEqual(self.outcomes(), ["cover", "error", "kept"])  # the pages don't wait for it
        self.assertEqual(self.events[1]["error"], "URLError")
        self.assertEqual(self.device.local["trackName"], "Matrix")

    def test_a_tuneshine_that_is_off_does_not_change_the_album_or_cover(self):
        album = Album("g1", "Now He Sings, Now He Sobs", "Chick Corea", art="https://art.invalid/real.jpg", reason="r")
        self.device.fail = urllib.error.URLError("off")
        self.tuneshine.show(track("Matrix", album="Single"), waiting=True)
        self.tuneshine.show(track("Matrix", album="Single"), album)  # found too late for this song
        self.tuneshine.show(track("Steps", album="Single"), waiting=True)
        self.assertIs(self.tuneshine.album, album)
        self.assertEqual([e["cover"][20:] for e in self.events if e.get("cover")], ["a.jpg", "a.jpg", "real.jpg"])

    def test_release_clears_only_our_cover(self):
        self.tuneshine.apply(track("Matrix", isrc="USBN1"))
        self.tuneshine.release()
        self.assertEqual(self.device.calls[-1][0], "DELETE")
        self.assertEqual(self.outcomes(), ["cover", "released"])
        calls = len(self.device.calls)
        self.tuneshine.release()  # nothing on screen: only a state read
        self.assertEqual([m for m, _, _ in self.device.calls[calls:]], ["GET"])


class Wiring(unittest.IsolatedAsyncioTestCase):
    async def test_plays_reach_the_display_newest_first(self):
        seen = []

        class Listener:
            def play(self, match):
                seen.append(match.title)

        recognizer = Recognizer(None, lambda **e: None, listeners=[Listener()])
        recognizer.handle(track("Matrix", isrc="A"))
        recognizer.handle(None)
        recognizer.handle(track("Matrix", isrc="A"))
        self.assertEqual(seen, ["Matrix", "Matrix"])  # new and continuing plays, not misses

        device = FakeDevice()
        tuneshine = Tuneshine("http://192.0.2.9", lambda **e: None, urlopen=device)
        tuneshine.play(track("First", album="One", isrc="1"))
        tuneshine.play(track("Second", album="Two", isrc="2", artwork="https://art.invalid/two.jpg"))
        tuneshine.play(track("Third", album="Three", isrc="3", artwork="https://art.invalid/three.jpg"))
        await tuneshine.task
        # All three arrived before the worker ran: only the newest reaches the device.
        self.assertEqual([p["trackName"] for p in device.posts()], ["Third"])


if __name__ == "__main__":
    unittest.main()
