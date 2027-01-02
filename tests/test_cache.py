import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from backend import cache, display, saved, sides
from backend.api import Hub
from tests import test_albums, test_saved
from tests.test_albums import song
from tests.test_saved import JPEG, OK, Image

A = "https://is1-ssl.mzstatic.com/image/thumb/Music/x/{}.jpg/400x400cc.jpg"
NODE = "https://{}.archive.org/{}/items/mbid-" + OK + "/mbid-" + OK + "-1_thumb250.jpg"


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "cache.db")
        self.now, self.asked, self.events = 1e9, [], []
        self.open()

    def open(self, **options):
        self.cache = cache.Cache(self.path, lambda **e: self.events.append(e), urlopen=self.image, clock=lambda: self.now, **options)
        self.addCleanup(self.cache.close)

    def image(self, request, timeout):
        self.asked.append(request.full_url)
        if "missing" in request.full_url:
            raise urllib.error.HTTPError(request.full_url, 404, "no", {}, None)
        if "page" in request.full_url:
            return Image(b"<html>", request.full_url, "text/html")
        return Image(JPEG, request.full_url, "image/jpeg")

    def want(self, url):
        self.cache.want(url)
        while worker := self.cache.worker:
            worker.join(5)

    def test_a_cover_is_loaded_once_and_kept_across_restarts(self):
        self.assertIsNone(self.cache.path(A.format(1)))
        self.want(A.format(1))
        self.want(A.format(1))
        self.assertEqual(self.asked, ["https://is1-ssl.mzstatic.com/image/thumb/Music/x/1.jpg/600x600cc.jpg"])
        self.open()
        path = self.cache.path(A.format(1))
        self.assertEqual(self.cache.cover(path.rsplit("/", 1)[1]), (JPEG, "image/jpeg"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_cover_the_archive_moved_is_the_same_one(self):
        self.want(NODE.format("ia1.us", 1))
        self.assertEqual(self.asked, [f"https://archive.org/download/mbid-{OK}/mbid-{OK}-1_thumb500.jpg"])
        self.assertIsNotNone(self.cache.path(NODE.format("dn2.ca", 0)))

    def test_what_is_not_a_cover_is_not_kept_nor_asked_for_again_at_once(self):
        for url in ("https://a.invalid/missing", "https://a.invalid/page"):
            for _ in range(2):
                self.want(url)
            self.assertIsNone(self.cache.path(url))
            self.assertEqual(self.asked.count(url), 1)
        self.now += cache.RETRY
        self.want("https://a.invalid/page")
        self.assertEqual(len(self.asked), 3)
        for url in (None, "", "http://192.0.2.1/x.jpg", "file:///etc/passwd"):
            self.want(url)
        self.assertEqual(len(self.asked), 3)

    def test_the_longest_unused_goes_when_it_is_full(self):
        self.open(limit=50 * 1000)
        for i in range(50):
            self.now += 7200
            self.cache.put(f"{i:032x}", "image/jpeg", b"x" * 1000)
        self.now += 7200
        self.cache.cover(f"{0:032x}")  # the oldest, but shown again just now
        self.cache.put("new", "image/jpeg", b"x" * 1000)
        left = {i for i in range(50) if self.cache.cover(f"{i:032x}")}
        self.assertEqual(left, {0, *range(21, 50)})
        self.assertLessEqual(self.cache.size, 50 * 1000)

    def test_a_cover_shown_again_counts_as_used(self):
        self.want(A.format(1))
        for i in range(30):
            self.now += 7200
            self.cache.put(f"{i:032x}", "image/jpeg", b"x" * 1000)
        self.want(A.format(1))  # on the Tuneshine, which loads it from the internet
        self.cache.allow(5000)
        self.assertIsNotNone(self.cache.path(A.format(1)))
        self.assertEqual(self.asked.count(self.asked[0]), 1)

    def test_a_lower_limit_drops_the_longest_unused_and_shrinks_the_file(self):
        for i in range(50):
            self.now += 7200
            self.cache.put(f"{i:032x}", "image/jpeg", os.urandom(20_000))
        on_disk = lambda: sum(os.path.getsize(self.path + end) for end in ("", "-wal"))
        self.assertGreater(on_disk(), 1_000_000)
        self.cache.allow(200_000)
        self.assertLess(on_disk(), 300_000)
        self.assertEqual([i for i in range(50) if self.cache.cover(f"{i:032x}")], list(range(40, 50)))
        self.cache.allow(400_000)
        self.assertEqual(self.cache.total(), 200_000)
        self.cache.clear()
        self.assertLess(on_disk(), 50_000)

    def test_a_nearly_full_disk_takes_no_more(self):
        for i in range(30):
            self.now += 7200
            self.cache.put(f"{i:032x}", "image/jpeg", b"x" * 1000)
        full = mock.patch.object(cache.shutil, "disk_usage", return_value=mock.Mock(free=cache.SPARE - 1))
        with full, mock.patch.object(cache, "LEAST", 5000):
            self.cache.put("new", "image/jpeg", b"x" * 1000)
        self.assertIsNotNone(self.cache.cover("new"))
        self.assertIsNone(self.cache.cover(f"{0:032x}"))
        self.assertLessEqual(self.cache.total(), 30_000)

    def test_a_new_receiver_on_a_nearly_full_disk_keeps_its_covers(self):
        with mock.patch.object(cache.shutil, "disk_usage", return_value=mock.Mock(free=cache.SPARE - 1)):
            for _ in range(3):
                for n in range(25):
                    self.want(A.format(n))
        self.assertEqual(len(self.asked), 25)  # each was loaded once

    def test_nothing_unused_stays_forever_but_last_years_playlist_does(self):
        self.cache.put("old", "image/jpeg", JPEG)
        self.now += 370 * 86400
        self.cache.put("this year", "image/jpeg", JPEG)
        self.assertIsNotNone(self.cache.get("old"))
        self.now += 401 * 86400
        self.cache.put("later", "image/jpeg", JPEG)
        self.assertIsNone(self.cache.get("old"))

    def test_a_full_disk_or_damage_never_stops_the_music(self):
        self.cache.db.close()
        self.cache.db = mock.Mock()
        self.cache.db.execute.side_effect = cache.sqlite3.OperationalError("disk full")
        self.assertIsNone(self.cache.get("x"))
        self.assertIsNone(self.cache.path(A.format(1)))
        self.cache.put("x", "image/jpeg", JPEG)
        self.assertEqual(self.cache.answer("x"), (None, False))
        self.assertTrue(all(e["event"] == "cache" for e in self.events))
        with open(self.path, "wb") as f:
            f.write(b"not a database" * 100)
        with mock.patch.dict(os.environ, GROOVESIGNAL_HISTORY=os.path.join(os.path.dirname(self.path), "history.db")):
            self.assertIsNone(cache.from_env(lambda **e: self.events.append(e)))
        with mock.patch.dict(os.environ, clear=True):
            self.assertIsNone(cache.from_env(None))

    def test_used_from_many_threads(self):
        def work(n):
            for i in range(20):
                self.cache.put(f"{n}-{i}", "image/jpeg", JPEG)
                self.assertTrue(self.cache.get(f"{n}-{i}"))
        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((self.cache.size, self.events), (120 * len(JPEG), []))


class Lookups(test_saved.Saved):
    """MusicBrainz answers and archive addresses kept across restarts, with the albums chosen as before."""
    def start(self, online=True):
        super().start(online)
        self.now = getattr(self, "now", 1e9)
        store = cache.Cache(os.path.join(os.path.dirname(self.path), "cache.db"), clock=lambda: self.now)
        self.addCleanup(store.close)
        self.mb.cache, answer, self.asked = store, self.mb.urlopen, []

        def ask(request, timeout):
            self.asked.append(request.full_url)
            return test_albums.Response(url=request.full_url) if "//ia.invalid/" in request.full_url and online else answer(request, timeout)
        self.mb.urlopen = ask

    test_an_album_right_from_its_first_song_is_remembered_too = None  # it counts the requests, and here there are none

    def test_a_playlist_heard_before_needs_no_musicbrainz(self):
        songs = [song(*s) for s in (("Cool Yule", "Louis Armstrong", "USMC15385420"), ("Bohemian Rhapsody", "Queen", "GBUM71029604"),
                                    ("Christmasland", "Tony Bennett", "USSM16801013"))]

        def playlist():
            album, before, shown = None, None, []
            for match in songs:
                album, before = self.mb.resolve(match, album, before), match
                shown.append((album and album.title, album and album.art, self.mb.length(match)))
            return shown
        first = playlist()
        self.assertGreaterEqual(len({title for title, _, _ in first if title}), 2)
        self.assertTrue([u for u in self.asked if "/ws/2/" in u])
        self.start()
        self.assertEqual(playlist(), first)
        # Only whether the covers are still where they were.
        self.assertEqual({u.split("/")[2] for u in self.asked}, {"ia.invalid"})
        self.now += cache.FRESH + 1
        self.start()
        self.assertEqual(playlist(), first)
        self.assertTrue([u for u in self.asked if "/ws/2/" in u])  # a month later MusicBrainz is asked again
        self.now += cache.FRESH + 1
        self.start(online=False)
        self.mb.art = lambda album, match: None
        self.assertEqual([s[::2] for s in playlist()], [s[::2] for s in first])  # an old answer beats none

    def test_with_an_old_answer_a_busy_service_is_asked_once(self):
        # Known music took minutes to get its cover: four tries for each question before the old answer counted.
        first = self.mb.get("isrc/USMC15385420")
        self.now += cache.FRESH + 1
        self.start(online=False)
        self.mb.interval, self.mb.sleep = 1, lambda seconds: None  # as with the public one
        self.assertEqual(self.mb.get("isrc/USMC15385420"), first)
        self.assertEqual(len(self.asked), 1)
        with self.assertRaises(urllib.error.URLError):
            self.mb.get("isrc/USSM16801013")
        self.assertEqual(len(self.asked), 5)

    def test_a_fresh_look_asks_again_and_keeps_the_new_answer(self):
        first = self.mb.get("isrc/USMC15385420")
        self.asked.clear()
        self.assertEqual((self.mb.get("isrc/USMC15385420", fresh=True), len(self.asked)), (first, 1))
        self.assertEqual((self.mb.get("isrc/USMC15385420"), len(self.asked)), (first, 1))
        self.start(online=False)
        self.asked.clear()
        self.mb.interval, self.mb.sleep = 1, lambda seconds: None  # as with the public one
        with self.assertRaises(urllib.error.URLError):  # an old answer would look like "still nothing"
            self.mb.get("isrc/USMC15385420", fresh=True)
        self.assertEqual((len(self.asked), self.mb.get("isrc/USMC15385420")), (2, first))

    def test_the_sides_need_no_second_look_at_the_track_lists(self):
        self.mb.read(self.mb.group(OK))
        asked = len(self.asked)
        sides.look_up(self.mb, OK)
        self.assertEqual(len(self.asked), asked)
        saved.editions(self.mb, OK, "Radiohead")  # nor does saving
        self.assertEqual(len(self.asked), asked)

    def test_a_known_cover_goes_up_while_the_archive_is_down(self):
        art = self.mb.front(f"release-group/{OK}")
        self.now += cache.FRESH + 1
        self.start(online=False)
        self.assertEqual(self.mb.front(f"release-group/{OK}"), art)
        with self.assertRaises(urllib.error.URLError):
            self.mb.front("release-group/snow")

    def test_an_empty_answer_is_not_kept(self):
        for answer in (None, {}, {"recordings": [], "count": 0}):
            self.mb.cache.keep("x", answer)
        self.assertEqual(self.mb.cache.answer("x"), (None, False))


class Device:
    """A Tuneshine that loads each new address it is given, unless a firewall keeps it from the receiver."""
    def __init__(self, blocked=False):
        self.blocked, self.loaded, self.state, self.posts = blocked, [], None, []

    def __call__(self, request, timeout):
        body = json.loads(request.data) if request.data else {}
        if request.get_method() == "DELETE":
            self.state = None
        elif body:
            self.posts.append(body)
            url = body["imageUrl"]
            if self.state is None or self.state.get("imageUrl") != url:
                self.loaded.append(url)
                failed = self.blocked and url.startswith("http://receiver")
                self.state = dict(lastImageError=None)
                if failed:  # then this is all the device keeps
                    self.state = dict(lastImageError="HTTP_CONNECT_ERROR")
                    return test_albums.Response(b"{}")
            self.state |= dict(itemId=body["itemId"], imageUrl=url)
        return test_albums.Response(json.dumps({"localMetadata": self.state}).encode())


class TuneshineCovers(Store):
    def start(self, blocked=False):
        self.device, self.time = Device(blocked), 1000.0
        albums = mock.Mock(cache=self.cache, saved=None)
        albums.resolve.return_value = None
        self.tuneshine = display.Tuneshine("http://192.0.2.9", lambda **e: self.events.append(e), urlopen=self.device,
                                           albums=albums, clock=lambda: self.time, receiver="http://receiver:8080")

    def play(self, n):
        self.tuneshine.apply(song(f"Song {n}", f"Artist {n}", album=f"Album {n}", artwork=A.format(n)))
        while worker := self.cache.worker:
            worker.join(5)

    def test_a_cover_heard_before_comes_from_the_receiver(self):
        self.start()
        for n in (1, 1, 2, 2, 1, 1):
            self.play(n)
        own = "http://receiver:8080" + self.cache.path(A.format(1))
        # Loaded once per showing: the copy kept meanwhile does not make the cover showing load again.
        self.assertEqual(self.device.loaded, [A.format(1), A.format(2), own])
        shown = [e for e in self.events if e.get("event") == "display"]
        self.assertEqual({e["cover"] for e in shown}, {A.format(1), A.format(2)})  # the history keeps the public address
        self.time += display.CONTINUES + 1
        self.play(1)
        self.assertEqual(self.device.posts[-1]["imageUrl"], own)

    def test_the_internet_serves_when_the_device_cannot_reach_the_receiver(self):
        self.start(blocked=True)
        for n in (1, 2, 1, 1, 2, 2):
            self.play(n)
        own = "http://receiver:8080" + self.cache.path(A.format(1))
        self.assertEqual(self.device.loaded, [A.format(1), A.format(2), own, A.format(1), A.format(2)])  # one failure, then none
        self.assertIsNone(self.device.state["lastImageError"])
        self.assertEqual([e["outcome"] for e in self.events].count("receiver_unreachable"), 1)
        self.assertNotIn("yielded", [e["outcome"] for e in self.events])
        self.device.blocked = False
        self.time += 3601
        self.play(1)
        self.assertEqual(self.device.loaded[-1], own)

    def test_only_a_picture_from_the_receiver_says_that_it_cannot_be_reached(self):
        self.start()
        for sent, told in ((("own:1", A.format(1)), 0), ((A.format(1), "http://receiver:8080/x"), 1)):  # Shazam's for someone's own picture
            self.tuneshine.sent, self.device.state = sent, dict(lastImageError="HTTP_CONNECT_ERROR")
            self.assertIsNone(self.tuneshine.ours())
            self.assertEqual([e["outcome"] for e in self.events].count("receiver_unreachable"), told)

    def test_a_cover_the_device_could_not_load_is_sent_again(self):
        self.start()
        self.play(1)
        self.device.state = dict(lastImageError="HTTP_CONNECT_ERROR")
        self.play(1)
        self.assertEqual((self.device.state["imageUrl"], self.events[-1]["outcome"]), (A.format(1), "kept"))
        self.device.state = dict(itemId="spotify:1", imageUrl="https://other.invalid/x", lastImageError=None)
        self.play(1)
        self.assertEqual((self.device.state["itemId"], self.events[-1]["outcome"]), ("spotify:1", "yielded"))

    def test_settings(self):
        env = dict(GROOVESIGNAL_TUNESHINE="http://192.0.2.9", GROOVESIGNAL_MODE="songs")
        for more, expected in (({}, None), ({"GROOVESIGNAL_URL": "http://r:8080/"}, "http://r:8080"),
                               ({"GROOVESIGNAL_URL": "http://r:8080", "GROOVESIGNAL_ASK_PASSWORD": "on"}, None)):
            with mock.patch.dict(os.environ, env | more, clear=True):
                self.assertEqual(display.from_env(None).receiver, expected)
        with mock.patch.dict(os.environ, env | {"GROOVESIGNAL_URL": "ftp://r:8080"}, clear=True), self.assertRaises(SystemExit):
            display.from_env(None)


class CoverApi(test_saved.AlbumApi):
    async def test_the_receiver_serves_the_covers_it_kept(self):
        store = cache.Cache(os.path.join(os.path.dirname(self.albums.path), "covers.db"), urlopen=self.albums.image)
        self.addCleanup(store.close)
        self.albums.mb.cache = store
        with mock.patch.object(test_saved, "Hub", side_effect=lambda: hub):
            hub = Hub()
            await self.serve(None)
        hub.record(dict(event="recognition", outcome="new", track_id="1", title="One", artist="A", album="B", isrc=None,
                        artwork=A.format(1), offset=None))
        song_of = lambda data: json.loads(data)["items"][0]
        self.assertIsNone(song_of((await self.request("GET", "/api/timeline"))[2])["saved_cover"])
        while worker := store.worker:
            worker.join(5)
        path = song_of((await self.request("GET", "/api/timeline"))[2])["saved_cover"]
        status, head, data = await self.request("GET", path)
        self.assertEqual((status, data), (200, JPEG))
        self.assertIn("Content-Type: image/jpeg", head)
        for wrong in ("/api/covers/" + "0" * 32, "/api/covers/../../etc/passwd", "/api/covers/"):
            self.assertEqual((await self.request("GET", wrong))[0], 404)
        self.assertEqual((await self.request("POST", path))[0], 405)

