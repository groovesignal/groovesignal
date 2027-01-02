import asyncio
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

from backend import albums, cache, display, login, quiet, receiver, saved, settings, settings_api
from backend.api import Api, Hub
from backend.history import History
from backend.push import Push
from tests import test_api, test_logfile
from tests.test_albums import Response
from tests.test_display import FakeDevice, track

ENV = {"GROOVESIGNAL_PASSWORD": ""}


def make(path=None, **env):
    with mock.patch.dict(os.environ, env, clear=True):
        return settings.Settings(path)


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")

    def test_defaults(self):
        s = make()
        self.assertEqual((s.get("mode"), s.musicbrainz, s.device, s.receiver, s.get("hold"), s.get("open_albums"), s.locked()),
                         ("albums", albums.PUBLIC, "", None, 90, False, {}))

    def test_the_file_is_private_from_the_start(self):
        make(self.path)  # opens it before the history does
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_changes_survive_a_restart(self):
        make(self.path).change({"mode": "songs", "tuneshine": "192.168.1.50/", "tuneshine_on": True, "hold": 180,
                                "url": "http://192.168.1.20:8080"})
        s = make(self.path)
        self.assertEqual((s.get("mode"), s.device, s.get("hold"), s.receiver),
                         ("songs", "http://192.168.1.50", 180, "http://192.168.1.20:8080"))
        s.change({"tuneshine_on": False})
        self.assertEqual((s.device, s.get("tuneshine")), ("", "http://192.168.1.50"))  # off, but the address is kept

    def test_the_environment_wins_and_locks(self):
        make(self.path).change({"tuneshine": "http://192.168.1.50", "mode": "songs"})
        s = make(self.path, GROOVESIGNAL_TUNESHINE="http://192.168.1.60", GROOVESIGNAL_URL="http://r:8080")
        self.assertEqual((s.device, s.receiver, s.get("mode")), ("http://192.168.1.60", "http://r:8080", "songs"))
        self.assertEqual(s.locked(), {"tuneshine": "GROOVESIGNAL_TUNESHINE", "tuneshine_on": "GROOVESIGNAL_TUNESHINE",
                                      "url": "GROOVESIGNAL_URL", "receiver_covers": "GROOVESIGNAL_URL"})
        for name in ("tuneshine_on", "receiver_covers"):
            with self.assertRaises(ValueError):
                s.change({name: False, "mode": "albums"})
        self.assertEqual(s.get("mode"), "songs")  # all or none

    def test_addresses_as_people_type_them(self):
        parse = settings.FIELDS["musicbrainz"][2]
        for text, expected in (("192.168.1.30:5000", "http://192.168.1.30:5000/ws/2"), (" http://m:5000/ws/2/ ", "http://m:5000/ws/2"),
                               ("https://musicbrainz.org/ws/2", albums.PUBLIC), ("", ""), ("http://m:5000//ws/2", "http://m:5000//ws/2")):
            self.assertEqual(parse(text), expected)
        for wrong in ("ftp://m", "http://", "http://m:port", "http://user:pw@m", "file:///etc/passwd", "http://m/a b", "http://m\r\nX: y", "http//m:5000",
                      "http://" + "a" * 300):
            with self.assertRaises(ValueError, msg=wrong):
                parse(wrong)

    def test_wrong_values_are_refused(self):
        s = make(self.path)
        for wrong in ({"mode": "fast"}, {"hold": 5}, {"hold": "x"}, {"open_albums": "maybe"}, {"password": "x"}, {"session_key": "x"},
                      {"mode": None}, {"mode": ["songs"]}):
            with self.assertRaises(ValueError, msg=wrong):
                s.change(wrong)
        self.assertEqual(s.stored, {})

    def test_capitals_do_not_matter(self):
        s = make(GROOVESIGNAL_MODE="Songs", GROOVESIGNAL_FLIP="ON", GROOVESIGNAL_MUTE_AFTER="Off", GROOVESIGNAL_DISCS="CD, Record",
                 GROOVESIGNAL_DISC="CD")
        self.assertEqual([s.get(name) for name in ("mode", "flip", "mute_after", "discs", "disc")],
                         ["songs", True, 0, ["record", "cd"], "cd"])
        with self.assertRaisesRegex(SystemExit, "^GROOVESIGNAL_MODE must be albums or songs. .*no comment"):
            make(GROOVESIGNAL_MODE="albums # mine")

    def test_a_file_that_cannot_be_read_keeps_the_pages_private(self):
        make(self.path).change({"ask_password": True, "mode": "songs"})
        with mock.patch.object(settings.Settings, "open", side_effect=sqlite3.OperationalError("database is locked")):
            s = make(self.path)
            self.assertEqual((s.path, s.get("ask_password"), s.get("pages"), s.get("mode")), (None, True, True, "albums"))
            self.assertFalse(make(self.path, GROOVESIGNAL_ASK_PASSWORD="off").get("ask_password"))
        s = make(self.path)
        self.assertEqual((s.get("ask_password"), s.get("mode")), (True, "songs"))
        s.change({"ask_password": False})
        self.assertFalse(make(self.path).get("ask_password"))

    def test_what_another_version_stored_is_ignored(self):
        make(self.path)
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO settings VALUES ('mode', 'fast'), ('hold', '180')")
        db.close()
        self.assertEqual((make(self.path).get("mode"), make(self.path).get("hold")), ("albums", 180))


class Live(unittest.TestCase):
    """Changing the settings while a song plays."""
    def setUp(self):
        self.device, self.events, self.now = FakeDevice(), [], 1000.0
        self.library = albums.MusicBrainz("http://mirror.invalid/ws/2")
        self.album = albums.Album("g1", "Real Album", "Chick Corea", art="https://art.invalid/real.jpg", reason="original album")
        self.library.resolve = lambda match, *a, **k: self.album
        self.covers = display.Tuneshine("", lambda **e: self.events.append(e), urlopen=self.device, albums=self.library,
                                        clock=lambda: self.now)
        self.settings = make()

    def change(self, **values):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.settings.change(values)
            self.covers.configure(self.settings)

    def test_a_tuneshine_turned_on_and_off_mid_song(self):
        self.covers.apply(track("Matrix"))
        self.assertEqual((self.covers.name, self.device.calls), ("off", []))
        self.change(tuneshine="http://192.0.2.9", tuneshine_on=True)
        self.assertEqual((self.covers.name, self.device.local["imageUrl"]), ("tuneshine", "https://art.invalid/real.jpg"))
        self.change(tuneshine_on=False)
        self.assertIsNone(self.device.local)
        calls = len(self.device.calls)
        self.covers.apply(track("Matrix"))
        self.assertEqual((len(self.device.calls), self.events[-1]["cover"]), (calls, "https://art.invalid/real.jpg"))

    def test_an_old_song_is_not_put_up(self):
        self.covers.apply(track("Matrix"))
        self.now += 91
        self.change(tuneshine="http://192.0.2.9", tuneshine_on=True)
        self.assertEqual(self.device.posts(), [])

    def test_a_new_hold_does_not_load_the_cover_again(self):
        self.change(tuneshine="http://192.0.2.9", tuneshine_on=True)
        self.covers.apply(track("Matrix"))
        self.change(hold=180)
        self.assertEqual(len(self.device.posts()), 1)
        self.covers.apply(track("Matrix"))
        self.assertEqual(self.device.posts()[-1]["expiresIn"], 180)

    def test_songs_only_from_the_next_song_on(self):
        self.covers.apply(track("Matrix"))
        self.change(mode="songs")
        self.covers.apply(track("Matrix"))
        self.assertEqual(self.covers.shown[1], "https://art.invalid/real.jpg")  # a song keeps its cover
        self.covers.apply(track("Steps", album="Other", artwork="https://art.invalid/b.jpg"))
        self.assertEqual((self.covers.shown[1], self.events[-1]["release_group"]), ("https://art.invalid/b.jpg", None))
        self.change(mode="albums", musicbrainz="")
        self.assertEqual((self.covers.albums.base, self.covers.albums.interval), (albums.PUBLIC, 1.0))

    def test_a_dead_tuneshine_does_not_stop_a_change(self):
        self.change(tuneshine="http://192.0.2.9", tuneshine_on=True)
        self.covers.apply(track("Matrix"))
        self.device.fail = urllib.error.URLError("down")
        self.change(tuneshine_on=False)
        self.assertEqual(self.covers.name, "off")


class Page(unittest.IsolatedAsyncioTestCase):
    PASSWORD = "correct horse"

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")
        self.cache = cache.Cache(os.path.join(folder.name, "cache.db"))
        self.addCleanup(self.cache.close)
        patch = mock.patch.object(login, "ROUNDS", 1000)
        patch.start()
        self.addCleanup(patch.stop)
        await self.start()
        self.assertTrue(self.api.login.store(login.hashed(self.PASSWORD)))
        self.cookie = None

    async def start(self, control_token=None, **env):
        self.device, self.events, self.receiver = FakeDevice(), [], test_api.FakeReceiver()
        report = lambda **e: self.events.append(e)
        self.settings = make(self.path, **env)
        self.library = albums.MusicBrainz("http://mirror.invalid/ws/2", saved=saved.SavedAlbums(self.path), cache=self.cache)
        self.covers = display.Tuneshine("", report, urlopen=self.device, albums=self.library)
        self.covers.configure(self.settings)
        self.hub = Hub(history=History(self.path))
        self.addCleanup(self.hub.history.close)
        self.api = Api(self.hub, self.receiver, report, control_token=control_token, fail_delay=0, info=dict(revision="abc"),
                       musicbrainz=self.library, login=login.Login(self.path, env.get("GROOVESIGNAL_PASSWORD"), api_key=env.get("GROOVESIGNAL_API_KEY")), settings=self.settings, covers=self.covers)
        server = await asyncio.start_server(self.api.handle, "127.0.0.1", 0, limit=8192)
        self.port = server.sockets[0].getsockname()[1]
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)

    async def request(self, method, path, body=None, host="192.168.1.20:8080", origin=True, cookie=True, key=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        body = json.dumps(body).encode() if isinstance(body, (dict, list)) else body or b""
        head = f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nContent-Length: {len(body)}\r\n"
        if origin:
            head += f"Origin: {origin if isinstance(origin, str) else 'http://' + host}\r\n"
        if cookie and self.cookie:
            head += f"Cookie: {self.cookie}\r\n"
        if key:
            head += f"Authorization: Bearer {key}\r\n"
        writer.write(head.encode() + b"\r\n" + body)
        head, _, data = (await asyncio.wait_for(reader.read(), 15)).partition(b"\r\n\r\n")
        writer.close()
        self.head = head.decode()
        for line in self.head.split("\r\n"):
            if line.startswith("Set-Cookie: "):
                self.fresh = line[12:].split(";")[0]
        kind = "json" if "application/json" in self.head else ""
        return int(head.split()[1]), json.loads(data) if kind and data else data

    async def sign_in(self):
        self.assertEqual((await self.request("POST", "/page/login", {"password": self.PASSWORD}))[0], 200)
        self.cookie = self.fresh

    async def act(self, name, body=None, **more):
        return await self.request("POST", "/page/settings/" + name, body or {}, **more)

    async def test_nothing_without_the_sign_in(self):
        status, page = await self.request("GET", "/settings")
        self.assertEqual((status, b"<h1>Settings</h1>" in page), (200, True))
        self.assertIn("frame-ancestors 'none'", self.head)
        self.assertEqual((await self.request("GET", "/albums"))[0], 200)
        self.assertIn("frame-ancestors 'none'", self.head)
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 401)
        self.assertEqual((await self.request("GET", "/page/albums/find?q=x"))[0], 401)
        for action in settings_api.ACTIONS:
            self.assertEqual((await self.act(action))[0], 401, action)
        self.assertEqual((await self.request("GET", "/page/settings/backup-file"))[0], 401)
        await self.sign_in()
        for action in settings_api.ACTIONS:  # signed in, but asked by another site, or by no page at all
            self.assertEqual((await self.act(action, origin="http://evil.invalid"))[0], 403, action)
            self.assertEqual((await self.act(action, origin=False))[0], 403, action)
            self.assertEqual((await self.request("GET", "/page/settings/" + action))[0], 404 if action == "backup-file" else 405, action)  # a backup is downloaded there
        self.assertEqual((self.receiver.commands, self.settings.stored), ([], {}))
        self.assertEqual((await self.act("handle"))[0], 404)
        self.assertEqual((await self.act("change", b"[1]"))[0], 400)

    async def test_who_sees_what(self):
        """The pages and the API have switches of their own."""
        album = "/api/albums/12345678-1234-1234-1234-123456789012/cover"
        self.cache.put("0" * 32, "image/jpeg", b"x")
        async def seen(key=None, cookie=False):
            """Statuses of: a page, its data, the API, its index, a cover, the settings page, its data."""
            return [(await self.request("GET", path, origin=False, cookie=cookie, key=key))[0] for path in (
                "/watch", "/page/now", "/api/now", "/api", "/api/covers/" + "0" * 32, "/settings", "/page/settings")]
        mute = lambda key, path="/api/mute": self.request("POST", path, origin=False, cookie=False, key=key)
        self.assertEqual(await seen(), [200, 200, 403, 403, 200, 200, 401])  # as it comes: the pages, no API
        self.assertEqual((await self.request("GET", album, cookie=False))[0], 404)  # allowed to ask, there is none
        await self.sign_in()
        status, shown = await self.act("api-key")
        key = shown["key"]
        self.assertEqual((status, len(key)), (200, 32))
        self.assertEqual((await seen(key))[2:4], [403, 403])  # a key alone does not turn it on
        for text in ("open", "OPEN", " Open "):  # in the .env file only
            self.assertEqual((await self.act("change", {"api": text}))[0], 400, text)
        self.assertRegex((await self.request("GET", "/api/now", cookie=False))[1]["pages"], "^[0-9a-f]{12}$")  # for a page from before an update
        self.assertEqual((await self.act("change", {"api": "on"}))[0], 200)
        self.assertEqual((await seen())[2:4], [401, 401])
        self.assertEqual((await seen("wrong"))[2:4], [401, 401])
        self.assertEqual((await seen(key))[2:4], [200, 200])
        self.assertEqual((await self.request("OPTIONS", "/api/now", cookie=False))[0], 204)  # browsers ask without the key
        # The key only reads, until its own switch lets it do more; never the settings.
        self.assertEqual((await mute(key))[0], 404)
        self.assertEqual((await self.request("DELETE", "/api/plays/1", origin=False, cookie=False, key=key))[0], 401)
        self.assertEqual((await self.act("change", {"api_control": True}))[0], 200)
        self.api.failures.clear()
        self.assertEqual(((await mute(key))[0], (await mute(None))[0], (await mute("wrong"))[0], (await mute(key, "/page/mute"))[0]), (200, 401, 401, 404))
        self.assertEqual(self.receiver.commands, ["mute"])
        self.assertEqual((await self.request("DELETE", "/api/plays/1", origin=False, cookie=False, key=key))[0], 404)  # allowed; no such play
        self.assertEqual((await self.request("GET", "/api/settings", cookie=False, key=key))[0], 404)
        self.assertEqual((await self.request("GET", "/page/settings", cookie=False, key=key))[0], 401)
        # Wrong keys for changing things are cut off, also while reading needs the key.
        self.api.failures.clear()
        self.assertEqual([(await mute(f"wrong{n}"))[0] for n in range(6)], [401] * 5 + [429])
        self.assertEqual((await mute(key))[0], 429)
        # The password on every page: the key still works for programs.
        self.api.failures.clear()
        self.assertEqual((await self.act("change", {"ask_password": True}))[0], 200)
        self.assertEqual(await seen(), [200, 401, 401, 401, 401, 200, 401])
        self.assertEqual(await seen(key), [200, 401, 200, 200, 200, 200, 401])
        self.assertEqual(await seen(cookie=True), [200] * 7)
        for path in ("history", "timeline", "albums", "status", "log", "events"):
            self.assertEqual((await self.request("GET", "/page/" + path, cookie=False))[0], 401, path)
        self.assertEqual((await self.request("GET", "/page/login", cookie=False))[0], 200)
        self.assertIsNone(self.settings.receiver)  # the Tuneshine cannot sign in
        # Without the pages, the settings stay, or nobody could turn them on again.
        self.assertEqual((await self.act("change", {"ask_password": False, "pages": False}))[0], 200)
        self.assertEqual(await seen(), [404, 401, 401, 401, 200, 200, 401])
        self.assertEqual([(await self.request("GET", page))[0] for page in ("/timeline", "/albums", "/settings", "/page/now")], [404, 404, 200, 200])
        # A new key ends the one before; off is off, whatever key there is.
        newer = (await self.act("api-key"))[1]["key"]
        self.assertEqual(((await seen(key))[2], (await seen(newer))[2]), (401, 200))
        await self.act("change", {"api": "off"})
        self.assertEqual((await seen(newer))[2], 403)
        self.api.failures.clear()
        self.assertEqual((await mute(newer))[0], 403)
        self.assertEqual((await self.request("DELETE", "/page/plays/1", origin=False, cookie=False, key=newer))[0], 401)
        shown = json.dumps((await self.request("GET", "/page/settings"))[1]) + json.dumps(self.events)
        self.assertNotIn(newer, shown)
        self.assertNotIn(self.api.login.api_key, shown)

    async def test_an_open_page_is_cut_off_when_that_changes(self):
        await self.sign_in()
        for action, body in (("change", {"ask_password": True}), ("change", {"api": "on"}), ("api-key", {}), ("sign-out-others", {})):
            listener = self.hub.subscribe()
            self.assertEqual((await self.act(action, body))[0], 200)
            self.cookie = getattr(self, "fresh", self.cookie)
            self.assertEqual((listener in self.hub.subscribers, listener[0].get_nowait()), (False, None), action)

    async def test_nothing_is_changed_by_others_while_the_api_is_off(self):
        for api, status, control in (("off", 403, False), ("on", 200, True)):
            await self.start(control_token="t" * 32, GROOVESIGNAL_API=api)
            self.assertEqual((await self.request("POST", "/api/mute", key="t" * 32))[0], status)
            self.assertEqual((self.api.controllable, self.api.status()["control"]), (control, control))

    async def test_the_key_from_env(self):
        await self.start(GROOVESIGNAL_API="open")
        self.assertEqual((await self.request("GET", "/api/now"))[0], 200)
        await self.start(GROOVESIGNAL_API="open", GROOVESIGNAL_ASK_PASSWORD="on")
        self.assertEqual((await self.request("GET", "/api/now"))[0], 401)
        await self.start(control_token="t" * 32, GROOVESIGNAL_API="on", GROOVESIGNAL_API_KEY="k" * 20)
        self.assertEqual([(await self.request("GET", "/api/now", key=key))[0] for key in ("k" * 20, "t" * 32, "x" * 20, "\xe9")], [200, 200, 401, 401])
        self.assertEqual([(await self.request("POST", "/api/mute", key=key))[0] for key in ("k" * 20, "t" * 32)], [401, 200])
        await self.sign_in()
        self.assertEqual((await self.act("api-key"))[0], 400)
        shown = (await self.request("GET", "/page/settings"))[1]
        self.assertEqual((shown["api_key"], shown["locked"]["api"]), ("fixed", "GROOVESIGNAL_API"))
        with mock.patch.dict(os.environ, GROOVESIGNAL_API_KEY="short"), self.assertRaises(SystemExit):
            login.from_env(lambda **e: None)
        with mock.patch.dict(os.environ, GROOVESIGNAL_API="0.0.0.0:8080", GROOVESIGNAL_WEB=""), self.assertRaisesRegex(SystemExit, "GROOVESIGNAL_WEB"):
            receiver.checked_port()

    async def test_what_the_page_shows(self):
        await self.sign_in()
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for heard in ("2020-01-01T00:00:00Z", now):
            self.hub.history.add(dict(track_id=heard, title="T", artist="A", started=heard, heard=heard))
        self.cache.put("0" * 32, "image/jpeg", b"x" * 1000)
        self.hub.record(dict(event="album", outcome="error", error="URLError"))
        self.hub.record(dict(event="display", outcome="receiver_unreachable", error="HTTP_CONNECT_ERROR"))
        status, shown = await self.request("GET", "/page/settings")
        self.assertEqual((status, shown["plays"], shown["plays_today"], shown["albums"], shown["covers"]["used"], shown["revision"]),
                         (200, 2, 1, 0, 1000, "abc"))
        self.assertEqual((shown["problems"]["count"], shown["problems"]["last"]["what"]), (2, "Tuneshine"))
        self.assertEqual((shown["values"]["mode"], shown["locked"], shown["microphone"]["mode"]), ("albums", {}, "unmuted"))
        self.assertNotIn("pbkdf2", json.dumps(shown))
        self.assertNotIn(self.api.login.key, json.dumps(shown))

    async def test_changes_apply_at_once_and_stay(self):
        await self.sign_in()
        status, shown = await self.act("change", {"tuneshine": "192.0.2.9", "tuneshine_on": True, "hold": 180, "open_albums": True})
        self.assertEqual((status, shown["values"]["tuneshine"], shown["receiver"]), (200, "http://192.0.2.9", "http://192.168.1.20:8080"))
        self.assertEqual((self.covers.base, self.covers.receiver, self.covers.hold, self.hub.hold), ("http://192.0.2.9", "http://192.168.1.20:8080", 180, 90))  # not the pages'
        self.assertEqual(self.events[-1]["changed"], ["hold", "open_albums", "tuneshine", "tuneshine_on"])
        self.assertTrue((await self.request("GET", "/page/timeline"))[1]["open"])
        for n in (1, 2):
            self.hub.history.add(dict(track_id=str(n), title=f"T{n}", artist="A", album="B", release_group="g", started="2020-01-01T00:00:00Z",
                                      heard="2020-01-01T00:00:00Z"))
        for disc in ("record", "stream"):
            self.assertEqual((await self.act("change", {"disc": disc}))[0], 200)
            self.assertEqual((await self.request("GET", "/page/timeline"))[1]["items"][0]["disc"], disc)
        self.assertEqual((await self.act("change", {"disc": "tape"}))[0], 400)
        disc = lambda: self.request("GET", "/page/timeline")
        self.assertEqual((await disc())[1]["discs"], ["record", "cd", "stream"])
        self.api.saved.set_disc("g", "cassette")
        self.assertEqual((await disc())[1]["items"][0]["disc"], "stream")  # turned off: the usual one
        self.assertEqual((await self.act("change", {"discs": "minidisc,cassette"}))[1]["values"]["discs"], ["cassette", "minidisc"])
        self.assertEqual((await disc())[1]["items"][0]["disc"], "cassette")
        await self.act("change", {"discs": "minidisc"})
        self.assertEqual((await disc())[1]["items"][0]["disc"], "minidisc")  # the usual one is off too
        for wrong in ("", ",", "tape", "cd,tape"):
            self.assertEqual((await self.act("change", {"discs": wrong}))[0], 400, wrong)
        status, answer = await self.act("change", {"tuneshine": "ftp://x", "hold": 90})
        self.assertEqual((status, self.covers.hold), (400, 180))
        await self.start()
        self.assertEqual((self.covers.base, self.settings.get("hold")), ("http://192.0.2.9", 180))
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 200)  # the sign-in stays too

    async def test_the_disc_on_the_now_playing_page(self):
        await self.sign_in()
        self.hub.covers_reported = True
        song = lambda n, artist="A": self.hub.record(dict(event="recognition", outcome="new", track_id=n, title="T" + n, artist=artist, offset=1.0))
        album = lambda n, group: self.hub.record(dict(event="display", outcome="cover", track_id=n, cover="https://c/" + group, album=group,
                                                      release_group=group))
        shown = lambda: self.hub.snapshot()["disc"]
        self.api.saved.set_disc("g1", "cd")
        song("1"), album("1", "g1")
        self.assertIsNone(shown())  # the cover alone is the default
        listener = self.hub.subscribe()
        self.assertEqual((await self.act("change", {"watch": "album"}))[0], 200)
        sent = []
        while not listener[0].empty():
            sent.append(listener[0].get_nowait())
        self.assertIn(("now", "cd"), [(e["event"], e.get("disc")) for e in sent])  # an open page changes at once
        song("2")
        self.assertEqual(shown(), "cd")  # not a record until the next song's album is known
        album("2", "g1")
        self.assertEqual(shown(), "cd")
        song("3", "B"), album("3", "g2")
        self.assertEqual(shown(), "record")  # an album without one of its own has the timeline's usual one
        await self.act("change", {"disc": "stream"})
        self.assertEqual(shown(), "stream")
        await self.act("change", {"watch": "cd"})
        self.assertEqual(shown(), "cd")  # always the same one
        self.assertEqual((await self.request("GET", "/page/now"))[1]["disc"], "cd")
        self.assertEqual((await self.act("change", {"watch": "tape"}))[0], 400)
        await self.act("change", {"discs": "cassette"})
        self.assertEqual(shown(), "cassette")  # CDs are off

    async def test_seasonal_effects_can_be_turned_off(self):
        await self.sign_in()
        for path in ("/page/now", "/page/timeline"):
            self.assertIs((await self.request("GET", path))[1]["seasonal"], True)
        for on, sent in ((True, "winter"), (False, True)):
            self.assertEqual((await self.act("change", {"winter": on}))[0], 200)
            self.assertEqual([(await self.request("GET", path))[1]["seasonal"] for path in ("/page/now", "/page/timeline")], [sent] * 2)
        await self.act("change", {"winter": True})
        listener = self.hub.subscribe()
        self.assertEqual((await self.act("change", {"seasonal": False}))[0], 200)
        sent = []
        while not listener[0].empty():
            sent.append(listener[0].get_nowait())
        self.assertIn(("now", False), [(e["event"], e.get("seasonal")) for e in sent])  # an open page changes at once
        for path in ("/page/now", "/page/timeline"):
            self.assertIs((await self.request("GET", path))[1]["seasonal"], False)

    async def test_the_flip_countdown_is_off_until_turned_on(self):
        await self.sign_in()
        self.assertIs((await self.request("GET", "/page/settings"))[1]["values"]["flip"], False)
        self.api.newest = mock.Mock(return_value=(None, None))
        self.assertIsNone(self.api.side())
        self.api.newest.assert_not_called()  # so no sides are looked up either
        listener = self.hub.subscribe()
        self.assertEqual((await self.act("change", {"flip": True}))[0], 200)
        self.assertIn("now", [listener[0].get_nowait()["event"] for _ in range(listener[0].qsize())])  # open pages follow at once
        self.api.newest.reset_mock()
        self.api.side()
        self.api.newest.assert_called_once()

    async def test_the_lock_screen_card_can_be_turned_off(self):
        await self.sign_in()
        self.assertIs((await self.request("GET", "/page/now"))[1]["lockscreen"], True)
        listener = self.hub.subscribe()
        self.assertEqual((await self.act("change", {"lockscreen": False}))[0], 200)
        sent = []
        while not listener[0].empty():
            sent.append(listener[0].get_nowait())
        self.assertIn(("now", False), [(e["event"], e.get("lockscreen")) for e in sent])  # off at once on open pages
        self.assertIs((await self.request("GET", "/page/now"))[1]["lockscreen"], False)

    async def test_localhost_is_no_address_for_the_tuneshine(self):
        await self.sign_in()
        for host in ("localhost:8080", "127.0.0.1:8080", "[::1]:8080"):
            await self.act("change", {"tuneshine": "192.0.2.9", "tuneshine_on": True}, host=host)
            self.assertIsNone(self.covers.receiver, host)

    async def test_a_proxy_does_not_replace_the_address_the_tuneshine_uses(self):
        await self.sign_in()
        on = {"tuneshine": "192.0.2.9", "tuneshine_on": True}
        proxy = lambda host: {"origin": f"https://{host}", "x-forwarded-proto": "https", "x-forwarded-for": "192.0.2.7"}
        address = lambda headers: self.api.settings.reachable(headers)
        self.assertEqual(address(proxy("groove.example")), "https://groove.example")  # none other is known
        await self.act("change", on, host="192.168.1.20:8080")
        self.assertEqual(self.covers.receiver, "http://192.168.1.20:8080")
        self.assertEqual(address(proxy("groove.example")), "http://192.168.1.20:8080")
        self.assertEqual(address({"origin": "http://192.168.1.21:8080"}), "http://192.168.1.21:8080")  # it has moved

    async def test_a_mirror_is_remembered_until_it_is_deleted(self):
        await self.sign_in()
        async def after(**change):
            values = (await self.act("change", change))[1]["values"]
            self.assertEqual((make(self.path).get("musicbrainz"), make(self.path).get("mirror")), (values["musicbrainz"], values["mirror"]))
            return values["musicbrainz"], values["mirror"]
        mine, public = "http://192.168.1.30:5000/ws/2", albums.PUBLIC
        self.assertEqual(await after(musicbrainz=public), (public, ""))
        self.assertEqual(await after(musicbrainz="192.168.1.30:5000"), (mine, mine))
        self.assertEqual(await after(musicbrainz=public), (public, mine))
        self.assertEqual(await after(mode="songs"), (public, mine))
        self.assertEqual(await after(musicbrainz=public, mirror=""), (public, ""))

    def test_a_mirror_from_before_they_were_remembered(self):
        first = make(self.path)
        first.change({"musicbrainz": "192.168.1.30:5000"})
        with first.open() as db:
            db.execute("DELETE FROM settings WHERE name = 'mirror'")
        again = make(self.path)
        again.change({"musicbrainz": albums.PUBLIC})
        self.assertEqual(make(self.path).get("mirror"), "http://192.168.1.30:5000/ws/2")

    async def test_songs_mode_lists_songs(self):
        await self.sign_in()
        for i in (1, 2):
            self.hub.history.add(dict(track_id=str(i), title=f"T{i}", artist="A", album="B", release_group="g",
                                      started=f"2026-03-23T00:0{i}:00Z", heard=f"2026-03-23T00:0{i}:30Z"))
        kinds = lambda answer: ([i["type"] for i in answer[1]["items"]], answer[1]["can_save"])
        self.assertEqual(kinds(await self.request("GET", "/page/timeline")), (["album"], True))
        await self.act("change", {"mode": "songs"})
        self.assertEqual(kinds(await self.request("GET", "/page/timeline")), (["song", "song"], False))
        self.assertEqual((await self.request("GET", "/page/status"))[1]["albums"], "off")
        self.assertEqual((await self.request("GET", "/page/albums/find?q=x"))[0], 404)
        self.assertIs((await self.request("GET", "/page/albums"))[1]["can_save"], False)
        await self.act("change", {"mode": "albums"})
        self.assertEqual(kinds(await self.request("GET", "/page/timeline")), (["album"], True))

    async def test_mute_works_and_a_hard_mute_stays(self):
        await self.sign_in()
        self.assertEqual((await self.act("mute"))[1]["mode"], "muted")
        self.assertEqual((await self.act("unmute"))[1]["mode"], "unmuted")
        self.receiver.mode = "hard_muted"
        status, answer = await self.act("unmute")
        self.assertEqual((status, answer["error"], self.receiver.mode), (409, "hard_muted", "hard_muted"))

    async def test_mute_when_the_music_stops(self):
        await self.sign_in()
        self.receiver.active = None
        muting = self.api.quiet = quiet.Quiet(self.receiver, self.settings, lambda **e: None)
        muting.record(dict(event="mode", mode="unmuted"))
        shown = (await self.request("GET", "/page/settings"))[1]
        self.assertEqual((shown["values"]["mute_after"], shown["microphone"]["mutes_in"]), (0, None))
        for wrong in (-5, 1441, "soon", 2.5):
            self.assertEqual((await self.act("change", {"mute_after": wrong}))[0], 400)
        self.assertEqual((await self.act("change", {"mute_after": 15}))[1]["values"]["mute_after"], 15)
        self.assertAlmostEqual((await self.request("GET", "/page/status"))[1]["microphone"]["mutes_in"], 900, delta=5)
        self.assertEqual(make(self.path).get("mute_after"), 15)
        muting.muting = True
        muting.record(dict(event="mode", mode="muted"))
        self.receiver.mode = "muted"
        microphone = (await self.request("GET", "/page/status"))[1]["microphone"]
        self.assertEqual((microphone["muted_after"], microphone["mutes_in"]), (15, None))
        self.assertTrue(microphone["muted_at"].endswith("Z"))
        self.assertEqual((await self.act("change", {"mute_after": 0}))[1]["values"]["mute_after"], 0)
        self.assertEqual(make(self.path, GROOVESIGNAL_MUTE_AFTER="30").get("mute_after"), 30)

    async def test_musicbrainz_test(self):
        await self.sign_in()
        entry, songs = {"id": settings_api.ARTIST}, {"recordings": [{"id": "1"}]}
        for answers, expected in (([entry, songs], (True, True)), ([entry, {"recordings": []}], (True, False)),
                                  ([entry, urllib.error.URLError("x")], (True, False)), ([{"id": "other"}], (False, None)),
                                  ([ValueError("no JSON")], (False, None)), ([TimeoutError()], (False, None))):
            asked = []

            def ask(url):
                asked.append(url)
                answer = answers[len(asked) - 1]
                if isinstance(answer, Exception):
                    raise answer
                return answer
            self.api.settings.ask = ask
            status, answer = await self.act("test-musicbrainz", {"address": "192.168.1.30:5000"})
            self.assertEqual((status, answer["ok"], answer.get("search")), (200, *expected))
            self.assertTrue(asked[0].startswith("http://192.168.1.30:5000/ws/2/artist/"))
        self.assertEqual((await self.act("test-musicbrainz", {"address": ""}))[0], 400)
        self.assertEqual(self.settings.stored, {})  # a test changes nothing

    async def test_tuneshine_test(self):
        await self.sign_in()
        got = []

        async def fetch(path):
            got.append(await self.request("GET", path, cookie=False))

        def device(request, timeout, fetches=True):
            if request.data and fetches:
                url = json.loads(request.data)["imageUrl"]
                self.assertTrue(url.startswith("http://192.168.1.20:8080/api/covers/"))
                asyncio.run_coroutine_threadsafe(fetch(url[len("http://192.168.1.20:8080"):]), loop)
            return self.device(request, timeout)
        loop = asyncio.get_running_loop()
        self.covers.urlopen = device
        status, answer = await self.act("test-tuneshine", {"address": "http://192.0.2.9"})
        self.assertEqual((status, answer["ok"], answer["loads"]), (200, True, True))
        await asyncio.sleep(0.05)
        self.assertEqual((got[0][0], got[0][1][:8]), (200, b"\x89PNG\r\n\x1a\n"))
        self.assertEqual((self.device.posts()[0]["expiresIn"], self.settings.stored), (8, {}))
        with mock.patch.object(settings_api, "LOADS", 0.05):  # a firewall in the way
            self.covers.urlopen = lambda request, timeout: device(request, timeout, False)
            answer = (await self.act("test-tuneshine", {"address": "http://192.0.2.9"}))[1]
            self.assertEqual((answer["ok"], answer["loads"], answer["receiver"]), (True, False, "http://192.168.1.20:8080"))
        self.assertIsNone(self.api.settings.trial)
        self.device.local = dict(itemId="spotify:1")  # someone else's picture stays
        posts = len(self.device.posts())
        answer = (await self.act("test-tuneshine", {"address": "http://192.0.2.9"}))[1]
        self.assertEqual((answer["busy"], answer["loads"], len(self.device.posts())), (True, None, posts))
        self.device.fail = urllib.error.URLError("down")
        self.assertFalse((await self.act("test-tuneshine", {"address": "http://192.0.2.9"}))[1]["ok"])
        self.covers.urlopen = lambda request, timeout: Response(b'{"name": "a printer"}')
        self.assertFalse((await self.act("test-tuneshine", {"address": "http://192.0.2.9"}))[1]["ok"])

    async def test_clearing_the_covers_keeps_the_rest(self):
        await self.sign_in()
        self.cache.put("0" * 32, "image/jpeg", b"x" * 1000)
        self.hub.history.add(dict(track_id="1", title="T", artist="A", started="2026-03-23T00:00:00Z", heard=None))
        self.assertEqual((await self.act("clear-covers"))[1]["used"], 0)
        self.assertEqual((self.cache.size, self.cache.cover("0" * 32), self.hub.history.count()), (0, None, 1))
        self.cache.put("1" * 32, "image/jpeg", b"x")
        self.assertEqual(self.cache.total(), 1)

    async def test_the_log_file_needs_the_password_and_has_nothing_private(self):
        self.assertEqual((await self.act("log"))[0], 401)
        await self.sign_in()
        self.settings.change({"tuneshine": "http://192.168.1.122", "tuneshine_on": True, "musicbrainz": "http://bigserver:5000/ws/2", "url": "http://my-pi:8080"})
        for n, secret in enumerate(test_logfile.SECRETS.values()):
            self.hub.record({"event": "display", "outcome": "error", "error": f"could not reach {secret}, sorry", "client": secret, "item": secret, "cover": secret})
        self.hub.record({"event": "album", "outcome": "error", "error": "certificate is not valid for 'bigserver' or MY-PI"})
        self.hub.record({"event": "recognition", "outcome": "new", "track_id": "1", "title": "Here Today", "artist": "The Beach Boys", "album": "Pet Sounds", "offset": 3})
        status, answer = await self.act("log")
        found = answer["text"]
        self.assertEqual(status, 200)
        self.assertRegex(answer["name"], r"^groovesignal-log-\d{4}-\d\d-\d\d\.txt$")
        for secret in (*test_logfile.SECRETS.values(), "bigserver", "my-pi", "192.168", "correct horse"):
            self.assertNotIn(secret.lower(), found.lower())
        for part in ("Here Today", "musicbrainz: own copy", "tuneshine_on: yes", "covers_limit: 5000"):
            self.assertIn(part, found)
        self.assertNotIn("Here Today", (await self.act("log", {"songs": False}))[1]["text"])
        self.assertIsNone(re.search(r"\b[0-9a-f]{32,}\b", found))

    async def test_the_live_log(self):
        await self.sign_in()
        self.hub.record({"event": "control_connected", "client": "192.168.1.9"})
        self.hub.record({"event": "album", "outcome": "error", "error": "http://192.168.1.9/x did not answer"})
        lines = (await self.act("live-log"))[1]["lines"]
        self.assertEqual([(l["text"], l["bad"]) for l in lines], [("control_connected", False), ('album [error] error="[private] did not answer"', True)])
        self.assertEqual((await self.act("live-log", {"since": lines[-1]["id"]}))[1], {"lines": [], "restarted": False})
        self.hub.record({"event": "gap", "seconds": 2.5})
        self.assertEqual([l["text"] for l in (await self.act("live-log", {"since": lines[-1]["id"]}))[1]["lines"]], ["gap seconds=2.5"])
        answer = (await self.act("live-log", {"since": 99999}))[1]  # the page was open while the receiver restarted
        self.assertEqual((answer["restarted"], len(answer["lines"])), (True, 3))
        self.assertEqual((await self.act("live-log", {"since": "x"}))[0], 400)
        self.assertEqual([e for e in self.events if "live" in e.get("command", "")], [])  # it does not fill the log with itself

    async def test_a_message_to_the_phone(self):
        await self.sign_in()
        with mock.patch("backend.settings_api.send") as send:
            self.assertEqual(await self.act("test-phone", {"address": "a-topic"}), (200, {"ok": True}))
            self.assertEqual(send.call_args.args[0], "https://ntfy.sh/a-topic")
            self.assertEqual((await self.act("test-phone", {"address": "a b"}))[0], 400)
            send.side_effect = urllib.error.URLError("no")
            self.assertFalse((await self.act("test-phone", {"address": "a-topic"}))[1]["ok"])
        status, shown = await self.act("change", {"phone": "a-topic", "phone_on": True})
        self.assertEqual((status, shown["values"]["phone"], self.settings.phone), (200, "https://ntfy.sh/a-topic", "https://ntfy.sh/a-topic"))
        self.assertNotIn("a-topic", str(self.events) + (await self.act("log"))[1]["text"])
        await self.act("change", {"phone_on": False})
        self.assertEqual((self.settings.phone, self.settings.get("phone")), ("", "https://ntfy.sh/a-topic"))

    async def test_alerts_on_this_device(self):
        self.api.push = Push(self.settings)
        phone = {"address": "https://web.push.apple.com/a-secret"}
        self.assertEqual((await self.act("push-on", phone))[0], 401)
        self.assertEqual(self.api.push.phones, {})
        await self.sign_in()
        self.assertEqual((await self.act("push-test", phone))[0], 400)  # only to one that was added
        self.assertEqual((await self.act("push-on", {"address": "http://192.168.1.1/x"}))[0], 400)
        with mock.patch.object(self.api.push, "send") as send, mock.patch("backend.push.WAITS", ()):
            status, answer = await self.act("push-on", phone)
            self.assertEqual((status, answer["sent"], answer["phones"]), (200, True, self.api.push.known()))
            send.assert_called_once_with(phone["address"], True)
            send.side_effect = urllib.error.HTTPError(phone["address"], 403, "no", {}, None)
            answer = (await self.act("push-test", phone))[1]
            self.assertEqual((answer["sent"], len(answer["phones"])), (False, 1))
            self.assertIn("403", answer["why"])
            send.side_effect = urllib.error.HTTPError(phone["address"], 410, "gone", {}, None)
            answer = (await self.act("push-test", phone))[1]
            self.assertEqual((answer["phones"], answer["gone"]), ([], True))  # the page then asks the browser for another address
        self.api.push.add(phone["address"], "Pixel")
        shown = (await self.act("push-off", {"id": "another"}))[1]["phones"]
        self.assertEqual([p["name"] for p in shown], ["Pixel"])
        self.assertEqual((await self.act("push-off", {"id": shown[0]["id"]}))[1]["phones"], [])
        self.assertNotIn("a-secret", str(self.events) + str(answer))

    async def test_the_limit_for_covers(self):
        await self.sign_in()
        for i in range(3):
            self.cache.put(str(i) * 32, "image/jpeg", b"x" * 60_000_000 if i < 2 else b"x")
        status, answer = await self.act("change", {"covers_limit": 100})
        self.assertEqual((status, answer["values"]["covers_limit"], answer["covers"]), (200, 100, {"used": 60_000_001, "limit": 100_000_000}))
        self.assertEqual((await self.act("change", {"covers_limit": 50}))[0], 400)

    async def test_a_new_password_ends_the_other_sign_ins(self):
        await self.sign_in()
        other = self.cookie
        self.assertEqual((await self.act("password", {"old": "wrong", "new": "another one"}))[0], 401)
        self.assertEqual((await self.act("password", {"old": self.PASSWORD, "new": "short"}))[0], 400)
        self.assertEqual((await self.act("password", {"old": self.PASSWORD, "new": "another one"}))[0], 200)
        self.cookie = self.fresh
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 200)
        self.cookie = other
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 401)
        self.assertEqual((await self.request("POST", "/page/login", {"password": self.PASSWORD}))[0], 401)
        self.assertEqual((await self.request("POST", "/page/login", {"password": "another one"}))[0], 200)
        self.assertNotIn("another one", json.dumps(self.events))

    async def test_the_old_password_ends_also_while_it_is_checked(self):
        await self.sign_in()
        real, newer = login.matches, login.hashed("set meanwhile")

        def matches(password, stored):
            found = real(password, stored)
            self.api.login.store(newer)  # set on the receiver just now
            return found
        for path, body in (("/page/login", {"password": self.PASSWORD}), ("/page/settings/password", {"old": self.PASSWORD, "new": "another one"})):
            self.api.login.store(login.hashed(self.PASSWORD))
            self.cookie = self.api.login.cookie().split(";")[0]
            with mock.patch.object(login, "matches", matches):
                self.assertEqual((await self.request("POST", path, body))[0], 401, path)
            self.assertEqual(self.api.login.stored, newer)
            self.assertNotIn("Set-Cookie", self.head)

    async def test_guessing_the_password_there_is_cut_off_too(self):
        await self.sign_in()
        for _ in range(5):
            self.assertEqual((await self.act("password", {"old": "wrong", "new": "another one"}))[0], 401)
        self.assertEqual((await self.act("password", {"old": self.PASSWORD, "new": "another one"}))[0], 429)

    async def test_signing_out_the_other_devices(self):
        await self.sign_in()
        other = self.cookie
        self.assertEqual((await self.act("sign-out-others"))[0], 200)
        self.cookie = self.fresh
        await self.start()
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 200)
        self.cookie = other
        self.assertEqual((await self.request("GET", "/page/settings"))[0], 401)

    async def test_signed_out_while_waiting_in_line(self):
        await self.sign_in()
        async with self.api.settings.changing:
            waiting = asyncio.create_task(self.act("api-key"))
            while not self.api.settings.changing._waiters:
                await asyncio.sleep(.01)
            self.api.login.renew()  # signed out from another device
        self.assertEqual(await waiting, (401, {"error": "sign in first"}))
        self.assertEqual(self.api.login.api_key, "")

    async def test_what_env_sets_is_locked(self):
        await self.start(GROOVESIGNAL_MODE="songs", GROOVESIGNAL_PASSWORD=self.PASSWORD)
        await self.sign_in()
        shown = (await self.request("GET", "/page/settings"))[1]
        self.assertEqual((shown["locked"], shown["password_fixed"]), ({"mode": "GROOVESIGNAL_MODE"}, True))
        self.assertEqual((await self.act("change", {"mode": "albums"}))[0], 400)
        self.assertEqual((await self.act("password", {"old": self.PASSWORD, "new": "another one"}))[0], 400)


if __name__ == "__main__":
    unittest.main()
