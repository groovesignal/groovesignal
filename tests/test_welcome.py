"""The first start: a receiver that makes its own key, and the page that leads to the first song."""
import asyncio
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import login, protocol, receiver, settings
from tests import test_settings


class Scripts(unittest.TestCase):
    @unittest.skipIf(shutil.which("node") is None, "needs node")
    def test_no_page_uses_a_name_twice(self):
        """A page and the files it loads share their names: the same one twice, and the page stays empty."""
        folder = Path(__file__).parent.parent / "backend" / "static"
        for page in sorted(folder.glob("*.html")):
            text = page.read_text()
            files = [(folder / name.lstrip("/")).read_text() for name in re.findall(r'<script src="([^"?]+)', text)]
            code = "\n".join(files + re.findall(r"<script>(.*?)</script>", text, re.S))
            done = subprocess.run(["node", "--check", "-"], input=code, capture_output=True, text=True, timeout=30)
            self.assertEqual((page.name, done.returncode, done.stderr), (page.name, 0, ""))


class Key(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "history.db")

    def test_made_once_and_kept(self):
        key = settings.Settings(self.path).own_key()
        self.assertRegex(key, "^[0-9a-f]{64}$")
        self.assertEqual(settings.Settings(self.path).own_key(), key)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_never_another_one_because_the_file_is_damaged(self):
        with open(self.path, "wb") as file:
            file.write(b"not a database, but the owner may have a backup" * 100)
        before = open(self.path, "rb").read()
        with self.assertRaisesRegex(SystemExit, "can't be used"):
            settings.Settings(self.path).own_key()
        self.assertEqual(open(self.path, "rb").read(), before)

    def test_a_configured_key_wins(self):
        with mock.patch.dict(os.environ, {"GROOVESIGNAL_PSK": "ab" * 32}):
            self.assertEqual(protocol.configured_key(needed=False), bytes.fromhex("ab" * 32))
        with mock.patch.dict(os.environ, {"GROOVESIGNAL_PSK": "ab"}), self.assertRaises(SystemExit):  # a slip is not "none"
            protocol.configured_key(needed=False)
        with mock.patch.dict(os.environ, {"GROOVESIGNAL_PSK": " "}):
            self.assertIsNone(protocol.configured_key(needed=False))
            with mock.patch.dict(os.environ, {"GROOVESIGNAL_HISTORY": self.path}):
                self.assertEqual(receiver.checked_port(), 8765)
            with mock.patch.dict(os.environ, {"GROOVESIGNAL_HISTORY": ""}), self.assertRaises(SystemExit):  # nowhere to keep one
                receiver.checked_port()


class Welcome(test_settings.Page):
    """The page's routes. Only these tests run here, not those of the settings page."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM settings WHERE name = 'password'")
        self.api.login = login.Login(self.path)
        self.api.login.welcoming, self.api.own_key = True, "cd" * 32

    async def choose(self, password="correct horse", **more):
        return (await self.request("POST", "/page/welcome", {"password": password}, **more))[0]

    async def test_the_first_password(self):
        status, seen = await self.request("GET", "/page/welcome?key")
        self.assertEqual((status, seen), (200, {"first": True, "password": False, "signed_in": False}))  # and no key
        for wrong in ("short", None, 12345678):
            self.assertEqual(await self.choose(wrong), 400)
        self.assertEqual(await self.choose(), 200)
        self.cookie = self.fresh
        _, seen = await self.request("GET", "/page/welcome?key")
        self.assertEqual((seen["signed_in"], seen["first"], seen["key"], seen["heard"]), (True, False, "cd" * 32, False))
        self.assertIn("no-store", self.head)
        self.assertIsNone((await self.request("GET", "/page/welcome"))[1]["key"])  # only when asked for
        self.assertEqual(await self.choose("another one"), 409)
        self.assertTrue(login.Login(self.path).check("correct horse"))
        self.cookie = None
        self.assertNotIn("key", (await self.request("GET", "/page/welcome?key"))[1])
        self.assertNotIn("cd" * 32, repr(self.events))

    async def test_a_password_that_cannot_be_stored(self):
        with mock.patch.object(self.api.login, "keep", side_effect=sqlite3.OperationalError("disk is full")):
            status, answer = await self.request("POST", "/page/welcome", {"password": "correct horse"})
        self.assertEqual((status, answer), (503, {"error": "could not store it: OperationalError"}))
        self.assertEqual(await self.choose(), 200)  # once there is room

    async def test_no_work_when_there_is_a_password(self):
        self.assertEqual(await self.choose(), 200)
        with mock.patch("backend.api.login.hashed") as hashed:  # slow on purpose, and signing in waits for it
            self.assertEqual(await self.choose("another one"), 409)
        hashed.assert_not_called()

    async def test_only_one_is_first(self):
        self.assertEqual(sorted(await asyncio.gather(*(self.choose(f"password {n}") for n in range(5)))), [200, 409, 409, 409, 409])

    async def test_not_from_another_site(self):
        self.assertEqual(await self.choose(origin="http://evil.invalid"), 403)
        self.assertEqual(await self.choose(origin=False), 403)
        for name in ("evil.invalid:8080", "192.168.1.20.evil.invalid", "evil.local.invalid", ""):  # led here under its own name
            self.assertEqual(await self.choose(host=name), 403, name)
        self.assertTrue(self.api.login.first)

    async def test_names_of_home(self):
        for name in ("192.168.1.20:8080", "localhost:8080", "127.0.0.1", "[::1]:8080", "pi:8080", "pi.local:8080"):
            with sqlite3.connect(self.path) as db:
                db.execute("DELETE FROM settings WHERE name = 'password'")
            self.api.login.stored = ""
            self.assertEqual(await self.choose(host=name), 200, name)

    async def test_not_where_a_key_is_configured(self):
        self.api.login.welcoming, self.api.own_key = False, None
        self.assertEqual(await self.choose(), 409)
        self.assertTrue(self.api.login.store(login.hashed(self.PASSWORD)))
        await self.sign_in()
        seen = (await self.request("GET", "/page/welcome?key"))[1]
        self.assertEqual((seen["key"], seen["own_key"]), (None, False))

    async def test_the_way_there(self):
        async def leads():
            reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
            writer.write(b"GET / HTTP/1.1\r\nHost: x\r\nAccept: text/html\r\n\r\n")
            head = (await reader.read()).decode()
            writer.close()
            return head.split("Location: ")[1].split("\r\n")[0]
        self.assertEqual(await leads(), "/welcome")
        self.settings.change({"ask_password": True, "pages": False})
        self.assertEqual((await self.request("GET", "/welcome"))[0], 200)
        self.assertEqual((await self.request("GET", "/page/welcome"))[0], 200)
        await self.choose()
        self.assertEqual(await leads(), "/settings")

    async def test_the_receivers_own_computer(self):
        """The page is open as localhost, where a Tuneshine cannot reach the receiver: the microphone knows the address."""
        api = self.api.settings
        headers = {"origin": "http://localhost:8081"}
        self.assertIsNone(api.reachable(headers))
        self.receiver.own_address, self.receiver.microphone_address = "192.168.1.20", "192.168.1.30"
        self.assertEqual(api.reachable(headers), "http://192.168.1.20:8081")
        self.assertEqual(api.reachable({"origin": "http://192.168.1.9:8080"}), "http://192.168.1.9:8080")
        await self.choose()
        self.cookie = self.fresh
        asked = []

        async def search(addresses, is_tuneshine):
            asked.extend(addresses)
            return []
        with mock.patch("backend.nearby.search", search):
            self.assertEqual((await self.request("POST", "/page/settings/find-tuneshine", {}, host="localhost:8081"))[0], 200)
        self.assertEqual((asked[0], asked[-1], len(asked)), ("192.168.1.1", "192.168.1.254", 254))


for each in dir(test_settings.Page):
    if each.startswith("test_") and each not in vars(Welcome):
        setattr(Welcome, each, None)
