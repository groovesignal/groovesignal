"""What the security audit found, so that it stays fixed. The microphone's part is in test_button.py."""
import asyncio
import http.client
import http.server
import io
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from backend import albums, cache, display, fetch, receiver, settings_api
from tests import test_settings

OTHER = "music.example.com"


class Pages(test_settings.Page):
    async def test_a_website_that_leads_a_browser_here_sees_nothing(self):
        """DNS rebinding: its own name, this receiver's address."""
        for path in ("now", "timeline", "history", "albums", "log", "status", "events"):
            self.assertEqual((await self.request("GET", f"/page/{path}", host="evil.invalid:8080"))[0], 401, path)
        for name in ("192.168.1.20:8080", "localhost:8080", "[::1]:8080", "pi", "pi.local", "music.lan", "music.home.arpa"):
            self.assertEqual((await self.request("GET", "/page/now", host=name))[0], 200, name)
        for host, origin in (("[::1", False), ("pi", "http://[")):  # no address at all still gets an answer
            self.assertEqual((await self.request("POST", "/page/login", {}, host=host, origin=origin))[0], 403)

    async def test_a_name_is_good_once_somebody_signed_in_there(self):
        self.assertEqual((await self.request("GET", "/page/now", host=OTHER))[0], 401)
        self.assertEqual((await self.request("POST", "/page/login", {"password": self.PASSWORD}, host=OTHER))[0], 200)
        self.cookie = self.fresh
        self.assertEqual((await self.request("GET", "/page/now", host=OTHER))[0], 200)
        self.cookie = None  # the TV, say
        self.assertEqual((await self.request("GET", "/page/now", host=OTHER))[0], 200)
        self.assertEqual((await self.request("GET", "/page/now", host="evil.invalid"))[0], 401)
        await self.start()  # and after a restart
        self.assertEqual((await self.request("GET", "/page/now", host=OTHER))[0], 200)

    async def test_the_list_of_names_stays_short(self):
        self.api.login.trust(f"{n}.example.com" for n in range(50))
        self.api.login.trust(["no name", "a" * 300, ""])
        self.assertEqual((len(self.api.login.names), self.api.login.names[-1]), (20, "49.example.com"))

    async def test_who_only_looks_does_not_see_the_log(self):
        for path in ("log", "status"):
            self.assertEqual((await self.request("GET", f"/page/{path}"))[0], 401)
        await self.sign_in()
        for path in ("log", "status"):
            self.assertEqual((await self.request("GET", f"/page/{path}"))[0], 200)

    async def stream(self, cookie=""):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"GET /page/events?level=1 HTTP/1.1\r\nHost: pi\r\n{cookie}\r\n".encode())
        await reader.readuntil(b"event: now")
        self.hub.record({"event": "level", "rms": 500})
        self.hub.record({"event": "api_command", "command": "login", "client": "192.168.1.9"})
        self.hub.record({"event": "mode", "mode": "muted"})  # the last one: a "now" follows
        seen = await asyncio.wait_for(reader.readuntil(b"event: now"), 5)
        writer.close()
        return [json.loads(line[6:]) for line in seen.decode().split("\n") if line.startswith("data: ")][1:]

    async def test_nor_how_loud_the_room_is(self):
        self.assertEqual([sorted(e) for e in await self.stream()], [["event", "id", "time"]] * 2)
        await self.sign_in()
        seen = await self.stream(f"Cookie: {self.cookie}\r\n")
        self.assertEqual([e["event"] for e in seen], ["level", "api_command", "mode"])
        self.assertEqual((seen[0]["rms"], seen[1]["client"]), (500, "192.168.1.9"))

    async def test_a_website_cannot_lock_the_owner_out(self):
        for _ in range(8):
            self.assertEqual((await self.request("POST", "/page/plays/1", b"{}", origin="http://evil.invalid"))[0], 401)
        tries = [(await self.request("POST", "/page/login", {"password": "wrong one"}, host="evil.invalid"))[0] for _ in range(7)]
        self.assertEqual(tries, [401] * 5 + [429] * 2)  # led here under its own name
        await self.sign_in()
        tries = [(await self.request("POST", "/page/login", {"password": "wrong one"}))[0] for _ in range(7)]
        self.assertEqual(tries, [401] * 5 + [429] * 2)  # and guessing at home still ends

    async def test_muting_waits_for_nothing(self):
        await self.sign_in()
        async with self.api.settings.changing:  # a Tuneshine that answers a byte now and then
            self.assertEqual((await asyncio.wait_for(self.act("mute"), 3))[0], 200)
        self.assertEqual(self.receiver.commands, ["mute"])

    async def test_what_stores_nothing_waits_for_nothing(self):
        await self.sign_in()
        async with self.api.settings.changing:
            for action, body in (("log", {}), ("test-musicbrainz", {"address": ""}), ("test-phone", {"address": ""})):
                self.assertEqual((await asyncio.wait_for(self.act(action, body), 3))[0], 200 if action == "log" else 400, action)

    async def test_an_answer_that_is_no_answer(self):
        await self.sign_in()
        self.api.settings.urlopen = mock.Mock(side_effect=http.client.BadStatusLine("SSH-2.0"))
        status, answer = await self.act("test-musicbrainz", {"address": "http://192.168.1.30:22"})
        self.assertEqual((status, answer), (200, {"ok": False, "error": "Something else answered at that address."}))


class Answers(unittest.TestCase):
    """fetch.py, with a real server."""
    def serve(self, answer):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    answer(self)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    @staticmethod
    def send(handler, body, length=None, status=200, **more):
        handler.send_response(status)
        for name, value in more.items():
            handler.send_header(name, value)
        if length is not None:
            handler.send_header("Content-Length", str(length))
        handler.end_headers()
        handler.wfile.write(body)

    def read(self, answer, most=1000, seconds=5):
        with urllib.request.urlopen(self.serve(answer), timeout=5) as response:
            return fetch.read(response, most, seconds)

    def test_a_good_one(self):
        self.assertEqual(self.read(lambda h: self.send(h, b"x" * 1000, 1000)), b"x" * 1000)
        self.assertEqual(self.read(lambda h: self.send(h, b"x" * 9)), b"x" * 9)

    def test_too_long_too_slow_or_cut_short(self):
        def drip(handler):
            self.send(handler, b"")
            for _ in range(100):
                handler.wfile.write(b" ")
                time.sleep(.05)
        started = time.monotonic()
        for answer, why in ((lambda h: self.send(h, b"x" * 1001, 1001), "too long"), (drip, "too long|too slow|takes"), (lambda h: self.send(h, b"x" * 5, 10), "cut short")):
            with self.assertRaisesRegex(OSError, why):
                self.read(answer, seconds=.3)
        self.assertLess(time.monotonic() - started, 3)

    def test_a_cover_does_not_lead_to_a_device_at_home(self):
        asked = []
        home = self.serve(lambda h: (asked.append(h.path), self.send(h, b"image", 5, **{"Content-Type": "image/png"})))
        leads = self.serve(lambda h: self.send(h, b"", 0, 302, Location=home + "reboot"))
        self.assertEqual(cache.fetch_image([leads]), (None, None))
        self.assertEqual(asked, [])
        endless = lambda h: (self.send(h, b"", None, 302, Location="https://127.0.0.1:9/"), [h.wfile.write(b" " * 1_000_000) for _ in range(3000)])
        started = time.monotonic()
        self.assertEqual(cache.fetch_image([self.serve(endless)]), (None, None))
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(cache.fetch_image([home])[0], b"image")  # that server is fine by itself

    def test_a_tuneshine_that_is_something_else(self):
        for answer in (lambda h: h.wfile.write(b"SSH-2.0\r\n"), lambda h: self.send(h, b"5\r\n{", None, **{"Transfer-Encoding": "chunked"})):
            with self.assertRaises(OSError):
                display.Tuneshine(self.serve(answer), lambda **e: None).call("GET", "/state")

    def test_a_very_long_title(self):
        started = time.monotonic()
        albums.titles("a: " * 5000)
        self.assertLess(time.monotonic() - started, 1)


class Log(unittest.TestCase):
    def test_how_loud_it_is_stays_out_of_dockers_log(self):
        seen = []
        with mock.patch.object(receiver, "SINKS", [seen.append]), mock.patch("sys.stdout", io.StringIO()) as out:
            receiver.report(event="level", rms=5)
            receiver.report(event="mode", mode="muted")
        self.assertEqual((len(seen), out.getvalue()), (2, '{"event": "mode", "mode": "muted"}\n'))


def load_tests(loader, tests, pattern):
    """Not the tests of the settings page again."""
    own = unittest.TestSuite(Pages(name) for name in vars(Pages) if name.startswith("test_"))
    return unittest.TestSuite([own, *(loader.loadTestsFromTestCase(case) for case in (Answers, Log))])


if __name__ == "__main__":
    unittest.main()
