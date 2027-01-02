import asyncio
import hashlib
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from backend import api, cache, login, scrobble
from backend.albums import album_id
from tests import test_settings

KEY, SECRET, SESSION, TOKEN = "a1" * 16, "5e" * 16, "the-session-key", "01234567-89ab-cdef-0123-456789abcdef"
METHODS = {"auth.getToken", "auth.getSession", "track.updateNowPlaying", "track.scrobble"}  # free, also with a key of a free account


class Service:
    """A stand-in for Last.fm: checks signatures, remembers what it was sent and fails when told to."""
    path = "/2.0/"

    def __init__(self):
        self.approved, self.user, self.fail, self.calls = False, "listener", None, []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                status, answer, *more = self.asked(handler, handler.rfile.read(int(handler.headers.get("Content-Length", 0))))
                body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                handler.send_response(status)
                handler.send_header("Content-Length", str(len(body)))
                for name, value in more:
                    handler.send_header(name, value)
                handler.end_headers()
                handler.wfile.write(body)

            do_GET = do_POST

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{self.path}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def asked(self, handler, body):
        return self.answer(dict(urllib.parse.parse_qsl(body.decode())))

    def answer(self, form):
        self.calls.append(form)
        error = lambda code, status=403: (status, {"error": code, "message": "words"})
        signed = "".join(k + form[k] for k in sorted(form) if k not in ("api_sig", "format")) + SECRET
        if self.fail is not None:
            return self.fail if isinstance(self.fail, tuple) else error(self.fail)
        if form["api_key"] != KEY:
            return error(10)
        if form["api_sig"] != hashlib.md5(signed.encode()).hexdigest():
            return error(13)
        if form["method"] == "auth.getToken":
            return 200, {"token": "the-token"}
        if form["method"] == "auth.getSession":
            return (200, {"session": {"name": self.user, "key": SESSION, "subscriber": 0}}) if self.approved else error(14)
        if form["sk"] != SESSION:
            return error(9)
        return 200, {"scrobbles": {"@attr": {"accepted": 1, "ignored": 0}}}

    def sent(self, method="track.scrobble"):
        """The songs of each request."""
        return [[form[k] for k in sorted((k for k in form if k.startswith("track")), key=lambda k: int(k[6:-1] or 0))]
                for form in self.calls if form["method"] == method]


class Brainz(Service):
    """A stand-in for ListenBrainz. fail: a status, or a whole answer."""
    path = "/1/"

    def asked(self, handler, body):
        self.calls.append(json.loads(body) if body else {})
        self.agent = handler.headers["User-Agent"]
        known = handler.headers["Authorization"] == f"Token {TOKEN}"
        if self.fail is not None:
            return self.fail if isinstance(self.fail, tuple) else (self.fail, {"code": self.fail, "error": "words"})
        if handler.path == "/1/validate-token" and handler.command == "GET":
            return 200, {"code": 200, "valid": known, "message": "words"} | ({"user_name": self.user} if known else {})
        if handler.path != "/1/submit-listens" or handler.command != "POST":
            return 404, {}
        return (200, {"status": "ok"}) if known else (401, {"code": 401, "error": "words"})

    def sent(self, *kinds):
        """The songs of each request."""
        return [[listen["track_metadata"]["track_name"] for listen in call["payload"]] for call in self.calls
                if call.get("listen_type") in (kinds or ("single", "import"))]


class Tests(unittest.IsolatedAsyncioTestCase):
    PASSWORD = test_settings.Page.PASSWORD
    start, request, sign_in, act = (getattr(test_settings.Page, name) for name in ("start", "request", "sign_in", "act"))

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")
        self.cache = cache.Cache(os.path.join(folder.name, "cache.db"))
        self.addCleanup(self.cache.close)
        self.service, self.other = Service(), Brainz()
        self.addCleanup(self.service.close)
        self.addCleanup(self.other.close)
        for patch in (mock.patch.object(login, "ROUNDS", 1000), mock.patch.object(scrobble.Lastfm, "URL", self.service.url),
                      mock.patch.object(scrobble.ListenBrainz, "URL", self.other.url)):
            patch.start()
            self.addCleanup(patch.stop)
        self.now, self.cookie = float(int(time.time())), None
        await self.restart()
        self.api.login.store(login.hashed(self.PASSWORD))
        await self.sign_in()

    async def restart(self, **env):
        await self.start(**env)
        self.hub.clock = lambda: self.now
        self.lastfm, self.brainz = (self.api.settings.scrobblers[name] for name in ("lastfm", "listenbrainz"))

    async def step(self, action, service="lastfm", **data):
        return await self.act(action, {"service": service, **data})

    async def connect(self):
        self.service.approved = True
        await self.step("connect", key=KEY, secret=SECRET)
        status, answer = await self.step("finish")
        self.assertEqual((status, answer["scrobblers"]["lastfm"]["user"]), (200, self.service.user))
        self.assertLessEqual({call["method"] for call in self.service.calls}, METHODS)
        self.service.calls.clear()

    async def connect_brainz(self):
        status, answer = await self.step("connect", "listenbrainz", token=TOKEN)
        self.assertEqual((status, answer["scrobblers"]["listenbrainz"]["user"]), (200, self.other.user))
        self.other.calls.clear()

    def hear(self, title, heard, length=None, offset=5, first=True, **more):
        """A song recognized at offset, and last so many seconds later."""
        song = dict(track_id=title, title=title, artist="Artist", album="Shazam's album", isrc=None, artwork=None) | more
        if first:
            self.hub.record(dict(song, event="recognition", outcome="new", offset=offset))
            if length:
                self.hub.record(dict(event="length", track_id=title, seconds=length))
        self.now += heard
        self.hub.record(dict(song, event="recognition", outcome="same", offset=offset + heard))

    async def later(self, seconds=scrobble.WAIT):
        self.now += seconds
        await asyncio.gather(self.lastfm.look(), self.brainz.look())

    # Connecting
    async def test_connecting(self):
        view = (await self.request("GET", "/page/settings"))[1]["scrobblers"]["lastfm"]
        self.assertEqual(view, {"user": None, "refused": None, "waiting": False, "approve": None})
        status, answer = await self.step("connect", key=f" {KEY} ", secret=SECRET)
        self.assertEqual((status, answer["scrobblers"]["lastfm"]["approve"]), (200, f"https://www.last.fm/api/auth/?api_key={KEY}&token=the-token"))
        self.assertEqual(await self.step("finish"), (400, {"error": "Not approved yet. Open Last.fm first."}))
        self.service.approved = True
        status, answer = await self.step("finish")
        self.assertEqual((status, answer["scrobblers"]["lastfm"]), (200, view | {"user": "listener"}))
        await self.restart()
        self.assertEqual((await self.request("GET", "/page/settings"))[1]["scrobblers"]["lastfm"]["user"], "listener")

    async def test_what_goes_wrong_while_connecting(self):
        for sent in ({}, {"key": KEY}, {"key": KEY, "secret": "short"}, {"key": [1], "secret": SECRET}):
            self.assertEqual((await self.step("connect", **sent))[0], 400, sent)
        self.assertEqual((await self.step("finish"))[0], 400)
        self.assertEqual(self.service.calls, [])
        for key, secret, words in (("b" * 32, SECRET, "doesn't know"), (KEY, "c" * 32, "shared secret doesn't match")):
            status, answer = await self.step("connect", key=key, secret=secret)
            self.assertEqual(status, 400)
            self.assertIn(words, answer["error"])
        await self.step("connect", key=KEY, secret=SECRET)
        for fail, words, goes_on in ((11, "error 11", True), ((200, b"<html>"), "Can't reach", True), ((200, {}), "Can't reach", True), (15, "too long", False)):
            self.service.fail = fail
            self.assertIn(words, (await self.step("finish"))[1]["error"])
            self.assertEqual(bool(self.lastfm.view()["approve"]), goes_on)
        self.assertIsNone(self.lastfm.view()["user"])

    async def test_no_secret_ever_leaves(self):
        """Not in any answer, event or error, whatever goes wrong; and only someone signed in may do anything."""
        seen, printed = [], []
        ask = self.request

        async def request(*args, **more):
            answer = await ask(*args, **more)
            seen.append(self.head + repr(answer))
            return answer
        self.request, self.act = request, lambda name, body=None: request("POST", "/page/settings/" + name, body or {})
        self.api.report = lambda **e: (printed.append(json.dumps(e)), self.hub.record(e))
        await self.step("connect", key=KEY, secret=SECRET)
        await self.connect()
        await self.connect_brainz()
        await self.step("connect", key=SECRET, secret=SECRET + "x")
        await self.step("connect", "listenbrainz", token=TOKEN + "\r\nX: y")
        await self.act("change", {"lastfm_secret": "x"})
        for number, fail in enumerate((None, 11, 6, (500, b"broken"), (200, b"[]"), 9)):
            self.service.fail, self.other.fail = fail, (None, 429, 400, (500, b"broken"), (200, b"<html>"), 401)[number]
            self.hear(f"Song {number}", 200, 200)
            self.now += 7200
            await self.later(0)
            for path in ("/page/settings", *api.ENDPOINTS):
                if "events" not in path:
                    await request("GET", path)
                    await request("GET", path.replace("/api/", "/page/"))
        self.assertEqual((self.lastfm.refused, self.brainz.refused), (9, 401))
        for text in seen + printed:
            for secret in (SECRET, SESSION, TOKEN):
                self.assertNotIn(secret, text)
        self.cookie = None
        self.assertEqual((await request("GET", "/page/settings"))[0], 401)
        for service in ("lastfm", "listenbrainz"):
            for action in ("connect", "finish", "disconnect"):
                self.assertEqual((await self.step(action, service, token=TOKEN))[0], 401)
        self.assertEqual((self.lastfm.view()["user"], self.brainz.view()["user"]), ("listener", "listener"))

    # What counts
    async def test_a_play_is_sent_once(self):
        self.hear("Before", 100, 180)
        await self.connect()
        self.hear("Before", 60, first=False)  # it still plays, but began before
        self.hear("Song", 170, 180.4, isrc="X")
        began = int(self.now - 175)
        await self.lastfm.look()
        await self.later(scrobble.WAIT - 1)
        self.assertEqual(self.service.sent(), [])  # it is told as playing now, but not as played
        await self.later(1)
        self.assertEqual(self.service.sent(), [["Song"]])
        form = self.service.calls[-1]
        self.assertEqual({k: form[k] for k in form if "[0]" in k}, {"artist[0]": "Artist", "track[0]": "Song", "timestamp[0]": str(began),
                                                                 "album[0]": "Shazam's album", "duration[0]": "180"})
        await self.later()
        await self.restart()
        await self.later()
        self.assertEqual(self.service.sent(), [["Song"]])

    async def test_how_long_a_song_must_be_heard(self):
        await self.connect()
        for title, heard, length in (("half", 90, 180), ("less", 80, 180), ("long", 240, 1200), ("long, less", 230, 1200), ("too short", 29, 30),
                                     ("unknown", 90, None), ("unknown, less", 80, None)):
            self.hear(title, heard, length)
            self.now += 900  # so that none begins where another one ends
        await self.later(scrobble.LONGEST_PAUSE)
        self.assertEqual(self.service.sent(), [["half", "long", "unknown"]])

    async def test_a_quiet_song_heard_to_its_end(self):
        """Shazam knew it only once, but the next one began when it was over."""
        await self.connect()
        self.hear("Quiet", 0, 180, offset=20)
        self.now += 165
        self.hear("Next", 170, 180)
        await self.later()
        self.assertEqual(self.service.sent(), [["Quiet", "Next"]])

    async def test_a_pause_is_not_listening_and_a_paused_song_goes_on(self):
        await self.connect()
        self.hear("Song", 40, 180)
        await self.later(1200)
        for heard, sent in ((20, []), (30, [["Song"]])):  # at 65 and 95 seconds
            await self.restart()
            self.hear("Song", heard, 180, offset=45 if heard == 20 else 65)
            self.assertEqual(self.hub.history.count(), 1)
            await self.later()
            self.assertEqual(self.service.sent(), sent)

    async def test_a_restart_in_the_middle(self):
        await self.connect()
        self.hear("Song", 60, 180)
        self.hub.save_heard()
        await self.restart()
        self.now += 10
        self.hear("Song", 60, 180, offset=75, track_id="another entry")
        await self.later()
        await self.restart()
        await self.later()
        self.assertEqual(self.service.sent(), [["Song"]])

    async def test_a_wrong_song_in_the_middle(self):
        """The long one is stored as two plays, each long enough."""
        await self.connect()
        self.hear("Long", 300, 1200)
        self.hear("Stray", 5)
        self.hear("Long", 300, 1200, offset=310)
        self.assertEqual(self.hub.history.count(), 3)
        await self.later()
        self.assertEqual(self.service.sent(), [["Long"]])

    async def test_removed_and_corrected(self):
        await self.connect()
        self.hear("Wrong", 170, 180)
        self.hear("Moved", 170, 180)
        wrong, moved = [p["id"] for p in self.hub.history.plays(2)[::-1]]
        await self.later(60)
        self.assertEqual((await self.request("DELETE", f"/page/plays/{wrong}"))[0], 200)
        self.hub.history.update(moved, album="The right one", release_group="g", chosen=1)
        await self.later()
        self.assertEqual((self.service.sent(), self.service.calls[-1]["album[0]"]), ([["Moved"]], "The right one"))

    async def test_the_album_is_the_one_on_the_timeline(self):
        await self.connect()
        for title in ("One", "Two"):
            self.hear(title, 170, 180)
        items = [{"type": "album", "title": "The record", "release_group": "g", "songs": [dict(id=i, how=how) for i, how in ((2, "other"), (1, "own"), (None, "unheard"))]}]
        with mock.patch.object(self.api, "grouped", lambda *a, **k: (items, None)):
            await self.later()
        self.assertEqual([self.service.calls[-1][f"album[{i}]"] for i in (0, 1)], ["The record", "Shazam's album"])

    async def test_playing_now(self):
        await self.connect()
        self.hub.record(dict(event="recognition", outcome="candidate", track_id="1", title="Song", artist="Artist", offset=1))
        await self.lastfm.look()
        self.assertEqual(self.service.calls, [])
        self.hub.covers_reported = True
        self.hear("Song", 0, 180)
        await self.lastfm.look()
        self.assertEqual(self.service.calls, [])  # its album is not chosen yet
        self.hub.record(dict(event="display", outcome="cover", track_id="Song", cover=None, album="The record"))
        for _ in range(2):
            await self.lastfm.look()
        self.assertEqual([(f["method"], f["track"], f["album"], f["duration"]) for f in self.service.calls],
                         [("track.updateNowPlaying", "Song", "The record", "180")])

    # When it does not work
    async def test_offline_plays_are_kept_and_sent_in_batches(self):
        await self.connect()
        with socket.socket() as nobody:
            nobody.bind(("127.0.0.1", 0))
            port = nobody.getsockname()[1]
        with mock.patch.object(scrobble.Lastfm, "URL", f"http://127.0.0.1:{port}/"):
            self.hear("Too old", 170, 180)
            await self.later()
            self.assertEqual(((await self.request("GET", "/page/settings"))[1]["scrobblers"]["lastfm"]["waiting"], self.events[-1]["error"]), (True, "URLError"))
            self.now += scrobble.Lastfm.OLDEST
            for number in range(120):
                self.hear(f"{number}", 170, 180)
        await self.later()
        self.hub.save_heard()
        await self.restart()
        for _ in range(4):
            await self.later(3600)
        self.assertEqual([len(songs) for songs in self.service.sent()], [50, 50, 20])
        self.assertEqual(sum(self.service.sent(), []), [str(n) for n in range(120)])
        self.assertFalse(self.lastfm.view()["waiting"])

    async def test_each_kind_of_error(self):
        await self.connect()
        for fail in (8, 11, 16, 29, (500, b"broken"), (503, b""), (200, b"<html>")):  # a try later, less and less often
            self.service.fail = fail
            self.lastfm.failures = 0
            self.hear(f"Song {fail}", 170, 180)
            await self.later(scrobble.WAIT)
            waits = []
            for _ in range(8):
                waits.append(self.lastfm.not_before - self.now)
                before = len(self.service.calls)
                await self.later(waits[-1] - 1)
                self.assertEqual(len(self.service.calls), before)
                await self.later(1)
                self.assertEqual(len(self.service.calls), before + 1)
            self.assertEqual(waits, [60, 120, 240, 480, 960, 1920, 3600, 3600])
            self.service.fail = None
            self.service.calls.clear()
            await self.later(3600)
            self.assertEqual(self.service.sent(), [[f"Song {fail}"]])
        self.service.fail = 6  # about the plays: not sent again, and the next ones go on
        self.hear("Bad", 170, 180)
        await self.later()
        await self.later()
        self.assertEqual((self.events[-1]["error"], self.events[-1]["plays"]), ("error 6", 1))
        self.service.fail = None
        self.service.calls.clear()
        self.hear("Good", 170, 180)
        await self.later()
        self.assertEqual(self.service.sent(), [["Good"]])

    async def test_a_song_goes_out_once_even_if_that_could_not_be_stored(self):
        await self.connect()
        self.hear("Song", 170, 180)
        with mock.patch.object(self.lastfm, "store", side_effect=sqlite3.OperationalError("database or disk is full")):
            await self.later(scrobble.WAIT)
        self.assertEqual(self.service.sent(), [["Song"]])
        await self.later(3600)  # room again, and no more music
        self.assertFalse(self.lastfm.view()["waiting"])
        await self.restart()
        await self.later(3600)
        self.assertEqual(self.service.sent(), [["Song"]])

    async def test_an_ended_session_stops_it_until_connected_again(self):
        await self.connect()
        self.service.fail = 9
        self.hear("Song", 170, 180)
        await self.later()
        await self.later(7200)
        self.assertEqual((len(self.service.calls), self.lastfm.view()["refused"]), (1, 9))
        self.service.fail = None
        self.service.calls.clear()
        await self.step("connect")  # with the key it has
        await self.step("finish")
        self.assertIsNone(self.lastfm.view()["refused"])
        await self.later()
        self.assertEqual(self.service.sent(), [["Song"]])
        self.hear("Not theirs", 170, 180)
        self.service.user = "someone else"
        await self.connect()
        await self.later()
        self.assertEqual(self.service.sent(), [])

    async def test_disconnecting(self):
        await self.connect()
        self.hear("Song", 170, 180)
        status, answer = await self.step("disconnect")
        self.assertEqual((status, answer["scrobblers"]["lastfm"]["user"]), (200, None))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT name FROM settings WHERE name LIKE 'lastfm%'").fetchall(), [])
        db.close()
        await self.later()
        await self.restart()
        await self.connect()
        await self.later()
        self.assertEqual(self.service.calls, [])  # nothing from before

    async def test_disconnecting_while_it_sends(self):
        await self.connect()
        self.hear("Song", 170, 180)
        self.lastfm.announced = 1
        ask = self.lastfm.ask

        def slow(*args, **params):
            asyncio.run_coroutine_threadsafe(self.step("disconnect"), loop).result(5)
            return ask(*args, **params)
        loop, self.lastfm.ask = asyncio.get_running_loop(), slow
        await self.later()
        self.assertEqual((len(self.service.sent()), self.lastfm.kept), (1, {}))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT name FROM settings WHERE name LIKE 'lastfm%'").fetchall(), [])
        db.close()

    # ListenBrainz
    async def test_connecting_to_listenbrainz(self):
        for service, action in (("nobody", "connect"), (None, "connect"), ("listenbrainz", "finish"), ("listenbrainz", "look")):
            self.assertIn((await self.step(action, service, token=TOKEN))[0], (400, 404))
        for token, words in (("", "Copy the user token"), ("f" * 36, "doesn't know that token"), ("two words " * 3, "Copy the user token")):
            status, answer = await self.step("connect", "listenbrainz", token=token)
            self.assertEqual(status, 400)
            self.assertIn(words, answer["error"])
        for fail, words in ((429, "error 429"), ((500, b"broken"), "Can't reach ListenBrainz"), ((200, b"<html>"), "Can't reach"), ((200, {}), "Can't reach")):
            self.other.fail = fail
            self.assertIn(words, (await self.step("connect", "listenbrainz", token=TOKEN))[1]["error"])
        self.other.fail = None
        await self.connect_brainz()
        await self.restart()
        view = (await self.request("GET", "/page/settings"))[1]["scrobblers"]
        self.assertEqual((view["listenbrainz"], view["lastfm"]["user"]), ({"user": "listener", "refused": None, "waiting": False}, None))
        await self.step("disconnect", "listenbrainz")
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT name FROM settings WHERE name LIKE 'listenbrainz%'").fetchall(), [])
        db.close()

    async def test_listenbrainz_gets_no_id_that_is_ours(self):
        await self.connect_brainz()
        self.hear("One", 170, 180, release_group=album_id(9))
        self.hub.history.update(1, release_group=album_id(9), album="Only on Discogs")
        await self.later()
        about = self.other.calls[-1]["payload"][0]["track_metadata"]
        self.assertEqual((about["release_name"], "release_group_mbid" in about["additional_info"]), ("Only on Discogs", False))

    async def test_what_listenbrainz_gets(self):
        await self.connect_brainz()
        self.hear("One", 170, 180.4, isrc="USX", release_group="g1")
        self.hub.history.update(1, release_group="g1", album="The record")
        began = int(self.now - 175)
        self.hub.confirmed.update(album="The record", release_group="g1")
        await self.brainz.look()
        about = {"artist_name": "Artist", "track_name": "One", "release_name": "The record", "additional_info": {
            "isrc": "USX", "release_group_mbid": "g1", "duration_ms": 180400, "media_player": "GrooveSignal", "submission_client": "GrooveSignal"}}
        self.assertEqual(self.other.calls, [{"listen_type": "playing_now", "payload": [{"track_metadata": about}]}])
        self.assertTrue(self.other.agent.startswith("GrooveSignal/dev ( http"))
        await self.later()
        self.assertEqual(self.other.calls[1:], [{"listen_type": "single", "payload": [{"listened_at": began, "track_metadata": about}]}])
        self.other.calls.clear()
        for title in ("Two", "Three"):
            self.hear(title, 100, album=None)
        await self.later()
        call = self.other.calls[0]
        self.assertEqual((call["listen_type"], [listen["track_metadata"] for listen in call["payload"]]), ("import", [
            {"artist_name": "Artist", "track_name": title, "additional_info": {"media_player": "GrooveSignal", "submission_client": "GrooveSignal"}}
            for title in ("Two", "Three")]))

    async def test_each_kind_of_listenbrainz_error(self):
        await self.connect_brainz()
        for fail, wait in ((429, 60), ((429, {}, ("X-RateLimit-Reset-In", "90")), 90), ((503, b""), 60), ((200, b"<html>"), 60)):
            self.other.fail = fail
            self.hear(f"Song {fail}", 170, 180)
            await self.later()
            self.assertEqual((self.brainz.not_before - self.now, self.brainz.view()["waiting"]), (wait, True))
            self.other.fail = None
            self.other.calls.clear()
            await self.later(wait)
            self.assertEqual(self.other.sent(), [[f"Song {fail}"]])
        self.other.fail = 400  # about the plays: not sent again
        self.hear("Bad", 170, 180)
        await self.later()
        self.other.fail = 401
        self.hear("Good", 170, 180)
        await self.later()
        self.assertEqual((self.other.sent()[-2:], self.brainz.view()["refused"]), ([["Bad"], ["Good"]], 401))
        self.other.fail = None
        await self.connect_brainz()
        await self.later()
        self.assertEqual(self.other.sent(), [["Good"]])

    async def test_one_failing_does_not_hold_up_or_repeat_the_other(self):
        await self.connect()
        await self.connect_brainz()
        self.hear("One", 170, 180)
        self.service.fail = 11
        await self.later()
        self.other.fail = 401
        self.hear("Two", 170, 180)
        self.service.fail = None
        await self.later(3600)
        self.hub.save_heard()
        await self.restart()
        self.other.fail = None
        self.hear("Three", 170, 180)
        self.hub.save_heard()
        await self.later()
        await self.later()
        self.assertEqual((self.service.sent()[1:], self.other.sent()), ([["One", "Two"], ["Three"]], [["One"], ["Two"], ["Two", "Three"]]))
        await self.step("disconnect")
        self.hear("Four", 170, 180)
        await self.later()
        self.assertEqual((len(self.service.sent()), self.other.sent()[-1]), (3, ["Four"]))

    async def test_old_plays_still_go_to_listenbrainz(self):
        await self.connect()
        await self.connect_brainz()
        self.hear("Old", 170, 180)
        await self.later(scrobble.Lastfm.OLDEST)
        self.assertEqual((self.service.sent(), self.other.sent()), ([], [["Old"]]))

    async def test_one_request_at_a_time(self):
        await self.connect_brainz()
        self.hear("One", 170, 180)
        self.now += scrobble.WAIT
        self.hear("Two", 0, 180)
        await self.brainz.look()
        self.assertEqual((self.other.sent("playing_now"), self.other.sent()), ([["Two"]], []))
        await self.brainz.look()
        self.assertEqual(self.other.sent(), [["One"]])


if __name__ == "__main__":
    unittest.main()
