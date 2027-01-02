import asyncio
import contextlib
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from backend import backup, receiver
from backend.backup import Backups, take
from backend.history import History
from backend.saved import SavedAlbums
from backend.settings import Settings
from tests import test_settings

UP = "upload-0a1b2c3d"
GROUP = "80c2bb42-0c5e-35ed-8c63-392da06d5983"
TRACKS = '[[["So What", "Miles Davis", 545]]]'


def fill(path, songs=3, album="Kind of Blue", **rows):
    """A file as the receiver has it."""
    with mock.patch.dict(os.environ, {}, clear=True):
        settings = Settings(str(path))
    history = History(str(path))
    for n in range(songs):
        history.run("INSERT INTO plays (began, title) VALUES (?, ?)", (1000.0 + n, f"Song {n}"))
    history.close()
    SavedAlbums(str(path))
    with settings.open() as db:
        db.execute("INSERT INTO saved_albums (release_group, title, artist, editions) VALUES (?, ?, 'Miles Davis', ?)", (GROUP, album, TRACKS))
        db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value", rows.items())


def asked(path, sql):
    with contextlib.closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


def settings_of(path):
    return dict(asked(path, "SELECT name, value FROM settings"))


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.now, self.events = Path(folder.name), 1_800_000_000.0, []
        self.path = str(self.folder / "history.db")
        fill(self.path, microphone_key="a" * 64, password="pbkdf2:1:aa:" + "0" * 64)
        self.backups = Backups(self.path, lambda **e: self.events.append(e), lambda: self.now)

    def write(self, sql="INSERT INTO plays (title) VALUES ('One more')"):
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute(sql)

    def test_a_copy_has_everything_and_is_private(self):
        with contextlib.closing(sqlite3.connect(self.path)) as open_elsewhere:  # what is only in the -wal file so far belongs to it
            open_elsewhere.execute("INSERT INTO plays (title) VALUES ('Playing now')")
            open_elsewhere.commit()
            name = self.backups.make()
        file = self.backups.file(name)
        self.assertEqual(self.backups.look(name), {"name": name, "plays": 4, "albums": 1, "last": 1002.0, "here": {"plays": 4, "albums": 1, "last": 1002.0}})
        self.assertEqual(settings_of(file)["microphone_key"], "a" * 64)
        self.assertEqual((os.stat(file).st_mode & 0o777, os.stat(self.backups.folder).st_mode & 0o777), (0o600, 0o700))
        self.assertEqual(sorted(os.listdir(self.backups.folder)), [f"{name}.db"])  # nothing half done stays

    def test_a_copy_signs_nobody_in(self):
        key = "5e55" * 16
        self.write(f"INSERT INTO settings VALUES ('session_key', '{key}')")
        name = self.backups.make()
        self.assertNotIn("session_key", settings_of(self.backups.file(name)))
        self.assertNotIn(key.encode(), self.backups.file(name).read_bytes())
        self.backups.prepare(name)
        take(self.path)
        self.assertEqual(settings_of(self.path)["session_key"], key)  # whoever put it back stays signed in

    def test_a_download_leaves_the_copy_of_the_day_alone(self):
        self.backups.daily()
        (day,) = self.backups.copies()
        self.write("DELETE FROM saved_albums")
        name = self.backups.make(name=self.backups.passing("download"))
        self.assertEqual(self.backups.look(name)["albums"], 0)
        self.assertEqual(self.backups.copies(), [day])
        self.assertEqual(self.backups.look(day["name"])["albums"], 1)
        self.now += 3500
        self.backups.tidy()
        self.assertTrue(self.backups.file(name).exists())
        self.now += 200
        for mine in ("download-12345678-mine.db", "family-replaced.db", "notes.txt"):  # not made by the receiver
            (self.backups.folder / mine).write_bytes(b"x")
            os.utime(self.backups.folder / mine, (1, 1))
        self.backups.tidy()
        self.assertFalse(self.backups.file(name).exists())
        take(self.path)
        self.assertEqual(len(list(self.backups.folder.iterdir())), 4)

    def test_what_was_replaced_goes_after_a_month(self):
        name = self.backups.make(replaced=True)
        self.now += 29 * backup.DAY
        self.backups.daily()
        self.assertTrue(self.backups.file(name).exists())
        self.now += 2 * backup.DAY
        self.backups.daily()
        self.assertFalse(self.backups.file(name).exists())
        self.assertEqual(len(self.backups.copies()), 1)

    def test_trying_several_loses_nothing(self):
        old = self.backups.make()
        self.write()
        for _ in range(5):
            self.now += 60
            self.backups.prepare(old)
            self.assertTrue(take(self.path, clock=lambda: self.now))
        self.assertEqual(max(self.backups.look(copy["name"])["plays"] for copy in self.backups.copies()), 4)

    def test_a_clock_that_was_wrong(self):
        self.now += 20 * 365 * backup.DAY
        self.backups.daily()
        self.now -= 20 * 365 * backup.DAY
        self.backups.daily()
        self.assertEqual(len(self.backups.copies()), 2)
        old = self.backups.make()
        self.backups.prepare(old)
        take(self.path, clock=lambda: 1_000_000_000.0)  # started before it knew the time
        self.backups.clock = time.time
        self.backups.tidy()
        self.assertEqual(sum(copy["name"].endswith("-replaced") for copy in self.backups.copies()), 1)

    def test_a_file_that_would_stop_the_next_start(self):
        for sql in ("UPDATE settings SET value = 'zz' WHERE name = 'microphone_key'", "UPDATE settings SET value = NULL WHERE name = 'microphone_key'",
                    "INSERT INTO settings VALUES ('names', NULL)", "UPDATE saved_albums SET editions = '[]'"):
            name = self.backups.make(name=self.backups.passing("upload"))
            with contextlib.closing(sqlite3.connect(self.backups.file(name))) as db, db:
                db.execute(sql)
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                self.backups.prepare(name)
            self.assertFalse(take(self.path))

    def test_a_backup_without_the_microphones_key(self):
        """Made while the key was in .env: the one used here stays."""
        name = self.backups.make()
        with contextlib.closing(sqlite3.connect(self.backups.file(name))) as db, db:
            db.execute("DELETE FROM settings WHERE name = 'microphone_key'")
        self.backups.prepare(name)
        take(self.path)
        self.assertEqual(settings_of(self.path)["microphone_key"], "a" * 64)

    def test_who_may_look_stays_as_it_is(self):
        self.write("INSERT INTO settings VALUES ('ask_password', 'off'), ('api', 'on'), ('api_control', 'on')")
        old = self.backups.make()
        self.write("UPDATE settings SET value = CASE name WHEN 'ask_password' THEN 'on' ELSE 'off' END WHERE name IN ('ask_password', 'api', 'api_control')")
        self.backups.prepare(old)
        take(self.path)
        now = settings_of(self.path)
        self.assertEqual((now["ask_password"], now["api"], now["api_control"]), ("on", "off", "off"))
        self.write("DELETE FROM settings WHERE name = 'api'")  # never chosen here, as on a new computer
        self.backups.prepare(old)
        take(self.path)
        self.assertEqual(settings_of(self.path)["api"], "on")

    def test_a_folder_it_may_not_open_stops_no_start(self):
        self.backups.make()
        self.backups.folder.chmod(0)
        self.addCleanup(self.backups.folder.chmod, 0o700)
        self.assertFalse(take(self.path, lambda **e: self.events.append(e)))
        self.backups.daily()
        self.assertTrue(self.events and all(e["outcome"] == "error" for e in self.events), self.events)

    def test_there_is_room_for_the_present_file_too(self):
        old = self.backups.make()
        self.write("CREATE TABLE much (a)")
        self.write("INSERT INTO much VALUES (zeroblob(9000000))")
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with mock.patch.object(backup.shutil, "disk_usage", return_value=mock.Mock(free=55_000_000)):
            with self.assertRaisesRegex(ValueError, "too full"):
                self.backups.prepare(old)

    def test_one_a_day_for_a_week(self):
        for day in range(10):
            self.now += backup.DAY
            self.write()
            os.utime(self.path, (self.now, self.now))
            self.backups.daily()
            self.now += 3600
            self.backups.daily()
        copies = self.backups.copies()
        self.assertEqual(len(copies), backup.KEEP)
        self.assertEqual(copies[0]["name"], self.backups.name())
        self.assertEqual(self.backups.look(copies[0]["name"])["plays"], 13)
        self.assertEqual(self.backups.look(copies[-1]["name"])["plays"], 7)
        self.now += backup.DAY  # nothing written since
        self.assertFalse(self.backups.due())
        self.assertEqual(self.events, [])

    def test_a_damaged_file_or_a_full_disk_spoils_no_copy(self):
        name = self.backups.make()
        before = self.backups.file(name).read_bytes()
        with mock.patch.object(backup.shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            with self.assertRaises(ValueError):
                self.backups.make()
        with open(self.path, "r+b") as file:
            file.seek(4096)
            file.write(b"\xff" * 20000)
        self.now += backup.DAY
        with mock.patch.object(self.backups, "due", return_value=True):
            self.backups.daily()
        self.assertEqual([(e["event"], e["outcome"]) for e in self.events], [("backup", "error")])
        self.assertEqual(self.backups.file(name).read_bytes(), before)

    def test_what_is_no_backup(self):
        file = self.backups.new(UP)
        for wrong in (b"", b"a photo", b"SQLite format 3\0" + b"x" * 5000):
            file.write_bytes(wrong)
            with self.assertRaises(ValueError):
                self.backups.look(UP)
        for sql in ("CREATE TABLE other (a)", "CREATE TABLE plays (a)", None):
            file.write_bytes(b"")
            if sql:
                with contextlib.closing(sqlite3.connect(file)) as db:
                    db.execute(sql)
                    db.commit()
            with self.assertRaises(ValueError):
                self.backups.look(UP)
        self.write("CREATE TRIGGER t AFTER INSERT ON plays BEGIN DELETE FROM settings; END")
        with self.assertRaises(ValueError):
            self.backups.look(self.backups.make())
        for sql in ("CREATE TRIGGER x AFTER INSERT ON settings BEGIN DELETE FROM plays; END; CREATE TABLE x (a)", "CREATE VIEW x AS SELECT 1",
                    "CREATE /* TABLE */ VIRTUAL TABLE x USING fts5(a)"):  # a trigger's name can be a table's too
            other = self.folder / "other.db"
            other.unlink(missing_ok=True)
            fill(other)
            with contextlib.closing(sqlite3.connect(other)) as db:
                db.executescript(sql)
            file.write_bytes(other.read_bytes())
            with self.assertRaises(ValueError):
                self.backups.look(UP)
        for name in ("../history", "history", "2026-01-01/..", "", None, 5, "waiting", "upload", "upload-0a1b2c3d/..", "2026-01-01"):
            with self.assertRaises(ValueError):
                self.backups.look(name)

    def test_putting_one_back(self):
        old = self.backups.make()
        self.now += 5 * backup.DAY
        self.write("DELETE FROM saved_albums")
        self.write("UPDATE settings SET value = 'a newer password' WHERE name = 'password'")
        self.write("UPDATE settings SET value = '" + "b" * 64 + "' WHERE name = 'microphone_key'")
        self.write()
        self.backups.prepare(old, [("url", "http://192.168.1.20:8080")])
        self.assertEqual(asked(self.path, "SELECT count(*) FROM saved_albums"), [(0,)])  # not before the next start
        self.assertTrue(take(self.path, lambda **e: self.events.append(e), lambda: self.now))
        self.assertEqual(asked(self.path, "SELECT title FROM saved_albums"), [("Kind of Blue",)])
        now = settings_of(self.path)
        self.assertEqual((now["password"], now["microphone_key"], now["url"]), ("a newer password", "a" * 64, "http://192.168.1.20:8080"))
        self.assertEqual(self.events, [{"event": "backup", "outcome": "restored"}])
        replaced = self.backups.copies()[0]["name"]
        self.assertTrue(replaced.endswith("-replaced"))
        self.assertEqual((self.backups.look(replaced)["plays"], self.backups.look(replaced)["albums"]), (4, 0))
        self.assertFalse(take(self.path))  # only once
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.backups.prepare(old, ["microphone_key"])  # the microphone is connected with the one it has now
        self.write("UPDATE settings SET value = '" + "c" * 64 + "' WHERE name = 'microphone_key'")
        self.backups.prepare(old, ["microphone_key"])
        take(self.path)
        self.assertEqual(settings_of(self.path)["microphone_key"], "c" * 64)

    def test_a_backup_made_with_the_commands_in_the_guide(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
        self.backups.new(UP).write_bytes(Path(self.path).read_bytes())
        self.assertEqual(self.backups.look(UP)["plays"], 3)
        self.backups.prepare(UP)
        self.assertTrue(take(self.path))

    def test_a_damaged_file_is_replaced_and_kept(self):
        old = self.backups.make()
        Path(self.path).write_bytes(b"broken" * 5000)
        self.assertIsNone(self.backups.look(old)["here"])
        self.backups.prepare(old)
        self.assertTrue(take(self.path))
        self.assertEqual(asked(self.path, "SELECT count(*) FROM plays"), [(3,)])
        kept = [c for c in self.backups.copies() if c["name"].endswith("-replaced")]
        self.assertEqual(kept[0]["size"], 30000)

    def test_a_damaged_file_is_kept_without_what_signs_in(self):
        old = self.backups.make()
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('session_key', 'a secret nobody else has')")
        self.backups.prepare(old)
        with mock.patch.object(Backups, "make", lambda *_, **more: (_ for _ in ()).throw(sqlite3.DatabaseError("malformed"))):
            self.assertTrue(take(self.path))
        kept = [c["name"] for c in self.backups.copies() if c["name"].endswith("-replaced")]
        self.assertEqual(asked(self.backups.file(kept[0]), "SELECT count(*) FROM settings WHERE name = 'session_key'"), [(0,)])
        self.assertNotIn(b"a secret nobody else has", self.backups.file(kept[0]).read_bytes())

    def test_which_accounts_a_backup_connects_again(self):
        write = lambda text, *rows: [db.execute(text, row) for db in [sqlite3.connect(self.path, isolation_level=None)] for row in rows]
        write("INSERT INTO settings VALUES (?, 'x')", ("lastfm_user",), ("discogs_user",), ("discogs_token",))
        old = self.backups.make()
        self.assertEqual(self.backups.connects(old), [])
        write("DELETE FROM settings WHERE name GLOB ?", ("discogs_*",))
        self.assertEqual(self.backups.connects(old), ["Discogs"])
        write("UPDATE settings SET value = 'another' WHERE name = ?", ("lastfm_user",))
        self.assertEqual(self.backups.connects(old), ["Last.fm", "Discogs"])
        Path(self.path).write_bytes(b"broken" * 5000)
        self.assertEqual(self.backups.connects(old), ["Last.fm", "Discogs"])

    def test_when_the_swap_fails_everything_stays(self):
        old = self.backups.make()
        self.write()
        self.backups.prepare(old)
        with mock.patch.object(backup.shutil, "disk_usage", return_value=mock.Mock(free=0)):
            self.assertFalse(take(self.path, lambda **e: self.events.append(e)))
        self.assertEqual(asked(self.path, "SELECT count(*) FROM plays"), [(4,)])
        self.assertEqual(self.events[0]["outcome"], "error")
        self.assertFalse(take(self.path))


class Pages(test_settings.Page):
    """Over the settings page, as someone does it."""

    async def start(self, *args, **more):
        await super().start(*args, **more)
        self.api.backups, self.api.restart = Backups(self.path), mock.Mock()
        self.receiver.microphone_address = "192.168.1.9"

    async def send(self, body, length=None, cookie=True, origin=True, path="/page/settings/backup-file", method="POST"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        head = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{self.port}", f"Content-Length: {len(body) if length is None else length}"]
        head += [f"Cookie: {self.cookie}"] if cookie else []
        head += [f"Origin: http://127.0.0.1:{self.port}"] if origin else []
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + body)
        if length:
            writer.write_eof()
        answer = await reader.read()
        writer.close()
        head, _, rest = answer.partition(b"\r\n\r\n")
        return int(head.split()[1]), head.decode(), rest

    async def test_down_and_up_again(self):
        await self.sign_in()
        self.assertEqual((await self.request("GET", "/page/settings"))[1]["backups"], {"copies": [], "downloaded": None})
        status, made = await self.act("backup")
        self.assertEqual(status, 200)
        self.assertEqual((await self.request("GET", "/page/settings"))[1]["backups"]["copies"], [])
        address = "/page/settings/backup-file?name=" + made["name"]
        self.assertEqual((await self.send(b"", path=address, method="GET", cookie=False))[0], 401)
        self.assertEqual((await self.send(b"", path="/page/settings/backup-file?name=../history", method="GET"))[0], 404)
        status, head, whole = await self.send(b"", path=address, method="GET")
        self.assertEqual((status, whole[:15], len(whole)), (200, b"SQLite format 3", self.api.backups.file(made["name"]).stat().st_size))
        self.assertIn("Content-Disposition: attachment", head)
        self.assertAlmostEqual((await self.request("GET", "/page/settings"))[1]["backups"]["downloaded"], time.time(), delta=5)
        for more, wanted in ((dict(cookie=False), 401), (dict(origin=False), 403), (dict(length=len(whole) + 10), 400), (dict(), 200)):
            status, _, answer = await self.send(whole, **more)
            self.assertEqual(status, wanted, (more, answer))
        answer = json.loads(answer)
        self.assertEqual((answer["plays"], answer["other_key"]), (answer["here"]["plays"], False))
        first = answer["name"]
        name = json.loads((await self.send(whole))[2])["name"]  # another page chose a file too: each puts back its own
        self.assertNotEqual(name, first)
        self.assertEqual((await self.act("backup-drop", {"name": first}))[0], 200)
        self.assertFalse(self.api.backups.file(first).exists())
        await self.act("backup-drop", {"name": self.api.backups.make()})  # only one that is on its way
        self.assertEqual(len(self.api.backups.copies()), 1)
        self.assertEqual((await self.send(b"", length=backup.MOST + 1))[0], 413)
        status, answer = await self.act("backup-restore", {"name": name})
        self.assertEqual((status, answer["started"]), (200, (await self.request("GET", "/page/settings"))[1]["started"]))
        self.assertFalse(self.api.backups.file(name).exists())
        await asyncio.sleep(.7)
        self.api.restart.assert_called_once()
        self.assertTrue(take(self.path))

    async def test_a_photo_is_refused(self):
        await self.sign_in()
        status, _, answer = await self.send(b"\xff\xd8\xff" + b"0" * 300_000)
        self.assertEqual((status, b"isn't a GrooveSignal backup" in answer), (400, True))
        self.assertEqual(os.listdir(self.api.backups.folder), [])  # nor does it stay on the disk
        await self.send(b"SQLite format 3\0" + b"0" * 1000, length=300_000)
        self.assertEqual(os.listdir(self.api.backups.folder), [])
        self.assertEqual((await self.act("backup-restore", {"name": UP}))[0], 400)
        self.api.restart.assert_not_called()

    async def test_a_damaged_file_still_shows_the_copies(self):
        await self.sign_in()
        self.api.backups.make()
        Path(self.path + "-wal").unlink(missing_ok=True)
        Path(self.path).write_bytes(b"broken" * 5000)
        status, shown = await self.request("GET", "/page/settings")
        self.assertEqual((status, len(shown["backups"]["copies"])), (200, 1))
        status, answer = await self.act("backup")
        self.assertEqual((status, "damaged" in answer["error"], "copies below" in answer["error"]), (400, True, True))

    async def test_another_key_for_the_microphone(self):
        await self.sign_in()
        self.api.login.keep("microphone_key", "b" * 64)
        old = self.api.backups.make()
        self.api.login.keep("microphone_key", "c" * 64)
        self.api.own_key = "c" * 64
        self.assertFalse((await self.act("backup-look", {"name": old}))[1]["other_key"])  # connected: it keeps its key
        self.receiver.microphone_address = None
        self.assertTrue((await self.act("backup-look", {"name": old}))[1]["other_key"])
        self.api.login.keep("microphone_key", "b" * 64)
        self.assertFalse((await self.act("backup-look", {"name": old}))[1]["other_key"])

    async def test_a_backup_brings_no_address_of_another_computer(self):
        await self.sign_in()
        with mock.patch.object(self.api.backups, "prepare") as prepare, mock.patch.object(self.api.settings, "reachable", return_value=None):
            await self.act("backup-restore", {"name": "2026-01-01"})
        self.assertIn(("url", ""), prepare.call_args[0][1])


for name in [n for n in dir(test_settings.Page) if n.startswith("test_")]:  # those are tested there
    setattr(Pages, name, None)


class Start(unittest.IsolatedAsyncioTestCase):
    async def test_the_receiver_starts_anew_with_the_backup(self):
        """The whole program: it ends itself cleanly, and would run again as it was started."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "history.db")
            fill(path)
            backups = Backups(path)
            name = backups.make()
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.execute("DELETE FROM plays")
            backups.prepare(name)
            env = {"GROOVESIGNAL_HISTORY": path, "GROOVESIGNAL_WEB": "127.0.0.1:0", "GROOVESIGNAL_RECOGNITION": "off", "GROOVESIGNAL_PASSWORD": "correct horse"}
            made = []
            real = receiver.api.from_env

            def served(*args, **more):
                made.append(real(*args, **more))
                return made[0]
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(receiver.api, "from_env", served), mock.patch("builtins.print"), \
                    mock.patch.object(receiver, "checked_port", return_value=0), mock.patch.object(receiver.api, "parse_bind", return_value=("127.0.0.1", 0)), \
                    mock.patch.object(receiver, "SINKS", []), mock.patch.object(receiver.os, "execv") as anew:
                running = asyncio.create_task(receiver.serve())
                for _ in range(100):
                    await asyncio.sleep(.05)
                    if made and made[0][0].restart:
                        break
                await asyncio.sleep(.2)
                web = made[0][0]
                self.assertEqual((web.hub.history.count(), web.backups.restored), (3, True))
                self.assertIn(("backup", "restored"), [(e["event"], e.get("outcome")) for e in web.hub.log])
                web.restart()
                await asyncio.wait_for(running, 10)
                anew.assert_called_once()
