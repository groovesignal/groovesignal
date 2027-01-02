import asyncio
import calendar
import dataclasses
import io
import json
import os
import sqlite3
import stat
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
from email.message import Message
from unittest import mock

from backend import regroup, saved
from backend.albums import Album, MusicBrainz, titles
from backend.api import AGAIN, Api, Hub
from backend.cache import Cache
from backend.display import Covers, Tuneshine
from backend.history import History
from tests import test_albums
from tests.test_albums import CoverDevice, FakeMusicBrainz, Response, song
from tests.test_sides import YESSONGS, release

NOW, OK, HITS = (f"{n}0000000-0000-0000-0000-000000000000" for n in "abc")
EDITION = "d0000000-0000-0000-0000-000000000000"
GROUPS = {
    NOW: dict(title="NOW", artist="Various Artists", date="1998", types=("Album", ["Compilation"]),
              tracks=["Together Again", "The Way", "Flagpole Sitta", "Karma Police", "Fly Away"],
              by={"Together Again": "Janet", "The Way": "Fastball", "Flagpole Sitta": "Harvey Danger",
                  "Karma Police": "Radiohead", "Fly Away": "Lenny Kravitz"}),
    OK: dict(title="OK Computer", artist="Radiohead", date="1997", types=("Album", []),
             tracks=["Airbag", "Paranoid Android", "Karma Police", "Fitter Happier"]),
    HITS: dict(title="Radiohead: The Best Of", artist="Radiohead", date="2008", types=("Album", ["Compilation"]),
               tracks=["Paranoid Android", "Creep", "Karma Police"]),
}
TOKEN = "t" * 32
JPEG = b"\xff\xd8 a cover"


class Image(Response):
    def __init__(self, body, url, kind):
        super().__init__(body, url)
        self.headers = Message()
        self.headers["Content-Type"] = kind


class Saved(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")
        self.history = History(self.path)
        self.addCleanup(self.history.close)
        patch = mock.patch.dict(test_albums.GROUPS, GROUPS)
        patch.start()
        self.addCleanup(patch.stop)
        self.images = []
        self.start()

    def start(self, online=True):
        """A receiver, as after a restart; offline, every lookup fails."""
        self.fake = FakeMusicBrainz()
        self.saved = saved.SavedAlbums(self.path, urlopen=self.image)
        self.mb = MusicBrainz("http://mirror.invalid/ws/2", saved=self.saved,
                              urlopen=self.fake if online else mock.Mock(side_effect=urllib.error.URLError("offline")))
        self.current = self.previous = None

    def image(self, request, timeout):
        self.images.append(request.full_url)
        return Image(JPEG, request.full_url, "image/jpeg")

    def test_an_album_known_without_its_date_is_saved_with_it(self):
        self.mb.groups[OK] = Album(OK, "OK Computer", "Radiohead")  # as after a restart, or when it was told by its order
        self.saved.save(self.mb, OK)
        self.assertEqual(self.saved.released(OK), "1997")

    def test_an_album_that_played_is_saved_while_musicbrainz_is_busy(self):
        # Seen live: Search for the New Land was playing with its track list on the timeline, and could not be saved.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mb.cache = Cache(os.path.join(folder.name, "cache.db"))
        self.addCleanup(self.mb.cache.close)

        def busy(request, timeout):  # the covers come from elsewhere
            if "mirror" in request.full_url:
                raise urllib.error.URLError("busy")
            return Response(b"", "https://ia.invalid/front-250.jpg")
        self.mb.editions(self.mb.group(OK))  # as for the timeline
        for restarted in (False, True):
            if restarted:
                self.saved.forget(OK)
                self.mb = MusicBrainz("http://mirror.invalid/ws/2", saved=self.saved, cache=self.mb.cache)
            self.mb.urlopen = busy
            album = self.saved.save(self.mb, OK)
            self.assertEqual((album.title, [t[0] for t in album.listing[0]], self.saved.released(OK)), ("OK Computer", GROUPS[OK]["tracks"], "1997"))
        self.assertRaises(OSError, self.saved.save, self.mb, HITS)  # never looked at

    def test_an_album_is_saved_without_its_date_when_that_is_all_that_is_missing(self):
        self.mb.groups[OK] = Album(OK, "OK Computer", "Radiohead")
        with mock.patch.object(self.mb, "about", side_effect=urllib.error.URLError("busy")):
            self.assertEqual(self.saved.save(self.mb, OK).title, "OK Computer")
        self.assertEqual(self.saved.released(OK), "")

    def test_an_edition_without_lengths_gives_way_to_one_with_them(self):
        edition = lambda status, *lengths: {"status": status, "media": [{"tracks": [
            {"title": t, "length": n} for t, n in zip(("Loie", "Favela"), lengths)]}]}
        releases = [edition("Official", None, None), edition("Official", 190000, None), edition("Official", 190000, 240000),
                    edition("Official", 191000, 241000), edition("Bootleg", 1000, 1000)]
        mb = mock.Mock(get=lambda *_, **__: {"releases": releases})
        self.assertEqual(saved.editions(mb, "soul-samba", "Ike Quebec"), [[["Loie", "", 190], ["Favela", "", 240]]])
        del releases[1:4]
        self.assertEqual(saved.editions(mb, "soul-samba", "Ike Quebec"), [[["Loie", "", None], ["Favela", "", None]]])

    def play(self, title, artist, album=None):
        match = song(title, artist, album=album, artwork="https://shazam.invalid/x.jpg")
        self.current, self.previous = self.mb.resolve(match, self.current, self.previous), match
        return self.current and self.current.title

    def test_a_saved_album_shows_from_its_first_song_without_lookups(self):
        self.assertEqual(self.saved.save(self.mb, OK).title, "OK Computer")
        self.assertEqual(self.saved.cover(OK), (JPEG, "image/jpeg"))
        self.start(online=False)
        self.assertEqual(self.play("Karma Police", "Radiohead"), "OK Computer")
        self.assertEqual((self.current.reason, self.current.art), ("saved album", f"https://ia.invalid/{OK}-front-250.jpg"))
        self.assertEqual(self.mb.length(song("Airbag", "Radiohead")), 180)
        self.assertEqual(self.play("Fitter Happier", "Radiohead"), "OK Computer")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_cover_that_cannot_be_changed_stays(self):
        # The archive busy, or the picture not loading: both took the cover away that the album had.
        self.saved.save(self.mb, OK)
        before = self.saved.get(OK), self.saved.cover(OK)
        busy = mock.Mock(side_effect=urllib.error.HTTPError("x", 503, "busy", {}, None))
        for what in (mock.patch.object(self.mb, "urlopen", busy), mock.patch.object(self.saved, "urlopen", busy)):
            with what, self.assertRaises(OSError):
                self.saved.save(self.mb, OK, EDITION)
            self.assertEqual((self.saved.get(OK), self.saved.cover(OK)), before)
        self.assertIn(EDITION, self.saved.save(self.mb, OK, EDITION).art)

    def test_a_saved_album_shows_when_its_cover_address_cannot_be_looked_up_again(self):
        self.saved.save(self.mb, OK)
        self.saved.rows("UPDATE saved_albums SET art = 'https://ia1.archive.org/x-front-250.jpg'")
        self.start(online=False)
        self.saved.stale.add(OK)
        self.assertEqual(self.play("Karma Police", "Radiohead"), "OK Computer")

    def test_a_saved_album_stays_when_skipping_far_ahead_without_musicbrainz(self):
        titles = [f"Song {n}" for n in "one two three four five six seven eight nine ten".split()]
        with mock.patch.dict(test_albums.GROUPS, {OK: dict(GROUPS[OK], tracks=titles)}):
            self.saved.save(self.mb, OK)
        for order in ((1, 2, 8, 9), (1, 6, 2, 9)):  # the lookup that failed took the album with it
            self.start(online=False)
            self.assertEqual([self.play(titles[n - 1], "Radiohead") for n in order], ["OK Computer"] * 4)

    def test_a_song_put_on_a_saved_album_is_free_again_after_the_next_song(self):
        later = ["Bee One", "Bee Two", "Bee Three", "Bee Four", "Karma Police"]
        with mock.patch.dict(test_albums.GROUPS, {HITS: dict(GROUPS[HITS], tracks=later)}):
            for group_id in (OK, HITS):
                self.saved.save(self.mb, group_id)
        self.start(online=False)
        covers = Tuneshine("", lambda **e: None, albums=self.mb)
        karma = song("Karma Police", "Radiohead")
        covers.apply(karma)
        play = dict(track_id="x", title="Karma Police", artist="Radiohead", isrc=None, release_group=OK, album="OK Computer", cover=None)
        covers.adopt([play], lambda p: 0)
        covers.apply(karma)
        self.assertEqual(covers.album.title, "OK Computer")
        shown = []
        for title in later:  # the other album has it too: there it had the cover of the first
            covers.apply(song(title, "Radiohead"))
            shown.append(covers.album.title)
        self.assertEqual(shown, ["Radiohead: The Best Of"] * 5)

    def test_undo_and_track_lists_are_tried_again_when_the_file_was_busy(self):
        def busy():
            raise sqlite3.OperationalError("database is locked")
        self.saved.save(self.mb, OK)
        before = self.saved.get(OK), self.saved.cover(OK)
        self.saved.forget(OK)
        with mock.patch.object(self.saved, "open", busy), self.assertRaises(sqlite3.OperationalError):
            self.saved.undo(OK)
        self.assertEqual((self.saved.undo(OK), self.saved.cover(OK)), before)
        self.saved.forget(OK)
        write = self.saved.rows
        with mock.patch.object(self.saved, "rows", lambda sql, values=(): [] if "seen_albums" in sql else write(sql, values)), \
                mock.patch.dict(test_albums.ISRCS, {n: [OK] for n in ("Airbag", "Paranoid Android", "Karma Police")}):
            for title in ("Airbag", "Paranoid Android"):
                match = song(title, "Radiohead", isrc=title)
                self.current, self.previous = self.mb.resolve(match, self.current, self.previous), match
        self.assertIsNone(self.saved.seen(OK))
        with mock.patch.dict(test_albums.ISRCS, {"Karma Police": [OK]}):
            self.mb.resolve(song("Karma Police", "Radiohead", isrc="Karma Police"), self.current, self.previous)
        self.assertEqual(self.saved.seen(OK)[0], "OK Computer")

    def test_a_song_by_someone_else_or_a_live_take_is_not_on_it(self):
        self.saved.save(self.mb, OK)
        self.assertIsNone(self.play("Karma Police", "The Flaming Lips"))
        self.current = self.previous = None
        self.assertIsNone(self.play("Karma Police (Live)", "Radiohead"))

    def test_a_live_album_that_prints_its_songs_without_live(self):
        """Seen live: Sinatra at the Sands began as a best-of that opens with its first song, so its sides and lengths were missing."""
        self.saved.save(self.mb, OK)
        self.start(online=False)  # nothing to look up
        first = song("Airbag (Live At The Sands/1966)", "Radiohead", album="OK computer")
        album = self.mb.resolve(first, None, None)
        self.assertEqual((album.title, album.saved), ("OK Computer", True))
        self.assertEqual(self.mb.resolve(song("Paranoid Android (Live At The Sands/1966)", "Radiohead", album="OK computer"), album, first).title, "OK Computer")
        for other in ("OK Computer (Live)", "OK Computer (Live at the Sands)", None):  # a live album called after the studio one is another
            self.start(online=False)
            with self.assertRaises(urllib.error.URLError):
                self.mb.resolve(song("Airbag (Live)", "Radiohead", album=other), None, None)

    def test_a_studio_take_of_a_song_on_a_live_album(self):
        """Seen live: "Fly Me to the Moon" opened It Might as Well Be Swing, and went to Sinatra at the Sands, which has it as track 7."""
        self.saved.save(self.mb, OK)
        def play(*names):
            for title in names:
                self.history.add(dict(started="2026-03-31T08:00:00Z", heard="2026-03-31T08:02:00Z", track_id=title, title=title, artist="Radiohead", album="OK Computer",
                                      isrc=None, artwork=None, cover=None, release_group=OK), began=1.0)
        def first(title):
            self.start(online=False)
            return self.mb.resolve(song(title, "Radiohead"), None, None).title
        play("Airbag (Live)")  # one answer for a studio album does not make it a live one, among others
        play("Karma Police", "Lucky")
        self.assertEqual(first("Airbag"), "OK Computer")
        play("Paranoid Android [Live At the Sands 1966]", "Lucky (Live)")
        self.assertRaises(urllib.error.URLError, first, "Airbag")  # looked up: another recording
        self.assertEqual(first("Airbag (Live At the Sands 1966)"), "OK Computer")
        self.assertEqual(first("Karma Police"), "OK Computer")  # never named as a live take there

    def test_the_pauses_are_heard_without_echoes(self):
        """A song named again at the start of the next side: the pause is the one after its real play."""
        stamp = lambda at: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
        for title, began, heard in (("Airbag", 1000, 1200), ("Paranoid Android", 1284, 1600), ("Paranoid Android", 1400, 1730), ("Karma Police", 1790, 2000), ("Karma Police", 2100, 2200)):
            self.history.add(dict(started=stamp(heard - 5), heard=stamp(heard), track_id=f"{title}{began}", title=title, artist="Radiohead", album="OK Computer", isrc=None, artwork=None, cover=None, release_group=OK), began=began)
        self.assertEqual([(a["began"], b["began"]) for a, b in self.saved.pairs(OK)], [(1000, 1284), (1284, 1790), (1790, 2100)])
        self.assertEqual([p["began"] for p in self.saved.played(OK)], [1000, 1284, 1790, 2100])

    def test_the_pauses_are_heard_without_false_starts(self):
        """Yesterday's last song named again at the start of the next side: it is no play, so there is no pause around it."""
        stamp = lambda at: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
        for title, began, first, heard, long in (("Airbag", 1000, 1005, 1280, 284), ("Paranoid Android", 1284, 1290, 1660, 383), ("Paranoid Android", 90000, 90379, 90384, 383),
                                                 ("Subterranean Homesick Alien", 90378, 90390, 90640, 267), ("Exit Music", 90645, 90650, 90900, 264)):
            self.history.add(dict(started=stamp(first), heard=stamp(heard), track_id=f"{title}{began}", title=title, artist="Radiohead", album="OK Computer", isrc=None, artwork=None, cover=None, release_group=OK), began=began)
            self.history.update(self.history.plays(1)[0]["id"], length=long)
        self.assertEqual([(a["began"], b["began"]) for a, b in self.saved.pairs(OK)], [(1000, 1284), (1284, 90378), (90378, 90645)])
        self.assertEqual([p["began"] for p in self.saved.played(OK)], [1000, 1284, 90378, 90645])

    def test_a_reprise_has_its_own_length(self):
        """Seen live: the reprise that ends Sinatra at the Sands got the length of the whole song, so it was not scrobbled."""
        live = " (Live At The Sands Hotel And Casino/1966)"
        self.saved.add_release(self.mb, saved.album_id(1), {"number": 1, "title": "Sinatra At The Sands", "artist": "Frank Sinatra", "first": "1966", "sides": [
            [1, [["My Kind Of Town", None, 184]]], [1, [["A Few Last Words", None, 150], ["My Kind Of Town (Reprise)", None, 60]]]]})
        for title, seconds in (("My Kind of Town" + live, 184), ("My Kind of Town (Reprise) [" + live[2:-1] + "]", 60), ("My Kind of Town", 184), ("My Kind of Town (Reprise)", 60)):
            self.assertEqual(self.mb.length(song(title, "Frank Sinatra")), seconds)
        # What says which take it is counts for more than where it was recorded or when it was remastered; one without a length says nothing.
        lists = [[["Town (Live at the Sands)", "F", 184], ["Town (Reprise)", "F", 60], ["Groove (Take 1) [Remastered 1999]", "F", 674], ["Groove (Take 2)", "F", 563], ["Dreams", "F", None]],
                 [["Dreams", "F", 257], ["Dreams (Demo) [2013 Remaster]", "F", 210], ["Home (2011 Remastered Version)", "F", 200], ["Home (Live)", "F", 400],
                  ["Street (Reprise) [At Studio 54]", "F", 60], ["Street", "F", 184]]]
        for title, seconds in (("Town", 184), ("Town (Reprise) [Live at the Sands Hotel]", 60), ("Groove (Take 1) [Original Mono Master Recording]", 674), ("Groove (Take 2)", 563),
                               ("Dreams (2013 Remaster)", 257), ("Dreams (Demo)", 210), ("Home", 200), ("Home (Live in Paris)", 400), ("Street (Reprise)", 60)):
            self.assertEqual(self.mb.saved_length(Album("", "", "", listing=lists), song(title, "F")), seconds, title)

    def test_a_live_take_is_not_on_an_album_whose_name_is_a_sign(self):
        self.saved.add_release(self.mb, saved.album_id(1), {"number": 1, "title": "\u00f7", "artist": "Ed Sheeran", "first": "", "sides": [[1, [["Eraser", None, None]]], [1, [["Dive", None, None]]]]})
        self.start(online=False)
        for other in (None, "=", "Live at Wembley"):
            with self.assertRaises(urllib.error.URLError):
                self.mb.resolve(song("Eraser (Live)", "Ed Sheeran", album=other), None, None)
        self.assertEqual(self.mb.resolve(song("Eraser", "Ed Sheeran"), None, None).title, "\u00f7")

    def test_a_saved_record_by_several_artists_needs_two_songs_in_order(self):
        self.saved.save(self.mb, NOW)
        self.start(online=False)
        with self.assertRaises(urllib.error.URLError):
            self.play("The Way", "Fastball")  # on its own it is looked up as before
        self.previous = song("The Way", "Fastball")
        self.assertEqual(self.play("Flagpole Sitta", "Harvey Danger"), "NOW")
        self.assertEqual(self.play("Karma Police", "Radiohead"), "NOW")

    def test_songs_of_a_saved_collection_keep_their_own_albums_in_a_playlist(self):
        self.saved.save(self.mb, NOW)
        self.saved.save(self.mb, OK)
        self.assertIsNone(self.play("Fly Away", "Lenny Kravitz"))
        self.assertEqual(self.play("Karma Police", "Radiohead"), "OK Computer")
        self.assertIsNone(self.play("Together Again", "Janet Jackson"))

    def test_a_saved_collection_survives_one_song_that_does_not_match(self):
        self.saved.save(self.mb, NOW)
        self.previous = song("Together Again", "Janet Jackson")
        self.assertEqual(self.play("The Way", "Fastball"), "NOW")
        self.assertIsNone(self.play("Another Spelling", "Harvey Danger"))
        self.assertEqual(self.play("Karma Police", "Radiohead"), "NOW")

    def test_an_album_right_from_its_first_song_is_remembered_too(self):
        first = song("Christmasland", "Tony Bennett", isrc="USSM16801013")
        second = song("I Love the Winter Weather", "Tony Bennett", artwork="https://shazam.invalid/x.jpg")
        album = self.mb.resolve(first)
        self.assertEqual((album.reason, self.saved.seen("snow")), ("original album", None))  # one song proves little
        self.assertIs(self.mb.resolve(second, album, first), album)
        tracks = test_albums.GROUPS["snow"]["tracks"]
        self.assertEqual([t[0] for t in self.saved.seen("snow")[4][0]], tracks)
        # After a restart the album goes on, with one look at its editions.
        self.start()
        covers = Covers(lambda **e: None, self.mb)
        covers.restore([dict(track_id="t", title="Christmasland", artist="Tony Bennett", isrc="USSM16801013",
                             album=album.title, release_group="snow", cover="https://c.invalid/x")], lambda play: 60)
        covers.apply(second)
        self.assertEqual((covers.album.title, covers.album.reason, self.fake.paths), (album.title, "album order", ["/ws/2/release"]))
        self.assertEqual([t[0] for t in self.saved.seen("snow")[4][0]], tracks)

    def test_two_saved_albums_with_the_same_songs(self):
        # Sinatra's A Jolly Christmas and Ultimate Christmas both have the pair, only one as neighbors.
        both = {OK: ["Airbag", "Karma Police", "Lucky"], HITS: ["Airbag", "Creep", "Just", "Karma Police", "Lucky"]}
        with mock.patch.dict(test_albums.GROUPS, {g: GROUPS[g] | dict(tracks=t) for g, t in both.items()}):
            for order in ((OK, HITS), (HITS, OK)):
                for group in order:
                    self.saved.forget(group)
                for day, group in enumerate(order, 1):
                    with mock.patch.object(saved.time, "strftime", return_value=f"2026-03-0{day}T00:00:00Z"):
                        self.saved.save(self.mb, group)
                self.current = self.previous = None
                self.play("Airbag", "Radiohead")
                self.play("Karma Police", "Radiohead")
                self.assertEqual(self.current.title, "OK Computer")

    def test_the_first_track_of_a_saved_album_means_it_was_put_on(self):
        # As Sinatra's two Christmas albums: each one's first song is further down the other.
        both = {OK: ["Airbag", "Karma Police", "Lucky"], HITS: ["Creep", "Lucky", "Airbag", "Karma Police"]}
        with mock.patch.dict(test_albums.GROUPS, {g: GROUPS[g] | dict(tracks=t) for g, t in both.items()}):
            self.saved.save(self.mb, OK)
            self.saved.save(self.mb, HITS)
            self.assertEqual(self.play("Creep", "Radiohead"), "Radiohead: The Best Of")
            for title in both[HITS][1:]:
                self.assertEqual(self.play(title, "Radiohead"), "Radiohead: The Best Of")
            for title in both[OK]:
                self.assertEqual(self.play(title, "Radiohead"), "OK Computer")
            for title in both[OK] + both[HITS]:  # the same record again, then the other one
                self.assertEqual(self.play(title, "Radiohead"), "OK Computer" if title != "Creep" and self.current.group_id == OK
                                 else "Radiohead: The Best Of")

    def test_a_box_set_does_not_take_the_place_of_a_saved_album(self):
        tracks, isrcs = GROUPS[OK]["tracks"], {}
        box = dict(title="The Whole Radiohead", artist="Radiohead", date="1999", types=("Album", ["Compilation"]), tracks=tracks * 2)
        for i, title in enumerate(tracks):
            isrcs[f"GBAYE970000{i}"] = [OK, "box"]
        with mock.patch.dict(test_albums.GROUPS, box=box), mock.patch.dict(test_albums.ISRCS, isrcs):
            self.saved.save(self.mb, OK)
            current = previous = None
            for start in (0, 0, 2):  # played, played again, and its second side once more
                for i in range(start, len(tracks)):
                    match = song(tracks[i], "Radiohead", isrc=f"GBAYE970000{i}")
                    current, previous = self.mb.resolve(match, current, previous), match
                    self.assertEqual(current.title, "OK Computer")

    def pet_sounds(self, restarted, save):
        """Seen live: The Pet Sounds Sessions has the songs of Pet Sounds in the same order, and Shazam
        names it for the third. What shows for songs one to four. As in Covers.drain: first the album it expects."""
        lp, box = "e0000000-0000-0000-0000-000000000000", "f0000000-0000-0000-0000-000000000000"
        songs = ["Wouldn't It Be Nice", "You Still Believe in Me", "That's Not Me", "Don't Talk"]
        groups = {lp: dict(title="Pet Sounds", artist="The Beach Boys", date="1966", types=("Album", []), tracks=songs),
                  box: dict(title="The Pet Sounds Sessions", artist="The Beach Boys", date="1997", types=("Album", ["Compilation"]), tracks=["Intro", *songs])}
        names = ["Love Songs - EP", "Pet Sounds (Mono & Stereo) [2001 Remaster]" if restarted else None, "The Pet Sounds Sessions (Deluxe Edition)", "Pet Sounds"]
        shown = []
        with mock.patch.dict(test_albums.GROUPS, groups), mock.patch.dict(test_albums.ISRCS, {name: [lp, box] for name in songs}):
            covers = Covers(lambda **e: None, self.mb)

            def hear(n):
                match = song(songs[n], "The Beach Boys", isrc=songs[n], album=names[n], artwork="https://shazam.invalid/x.jpg")
                if known := self.mb.expected(match):
                    covers.show(match, known)
                covers.apply(match)
            hear(0)
            hear(1)
            if restarted:
                self.start()
                covers = Covers(lambda **e: None, self.mb)
                covers.restore([dict(track_id=name, title=name, artist="The Beach Boys", isrc=name, album="Pet Sounds", release_group=lp,
                                     cover="https://c.invalid/x") for name in songs[1::-1]], lambda play: 60)
                hear(1)
            if save:
                self.saved.save(self.mb, lp)
            for n in (1, 2, 2, 3):
                hear(n)
                shown.append(covers.album.title)
        return shown, covers.album.saved

    def test_an_album_saved_while_it_plays_stays(self):
        self.assertEqual(self.pet_sounds(False, True), (["Pet Sounds"] * 4, True))

    def test_what_shazam_named_counts_after_a_restart(self):
        self.assertEqual(self.pet_sounds(True, False), (["Pet Sounds"] * 4, False))

    def test_saved_after_a_restart(self):
        self.assertEqual(self.pet_sounds(True, True), (["Pet Sounds"] * 4, True))

    def test_nothing_changes_the_cover_of_a_saved_album_that_plays(self):
        """A firm rule, against everything that could: a box with the same songs that Shazam names and MusicBrainz
        prefers, another order, stray songs in between, pauses, restarts, and no MusicBrainz."""
        lp, box, single = (f"{n}0000000-0000-0000-0000-000000000000" for n in "e19")
        songs = [f"{word} Song" for word in ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth")]
        kind = dict(artist="Singer", types=("Album", ["Compilation"]))
        groups = {lp: dict(kind, title="The LP", date="1966", tracks=songs), box: dict(kind, title="The Box", date="1950", tracks=songs[::2] + songs[1::2] + songs),
                  single: dict(title="Stray", artist="Nobody", date="1950", types=("Single", []), tracks=["Stray"])}
        isrcs = {name: [box, lp] for name in songs} | {"Stray": [single]}
        ways = {"in order": songs, "side two again": songs + songs[4:], "skipping": songs[:3] + [songs[n] for n in (6, 4, 0, 7, 2, 5)],
                "the order of the box": songs[:3] + songs[::2] + songs[1::2], "stray songs": sum(([name, "Stray"] for name in songs), [])[2 * 2:]}
        ways["stray songs"] = songs[:3] + ways["stray songs"][2:]
        with mock.patch.dict(test_albums.GROUPS, groups), mock.patch.dict(test_albums.ISRCS, isrcs):
            self.saved.save(self.mb, lp)
            for how, played in ways.items():
                for pause in (5, 100):
                    for trouble in (None, "restart", "offline"):
                        with self.subTest(how, pause=pause, trouble=trouble):
                            self.start()
                            now, reports = [1e6], []
                            self.mb.clock = lambda: now[0]
                            covers = Covers(lambda **e: reports.append(e), self.mb, clock=self.mb.clock)
                            history = []
                            for n, name in enumerate(played):
                                now[0] += 200 + pause
                                if n == 4 and trouble:
                                    self.start(online=trouble != "offline")
                                    self.mb.clock = lambda: now[0]
                                    covers = Covers(lambda **e: reports.append(e), self.mb, clock=self.mb.clock)
                                    covers.restore(history[::-1], lambda play: now[0] - play["at"])
                                match = song(name, "Nobody" if name == "Stray" else "Singer", isrc=name, album="The Box", artwork="https://shazam.invalid/x.jpg")
                                for offset in (5, 195):
                                    now[0] += 190 if offset == 195 else 0
                                    match = dataclasses.replace(match, offset=offset)
                                    if (known := self.mb.expected(match)) and offset == 5:
                                        covers.show(match, known)
                                    covers.apply(match)
                                    if name != "Stray":
                                        self.assertEqual((covers.album.title, covers.album.saved), ("The LP", True), f"{n}: {name}")
                                        self.assertIn("/api/albums/", reports[-1]["saved_cover"] or "", f"{n}: {name}")
                                now[0] -= 190
                                group = covers.album.group_id if covers.album else None
                                history.append(dict(track_id=name, title=name, artist=match.artist, isrc=name, album="The LP", release_group=group,
                                                    cover="https://c.invalid/x", at=now[0] + 190))

    def test_last_nights_record_says_nothing_about_tonight(self):
        self.saved.save(self.mb, HITS)
        now = [self.mb.clock()]
        self.mb.clock = lambda: now[0]
        covers = Covers(lambda **e: None, self.mb, clock=self.mb.clock)
        covers.apply(song("Creep", "Radiohead", artwork="https://shazam.invalid/x.jpg"))
        self.saved.save(self.mb, OK)
        now[0] += 60
        karma = song("Karma Police", "Radiohead", artwork="https://shazam.invalid/x.jpg")
        covers.apply(karma)
        self.assertEqual(covers.album.title, "Radiohead: The Best Of")  # on both, so the one showing
        now[0] += 11 * 3600
        covers.apply(karma)
        self.assertEqual(covers.album.title, "Radiohead: The Best Of")  # it goes on where it stopped
        now[0] += 13 * 3600
        covers.apply(karma)
        self.assertEqual(covers.album.title, "OK Computer")  # on both, so the one saved last

    def test_an_album_put_back_after_a_restart_is_still_an_original(self):
        # Seen live: Songs for Swingin' Lovers! was put back without that mark, so its songs showed The Hits later on.
        with mock.patch.dict(test_albums.ISRCS, GBAYE9700001=[OK, HITS]):
            album = self.mb.group(OK)
            order = tuple(map(titles, GROUPS[OK]["tracks"]))
            album.editions, album.shown = (order, order + (titles("Bonus"),)), (tuple(GROUPS[OK]["tracks"]), (*GROUPS[OK]["tracks"], "Bonus"))
            self.saved.note(album)
            self.start()
            covers = Covers(lambda **e: None, self.mb)
            covers.restore([dict(track_id="t", title="Airbag", artist="Radiohead", isrc=None, album="OK Computer", release_group=OK,
                                 cover="https://c.invalid/x")], lambda play: 60)
            self.assertEqual(covers.album.title, "OK Computer")
            self.mb.home = (None, None, 0)  # the next day
            alone = self.mb.resolve(song("Karma Police", "Radiohead", isrc="GBAYE9700001"))
            self.assertEqual((alone.title, alone.reason), ("OK Computer", "original album"))

    def test_a_restart_goes_on_with_the_record(self):
        def restart(plays, ago=60):
            self.start()
            covers = Covers(lambda **e: None, self.mb)
            covers.restore(plays, lambda play: ago)
            return covers
        row = lambda title, artist, group, album: dict(track_id="t", title=title, artist=artist, isrc=None, album=album,
                                                       release_group=group, cover="https://c.invalid/x")
        plays = [row("Karma Police", "Radiohead", HITS, "Radiohead: The Best Of"), row("Creep", "Radiohead", HITS, "Radiohead: The Best Of")]
        self.assertIsNone(restart(plays).album)  # no track list kept
        self.saved.note(self.mb.group(HITS) if self.mb.tracks(self.mb.group(HITS)) else None)
        covers = restart(plays)
        self.assertEqual((covers.album.title, covers.album.art), ("Radiohead: The Best Of", "https://c.invalid/x"))
        covers.apply(song("Karma Police", "Radiohead", album="OK Computer", artwork="https://shazam.invalid/x.jpg"))
        self.assertEqual(covers.album.title, "Radiohead: The Best Of")  # the song goes on
        self.assertLessEqual(self.fake.paths, ["/ws/2/release"])  # none when a cache has the answer
        self.start(online=False)
        covers = Covers(lambda **e: None, self.mb)
        covers.restore(plays, lambda play: 60)
        covers.apply(song("Karma Police", "Radiohead", album="OK Computer", artwork="https://shazam.invalid/x.jpg"))
        self.assertEqual(covers.album.title, "Radiohead: The Best Of")  # without MusicBrainz too
        covers = restart(plays, ago=3600)
        self.assertIsNone(covers.album)  # not showing any more, but it can go on where it stopped
        covers.apply(song("Karma Police", "Radiohead", album="OK Computer", artwork="https://shazam.invalid/x.jpg"))
        self.assertEqual(covers.album.title, "Radiohead: The Best Of")
        covers = restart(plays, ago=13 * 3600)
        covers.apply(song("Karma Police", "Radiohead", album="OK Computer", artwork="https://shazam.invalid/x.jpg"))
        self.assertIsNone(covers.album)  # another evening
        self.assertIsNone(restart([]).album)
        # A record by several artists goes on too, though one of its songs says little.
        self.saved.save(self.mb, NOW)
        covers = restart([row("The Way", "Fastball", NOW, "NOW"), row("Together Again", "Janet", NOW, "NOW")])
        covers.apply(song("Flagpole Sitta", "Harvey Danger", artwork="https://shazam.invalid/x.jpg"))
        self.assertEqual(covers.album.title, "NOW")

    def test_bonus_tracks_belong_to_the_album_unless_there_was_time_to_change_records(self):
        # Seen live: A Jolly Christmas on CD goes on with "White Christmas" and "The Christmas Waltz", which open the
        # saved Ultimate Christmas in that order; the second is on the CD twice.
        lp = ["You", "Creep", "Blow Out"]
        honey = dict(title="Pablo Honey", artist="Radiohead", date="1993", types=("Album", []), tracks=lp,
                     editions=[lp, lp + ["Paranoid Android", "Creep", "Fitter Happier"]])
        for quiet, last in ((5, "Pablo Honey"), (90, "Radiohead: The Best Of")):
            with mock.patch.dict(test_albums.GROUPS, honey=honey), mock.patch.dict(test_albums.ISRCS, you=["honey"], blow=["honey"]):
                self.start()
                self.saved.save(self.mb, HITS)
                now, shown = [0], []
                covers = Covers(lambda **e: None, self.mb, clock=lambda: now[0])
                for title, isrc, wait in (("You", "you", 0), ("Creep", None, 5), ("Blow Out", "blow", 5), ("Paranoid Android", None, quiet), ("Creep", None, 5)):
                    now[0] += wait + 10
                    match = dataclasses.replace(song(title, "Radiohead", isrc, artwork="https://shazam.invalid/x.jpg"), offset=10)
                    covers.apply(match)
                    shown.append(covers.album and covers.album.title)
                    now[0] += 170
                    covers.apply(dataclasses.replace(match, offset=180))
                self.assertEqual(shown[2:], ["Pablo Honey", last, last])
                self.assertEqual(len(self.saved.seen("honey")[2]), 2)  # both editions are kept for the timeline

    def test_a_song_on_two_saved_albums_shows_the_one_it_starts(self):
        self.saved.save(self.mb, OK)
        self.saved.save(self.mb, HITS)
        self.assertEqual(self.play("Paranoid Android", "Radiohead"), "Radiohead: The Best Of")
        self.assertEqual(self.play("Creep", "Radiohead"), "Radiohead: The Best Of")
        self.assertEqual(self.play("Karma Police", "Radiohead"), "Radiohead: The Best Of")

    def test_an_edition_padded_with_other_hits_does_not_count(self):
        # Seen live: an edition of Phil Spector's Christmas album also holds Brenda Lee and Bobby Helms.
        tracks = GROUPS[NOW]["tracks"]
        padded = tracks + [f"Hit {i}" for i in range(6)]
        with mock.patch.dict(test_albums.GROUPS[NOW], editions=[padded, tracks, tracks, tracks[::-1] + ["Bonus"]]):
            album = self.saved.save(self.mb, NOW)
        self.assertEqual([[t[0] for t in e] for e in album.listing], [tracks, tracks[::-1] + ["Bonus"]])

    def test_forgetting_and_unknown_albums(self):
        self.saved.save(self.mb, OK)
        self.assertEqual([a["title"] for a in self.saved.list()], ["OK Computer"])
        self.assertTrue(self.saved.forget(OK))
        self.assertFalse(self.saved.forget(OK))
        self.assertEqual((self.saved.list(), self.play("Karma Police", "Radiohead")), ([], None))

    def test_forgetting_the_album_that_plays(self):
        # It went on as a saved one: with the receiver's copy of a cover that is gone, and no track list on the timeline.
        self.saved.save(self.mb, OK)
        events = []
        covers = Covers(lambda **e: events.append(e), self.mb)
        for title in GROUPS[OK]["tracks"][:3]:
            covers.apply(song(title, "Radiohead", artwork="https://shazam.invalid/x.jpg"))
            self.assertEqual(covers.album.title, "OK Computer")
            if title == "Paranoid Android":
                self.saved.forget(OK)
        self.assertNotIn("/api/albums/", events[-1]["saved_cover"] or "")
        self.assertEqual([t[0] for t in self.saved.seen(OK)[4][0]], GROUPS[OK]["tracks"])

    def test_albums_saved_in_the_same_second_come_newest_first(self):
        for order in ((OK, HITS), (HITS, OK)):
            with mock.patch.object(saved.time, "strftime", return_value="2026-03-23T00:00:00Z"):
                for group in order:
                    self.saved.forget(group)
                for group in order:
                    self.saved.save(self.mb, group)
            self.assertEqual([a.group_id for a in self.saved.find(song("Karma Police", "Radiohead"))], [*order[::-1]])

    def test_the_cover_seen_is_the_cover_saved(self):
        seen = f"https://ia.invalid/mbid-{EDITION}-1_thumb250.jpg"
        self.history.add(dict(title="x", album="Something else", release_group=OK, cover="https://wrong.invalid/x.jpg"))
        self.history.add(dict(title="x", album="OK Computer", release_group=OK, cover=seen))
        self.history.add(dict(title="x", album="A late match", release_group=OK, cover="https://wrong.invalid/x.jpg"))
        self.assertEqual(self.saved.save(self.mb, OK).art, seen)
        self.assertEqual(self.images, [f"https://ia.invalid/mbid-{EDITION}-1_thumb500.jpg"])
        self.saved.renew(self.mb, OK)  # not an archive.org address here, so it stays
        self.assertEqual(self.saved.get(OK).art, seen)
        # Another edition's cover, then MusicBrainz's pick.
        self.assertEqual(self.saved.save(self.mb, OK, EDITION).art, f"https://ia.invalid/{EDITION}-front-250.jpg")
        self.assertEqual(self.saved.save(self.mb, OK, "album").art, f"https://ia.invalid/{OK}-front-250.jpg")
        self.assertEqual(len(self.saved.list()), 1)

    def test_the_display_and_the_page_show_the_same_album(self):
        self.saved.save(self.mb, OK)
        hub = Hub(clock=lambda: 1000.0, covers_reported=True)
        device = CoverDevice()
        covers = Tuneshine("http://192.0.2.9", lambda **e: hub.record(e), urlopen=device, albums=self.mb)
        shown = []
        for i, title in enumerate(("Karma Police", "Fitter Happier")):
            if i:
                self.saved.save(self.mb, OK, EDITION)  # changed while the album plays: from the next song
            match = song(title, "Radiohead", album="Some Compilation", artwork="https://shazam.invalid/x.jpg")
            hub.record(dict(event="recognition", outcome="new", track_id=match.track_id, title=title, artist="Radiohead",
                            album=match.album, artwork=match.artwork, offset=5.0))
            covers.apply(match)
            now, posted = hub.snapshot(), device.posts[-1]
            self.assertEqual((now["album"], now["cover"]), (posted["albumName"], posted["imageUrl"]))
            self.assertEqual(now["saved_cover"], saved.cover_path(OK, now["cover"]))
            shown.append(now["cover"])
        self.assertEqual(shown, [f"https://ia.invalid/{OK}-front-250.jpg", f"https://ia.invalid/{EDITION}-front-250.jpg"])

    def test_a_cover_the_display_refuses_does_not_change_the_album_on_the_page(self):
        self.saved.save(self.mb, OK)
        hub = Hub(clock=lambda: 1000.0, covers_reported=True)
        device = CoverDevice()

        def refuse(request, timeout):
            if request.get_method() == "POST":
                raise urllib.error.HTTPError(request.full_url, 500, "no", {}, None)
            return device(request, timeout)
        covers = Tuneshine("http://192.0.2.9", lambda **e: hub.record(e), urlopen=refuse, albums=self.mb)
        hub.record(dict(event="recognition", outcome="new", track_id="Airbag", title="Airbag", artist="Radiohead",
                        album="Some Compilation", artwork="https://shazam.invalid/x.jpg", offset=5.0))
        match = song("Airbag", "Radiohead", album="Some Compilation", artwork="https://shazam.invalid/x.jpg")
        covers.apply(match)
        self.assertEqual(hub.snapshot()["album"], "OK Computer")
        covers.urlopen = device
        covers.apply(match)
        self.assertEqual((device.posts[-1]["albumName"], device.posts[-1]["imageUrl"]),
                         (hub.snapshot()["album"], hub.snapshot()["cover"]))


class AlbumApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.albums = Saved("start")
        self.albums.setUp()
        self.addCleanup(self.albums.doCleanups)
        self.events = []
        await self.serve(TOKEN)

    async def serve(self, token):
        self.hub = Hub()
        api = self.api = Api(self.hub, None, lambda **e: self.events.append(e), control_token=token, fail_delay=0, cors=["*"],
                  musicbrainz=self.albums.mb)
        server = await asyncio.start_server(api.handle, "127.0.0.1", 0, limit=8192)
        self.port = server.sockets[0].getsockname()[1]
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)

    async def request(self, method, path, body=b"", token=TOKEN):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        auth = f"Authorization: Bearer {token}\r\n" if token else ""
        writer.write(f"{method} {path} HTTP/1.1\r\n{auth}Content-Length: {len(body)}\r\n\r\n".encode() + body)
        head, _, data = (await asyncio.wait_for(reader.read(), 5)).partition(b"\r\n\r\n")
        writer.close()
        return int(head.split()[1]), head.decode(), data

    async def test_save_change_and_forget(self):
        path = f"/api/albums/{OK}"
        status, _, data = await self.request("POST", path)
        self.assertEqual((status, json.loads(data)["title"]), (200, "OK Computer"))
        status, _, data = await self.request("GET", "/api/albums", token=None)
        self.assertEqual([(a["release_group"], a["tracks"], a["saved_cover"]) for a in json.loads(data)["albums"]],
                         [(OK, 4, saved.cover_path(OK, f"https://ia.invalid/{OK}-front-250.jpg"))])
        status, head, data = await self.request("GET", path + "/cover", token=None)
        self.assertEqual((status, data), (200, JPEG))
        self.assertIn("Content-Type: image/jpeg", head)
        status, _, data = await self.request("POST", path, json.dumps({"cover": EDITION}).encode())
        self.assertEqual(json.loads(data)["cover"], f"https://ia.invalid/{EDITION}-front-250.jpg")
        self.assertEqual((await self.request("DELETE", path))[0], 200)
        self.assertEqual((await self.request("DELETE", path))[0], 404)
        self.assertEqual((await self.request("GET", path + "/cover"))[0], 404)
        self.assertEqual([e["command"] for e in self.events],
                         ["save_album", "save_album", "forget_album", "forget_album"])

    async def test_now_playing_the_timeline_and_the_tuneshine_show_the_same_saved_album(self):
        """Seen live: songs of the saved Pet Sounds were stored under The Pet Sounds Sessions. The timeline had them
        on Pet Sounds, the now-playing page and the Tuneshine showed the box. From a restart, and without one."""
        lp, box = "e0000000-0000-0000-0000-000000000000", "f0000000-0000-0000-0000-000000000000"
        songs = ["Wouldn't It Be Nice", "You Still Believe in Me", "That's Not Me", "Don't Talk", "Sloop John B", "God Only Knows", "Here Today", "Caroline, No"]
        by = dict(artist="The Beach Boys", types=("Album", []))
        groups = {lp: dict(by, title="Pet Sounds", date="1966", tracks=songs), box: dict(by, title="The Pet Sounds Sessions", date="1997", tracks=["Intro", *songs])}
        for patch in (mock.patch.dict(test_albums.GROUPS, groups), mock.patch.dict(test_albums.ISRCS, {name: [box, lp] for name in songs})):
            patch.start()
            self.addCleanup(patch.stop)
        for restarted in (True, False):
            with self.subTest(restarted=restarted):
                self.albums.doCleanups()
                self.albums.setUp()
                for patch in (mock.patch.dict(test_albums.GROUPS, groups),):
                    patch.start()
                    self.addCleanup(patch.stop)
                self.albums.saved.save(self.albums.mb, lp)
                order = tuple(map(titles, groups[box]["tracks"]))
                self.albums.saved.note(Album(box, "The Pet Sounds Sessions", "The Beach Boys", editions=(order,), shown=(tuple(groups[box]["tracks"]),)))
                now = [time.time() - 200 * len(songs)]
                iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
                for n, name in enumerate(songs[:6]):
                    group = lp if n < 2 else box
                    self.albums.history.add(dict(track_id=name, title=name, artist="The Beach Boys", album=groups[group]["title"], artwork="https://s.invalid/x",
                                                 cover="https://box.invalid/x", isrc=name, release_group=group, started=iso(now[0]), heard=iso(now[0] + 180)))
                    now[0] += 200
                self.albums.mb.clock = lambda: now[0]
                device = CoverDevice()
                hub = Hub(clock=lambda: now[0], covers_reported=True, history=self.albums.history)
                record = lambda **event: hub.record(event)
                covers = Tuneshine("http://192.0.2.9", record, urlopen=device, albums=self.albums.mb, clock=lambda: now[0])
                api = Api(hub, None, record, musicbrainz=self.albums.mb, covers=covers)
                with mock.patch("backend.api.ago", lambda play: now[0] - calendar.timegm(time.strptime(play["heard"] or play["started"], "%Y-%m-%dT%H:%M:%SZ"))):
                    if restarted:
                        api.restore()
                    else:  # it was on the box when this began
                        covers.restore(self.albums.history.plays(5), lambda play: 20)
                        self.assertEqual(covers.album.group_id, box)
                        covers.latest = song(songs[5], "The Beach Boys", isrc=songs[5]), now[0] - 20
                    for name in songs[6:]:
                        match = song(name, "The Beach Boys", isrc=name, album="The Pet Sounds Sessions (Deluxe Edition)", artwork="https://box.invalid/x")
                        for offset in (10, 60, 110):
                            hub.record(dict(event="recognition", outcome="new" if offset == 10 else "same", track_id=name, title=name, artist=match.artist,
                                            isrc=name, album=match.album, artwork=match.artwork, offset=offset))
                            await asyncio.to_thread(covers.apply, match)
                            shown = hub.snapshot()
                            if api.following:
                                await api.following
                            on = api.newest()[1]
                            want = "Pet Sounds", f"https://ia.invalid/{lp}-front-250.jpg"
                            self.assertEqual((on["title"], on["cover"]), want)
                            self.assertEqual((shown["album"], shown["cover"], shown["saved_cover"]), (*want, on["saved_cover"]))
                            self.assertEqual((device.posts[-1]["albumName"], device.posts[-1]["imageUrl"], device.posts[-1]["trackName"]), (*want, name))
                            self.assertEqual(covers.album.group_id, lp)
                            now[0] += 50
                        now[0] += 20

    async def test_now_playing_and_the_timeline_agree_when_the_archive_was_down(self):
        # The right cover follows the borrowed one while the album plays: on both at once, and never on a saved album.
        songs = ["Airbag", "Paranoid Android", "Karma Police", "Fitter Happier"]
        right = f"https://ia.invalid/{OK}-front-250.jpg"
        for kept in (False, True):
            for back in (1, 2, 3):  # the song with which the archive answers again
                with self.subTest(saved=kept, back=back):
                    self.albums.doCleanups()
                    self.albums.setUp()
                    if kept:
                        self.albums.saved.save(self.albums.mb, OK)
                    now, down, fake = [time.time() - 200 * len(songs)], [True], self.albums.fake

                    def fetch(request, timeout):
                        if down[0] and "coverartarchive" in request.full_url:
                            raise urllib.error.HTTPError("x", 503, "busy", {}, None)
                        return fake(request, timeout)
                    self.albums.mb.urlopen, self.albums.mb.clock = fetch, lambda: now[0]
                    device = CoverDevice()
                    hub = Hub(clock=lambda: now[0], covers_reported=True, history=self.albums.history)
                    loop = asyncio.get_running_loop()
                    record = lambda **e: loop.call_soon_threadsafe(hub.record, e)  # as the receiver does
                    covers = Tuneshine("http://192.0.2.9", record, urlopen=device, albums=self.albums.mb, clock=lambda: now[0])
                    api = Api(hub, None, record, musicbrainz=self.albums.mb, covers=covers)
                    seen = []
                    with mock.patch("backend.api.ago", lambda play: now[0] - calendar.timegm(time.strptime(play["heard"] or play["started"], "%Y-%m-%dT%H:%M:%SZ"))), \
                            mock.patch.dict(test_albums.ISRCS, {name: [OK] for name in songs}):
                        for n, name in enumerate(songs):
                            match = song(name, "Radiohead", isrc=name, album="Hits", artwork=f"https://s.invalid/{n}")
                            for offset in (10, 60, 110):
                                down[0] = n < back
                                hub.record(dict(event="recognition", outcome="new" if offset == 10 else "same", track_id=name, title=name, artist=match.artist,
                                                isrc=name, album=match.album, artwork=match.artwork, offset=offset))
                                await asyncio.to_thread(covers.apply, match)
                                await asyncio.sleep(0)
                                shown = hub.snapshot()
                                if api.following:
                                    await api.following
                                play, album = api.newest()
                                self.assertEqual({shown["cover"], device.posts[-1]["imageUrl"]}, {(album or play)["cover"]}, (n, offset))
                                seen.append(shown["cover"])
                                now[0] += 50
                            now[0] += 20
                    self.assertEqual(seen, [right] * 12 if kept else ["https://s.invalid/0"] * 3 * back + [right] * 3 * (4 - back))

    async def by_hand(self, *songs):
        """The songs as heard, (title, release group) each; returns what moves them, and the timeline as [title, songs]."""
        for title, group in songs:
            self.albums.history.add(dict(track_id=title, title=title, artist="Radiohead", album="Shazam's", artwork="https://s.invalid/x", cover="https://s.invalid/x",
                                         isrc=None, release_group=group, started="2026-03-22T10:00:00Z", heard="2026-03-22T10:03:00Z"))
        self.hub.history = self.albums.history

        async def call(method, path, **body):
            status, _, data = await self.request(method, "/api/plays/" + path, json.dumps(body).encode() if body else b"")
            return status, json.loads(data)

        async def shown():
            items = json.loads((await self.request("GET", "/api/timeline"))[2])["items"]
            return [(i["title"], len([s for s in i["songs"] if s["started"]]), i["chosen"]) if i["type"] == "album" else i["title"] for i in items[::-1]]
        return call, shown

    async def test_the_next_track_is_the_guess_while_shazam_does_not_know_it(self):
        names, start = ("Morning Tide", "Isotope", "Work I"), 1.7e9
        self.albums.saved.note(Album("mine", "Mine", "Kosuke Mine", editions=(tuple(map(titles, names)),), shown=(names,), lengths=((100, 200, 300),)))
        now = [start]
        self.hub.clock = lambda: now[0]
        self.hub.history = self.albums.history
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))

        def played(title, began, heard):
            now[0] = heard
            self.hub.history.add(dict(track_id=title, title=title, artist="Kosuke Mine", album="Mine", release_group="mine", cover="https://c.invalid/x",
                                      started=stamp(began), heard=stamp(heard)), began=began)

        def guess(at, outcome="no_match"):
            now[0] = start + at
            self.hub.record(dict(event="recognition", outcome=outcome))
            shown = self.hub.snapshot()
            return shown["listening"], shown["probably"] and (shown["probably"]["number"], shown["probably"]["title"], shown["probably"]["album"])
        with mock.patch("backend.api.ago", lambda play: now[0] - calendar.timegm(time.strptime(play["heard"], "%Y-%m-%dT%H:%M:%SZ"))):
            played("Morning Tide", start, start + 90)
            played("Isotope", start + 100, start + 290)
            self.assertEqual(guess(295), (True, None))  # its last seconds
            self.assertEqual(guess(400), (True, (3, "Work I", "Mine")))
            how_far = {"album_position": 400.0, "album_length": 600}  # for a cassette's tape
            self.assertEqual({k: self.hub.snapshot()["probably"][k] for k in how_far}, how_far)
            self.assertEqual((self.hub.album({"release_group": "mine"}), self.hub.album({"release_group": "other"})), (how_far, {}))
            self.assertEqual(guess(410, "quiet"), (False, None))
            self.assertEqual(guess(420), (True, (3, "Work I", "Mine")))
            self.assertFalse(self.hub.snapshot()["unreachable"])
            self.hub.record(dict(event="recognition", outcome="error", error="timed out"))
            self.assertTrue(self.hub.snapshot()["unreachable"])
            now[0] += 91
            self.assertEqual(self.hub.snapshot()["listening"], False)  # nothing was looked up since
            self.assertIsNone(self.hub.snapshot(False)["probably"])  # muted
            self.assertEqual(guess(700), (True, None))  # that track is over too
            played("Isotope", start + 1000, start + 1060)  # the needle was lifted halfway
            self.assertEqual(guess(1250), (True, None))
            played("Work I", start + 2000, start + 2290)  # the last track
            self.assertEqual(guess(2350), (True, None))

    async def test_the_guess_comes_soon_after_the_end_of_the_song_before(self):
        names, start = ("Chitlins con Carne", "Mule", "Soul Lament", "Midnight Blue"), 1.7e9
        self.albums.saved.note(Album("blue", "Midnight Blue", "Kenny Burrell", editions=(tuple(map(titles, names)),), shown=(names,), lengths=((330, 419, 163, 242),)))
        now = [start]
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history

        def heard(title, at, offset, outcome="new"):
            now[0] = start + at
            self.hub.record(dict(event="recognition", outcome=outcome, track_id=title, title=title, artist="Kenny Burrell", album="Midnight Blue", offset=offset))
            self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist="Kenny Burrell", album="Midnight Blue", release_group="blue", cover=None))

        def shown(until, answer="no_match", every=5):
            """What shows, each time it changes: (seconds, title, whether it is a guess)."""
            out = []
            while now[0] < start + until:
                now[0] += 1
                self.hub.record({"event": "level", "rms": 900})
                if (now[0] - start) % every == 0 and answer:
                    self.hub.record(dict(event="recognition", outcome=answer))
                told = self.hub.snapshot()
                at = told["title"] if told["playing"] else (told["probably"] or {}).get("title"), not told["playing"]
                if not out or out[-1][1:] != at:
                    out.append((round(now[0] - start), *at))
            return out
        with mock.patch("backend.api.ago", lambda play: 0):
            heard("Chitlins con Carne", -735, 5)
            heard("Chitlins con Carne", -415, 325, "same")
            heard("Mule", -400, 10)
            heard("Mule", 0, 410, "same")
            self.hub.record(dict(event="length", track_id="Mule", seconds=419))
            self.assertEqual(shown(150), [(1, "Mule", False), (30, "Soul Lament", True)])  # it ended after 9 s
            heard("Midnight Blue", 175, 3)
            self.assertEqual(shown(180), [(176, "Midnight Blue", False)])
            songs = json.loads((await self.request("GET", "/api/timeline"))[2])["items"][0]["songs"]
            self.assertEqual([(s["title"], s.get("played")) for s in songs], [("Midnight Blue", None), ("Soul Lament", True), ("Mule", None), ("Chitlins con Carne", None)])
            heard("Mule", 1000, 419)  # longer than its length says: nothing was asked since, or without an answer
            self.hub.record(dict(event="length", track_id="Mule", seconds=419))
            self.assertEqual(shown(1029, None), [(1001, "Mule", False)])
            self.assertEqual(shown(1060, "error"), [(1030, "Mule", False)])
            heard("Chitlins con Carne", 2000, 5)
            heard("Mule", 2330, 10)
            heard("Mule", 2760, 440, "same")
            self.assertEqual(shown(2790, None) + shown(2794, every=10), [(2761, "Mule", False), (2791, "Mule", False)])  # one miss
            heard("Mule", 2795, 475, "same")
            self.assertEqual(shown(2800), [(2796, "Mule", False)])

    async def test_when_to_flip_the_record(self):
        self.api.flips = lambda: True
        store, start = self.albums.saved, 1.7e9
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, first_release, several, editions) VALUES ('yes', 'Yessongs', 'Yes', '1973', 0, ?)",
                       (json.dumps([[[t, "Yes", s] for _, _, t, s in YESSONGS]]),))
        now, asked = [start], []
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history

        def get(path, **query):
            asked.append(query["release-group"])
            if len(asked) == 1:
                raise urllib.error.URLError("busy")
            return {"release-count": 1, "releases": [release(YESSONGS)]}

        def heard(title, at, offset=10, outcome="new"):
            now[0] = start + at
            self.hub.record(dict(event="recognition", outcome=outcome, track_id=title, title=title, artist="Yes", album="Yessongs", offset=offset))
            self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist="Yes", album="Yessongs", release_group="yes", cover=None))

        def flip(at, streaming=True):
            now[0] = start + at
            found = self.hub.snapshot(streaming)["flip"]
            return found and (found["left"], found["then"])

        async def looked_up():
            self.hub.snapshot()
            await self.api.learning
        sound = lambda at: (now.__setitem__(0, start + at), self.hub.record(dict(event="recognition", outcome="no_match")))
        with mock.patch.object(self.albums.mb, "get", get), mock.patch("backend.api.ago", lambda play: 0):
            heard("Your Move", 10)  # side four, from the first song on
            self.assertIsNone(flip(11))
            await looked_up()  # no answer: asked again for the next song only
            self.assertIsNone(flip(12))
            heard("Close to the Edge", 1010)  # the third record
            await looked_up()
            self.assertEqual((flip(1011), asked), ((1121 - 11, "flip"), ["yes", "yes"]))
            self.assertEqual(self.hub.snapshot()["place"], {"side": "E", "track": 1, "of": 1})
            heard("Close to the Edge", 2080, 1080, "same")
            self.assertEqual((flip(2090), flip(2090, False)), ((31, "flip"), None))  # muted: nothing
            self.assertEqual(flip(2121 + 60), (-60, "flip"))
            self.assertTrue(self.hub.snapshot()["flip"]["last_song"])  # the only one on that side
            sound(2121 + 100)  # the last groove, or talk
            self.assertEqual((flip(2121 + 120), self.hub.snapshot()["probably"]), ((-120, "flip"), None))
            self.assertIsNone(flip(2121 + 301))  # nobody did
            # Stopped halfway: nothing when the side would have been over, also with music from another room by then.
            confirmed = self.hub.confirmed["heard"]
            self.hub.confirmed["heard"] = start + 1700
            self.assertIsNone(flip(2121 + 60))
            self.hub.confirmed["heard"] = confirmed
            self.assertEqual(flip(2121 + 60), (-60, "flip"))
            heard("Yours Is No Disgrace", 3010, outcome="candidate")
            self.assertIsNone(flip(3011))
            self.assertIsNone(self.hub.snapshot()["place"])  # not sure of the song yet: not the place of the one before
            heard("Yours Is No Disgrace", 3020, 20)
            self.assertFalse(self.hub.snapshot()["flip"]["last_song"])
            self.assertEqual(flip(3020), (861 + 564 - 20, "side"))  # the first two records may still come
            self.assertEqual(len(asked), 2)
            self.assertEqual(self.hub.snapshot()["place"], {"side": "F", "track": 1, "of": 2})
            store.set_disc("yes", "stream")
            self.assertIsNone(flip(3021))
            self.assertIsNone(self.hub.snapshot()["place"])
            store.set_disc("yes", "cd")  # one side: the whole album
            self.assertEqual((flip(3021), self.hub.snapshot()["flip"]["last_song"]), ((861 + 564 - 21, "end"), False))
            heard("Starship Trooper", 3871)
            self.assertEqual((flip(3871), self.hub.snapshot()["flip"]["last_song"]), ((564 - 10, "end"), True))
            self.assertEqual(self.hub.snapshot()["place"], {"side": None, "track": len(YESSONGS), "of": len(YESSONGS)})
            self.assertEqual(self.hub.snapshot()["flip"]["length"], sum(s for *_, s in YESSONGS))
            self.assertIsNone(flip(3861 + 565))  # nothing to do then
        store.forget("yes")
        self.assertEqual((store.sides("yes"), store.rows("SELECT * FROM sides")), ([], []))

    async def test_the_year_a_saved_album_first_came_out(self):
        store, now, asked = self.albums.saved, [1.7e9], []
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history
        answers = [urllib.error.URLError("busy"), {"first-release-date": ""}, {"first-release-date": "1959-08-17"}]

        def get(path, **query):
            asked.append(path)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        def heard(title, album, group, display=True):
            now[0] += 10
            self.hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist="Yes", album="A remaster", offset=5))
            if display:
                self.hub.record(dict(event="display", outcome="cover", track_id=title, title=title, artist="Yes", album=album, release_group=group,
                                     cover="https://c.invalid/x"))
            return self.hub.snapshot()["year"]

        def saves(group, first):
            with store.open() as db:
                db.execute("INSERT INTO saved_albums (release_group, title, artist, first_release, several, editions) VALUES (?, ?, 'Yes', ?, 0, "
                           "'[[[\"One\", \"Yes\", 100], [\"Two\", \"Yes\", 100]]]')", (group, group, first))
        with mock.patch.object(self.albums.mb, "get", get), mock.patch("backend.api.ago", lambda play: 0):
            self.assertIsNone(heard("One", "yes", "yes"))  # not saved
            saves("yes", "1973-05-18")
            self.assertEqual(self.hub.snapshot()["year"], 1973)
            self.hub.covers_reported = True
            self.assertEqual(heard("Two", "yes", "yes", display=False), 1973)  # its own album is not known yet, but this one shows
            self.assertEqual(asked, [])
            saves("old", "")
            for want, wait in ((None, 0), (None, 3601), (1959, 3601)):  # no answer, not known, and at last
                now[0] += wait
                heard("Old", "old", "old")
                for _ in range(3):
                    self.hub.snapshot()  # asks once an hour, not every time
                await self.api.dating
                self.assertEqual(self.hub.snapshot()["year"], want)
            self.assertEqual((len(asked), store.released("old"), store.released("new")), (3, "1959-08-17", None))
            store.forget("old")
            self.assertIsNone(self.hub.snapshot()["year"])

    async def test_an_album_without_vinyl_is_looked_up_again_when_opened(self):
        # Miles '54: its vinyl edition was added to MusicBrainz two hours after the receiver had looked.
        store = self.albums.saved
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, '[]')", (OK,))
            db.execute("INSERT INTO sides VALUES (?, '[]')", (OK,))
        songs = [(1, number, f"Song {number}", 100) for number in ("A1", "A2", "B1")]
        cd = release([(1, str(i), *song[2:]) for i, song in enumerate(songs, 1)])
        cd["media"][0]["format"] = "CD"

        async def opened(answer):
            self.hub.clock = lambda at=self.hub.clock() + 3600: at
            with mock.patch.object(self.albums.mb, "get", **answer) as get:
                found = json.loads((await self.request("GET", f"/api/albums/{OK}/copies"))[2])
                if found.get("looked", 0) is None:  # what is known is there at once
                    found = json.loads((await self.request("GET", f"/api/albums/{OK}/copies?wait=1"))[2])
                json.loads((await self.request("GET", f"/api/albums/{OK}/copies"))[2])  # not again within the hour
            return [c["sides"] for c in found["copies"] if c["kind"] == "record"], found["asked"], [c.kwargs.get("fresh") for c in get.call_args_list]
        self.assertEqual(await opened({"side_effect": urllib.error.URLError("busy")}), ([], True, [True]))
        self.assertEqual(await opened({"return_value": {"release-count": 1, "releases": [cd]}}), ([], True, [True]))
        store.set_copies(OK, [{"kind": "cd", "sides": []}], 0)
        self.assertEqual((await opened({"side_effect": AssertionError}))[1:], (True, []))  # they said what they have
        store.set_copies(OK, [], 0)
        both = {"return_value": {"release-count": 2, "releases": [cd, release(songs)]}}
        self.assertEqual(await opened(both), ([[2, 1]], True, [True]))
        self.assertEqual(await opened({"side_effect": AssertionError}), ([[2, 1]], True, []))

    async def test_a_set_for_a_record_changer(self):
        store, path = self.albums.saved, f"/api/albums/{OK}/copies"
        songs = [[w, "Radiohead", 100] for w in ("One", "Two", "Three", "Four")]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)", (OK, json.dumps([songs])))
        def printed(*records):
            with store.open() as db:
                db.execute("INSERT OR REPLACE INTO sides VALUES (?, ?)", (OK, json.dumps([[[r, [[t, 100]]] for r, (t, *_) in zip(records_, songs)] for records_ in records])))
        async def ask(sent=None):
            status, _, body = await self.request("POST" if sent else "GET", path, json.dumps(sent).encode() if sent else b"")
            return status, json.loads(body)
        async def state():
            return [(c["have"], c.get("changer")) for c in (await ask())[1]["copies"]]
        printed((1, 1, 2, 2))
        lp, cd = {"kind": "record", "sides": [1, 1, 1, 1]}, {"kind": "cd", "sides": []}
        for bad in ({"changer": True, "copy": 0}, {"changer": True}):  # nobody said they have it
            self.assertEqual((await ask(bad))[0], 400)
        await ask({"copies": [cd, lp]})
        self.assertEqual(await state(), [(True, False), (True, None)])
        for bad in ({"changer": True, "copy": 0}, {"changer": 1, "copy": 1}, {"changer": True, "copy": 2}, {"changer": True, "copy": -1}, {"changer": True, "copy": True}, {"changer": True}):
            self.assertEqual((await ask(bad))[0], 400, bad)
        store.set_disc(OK, "stream")
        self.assertEqual((await ask({"changer": True, "copy": 1}))[0], 200)
        self.assertEqual((await state(), store.discs()[OK], store.copies[OK][1]), ([(True, True), (True, None)], "stream", 1))  # still shown as before
        # It stays when the copies are sent without it, as the page does, and through unsaving and a restart.
        await ask({"copies": [lp]})
        await ask({"copies": [lp, cd]})
        store.forget(OK), store.undo(OK)
        self.assertEqual((await state(), [c.get("changer") for c in type(store)(store.path).copies[OK][0]]), ([(True, True), (True, None)], [True, None]))
        # An edition that is listed that way needs no tick, and what someone says goes before it.
        printed((1, 2, 2, 1), (1, 1, 2, 2))
        await ask({"changer": False, "copy": 0})
        self.assertEqual((await state())[0], (True, False))
        await ask({"copies": []})
        self.assertEqual((await state())[0], (False, True))

    async def test_the_songs_by_side(self):
        store = self.albums.saved
        cd = ["One", "Two", "Three", "Four", "Only on the CD"]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)",
                       (OK, json.dumps([[[song, "Radiohead", 100] for song in cd]])))
        def printed(*editions):
            self.api.anew(OK)
            with store.open() as db:
                db.execute("INSERT OR REPLACE INTO sides VALUES (?, ?)", (OK, json.dumps([[[1, [[t, 100] for t in side]] for side in edition] for edition in editions])))
        def shelf():
            album = self.api.shelf()[0]
            return album["songs"], album.get("on_sides"), album.get("others"), album.get("songs_on")
        order = lambda: self.api.shelf()[0].get("inferred")
        async def ask(method="GET", more="", **sent):
            status, _, body = await self.request(method, f"/api/albums/{OK}/copies{more}", json.dumps(sent).encode() if sent else b"")
            return json.loads(body)
        lp, disc = {"kind": "record", "sides": [2, 2]}, {"kind": "cd", "sides": []}
        printed()
        self.assertEqual(shelf(), (cd, None, None, None))  # sides not known
        # In the order of the record, with what is only on the CD apart.
        printed([["Four", "Two"], ["Three", "One"]])
        self.assertEqual((shelf(), order()), ((["Four", "Two", "Three", "One"], [2, 2], ["Only on the CD"], None), False))
        await ask("POST", copies=[lp])
        self.assertEqual(shelf()[3], 0)
        # Of two editions with as many on each side, the one that was heard. Worked out again only when something new was.
        printed([["One", "Two"], ["Three", "Four"]], [["One", "Two"], ["Three", "Another"]])
        with mock.patch.object(store, "by_side", wraps=store.by_side) as worked:
            self.assertEqual((shelf()[0][3], shelf()[0][3], worked.call_count), ("Four", "Four", 1))
            self.albums.history.add(dict(track_id="1", title="Another", release_group=OK, started="2026-03-01T10:00:00Z"))
            self.assertEqual((shelf()[0][3], worked.call_count), ("Another", 2))
        # The songs are those of the copy that played last; what was heard tells which CD it is, and a CD has no sides.
        await ask("POST", copies=[lp, disc])
        await ask("POST", playing=1)
        with store.open() as db:
            db.execute("UPDATE saved_albums SET editions = ?", (json.dumps([[[song, "Radiohead", 100] for song in songs] for songs in (cd, [*cd, "Another"])]),))
        printed()
        self.assertEqual(shelf(), ([*cd, "Another"], None, None, 1))
        with store.open() as db:
            db.execute("UPDATE saved_albums SET editions = ?", (json.dumps([[[song, "Radiohead", 100] for song in cd]]),))
            db.execute("DELETE FROM plays")
        self.assertEqual(shelf(), (cd, None, None, None))  # nothing heard

    async def test_sides_someone_typed_are_looked_for_again(self):
        store, mb = self.albums.saved, self.albums.mb
        cd, lp, typed = ["One", "Two", "Three", "Four", "Bonus Song"], [["One", "Two"], ["Three", "Four"]], {"kind": "record", "sides": [3, 2]}
        edition = lambda *sides: [[1, [[t, 100] for t in side]] for side in sides]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)",
                       (OK, json.dumps([[[song, "Radiohead", 100] for song in cd]])))
            db.execute("INSERT INTO sides VALUES (?, ?)", (OK, json.dumps([edition(*lp)])))
        async def ask(method="GET", more="", **sent):
            return json.loads((await self.request(method, f"/api/albums/{OK}/copies{more}", json.dumps(sent).encode() if sent else b""))[2])
        async def looked():
            """What the page is told at first, and after it waited."""
            return (await ask()).get("looked", False), (await ask(more="?wait=1")).get("looked", False)
        shelf = lambda: [self.api.shelf()[0].get(key) for key in ("songs", "on_sides", "others", "inferred")]
        vinyl = lambda *numbers: release([(1, n, t, 100) for n, t in zip(numbers, ("Two", "One", "Three", "Four", "Bonus Song"))])
        right, wrong = vinyl("A1", "A2", "A3", "B1", "B2"), vinyl("A1", "A2", "B1", "B2")
        now = self.hub.clock()
        self.hub.clock = lambda: now
        # It is one of two records, and MusicBrainz has none like the other.
        await ask("POST", copies=[typed, {"kind": "record", "sides": [1, 4]}])
        self.assertEqual(shelf(), [cd, [3, 2], [], True])
        with mock.patch.object(mb, "get", side_effect=urllib.error.URLError("busy")) as get:
            self.assertEqual((await looked(), get.called), ((None, False), True))
        with mock.patch.object(mb, "get", return_value={"release-count": 1, "releases": [wrong]}) as get:
            now += AGAIN - 1
            self.assertEqual((await looked(), get.called), ((False, False), False))  # once an hour
            now += 1
            self.assertEqual((await looked(), get.call_count, store.vinyl(OK)), ((None, False), 1, [edition(*lp)]))  # what is known stays
        # On the second page, behind one with other sides.
        pages = lambda path, offset=0, **more: {"release-count": 2, "releases": [[wrong, right][offset]]}
        with mock.patch.object(mb, "get", side_effect=pages) as get:
            now += AGAIN
            self.assertEqual((await looked(), get.call_count), ((None, True), 2))
            self.assertEqual(shelf(), [["Two", "One", "Three", "Four", "Bonus Song"], [3, 2], [], False])
            await ask("POST", copies=[typed])
            now += AGAIN
            self.assertEqual(("looked" in await ask(), get.call_count), (False, 2))  # known now
        self.assertEqual(sorted(len(tracks) for sides in store.vinyl(OK) for _, tracks in sides), [2, 2, 2, 3])
        # Switched to the CD while MusicBrainz is asked, and it has nothing: what is known stays.
        known = store.vinyl(OK)
        await ask("POST", copies=[{"kind": "record", "sides": [1, 4]}])
        def switched(*_, **more):
            store.set_copies(OK, [{"kind": "cd", "sides": []}])
            return {"release-count": 0, "releases": []}
        with mock.patch.object(mb, "get", side_effect=switched):
            now += AGAIN
            self.assertEqual((await looked(), store.vinyl(OK)), ((None, False), known))

    def test_songs_that_are_not_on_a_record(self):
        not_on = lambda names, *tracks: saved.not_on(names, [[title] for title in tracks])
        self.assertEqual(not_on(["Doxy (alternate take)", "Doxy", "Oleo", "Oleo (live)", "Extra"], "Doxy", "Oleo"), ["Doxy (alternate take)", "Oleo (live)", "Extra"])
        self.assertEqual(not_on(["But Not for Me (take 1)", "But Not for Me (take 2)"], "But Not for Me (Take 2)"), ["But Not for Me (take 1)"])
        self.assertEqual(not_on(["Sweetest Goodbye", "Sunday Morning", "Songbird"], "Sweetest Goodbye / Sunday Morning", "Songbird (Remastered)"), [])
        self.assertEqual(not_on(["What the World Needs Know Is Love", "Blue Moon", "Blue Moon"], "What the World Needs Now Is Love", "Blue Moon"), ["Blue Moon"])

    async def test_the_copies_someone_has(self):
        store, path = self.albums.saved, f"/api/albums/{OK}/copies"
        songs = [[f"Song {w}", "Radiohead", 100] for w in "one two three four five six".split()]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)",
                       (OK, json.dumps([songs[:4], songs])))
        vinyl = release([(1, "A1", *songs[0][::2]), (1, "A2", *songs[1][::2]), (1, "B1", *songs[2][::2]), (1, "B2", *songs[3][::2])])
        lp, cd, longer, typed = ({"kind": k, "sides": s} for k, s in (("record", [2, 2]), ("cd", [4]), ("cd", [6]), ("record", [2, 1, 2, 1])))

        async def ask(method="GET", sent=None, **more):
            status, _, body = await self.request(method, path, json.dumps(sent).encode() if sent else b"", **more)
            return status, json.loads(body)
        tick = lambda *copies: ask("POST", {"copies": copies})
        any_cd = {"kind": "cd", "sides": []}  # its songs tell which one
        listed = lambda *had: [c | ({"changer": False, "typed": True} if c is typed else {}) | {"have": c in had} for c in (lp, *([typed] if typed in had else []), any_cd, *(c for c in (cd, longer) if c in had))]
        guess = {"sides": [2, 2], "after": [], "learned": False, "sure": False, "straight": False}
        with mock.patch.object(self.albums.mb, "get", side_effect=urllib.error.URLError("busy")):
            self.assertEqual((await ask())[1], {"copies": [any_cd | {"have": False}], "songs": [4, 6], "asked": False,
                                                 "chosen": False, "detected": None, "discogs": False})
        with mock.patch.object(self.albums.mb, "get", return_value={"release-count": 1, "releases": [vinyl]}) as get:
            self.assertEqual((await ask())[1], {"copies": listed(), "songs": [4, 6], "asked": True, "chosen": False, "detected": guess, "discogs": False, "looked": True})
            await ask()
            self.assertEqual(get.call_count, 1)  # kept
        # The page with all albums says it too, and works it out again only after another play.
        side = lambda: [(a["disc"], a["sides"], a["copies"]) for a in self.api.shelf()]
        with mock.patch.object(self.api, "detected", wraps=self.api.detected) as worked:
            self.assertEqual((side(), side()), ([("record", [2, 2], [])],) * 2)
            with store.open() as db:
                db.execute("INSERT INTO plays (title, artist, started, began, release_group) VALUES ('Song one', 'Radiohead', '2026-11-01T00:00:00Z', 1000, ?)", (OK,))
            self.assertEqual((side(), worked.call_count), ([("record", [2, 2], [])], 2))
            store.set_disc(OK, "stream")
            self.assertEqual(side(), [("stream", None, [])])
            store.set_disc(OK, None)
        with store.open() as db:
            db.execute("DELETE FROM plays WHERE release_group = ?", (OK,))
        self.assertEqual((await ask(token="wrong" * 5))[0], 401)
        self.assertEqual((await ask("POST", {"copies": [lp]}, token="wrong" * 5))[0], 401)
        self.assertEqual((await self.request("DELETE", path))[0], 405)
        self.assertEqual((await self.request("GET", f"/api/albums/{HITS}/copies"))[0], 404)
        for bad in ({}, {"playing": 0}, {"copies": 3}, {"copies": [1]}, {"copies": [lp | {"kind": "tape"}]}, {"copies": [cd | {"sides": [5]}]}, {"copies": [lp | {"sides": [2, 100]}]}, {"copies": [lp | {"sides": [1] * 27}]},
                    {"copies": [lp | {"sides": [4]}]}, {"copies": [cd | {"sides": [2, 2]}]}, {"copies": [lp | {"sides": []}]}, {"copies": [cd | {"sides": None}]}, {"copies": [lp | {"sides": [5, -1]}]},
                    {"copies": [lp | {"sides": [True, 3]}]}, {"copies": [lp | {"sides": "22"}]}, {"copies": [{}]}, {"copies": [lp | {"sides": [1, n]} for n in range(1, 12)]}):
            self.assertEqual((await ask("POST", bad))[0], 400, bad)
        self.assertEqual(store.copies, {})
        self.assertEqual(await tick(longer, typed, typed), (200, {"ok": True, "copies": [longer, typed]}))
        self.assertEqual((await ask())[1]["copies"], listed(longer, typed))
        shelf = await asyncio.to_thread(self.api.shelf)
        self.assertEqual((shelf[0]["copies"], shelf[0]["disc"], shelf[0]["sides"]), ([longer, typed], "record", None))  # the record, though ticked after the CD
        self.assertEqual((await ask("POST", {"playing": 1}))[0], 200)
        self.assertEqual((store.copies[OK][1], store.discs()[OK]), (1, "record"))
        await tick(lp, typed)  # the one that played stays that
        self.assertEqual(store.copies[OK], ([lp, typed], 1))
        for bad in (2, -1, True, "0"):
            self.assertEqual((await ask("POST", {"playing": bad}))[0], 400)
        await tick()
        self.assertEqual((store.copies, (await ask())[1]["copies"]), ({}, listed()))
        # Without copies it is shown as before the first one, also after a restart; a choice made since then stays.
        for before, since, after in ((None, None, None), ("stream", None, "stream"), ("stream", "cassette", "cassette")):
            with store.open() as db:
                db.execute("DELETE FROM discs")
            if before:
                store.set_disc(OK, before)
            await tick(cd)
            await tick(cd, lp)
            store.copies = saved.SavedAlbums(store.path).copies
            if since:
                store.set_disc(OK, since)
            await tick()
            self.assertEqual(store.discs().get(OK), after)
        # What it is can be left to the receiver again; that forgets the copies and the disc.
        await tick(any_cd)
        self.assertEqual((store.copies[OK][0], store.discs()[OK], (await ask())[1]["chosen"]), ([any_cd], "cd", True))
        path = f"/api/albums/{OK}/disc"
        for bad in ({}, {"disc": ""}, {"disc": "tape"}):
            self.assertEqual((await ask("POST", bad))[0], 400)
        self.assertEqual(await ask("POST", {"disc": None}), (200, {"ok": True, "disc": None}))
        self.assertEqual((store.copies, saved.SavedAlbums(store.path).copies, store.discs(), store.rows("SELECT * FROM before_copies")), ({}, {}, {}, []))
        # What was heard of it: turned after song two.
        with store.open() as db:
            for title, began in (("Song one", 1000), ("Song two", 1100), ("Song three", 1240), ("Song four", 1340)):
                db.execute("INSERT INTO plays (title, artist, began, started, release_group) VALUES (?, 'Radiohead', ?, '2026-03-26T00:00:00Z', ?)", (title, began, OK))
        path = f"/api/albums/{OK}/copies"
        self.assertEqual((await ask())[1]["detected"], guess | {"after": [2], "sure": True})

    async def test_undo_puts_a_forgotten_album_back_as_it_was(self):
        store, path = self.albums.saved, f"/api/albums/{OK}"
        await self.request("POST", path)
        with store.open() as db:
            db.execute("UPDATE saved_albums SET art = 'https://ia.invalid/picked.jpg', cover = ?, saved = '2026-01-01T00:00:00Z'", (JPEG + b"2",))
        rows = lambda: [sorted(store.rows(f"SELECT * FROM {t}")) for t in ("saved_albums", "saved_names", "sides")]
        before = rows()
        undo = json.dumps({"undo": True}).encode()
        self.assertEqual((await self.request("POST", path, undo))[0], 404)  # nothing forgotten
        await self.request("DELETE", path)
        self.assertEqual((await self.request("POST", path, undo, token="wrong" * 5))[0], 401)
        with mock.patch.object(self.albums.mb, "get", side_effect=urllib.error.URLError("busy")):  # it needs no internet
            self.assertEqual((await self.request("POST", path, undo))[0], 200)
        self.assertEqual(rows(), before)
        self.assertEqual((await self.request("POST", path, undo))[0], 404)

    async def test_the_timeline_says_that_it_learns_the_sides(self):
        """A record MusicBrainz has no vinyl edition of (Love Actually): there is no countdown yet, and typing the sides in gives one."""
        self.api.flips = lambda: True
        store, start, now = self.albums.saved, 1.7e9, [1.7e9]
        songs = [[f"Song {w}", "Radiohead", 100] for w in "one two three four".split()]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)", (OK, json.dumps([songs])))
            db.execute("INSERT INTO sides VALUES (?, '[]')", (OK,))
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history
        self.api.settings = None

        async def listen(began, turned, upto=4):
            out = []
            for i, (title, artist, _) in enumerate(songs[:upto]):
                now[0] = start + began + 100 * i + (40 if turned and i > 1 else 0)
                self.hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist=artist, album="OK", offset=0))
                self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist=artist, album="OK", release_group=OK, cover=None))
                out.append((await said(), bool(self.hub.snapshot()["flip"])))
            return out

        async def said():
            return json.loads((await self.request("GET", "/api/timeline"))[2])["items"][0].get("learning")
        with mock.patch("backend.api.ago", lambda play: 0):
            self.assertEqual(await listen(0, True), [(False, False), (True, False), (False, True), (False, True)])  # the first flip tells enough to count down
            told = await listen(1000000, True)
            self.assertEqual(told[1:], [(False, True)] * 3)  # the countdown says it all
            self.api.flips = lambda: False
            self.assertFalse(await said())
            self.api.flips = lambda: True
            with store.open() as db:
                db.execute("DELETE FROM plays")
            await listen(2000000, True, upto=2)
            self.assertTrue(await said())
            await self.request("POST", f"/api/albums/{OK}/copies", json.dumps({"copies": [{"kind": "record", "sides": [2, 2]}]}).encode())
            self.assertEqual((await said(), self.hub.snapshot()["flip"]["then"]), (False, "flip"))  # typed in, while it plays
            await self.request("POST", f"/api/albums/{OK}/copies", b'{"copies": []}')
            with store.open() as db:
                db.execute("DELETE FROM plays")
            self.assertEqual([one for one, _ in await listen(3000000, False)][1:], [True, True, False])  # straight through: a stream

    async def test_a_record_next_to_a_stream(self):
        """Seen live: an album first heard as a stream, then bought. Picking the record took the stream away, as only records and CDs
        could be two copies."""
        self.api.flips = lambda: True
        store, start, now = self.albums.saved, 1.7e9, [1.7e9]
        songs = [[f"Song {w}", "Radiohead", 100] for w in "one two three four".split()]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)", (OK, json.dumps([songs])))
            db.execute("INSERT INTO sides VALUES (?, ?)", (OK, json.dumps([[[1, [["Song one", 100], ["Song two", 100]]], [1, [["Song three", 100], ["Song four", 100]]]]])))
        lp, stream = {"kind": "record", "sides": [2, 2]}, {"kind": "stream", "sides": []}
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history
        self.api.settings = None

        def heard(n, at):
            now[0] = start + at
            title, artist, _ = songs[n - 1]
            self.hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist=artist, album="OK", offset=0))
            self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist=artist, album="OK", release_group=OK, cover=None))
            said = self.hub.snapshot()
            return said["flip"] and said["flip"]["then"], said["copies"]["playing"], store.discs()[OK]
        store.set_disc(OK, "stream")
        path = f"/api/albums/{OK}/copies"
        status, _, body = await self.request("POST", path, json.dumps({"copies": [stream, lp]}).encode())
        self.assertEqual((status, json.loads(body)["copies"], store.discs()[OK]), (200, [stream, lp], "record"))
        shelf = await asyncio.to_thread(self.api.shelf)
        self.assertEqual((shelf[0]["copies"], shelf[0]["disc"]), ([stream, lp], "record"))
        for bad in ([5], [2, 2], None):
            self.assertEqual((await self.request("POST", path, json.dumps({"copies": [{"kind": "stream", "sides": bad}]}).encode()))[0], 400)
        with mock.patch("backend.api.ago", lambda play: 0):
            self.assertEqual([heard(1, 0), heard(2, 100)], [("flip", 1, "record")] * 2)
            self.assertEqual([heard(3, 200), heard(4, 300)], [(None, 0, "stream")] * 2)  # played on where a record is turned: nothing to flip
            self.assertEqual([heard(1, 90000), heard(2, 90100)], [(None, 0, "stream")] * 2)  # as the last time
            self.assertEqual([heard(3, 90240), heard(4, 90340)], [("last", 1, "record")] * 2)  # turned
        await self.request("POST", path, json.dumps({"copies": [stream]}).encode())
        self.assertEqual((store.copies[OK], store.discs()[OK]), (([stream], 0), "stream"))

    async def test_sides_typed_for_a_record_that_is_not_listed(self):
        """Seen live: 6+6 was refused for an album listed with 15 songs, so the countdown went by a version of 8+7, and so did the timeline."""
        self.api.flips = lambda: True
        store, now, path = self.albums.saved, [1.7e9], f"/api/albums/{OK}/copies"
        words = "one two three four five".split()
        songs = [[f"Song {w}", "Radiohead", 100] for w in words]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)", (OK, json.dumps([songs])))
            db.execute("INSERT INTO sides VALUES (?, ?)", (OK, json.dumps([[[1, [[t, n] for t, _, n in songs[:3]]], [1, [[t, n] for t, _, n in songs[3:]]]]])))
        self.hub.clock, self.hub.history, self.api.settings = lambda: now[0], self.albums.history, None
        typed, order = {"kind": "record", "sides": [2, 2]}, (0, 2, 4, 1)
        status, _, body = await self.request("POST", path, json.dumps({"copies": [typed]}).encode())
        self.assertEqual((status, json.loads(body)["copies"]), (200, [typed]))

        def spin(start):
            out = []
            for i, n in enumerate(order):
                now[0] = start + 100 * i + 40 * (i > 1)
                title = songs[n][0]
                self.hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist="Radiohead", album="OK", offset=0))
                self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist="Radiohead", album="OK", release_group=OK, cover=None))
                flip = self.hub.snapshot()["flip"]
                out.append(flip and (flip["then"], round(flip["left"]), flip.get("about", False)))
            return out
        hint = lambda answer: {k for k in ("learning", "another") if json.loads(answer[2]).get(k)}
        with mock.patch("backend.api.ago", lambda play: 0), mock.patch.object(self.albums.mb, "get", side_effect=urllib.error.URLError("busy")):
            self.assertEqual(hint(await self.request("GET", path)), {"learning"})
            self.assertEqual(self.api.shelf()[0]["songs"], [s[0] for s in songs])  # nothing is known yet
            self.assertEqual(spin(1.7e9), [("flip", 200, True), ("flip", 100, False), ("last", 200, True), ("last", 100, False)])
            self.assertEqual(hint(await self.request("GET", path)), set())
            album = self.api.shelf()[0]
            self.assertEqual((album["songs"], album["on_sides"], album["others"], album["inferred"]), ([songs[n][0] for n in order], [2, 2], ["Song four"], False))
            self.assertEqual(spin(1.7e9 + 90000), [("flip", 200, False), ("flip", 100, False), ("last", 200, False), ("last", 100, False)])
            item = (await self.api.timeline(0))["items"][0]
            self.assertEqual((item["tracks"], [(s["number"], s["title"]) for s in item["songs"]][::-1]), (4, [(i, songs[n][0]) for i, n in enumerate(order, 1)]))

    async def test_the_albums_page_says_when_a_copy_seems_to_be_another(self):
        store = self.albums.saved
        songs = [[f"Song {w}", "Radiohead", 100] for w in "one two three four".split()]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)", (OK, json.dumps([songs])))
            db.execute("INSERT INTO sides VALUES (?, ?)", (OK, json.dumps([[[1, [["Song one", 100], ["Song two", 100]]], [1, [["Song three", 100], ["Song four", 100]]]]])))
            for i, n in enumerate((0, 2, 1)):
                db.execute("INSERT INTO plays (title, artist, began, started, release_group) VALUES (?, 'Radiohead', ?, '2026-03-26T00:00:00Z', ?)", (songs[n][0], 1000 + 100 * i, OK))

        async def said():
            return json.loads((await self.request("GET", f"/api/albums/{OK}/copies"))[2]).get("another")
        self.assertIsNone(await said())  # nobody picked one
        for copy, want in (({"kind": "record", "sides": [2, 2]}, True), ({"kind": "cd", "sides": []}, None), ({"kind": "stream", "sides": []}, None)):
            store.set_copies(OK, [copy])
            self.assertEqual(await said(), want)

    async def test_which_copy_plays_comes_from_the_songs_and_the_pauses(self):
        self.api.flips = lambda: True
        store, start, now = self.albums.saved, 1.7e9, [1.7e9]
        songs = [[f"Song {w}", "Radiohead", 100] for w in "one two three four five six".split()]
        with store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'OK', 'Radiohead', 0, ?)",
                       (OK, json.dumps([songs[:4], songs])))
            db.execute("INSERT INTO sides VALUES (?, ?)", (OK, json.dumps([[[1, [["Song one", 100], ["Song two", 100]]],
                                                                          [1, [["Song three", 100], ["Song four", 100]]]]])))
        lp, cd, longer = {"kind": "record", "sides": [2, 2]}, {"kind": "cd", "sides": [4]}, {"kind": "cd", "sides": [6]}
        self.hub.clock, self.hub.history = lambda: now[0], self.albums.history
        self.api.settings = None

        def heard(n, at):
            now[0], title = start + at, songs[n - 1][0]
            self.hub.record(dict(event="recognition", outcome="new", track_id=title, title=title, artist="Radiohead", album="OK", offset=0))
            self.hub.record(dict(event="display", outcome="kept", track_id=title, title=title, artist="Radiohead", album="OK", release_group=OK, cover=None))
            return says()

        def says():
            found = self.hub.snapshot()
            return found["flip"] and (found["flip"]["then"], found["flip"]["left"]), (found["copies"] or {}).get("playing"), store.discs().get(OK)
        with mock.patch("backend.api.ago", lambda play: 0):
            store.set_copies(OK, [lp, longer])
            self.assertEqual(heard(1, 0), (("flip", 200), 0, "record"))
            self.assertEqual(self.hub.snapshot()["copies"], {"release_group": OK, "list": [lp, longer], "playing": 0})
            heard(2, 100)
            self.assertEqual(heard(3, 200), (("end", 400), 1, "cd"))  # no pause: the CD
            self.assertEqual(self.api.newest()[1]["length"], 600)  # the timeline's "ends around" as well
            # The next listen starts as the last one, until it is turned over.
            self.assertEqual(heard(1, 1000000), (("end", 600), 1, "cd"))
            heard(2, 1000100)
            self.assertEqual(heard(3, 1000240), (("last", 200), 0, "record"))
            self.assertEqual(self.api.newest()[1]["length"], 400)
            # Picked by hand, it stays for this listen, whatever is heard.
            path = f"/api/albums/{OK}/copies"
            self.assertEqual((await self.request("POST", path, b'{"playing": 1}'))[0], 200)
            self.assertEqual(says(), (("end", 400), 1, "cd"))
            self.assertEqual(heard(4, 1000340), (("end", 300), 1, "cd"))
            heard(1, 2000000), heard(2, 2000100)
            self.assertEqual(heard(3, 2000240)[1:], (0, "record"))
            await self.request("POST", path, json.dumps({"copies": [lp]}).encode())  # one copy: nothing to switch
            self.assertEqual(says(), (("last", 200), None, "record"))
            store.set_disc(OK, "cd")  # shown as one by hand: no flips
            self.assertEqual(says()[0][0], "end")
            store.set_disc(OK, "record")
            # A stream of a record someone has: to the end of the album, and the next listen is the record again.
            heard(1, 3000000), heard(2, 3000100)
            self.assertEqual(heard(3, 3000200), (("end", 200), None, "record"))
            self.assertEqual(heard(1, 4000000), (("flip", 200), None, "record"))
            await self.request("POST", path, json.dumps({"copies": [cd, longer]}).encode())
            heard(2, 4000100), heard(3, 4000200), heard(4, 4000300)
            self.assertEqual(says(), (("end", 100), 0, "cd"))
            with mock.patch.object(store, "set_copies", side_effect=sqlite3.OperationalError("disk is full")):  # the page goes on
                self.assertEqual(heard(5, 4000400), (("end", 200), 1, "cd"))  # a song only the longer one has
            self.assertEqual(store.copies[OK][1], 0)
            self.assertEqual((heard(6, 4000500), store.copies[OK][1]), ((("end", 100), 1, "cd"), 1))
            store.set_disc(OK, "stream")
            self.assertEqual(says(), (None, 1, "stream"))
            self.api.settings = mock.Mock(settings=mock.Mock(get=lambda name: "songs", disc=lambda kind: "record"))
            self.assertEqual(self.hub.snapshot()["copies"], None)  # "Show each song"
            self.api.settings = None

    async def test_an_album_is_found_and_saved_before_it_ever_played(self):
        find = lambda text, **more: self.request("GET", "/api/albums/find?q=" + urllib.parse.quote(text), **more)
        albums = lambda answer: [(a["title"], a["year"], a["type"], a["saved"]) for a in json.loads(answer[2])["albums"]]
        ok, hits = ("OK Computer", "1997", "", False), ("Radiohead: The Best Of", "2008", "Compilation", False)
        with mock.patch.dict(test_albums.GROUPS[HITS], editions=[GROUPS[HITS]["tracks"]] * 3):
            self.assertEqual(albums(await find("radiohead")), [hits, ok])  # the one with the most editions first
        self.assertEqual(self.albums.fake.paths, ["/ws/2/release-group"])  # one request
        self.assertIn("status:official AND NOT primarytype:single", self.albums.fake.queries[0])
        self.assertEqual((albums(await find(" ")), len(self.albums.fake.paths)), ([], 1))
        for kind in ("release-group", "release"):
            self.albums.fake.paths.clear()
            self.assertEqual(albums(await find(f"https://musicbrainz.org/{kind}/{OK}")), [ok])
            self.assertEqual(len(self.albums.fake.paths), 1)
        self.assertEqual((await self.request("POST", f"/api/albums/{OK}"))[0], 200)
        found = json.loads((await find("ok computer"))[2])["albums"]
        self.assertEqual(found, [dict(release_group=OK, title="OK Computer", artist="Radiohead", year="1997", type="", saved=True,
                                      cover=saved.cover_path(OK, f"https://ia.invalid/{OK}-front-250.jpg"))])
        self.albums.start(online=False)  # when it plays, it is known without a lookup
        self.assertEqual((self.albums.play("Airbag", "Radiohead"), self.albums.current.reason), ("OK Computer", "saved album"))

    async def test_who_may_search_and_when_it_ends(self):
        path = "/api/albums/find?q=radiohead"
        self.assertEqual([(await self.request(*r))[0] for r in (("POST", path), ("DELETE", path), ("OPTIONS", path))], [405, 405, 204])
        self.assertEqual((await self.request("GET", path, token="wrong" * 5))[0], 401)
        real = self.albums.mb.aside

        def typed_on(wanted):
            self.api.finding = object()  # another search started
            return real(wanted)
        with mock.patch.object(self.albums.mb, "aside", typed_on):
            self.assertEqual((await self.request("GET", path))[0], 502)
        self.assertEqual(self.albums.fake.paths, [])
        self.albums.start(online=False)
        await self.serve(TOKEN)
        status, _, data = await self.request("GET", path)
        self.assertEqual((status, json.loads(data)), (502, {"ok": False, "error": "could not finish: URLError"}))
        self.albums.mb.urlopen = mock.Mock(side_effect=urllib.error.HTTPError("https://mb.invalid", 503, "busy", {}, io.BytesIO()))
        self.assertEqual(json.loads((await self.request("GET", path))[2])["error"], "could not finish: HTTP 503")
        await self.serve(None)
        self.assertEqual((await self.request("GET", path))[0], 404)

    def test_the_order_of_what_a_search_finds(self):
        by = lambda title, artist, count: dict(id=title + artist, title=title, count=count, **{"artist-credit": [{"name": artist}]})
        groups = [by("Third Kind of Blue", "Third Kind", 2), by("Kind of Blue: Live", "Miles Davis", 90), by("Kind Of Blue", "Swiss Blues", 1), by("Kind of Blue", "Miles Davis", 80)]
        library = mock.Mock(get=lambda path, **query: {"release-groups": groups})
        found = lambda text, limit=9: [(g["title"], g["count"]) for g in regroup.searched(library, text, limit)]
        self.assertEqual(found("kind of blue"), [("Kind of Blue", 80), ("Kind Of Blue", 1), ("Kind of Blue: Live", 90), ("Third Kind of Blue", 2)])
        self.assertEqual(found("Swiss Blues kind of blue", 1), [("Kind Of Blue", 1)])  # by few, but just what was typed

    async def test_what_the_albums_page_shows(self):
        await self.request("POST", f"/api/albums/{OK}")
        await self.request("POST", f"/api/albums/{HITS}")
        await self.request("POST", f"/api/albums/{HITS}/disc", b'{"disc": "cd"}')
        for day in (3, 1, 2, 4):
            play = self.albums.history.add(dict(track_id=str(day), title="Airbag", release_group=OK, started=f"2026-03-0{day}T10:00:00Z"))
        self.albums.history.remove(play)
        status, _, data = await self.request("GET", "/api/albums", token=None)
        shown = json.loads(data)
        self.assertEqual((status, shown["can_save"], shown["discs"]), (200, True, ["record"]))
        self.assertEqual({a["title"]: (a["songs"], a["tracks"], a["disc"], a["last"]) for a in shown["albums"]}, {
            "OK Computer": (GROUPS[OK]["tracks"], 4, "record", "2026-03-03T10:00:00Z"),
            "Radiohead: The Best Of": (GROUPS[HITS]["tracks"], 3, "cd", None)})

    async def test_songs_put_on_an_album_by_hand(self):
        call, shown = await self.by_hand(("Airbag", None), ("Waltz", None), ("Paranoid Android", HITS), ("Karma Police", HITS))
        before = await shown()
        with mock.patch.dict(test_albums.SEARCH, {(t, "Radiohead"): [OK, HITS] for t in ("paranoid android", "karma police")} | {("airbag", "Radiohead"): [OK]}):
            status, found = await call("GET", "1,3,4/albums")
            self.assertEqual((status, [(a["title"], a["songs"], a["ordered"], a["saved"]) for a in found["albums"]]), (200, [
                ("OK Computer", {"1": 1, "3": 2, "4": 3}, True, False), ("Radiohead: The Best Of", {"3": 1, "4": 3}, True, False)]))
            near = (await call("GET", "3,4/albums?near=1,2"))[1]["albums"]  # both have the two; one also the song before them
            self.assertEqual([(a["title"], a["near"]) for a in near], [("OK Computer", {"1": 1}), ("Radiohead: The Best Of", {})])
        for text in ("best%20radiohead", f"https://musicbrainz.org/release-group/{HITS}", f"musicbrainz.org/release/{HITS}?x"):
            self.assertEqual([a["title"] for a in (await call("GET", "1/albums?q=" + text))[1]["albums"]], ["Radiohead: The Best Of"], text)
        self.assertEqual((await call("GET", "1/albums?q=%22%29"))[1]["albums"], [])
        status, done = await call("POST", "1,2,3,4/album", release_group=OK, save=True)
        self.assertEqual((status, done["moved"], await shown()), (200, 3, [("OK Computer", 4, True)]))  # the waltz is between them
        self.assertEqual([p["release_group"] for p in self.albums.history.plays(9)], [OK, OK, None, OK])
        self.assertEqual([a["title"] for a in self.albums.saved.list()], ["OK Computer"])
        self.assertEqual((await call("POST", "1/album", undo=done["undo"]))[0], 200)
        self.assertEqual((await shown(), self.albums.saved.list()), (before, []))
        self.assertEqual((await call("POST", "1/album", undo=done["undo"]))[0], 400)  # once
        # Not saved, with a song that is not on its track list; then all on their own.
        self.assertEqual((await call("POST", "1,2/album", release_group=OK, all=True))[1]["moved"], 2)
        self.assertEqual((await shown(), self.albums.saved.list()), ([("OK Computer", 2, True), ("Shazam's", 2, False)], []))
        self.assertEqual((await call("POST", "1,2,3,4/album", release_group=None))[0], 200)
        self.assertEqual(await shown(), ["Airbag", "Waltz", "Paranoid Android", "Karma Police"])

    async def test_a_song_shazam_names_wrong_is_remembered(self):
        """Shazam calls "Four", the first song of Miles '54, "Four in One", and it was put on the album by hand."""
        call, shown = await self.by_hand(("Airbus", None), ("Paranoid Android", None), ("Karma Police", None), ("Waltz", None))
        store, history = self.albums.saved, self.albums.history
        for play, isrc in ((1, "GB1"), (4, "GB4")):
            history.update(play, isrc=isrc)
        history.update(4, artist="Someone Else")
        heard = lambda: self.albums.mb.resolve(song("Airbus", "Radiohead", isrc="GB1"))
        await call("POST", "1,2,3,4/album", release_group=OK, save=True)
        self.assertEqual(store.names(), {})  # only when someone says that all are on it
        _, done = await call("POST", "1,2,3,4/album", release_group=OK, all=True)
        self.assertEqual(store.names(), {"GB1": titles(GROUPS[OK]["tracks"][0])})  # not the last one, which is by someone else
        self.assertEqual(heard().group_id, OK)  # the next time from the first song on
        await call("POST", "1/album", undo=done["undo"])
        self.assertEqual(store.names(), {})
        # Dropped on the album alone: the songs that are on it tell which one it is, and only that one is moved.
        await call("POST", "1/album", release_group=None)
        await call("POST", "4/album", release_group=None)
        _, done = await call("POST", "1/album?near=2,3", release_group=OK, all=True)
        self.assertEqual((done["moved"], store.names()), (1, {"GB1": titles(GROUPS[OK]["tracks"][0])}))
        await call("POST", "1/album", undo=done["undo"])
        # A song too many between two tracks, or two unknown ones in a row, could be any.
        album, tracks = mock.Mock(artist="Radiohead", by=""), list("abcdef")
        play = lambda i, title="": dict(id=i, isrc=str(i), artist="Radiohead", title=title)
        for songs, named in (({2: 2}, [("1", "a")]), ({1: 1, 3: 3}, [("2", "b")]), ({1: 5}, [("2", "f")]), ({1: 1, 3: 2}, []), ({1: 1, 4: 4}, []), ({2: 3}, [])):
            self.assertEqual(regroup.misnamed([play(i) for i in range(1, max(2, *songs) + 1)], album, dict(songs=songs, tracks=tracks)), named, songs)
        # Moved alone, the one track whose whole name is in Shazam's; not when two are, or it was heard itself.
        for title, tracks, songs, named in (("Four In One", ["Four", "Solar", "Oleo"], {}, ["Four"]), ("Four In One", ["Four", "One", "Oleo"], {}, []),
                                            ("Fourteen", ["Four", "Solar", "Oleo"], {}, []), ("Four In One", ["Solar", "Four", "Oleo"], {2: 2, 3: 3}, ["Solar"]),
                                            ("Four In One", ["Solar", "Oleo", "Airegin", "Four"], {2: 4}, [])):
            plays = [play(1, title), *(play(i) for i in songs)]
            self.assertEqual([name for _, name in regroup.misnamed(plays, album, dict(songs=songs, tracks=tracks))], named, (title, tracks))

    async def test_albums_heard_before_are_offered_while_musicbrainz_is_busy(self):
        # Seen live: 13 of 20 searches for the right album ended with "busy", though it had played minutes before.
        call, shown = await self.by_hand(("Airbag", HITS), ("Paranoid Android", HITS))
        mb, store = self.albums.mb, self.albums.saved
        album = mb.group(OK)
        mb.editions(album)
        store.note(album)
        busy = mock.Mock(side_effect=urllib.error.HTTPError("x", 503, "busy", {}, None))
        with mock.patch.object(mb, "ask", busy):
            for query in ("", "&q=computer%20ok"):
                status, found = await call("GET", "1,2/albums?known=1" + query)
                self.assertEqual((status, [(a["title"], a["songs"]) for a in found["albums"]]), (200, [("OK Computer", {"1": 1, "2": 2})]))
            self.assertEqual((await call("GET", "1,2/albums?known=1&q=computers"))[1]["albums"], [])
            busy.assert_not_called()
            self.assertEqual((await call("GET", "1,2/albums"))[0], 502)
            status, done = await call("POST", "1,2/album", release_group=OK, save=True)
            self.assertEqual((status, done["moved"], done["saved"], await shown()), (200, 2, False, [("OK Computer", 2, True)]))
            self.assertEqual((await call("POST", "1/album", undo=done["undo"]))[0], 200)

    async def test_one_busy_answer_does_not_end_the_search_and_a_newer_one_does(self):
        call, _ = await self.by_hand(("Airbag", None), ("Paranoid Android", HITS))
        mb, real = self.albums.mb, self.albums.mb.ask
        with mock.patch.dict(test_albums.SEARCH, {(t, "Radiohead"): [OK, HITS] for t in ("airbag", "paranoid android")}):
            asked = []

            def first_busy(path, query, wanted):
                asked.append(path)
                if len(asked) == 1:
                    raise urllib.error.HTTPError("x", 503, "busy", {}, None)
                return real(path, query)
            with mock.patch.object(mb, "ask", first_busy):
                self.assertIn("OK Computer", [a["title"] for a in (await call("GET", "1,2/albums"))[1]["albums"]])
            asked.clear()

            def typed_on(path, query, wanted):
                answer = real(path, query, wanted)
                asked.append(path)
                self.api.finding = object()  # another search started
                return answer
            with mock.patch.object(mb, "ask", typed_on):
                self.assertEqual((await call("GET", "1,2/albums?q=radiohead"))[0], 502)
            self.assertEqual(len(asked), 1)

    async def test_an_undo_that_did_not_work_can_be_tried_again(self):
        call, shown = await self.by_hand(("Airbag", None))
        before = await shown()
        _, done = await call("POST", "1/album", release_group=OK, save=True)
        with mock.patch.object(self.albums.saved, "forget", side_effect=sqlite3.OperationalError("disk is full")):
            self.assertEqual((await call("POST", "1/album", undo=done["undo"]))[0], 502)
        async with self.api.saving:  # both have to wait
            twice = [asyncio.create_task(call("POST", "1/album", undo=done["undo"])) for _ in range(2)]
            await asyncio.wait(twice, timeout=.2)
        (first, _), (second, answer) = [await each for each in twice]
        self.assertEqual((first, second, await shown(), self.albums.saved.list()), (200, 400, before, []))
        self.assertIn("undo key", answer["error"])

    async def test_what_plays_follows_changes_to_the_songs_before_it(self):
        call, _ = await self.by_hand(*((title, OK) for title in ("Airbag", "Paranoid Android", "Karma Police")))
        on_album = lambda: self.api.newest()[1]["plays"]
        self.assertEqual(on_album(), [1, 2, 3])
        told = self.api.hub.subscribe(False)[0]
        self.assertEqual((await call("DELETE", "1"))[0], 200)
        self.assertIn("now", [told.get_nowait()["event"] for _ in range(told.qsize())])
        self.assertEqual(on_album(), [2, 3])
        self.assertEqual((await call("POST", "1"))[0], 200)
        self.assertEqual(on_album(), [1, 2, 3])
        _, done = await call("POST", "1/album", release_group=None)
        self.assertEqual(on_album(), [2, 3])
        self.assertEqual((await call("POST", "1/album", undo=done["undo"]))[0], 200)
        self.assertEqual(on_album(), [1, 2, 3])

    async def test_moving_songs_needs_the_token_and_sound_values(self):
        call, _ = await self.by_hand(("Airbag", None))
        self.assertEqual((await self.request("GET", "/api/plays/1/albums", token="wrong" * 5))[0], 401)
        self.assertEqual((await self.request("POST", "/api/plays/1/album", json.dumps({"release_group": OK}).encode(), token="wrong" * 5))[0], 401)
        for body in ({"x": 1}, {"release_group": "x"}, {"release_group": 3}, {"undo": "x"}, {"undo": [1]}):
            self.assertEqual((await call("POST", "1/album", **body))[0], 400, body)
        self.assertEqual((await self.request("POST", "/api/plays/1/album", b"[]"))[0], 400)
        self.assertEqual((await call("GET", "1/albums?near=x"))[0], 400)
        self.assertEqual((await call("GET", ",".join(map(str, range(1, 303))) + "/albums"))[0], 400)
        self.assertEqual([(await call(*r))[0] for r in (("POST", "1/albums"), ("DELETE", "1/album"), ("GET", "7/albums"))], [405, 405, 404])
        self.albums.start(online=False)
        await self.serve(TOKEN)
        self.hub.history = self.albums.history
        self.assertEqual((await call("GET", "1/albums"))[0], 502)
        self.assertEqual((await call("POST", "1/album", release_group=OK))[0], 502)
        self.assertEqual([p["release_group"] for p in self.albums.history.plays(9)], [None])

    async def test_the_song_playing_now_goes_along(self):
        covers = Tuneshine("", lambda **e: self.hub.record(e), albums=self.albums.mb)
        self.hub = Hub(history=self.albums.history, covers_reported=True)
        api = Api(self.hub, None, lambda **e: None, control_token=TOKEN, musicbrainz=self.albums.mb, covers=covers)

        def hear(title, outcome="new"):
            match = song(title, "Radiohead", artwork="https://shazam.invalid/x.jpg")
            self.hub.record(dict(event="recognition", outcome=outcome, track_id=title, title=title, artist="Radiohead", album=None, artwork=match.artwork, offset=5.0))
            covers.apply(match)
        both = {(t, "Radiohead"): [HITS] for t in ("paranoid android", "karma police")}
        with mock.patch.dict(test_albums.SEARCH, both), \
                mock.patch.dict(test_albums.GROUPS, {HITS: GROUPS[HITS] | dict(types=("Album", []))}):
            hear("Paranoid Android")
            self.assertEqual(self.hub.now["release_group"], HITS)
            plays = self.hub.history.some([1])
            fields, *_ = regroup.move(self.albums.mb, self.albums.saved, plays, OK, False, False)
            await api.moved(fields)
            now = self.hub.snapshot()
            self.assertEqual((now["album"], now["release_group"]), ("OK Computer", OK))
            self.assertNotIn("chosen", now)
            hear("Paranoid Android", "same")  # the next answer for this song does not take it back
            self.assertEqual(self.hub.history.plays(1)[0]["release_group"], OK)
            hear("Karma Police")  # and the record goes on, though this song alone says the other one
            self.assertEqual([p["release_group"] for p in self.hub.history.plays(9)], [OK, OK])
            await api.moved(regroup.loosen(self.hub.history.some([1, 2])))
            hear("Karma Police", "same")
            self.assertEqual([p["release_group"] for p in self.hub.history.plays(9)], [None, None])

    async def test_changes_need_the_token(self):
        path = f"/api/albums/{OK}"
        for method, part in (("POST", ""), ("DELETE", ""), ("GET", "/covers")):
            self.assertEqual((await self.request(method, path + part, token="wrong" * 5))[0], 401)
        self.assertEqual(self.albums.saved.list(), [])
        _, head, _ = await self.request("OPTIONS", path, token=None)
        self.assertNotIn("Access-Control-Allow-Methods: POST", head)
        await self.serve(None)  # no token configured: the album list can be read, nothing can be changed
        self.assertEqual((await self.request("POST", path))[0], 404)
        self.assertEqual((await self.request("GET", "/api/albums"))[0], 200)

    async def test_looking_for_covers_keeps_nobody_waiting(self):
        async with self.api.saving:  # an album is being saved
            status, _, data = await self.request("GET", f"/api/albums/{OK}/covers")
        self.assertEqual((status, json.loads(data)), (200, {"covers": []}))

    async def test_the_disc_an_album_is_shown_as(self):
        path = f"/api/albums/{OK}/disc"
        for title in ("Airbag", "Paranoid Android"):
            self.albums.history.add(dict(track_id=title, title=title, artist="Radiohead", album="OK Computer", release_group=OK,
                                         started="2026-03-22T10:00:00Z", heard="2026-03-22T10:03:00Z"))
        self.hub.history = self.albums.history
        shown = lambda data: [i["disc"] for i in json.loads(data)["items"] if i["type"] == "album"]
        self.assertEqual(shown((await self.request("GET", "/api/timeline"))[2]), ["record"])
        for body in (b"", b"{}", b'{"disc": "tape"}', b'{"disc": ["cd"]}'):
            self.assertEqual((await self.request("POST", path, body))[0], 400)
        self.assertEqual((await self.request("POST", path, b'{"disc": "cd"}', token="wrong" * 5))[0], 401)
        self.assertEqual((await self.request("POST", path, b'{"disc": "cd"}'))[0], 200)  # the album is not saved
        self.assertEqual((await self.request("DELETE", path))[0], 405)
        self.assertEqual((await self.request("POST", f"/api/albums/{OK}/covers"))[0], 405)
        self.albums.start()  # kept over a restart
        await self.serve(TOKEN)
        self.hub.history = self.albums.history
        self.assertEqual(shown((await self.request("GET", "/api/timeline"))[2]), ["cd"])

    async def test_bad_requests(self):
        path = f"/api/albums/{OK}"
        for body in (b"{", b"[]", b'{"cover": "https://evil.invalid/x.jpg"}', b'{"cover": 5}'):
            self.assertEqual((await self.request("POST", path, body))[0], 400)
        for bad in ("/api/albums/1", "/api/albums/../history.db", path + "/other"):
            self.assertEqual((await self.request("POST", bad))[0], 404)
        self.assertEqual((await self.request("PUT", path))[0], 405)
        self.albums.start(online=False)
        await self.serve(TOKEN)
        self.assertEqual((await self.request("POST", path))[0], 502)
        self.assertEqual(self.albums.saved.list(), [])


if __name__ == "__main__":
    unittest.main()
