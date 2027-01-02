import asyncio
import itertools
import json
import threading
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from backend import api, discogs, regroup, saved, sides
from backend.albums import album_id
from tests import test_albums, test_saved, test_settings
from tests.test_albums import song
from tests.test_scrobble import Service

TOKEN, GROUP = "aBcD" * 10, "a0000000-0000-0000-0000-000000000000"
SONGS = [["One", "Ella", 100], ["Two", "Ella", 110], ["Three", "Ella", 120], ["Four", "Ella", 130]]
PATH = f"/page/albums/{GROUP}/pressings"


def track(position, title, duration="", **more):
    return {"position": position, "type_": "track", "title": title, "duration": duration} | more


def release(number, *tracks):
    return {"id": number, "title": "Songbook", "year": 1976, "country": "US", "labels": [{"name": "Verve", "catno": "VE-2-2511"}],
            "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP", "Album"]}], "tracklist": list(tracks)}


class Store(Service):
    """A stand-in for Discogs."""
    path = "/"

    def __init__(self):
        super().__init__()
        self.releases, self.results, self.headers = {}, {}, None

    def asked(self, handler, body):
        parts = urllib.parse.urlsplit(handler.path)
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.calls.append((parts.path, query))
        self.headers = handler.headers
        if self.fail is not None:
            return self.fail, {"message": "words"}
        if handler.headers["Authorization"] != f"Discogs token={TOKEN}":
            return 401, {"message": "Invalid consumer token."}
        if parts.path == "/oauth/identity":
            return 200, {"username": "listener"}
        if parts.path == "/database/search":
            return 200, {"results": next((self.results[query[k]] for k in ("barcode", "catno", "release_title", "q") if query.get(k) in self.results), [])}
        found = self.releases.get(parts.path.removeprefix("/releases/"))
        return (200, found) if found else (404, {"message": "Release not found."})


class Sides(unittest.TestCase):
    def split(self, *tracks):
        return [(record, [(title, long) for title, _, long in songs]) for record, songs in discogs.split({"tracklist": list(tracks)})]

    def test_sides(self):
        self.assertEqual(self.split(track("A1", "One", "3:15"), track("A2", "Two", "1:02:03"), track("B1", "Three"), track("C1", "Four", "x:10"), track("D1", "Five", "0:00")),
                         [(1, [("One", 195), ("Two", 3723)]), (1, [("Three", None)]), (2, [("Four", None)]), (2, [("Five", None)])])
        # Headings, the CD that came with it, a set for a record changer, parts of a track and a work with its parts.
        self.assertEqual(self.split({"position": "", "type_": "heading", "title": "First"}, track("A1a", "One", "1:00"), track("A1b", "Two", "2:00"), track("A2", "Three"), track("B", "Four"),
                                    track("CD1-1", "One"), track("1", "One"), track("DVD1", "One")), [(1, [("One / Two", 180), ("Three", None)]), (1, [("Four", None)])])
        self.assertEqual([songs[0][0] for _, songs in self.split(track("A1", "a"), track("D1", "d"), track("B1", "b"), track("C1", "c"))], list("abcd"))
        self.assertEqual(self.split({"position": "", "type_": "index", "title": "Suite", "sub_tracks": [track("A1", "I"), track("B1", "II")]}), [(1, [("I", None)]), (1, [("II", None)])])
        self.assertEqual(self.split(track("LP1-A1", "One"), track("LP1-B1", "Two")), [(1, [("One", None)]), (1, [("Two", None)])])
        both = self.split(*(track(at, at) for at in ("LP1-A1", "LP1-A2", "LP1-B1", "LP2-A1", "LP2-B1")))  # each record begins at A
        self.assertEqual([(record, [title for title, _ in songs]) for record, songs in both], [(1, ["LP1-A1", "LP1-A2"]), (1, ["LP1-B1"]), (2, ["LP2-A1"]), (2, ["LP2-B1"])])
        for places, records in ((("LP1-A1", "LP1-B1", "LP2-C1", "LP2-D1"), (1, 1, 2, 2)), (("LP1-A1", "LP1-B1", "C1", "D1"), (1, 1, 2, 2)), (("LP1-A1", "LP1-B1", "LP1-C1", "LP1-D1"), (1, 1, 2, 2)),
                                # For a record changer: A and D are on one record.
                                (("LP1-A1", "LP1-D1", "LP2-B1", "LP2-C1"), (1, 2, 2, 1)), (("LP1-A1", "LP2-B1", "LP2-C1", "LP1-D1"), (1, 2, 2, 1)), (("A1", "D1", "B1", "C1"), (1, 2, 2, 1))):
            self.assertEqual([(record, songs[0][0]) for record, songs in self.split(*(track(at, at[-2]) for at in places))], list(zip(records, "ABCD")))
        self.assertEqual(self.split(track("A", "One"), track("AA", "Two")), [(1, [("One", None)]), (1, [("Two", None)])])
        for nothing in ((), (track("1", "One"), track("2", "Two")), (track("A1", "One"), track("A2", "Two")), (track("CD1", "One"), track("CD2", "Two")), (track(None, None),)):
            self.assertEqual(self.split(*nothing), [])


    def test_a_set_for_a_record_changer_says_when_to_change_the_record(self):
        found = discogs.split({"tracklist": [track(at, at, "3:00") for at in ("A1", "D1", "B1", "C1")]})
        pressing = [[record, [[title, long] for title, _, long in songs]] for record, songs in found]
        then = lambda n: sides.playing([pressing], [dict(title=title, began=1000 + 210 * i) for i, title in enumerate(("A1", "B1", "C1", "D1")[:n])], known=True)["then"]
        self.assertEqual([then(n) for n in (1, 2, 3, 4)], ["change", "flip", "change", "last"])

    def test_who_it_is_by(self):
        # Seen live: Sinatra at the Sands prints only "Sinatra", so no song by "Frank Sinatra" was found on it.
        name = lambda *artists: discogs.by({"artists": [dict(zip(("name", "join", "anv"), a)) for a in artists]})
        self.assertEqual([name(("Genesis (2)",)), name(("Ella Fitzgerald", "&"), ("Louis Armstrong", "", "Satchmo")), name(("A", ","), ("B", "")), name(("Various",)), name()],
                         ["Genesis", "Ella Fitzgerald & Louis Armstrong", "A, B", "Various Artists", ""])
        self.assertEqual(discogs.printed({"artists": [{"name": "The Bill Evans Trio", "anv": "Bill Evans Trio"}], "tracklist": [
            track("A1", "One"), track("A2", "Two", artists=[{"name": "Louis Armstrong", "anv": "Satchmo"}]), track("A3", "Three", artists=[{"name": "Ella"}])]}),
                         {"The Bill Evans Trio": "Bill Evans Trio", "Louis Armstrong": "Satchmo"})
        songs = discogs.split({"artists": [{"name": "Various"}], "tracklist": [track("A1", "One", artists=[{"name": "Ella"}]), track("B1", "Two")]})
        self.assertEqual(songs, [[1, [["One", "Ella", None]]], [1, [["Two", None, None]]]])


class Pressings(unittest.IsolatedAsyncioTestCase):
    PASSWORD = test_settings.Page.PASSWORD
    start, request, sign_in, act, asyncSetUp = (getattr(test_settings.Page, name) for name in ("start", "request", "sign_in", "act", "asyncSetUp"))

    async def ready(self, connect=True):
        self.discogs = Store()
        self.addCleanup(self.discogs.close)
        patch = mock.patch.object(discogs.Discogs, "URL", self.discogs.url)
        patch.start()
        self.addCleanup(patch.stop)
        await self.sign_in()
        self.store = self.library.saved
        self.library.aside = lambda *_: mock.Mock(get=mock.Mock(return_value={}))  # for what an album from Discogs lacks
        with self.store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'Songbook', 'Ella', 0, ?)", (GROUP, json.dumps([SONGS])))
            db.execute("INSERT INTO sides VALUES (?, '[]')", (GROUP,))
        if connect:
            self.assertEqual((await self.act("connect", {"service": "discogs", "token": f" {TOKEN} "}))[0], 200)
            self.discogs.calls.clear()

    async def test_connecting(self):
        await self.ready(connect=False)
        self.assertEqual((await self.request("GET", PATH))[1]["error"], "Connect Discogs in Settings first.")
        for token, words in (("short", "Copy the token"), ("x" * 40, "doesn't know that token")):
            status, answer = await self.act("connect", {"service": "discogs", "token": token})
            self.assertEqual((status, words in answer["error"]), (400, True))
        status, answer = await self.act("connect", {"service": "discogs", "token": TOKEN})
        self.assertEqual((status, answer["discogs"]), (200, {"user": "listener", "refused": None}))
        self.assertIn("groovesignal", self.discogs.headers["User-Agent"].lower())
        self.assertNotIn(TOKEN, json.dumps([answer, self.events, (await self.request("GET", "/page/settings"))[1]]))
        await self.start()  # it is still there after a restart
        self.assertEqual(self.api.settings.discogs.view()["user"], "listener")
        self.discogs.fail = 401
        self.assertIn("turned down", (await self.request("GET", PATH))[1]["error"])
        self.assertEqual((await self.request("GET", "/page/settings"))[1]["discogs"]["refused"], 401)
        status, answer = await self.act("disconnect", {"service": "discogs"})
        self.assertEqual((answer["discogs"], self.store.rows("SELECT name FROM settings WHERE name GLOB 'discogs*'")), ({"user": None, "refused": None}, []))

    async def test_searching(self):
        await self.ready()
        one = {"id": 5, "title": "Ella - Songbook", "year": "1976", "country": "US", "label": ["Verve", "Polydor"], "catno": "VE-2-2511", "format": ["Vinyl"],
               "formats": [{"name": "Vinyl", "qty": "2", "descriptions": ["LP", "Mono"], "text": "Gatefold"}]}
        self.discogs.results = {"Songbook": [one], "VE-2-2511": [one], "602445879113": [one], "words": [{"id": 6}]}
        self.discogs.releases = {"7": release(7)}
        found = {"id": 5, "title": "Ella - Songbook", "year": "1976", "country": "US", "label": "Verve", "catno": "VE-2-2511", "format": "2 \u00d7 LP, Mono, Gatefold", "url": "https://www.discogs.com/release/5"}
        look = lambda text: self.request("GET", PATH + "?q=" + urllib.parse.quote(text))
        self.assertEqual((await look(""), self.discogs.calls), ((200, {"pressings": [found]}), [("/database/search", {
            "type": "release", "format": kind, "per_page": "25", "release_title": "Songbook", "artist": "Ella"}) for kind in ("LP", "Vinyl")]))
        for text, asked in (("VE-2-2511", {"catno": "VE-2-2511"}), ("6 02445 87911 3", {"barcode": "602445879113"})):
            self.discogs.calls.clear()
            self.assertEqual((await look(text), self.discogs.calls), ((200, {"pressings": [found]}), [("/database/search", {"type": "release", "format": "Vinyl", "per_page": "25"} | asked)]))
        # An album's other name; LPs are asked for before singles.
        with self.store.open() as db:
            db.execute("UPDATE saved_albums SET title = 'Songbook: The Music'")
        self.discogs.results |= {"Songbook: The Music": [{"id": 1}], "Songbook": [{"id": 1}, one]}
        self.discogs.calls.clear()
        self.assertEqual([p["id"] for p in (await look(""))[1]["pressings"]], [1, 5])
        self.assertEqual([call[1]["format"] for call in self.discogs.calls], ["LP", "LP", "Vinyl", "Vinyl"])
        self.assertEqual((await look("words"))[1]["pressings"][0]["catno"], "")
        self.assertEqual((await look("nothing 1"))[1], {"pressings": []})
        self.assertEqual([call[1].get("catno") or call[1].get("q") for call in self.discogs.calls[-2:]], ["nothing 1", "nothing 1"])
        for link in ("https://www.discogs.com/release/7-Ella-Songbook", "discogs.com/de/release/7", "https://www.discogs.com/Ella-Songbook/release/7"):
            self.assertEqual((await look(link))[1]["pressings"], [found | {"id": 7, "title": "Songbook", "format": "2 \u00d7 LP, Album", "url": "https://www.discogs.com/release/7"}])
        self.assertIn("all versions", (await look("https://www.discogs.com/master/249899-Ella"))[1]["error"])
        for fail, words in ((429, "busy"), (500, "Can't reach"), (404, "doesn't have")):
            self.discogs.fail = fail
            status, answer = await look("x")
            self.assertEqual((status, words in answer["error"]), (400, True), fail)

    async def test_picking_one(self):
        await self.ready()
        copies = f"/page/albums/{GROUP}/copies"
        self.discogs.releases = {
            "1": release(1, track("A1", "Two", "2:00"), track("A2", "One"), track("B1", "Three", "2:10"), track("B2", "Four"), track("B3", "A Bonus", "3:00")),
            "2": release(2, track("A1", "Other", "2:00"), track("B1", "Songs"), track("B2", "One")), "3": release(3, track("1", "One"))}
        pick = lambda number: self.request("POST", PATH, {"id": number})
        self.assertEqual(await pick(1), (200, {"ok": True, "sides": [2, 3]}))
        self.assertEqual(self.store.sides(GROUP), [[[1, [["Two", 120], ["One", 100]]], [1, [["Three", 130], ["Four", 130], ["A Bonus", 180]]]]])  # lengths it lacks come from MusicBrainz
        lp = {"kind": "record", "sides": [2, 3]}
        self.assertEqual((await self.request("POST", copies, {"copies": [lp]}))[0], 200)
        answer = (await self.request("GET", copies))[1]
        self.assertEqual((answer["copies"][0], answer["songs"], answer["discogs"]), (lp | {"have": True}, [4, 5], True))
        # Its order and the song only it has tell the album, also after a second time.
        await pick(1)
        album = self.store.get(GROUP)
        self.assertEqual((len(album.editions), [t[0] for t in album.listing[1]], album.listing[0]), (2, ["Two", "One", "Three", "Four", "A Bonus"], SONGS))
        self.assertEqual([a.group_id for a in self.store.find(test_albums.song("A Bonus", "Ella"))], [GROUP])
        for number, words in ((2, "different album"), (3, "Enter its sides"), (4, "doesn't have"), ("1", "must be"), (True, "must be"), (0, "must be")):
            status, answer = await pick(number)
            self.assertEqual((status, words in answer["error"]), (400, True), number)
        # Forgotten with the album, and put back with it.
        self.store.forget(GROUP)
        self.assertEqual((self.store.rows("SELECT * FROM pressings"), (await pick(1))[0]), ([], 404))
        self.store.undo(GROUP)
        self.assertEqual(len(self.store.sides(GROUP)), 1)

    async def sought(self, path=f"/page/albums/{GROUP}/copies"):
        """What Discogs was asked for by opening the album, and the sides known then."""
        self.discogs.calls.clear()
        self.assertEqual((await self.request("GET", path))[0], 200)
        return [call[0] for call in self.discogs.calls], [saved.counted(edition) for edition in self.store.sides(GROUP)]

    async def test_the_sides_of_a_saved_record_come_by_themselves(self):
        """Alexandria the Great: MusicBrainz lists its vinyl without sides, and someone had to find it on Discogs by hand."""
        await self.ready()
        now = self.hub.clock()
        self.hub.clock = lambda: now
        at = lambda *places: [track(place, title) for place, title in zip(places, ("One", "Two", "Three", "Four"))]
        self.discogs.releases = {"1": release(1, *at("A1", "A2", "A3", "B1")), "2": release(2, *at("A1", "A2", "B1", "B2")), "3": release(3, *at("1", "2", "3", "4")),
                                 "4": release(4, track("A1", "Other"), track("A2", "Songs"), track("B1", "One"), track("B2", "Two")), "6": release(6, *at("A1", "A2", "B1", "B2"))}
        self.discogs.results = {"Songbook": [{"id": n, "community": {"have": have}} for n, have in ((1, 30), (2, 20), (3, 90), (4, 80), (5, 70), (6, 15), (7, 1))]}
        with mock.patch("backend.sides.look_up", return_value=[]):
            self.discogs.fail = 429  # busy: the next one who looks asks again
            self.assertEqual(await self.sought(), (["/database/search"], []))
            self.discogs.fail = None
            self.assertEqual(await self.sought(), ([], []))  # a while later
            now += api.RETRY
            # The five that most people have are opened. One tells no sides, one is another album, one is gone.
            self.assertEqual(await self.sought(), (["/database/search", *(f"/releases/{n}" for n in (3, 4, 5, 1, 2))], [[3, 1], [2, 2]]))
            self.assertEqual((await self.sought())[0], [])
            self.assertEqual(self.api.shelf()[0]["sides"], [3, 1])
            with self.store.open() as db:
                db.execute("DELETE FROM pressings")
            self.assertEqual((await self.sought())[0], [])  # not before its time
            now += api.FRESH
            with mock.patch.object(discogs, "OPENED", 6):
                self.assertEqual((await self.sought())[1], [[2, 2], [3, 1]])  # 35 have 2+2, in two pressings
            with self.store.open() as db:
                db.execute("DELETE FROM pressings")
            now += api.FRESH
            self.store.set_disc(GROUP, "stream")
            self.assertEqual(await self.sought(), ([], []))
            self.store.set_disc(GROUP, None)
            self.api.set_copies(GROUP, {"copies": [{"kind": "record", "sides": [1, 3]}]})  # someone said what they have
            self.assertEqual(await self.sought(), ([], []))
            self.api.set_copies(GROUP, {"copies": []})
            await self.act("disconnect", {"service": "discogs"})
            self.assertEqual(await self.sought(), ([], []))

    async def test_the_countdown_of_a_record_that_plays_asks_for_its_sides(self):
        await self.ready()
        self.discogs.releases = {"2": release(2, *(track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))))}
        self.discogs.results = {"Songbook": [{"id": 2}]}
        self.api.flips = lambda: True
        self.hub.record(dict(event="recognition", outcome="new", track_id="1", title="One", artist="Ella", album="Songbook", offset=0))
        self.hub.record(dict(event="display", outcome="kept", track_id="1", title="One", artist="Ella", album="Songbook", release_group=GROUP, cover=None))
        self.hub.snapshot()
        await self.api.seeking[GROUP]
        flip = self.hub.snapshot()["flip"]
        self.assertEqual((round(flip["left"], -1), flip["then"], flip.get("about")), (210, "flip", None))

    @staticmethod
    def cut(*places):
        return release(0, *(track(at, title) for at, title in zip(places, ("One", "Two", "Three", "Four"))))

    async def test_a_slow_discogs_keeps_no_album_waiting(self):
        await self.ready()
        slow, found = threading.Event(), [discogs.told(2, self.cut("A1", "A2", "B1", "B2"))]
        self.addCleanup(slow.set)
        other = GROUP[:-1] + "9"
        with self.store.open() as db:
            db.execute("INSERT INTO saved_albums (release_group, title, artist, several, editions) VALUES (?, 'Other', 'Ella', 0, ?)", (other, json.dumps([SONGS])))
            db.execute("INSERT INTO sides VALUES (?, '[]')", (other,))

        async def divided(artist, title, fits):
            if title == "Songbook":
                await asyncio.to_thread(slow.wait, 20)
                return found
            return []
        opened = lambda group, more="": self.request("GET", f"/page/albums/{group}/copies{more}")
        with mock.patch("backend.sides.look_up", return_value=[]), mock.patch.object(api, "SOON", .05), mock.patch.object(self.api.settings.discogs, "divided", divided):
            self.assertIsNone((await opened(GROUP))[1]["looked"])
            await opened(other)  # MusicBrainz is asked again in the background
            await self.api.compared[other][1]
            self.assertNotIn("looked", (await opened(other))[1])  # it doesn't wait for that of another album
            waits = asyncio.create_task(opened(GROUP, "?wait=1"))
            await asyncio.sleep(.05)
            self.assertFalse(waits.done())
            slow.set()
            answer = (await waits)[1]
            self.assertEqual((answer["looked"], answer["copies"][0]["sides"]), (True, [2, 2]))

    async def test_musicbrainz_is_asked_again_while_only_discogs_tells_the_sides(self):
        await self.ready()
        self.store.add_pressing(GROUP, discogs.told(1, self.cut("A1", "B1", "B2", "B3")), discogs.told(3, self.cut("A1", "A2", "A3", "B1")))
        self.assertEqual([saved.counted(edition) for edition in self.store.sides(GROUP)], [[3, 1], [1, 3]])
        lp = [[1, [["One", 1], ["Two", 1]]], [1, [["Three", 1], ["Four", 1]]]]
        with mock.patch("backend.sides.look_up", return_value=[lp]) as look_up:
            self.assertIsNone((await self.request("GET", f"/page/albums/{GROUP}/copies"))[1]["looked"])
            await self.request("GET", f"/page/albums/{GROUP}/copies?wait=1")
            self.assertEqual(look_up.call_count, 1)
        self.assertEqual(saved.counted(self.store.sides(GROUP)[0]), [2, 2])  # before those nobody picked

    async def test_which_releases_tell_the_sides(self):
        await self.ready()
        here = lambda *titles: dict(number=1, title="Songbook", artist="Ella", first="", sides=[(1, [(title, 1) for title in titles])])
        self.assertTrue(self.store.tells(GROUP, here("One", "Two", "Three")))
        self.assertFalse(self.store.tells(GROUP, here("One", "Two")))  # one record of a set that was sold apart
        self.assertFalse(self.store.tells(GROUP, here("One", "One", "One", "Two")))
        self.assertFalse(self.store.tells(GROUP, here("One", "Two", "Three", "Else", "Other")))
        # One LP that tells no sides doesn't end the search.
        self.discogs.releases = {"1": release(1, track("1", "One")), "2": release(2, *(track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))))}
        self.discogs.results = {"Songbook: Live": [{"id": 1}], "Songbook": [{"id": 1}, {"id": 2}]}
        ways = await self.api.settings.discogs.divided("Ella", "Songbook: Live", lambda found: bool(found["sides"]) and self.store.tells(GROUP, found))
        self.assertEqual([way["number"] for way in ways], [2])
        self.assertEqual([call[0] for call in self.discogs.calls], ["/database/search", "/releases/1", "/database/search", "/releases/2"])

    async def test_an_album_only_discogs_has(self):
        await self.ready()
        rare = release(9, track("A1", "Dawn", "3:00"), track("A2", "Noon", "4:00"), track("B1", "Dusk"), track("B2", "Night", "5:00")) | {
            "title": "Rare One", "artists": [{"name": "The Group (3)"}], "year": 1976, "master_id": 77}
        self.discogs.releases = {"9": rare}
        self.discogs.results = {"rare one": [{"id": 9, "title": "The Group (3) - Rare One", "year": "1976", "country": "US", "catno": "R-1", "formats": rare["formats"]}]}
        found = "/page/albums/find?discogs=1&q=rare+one"
        status, answer = await self.request("GET", found)
        number = album_id(9)
        self.assertTrue(saved.ID.fullmatch(number))
        self.assertEqual((status, answer), (200, {"loose": True, "more": False, "discogs": True, "albums": [dict(release_group=number, title="Rare One", artist="The Group", year="",
                          type="", pressing="R-1 \u00b7 US 1976 \u00b7 2 \u00d7 LP, Album", saved=False, cover=None, url="https://www.discogs.com/release/9")]}))
        with mock.patch.object(self.library, "ask", side_effect=AssertionError("MusicBrainz was asked")):
            status, answer = await self.request("POST", f"/page/albums/{number}")
            self.assertEqual((status, answer["title"], answer["release_group"]), (200, "Rare One", number))
            album = self.store.get(number)
            self.assertEqual((album.artist, album.first_release, album.listing), ("The Group", "1976", [[["Dawn", "The Group", 180], ["Noon", "The Group", 240], ["Dusk", "The Group", None], ["Night", "The Group", 300]]]))
            copies = (await self.request("GET", f"/page/albums/{number}/copies"))[1]
            self.assertEqual((copies["copies"][0], copies["asked"]), ({"kind": "record", "sides": [2, 2], "have": True}, True))
            self.assertTrue((await self.request("GET", found))[1]["albums"][0]["saved"])
            # Playing it: found by its songs, and MusicBrainz is not needed for any of them.
            heard = [test_albums.song(title, "The Group", artwork="https://is.invalid/x.jpg") for title in ("Dawn", "Noon", "Dusk")]
            playing = before = None
            for match in heard:
                playing, before = self.library.resolve(match, playing, before), match
                self.assertEqual((playing.group_id, playing.saved), (number, True))
            # Its cover is the one it last showed.
            self.assertEqual(self.store.list()[0]["cover"], None)
            self.hub.history.add(dict(started="2026-03-30T10:00:00Z", heard="2026-03-30T10:02:00Z", track_id="1", title="Dawn", artist="The Group", album="Rare One",
                                      isrc=None, artwork=None, cover="https://is.invalid/x.jpg", release_group=number), began=1.0)
            self.assertEqual(self.store.list()[0]["cover"], "https://is.invalid/x.jpg")
            # Forgotten and saved anew, as after a restart.
            self.store.forget(number)
            self.store.forgotten.clear()
            self.assertEqual((await self.request("POST", f"/page/albums/{number}"))[0], 200)
        with mock.patch.object(self.library, "get", return_value={}):
            self.assertEqual((await self.request("GET", f"/page/albums/{number}/covers"))[1], {"covers": []})  # not there either
        self.assertEqual((await self.request("POST", f"/page/albums/{album_id(8)}"))[1]["error"], "Discogs doesn't have that one.")

    async def test_songs_put_on_an_album_from_discogs(self):
        """"Which album is this?" on the timeline looks there too."""
        await self.ready()
        self.discogs.releases = {n: release(int(n), *(track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), names))) | {"title": name, "artists": [{"name": who}]} for n, name, who, names in (
            ("9", "Rare One", "The Group", ("Dawn", "Noon", "Dusk", "Night")), ("1", "Songbook", "Ella", ("One", "Two", "Three", "Four")))} | {"3": release(3, track("1", "Dawn"))}
        self.discogs.results = {"R-1": [{"id": 9, "title": "The Group - Rare One", "year": "1976", "country": "US", "catno": "R-1"}]}
        plays = [self.hub.history.add(dict(started=f"2026-03-30T10:0{i}:00Z", heard=f"2026-03-30T10:0{i}:50Z", track_id=title, title=title, artist="The Group", album="A Box", isrc=None,
                                           artwork=None, cover=None, release_group=None), began=i * 60.0) for i, title in enumerate(("Dawn", "Noon", "Other", "Dusk"))]
        path, number = f"/page/plays/{plays[0]},{plays[1]},{plays[2]}", album_id(9)
        with mock.patch.object(self.library, "aside", side_effect=lambda *_: self.library), mock.patch.object(self.library, "get", return_value={}):
            self.assertEqual((await self.request("GET", f"{path}/albums?q=x&known=1"))[1], {"albums": [], "discogs": True})
            status, answer = await self.request("GET", f"{path}/albums?q=R-1&discogs=1")
            self.assertEqual((status, [(a["release_group"], a["title"], a["pressing"], a["saved"]) for a in answer["albums"]]), (200, [(number, "Rare One", "R-1 \u00b7 US 1976", False)]))
            one = (await self.request("GET", f"{path}/albums?discogs={number}&near={plays[3]}"))[1]["albums"][0]
            self.assertEqual((one["tracks"], one["songs"], one["near"], one["ordered"]), (["Dawn", "Noon", "Dusk", "Night"], {str(plays[0]): 1, str(plays[1]): 2}, {str(plays[3]): 3}, True))
            for wrong, status in ((album_id(3), 400), (album_id(8), 400), (GROUP, 404), ("9", 404)):
                self.assertEqual((await self.request("GET", f"{path}/albums?discogs={wrong}"))[0], status, wrong)
            # It is saved with its sides, as only that keeps its songs; taking it back forgets it.
            group = lambda: [p["release_group"] for p in self.hub.history.plays(9)][::-1]
            status, done = await self.request("POST", f"{path}/album", {"release_group": number, "save": False})
            self.assertEqual((status, done["moved"], done["saved"], done["release_group"], group()), (200, 2, True, number, [number, number, None, None]))
            self.assertEqual(self.store.copies[number][0], [{"kind": "record", "sides": [2, 2]}])
            self.assertEqual((await self.request("POST", f"{path}/album", {"undo": done["undo"]}))[0], 200)
            self.assertEqual((self.store.get(number), group()), (None, [None] * 4))
            # One that is saved from MusicBrainz already stays that, also when it is taken back.
            status, done = await self.request("POST", f"{path}/album", {"release_group": album_id(1), "all": True})
            self.assertEqual((status, done["release_group"], group()), (200, GROUP, [GROUP] * 3 + [None]))
            self.assertEqual((await self.request("POST", f"{path}/album", {"undo": done["undo"]}))[0], 200)
            self.assertEqual((bool(self.store.get(GROUP)), group()), (True, [None] * 4))
            # Put on the wrong album: one with nearly its name, or its songs, stays another one. With the same name it is this album.
            live = {n: release(int(n), *(track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four")))) | {"title": name, "artists": [{"name": "Ella"}]}
                    for n, name in (("5", "Songbook (Live)"), ("6", "At the Opera"), ("7", "Songbook"))}
            self.discogs.releases |= live
            for n, name, into, before in [(*one, before) for before in (GROUP, None) for one in ((5, "Songbook (Live)", album_id(5)), (6, "At the Opera", album_id(6)), (7, "Songbook", GROUP))]:
                await self.request("POST", f"{path}/album", {"release_group": before, "all": True})
                status, done = await self.request("POST", f"{path}/album", {"release_group": album_id(n), "all": True})
                self.assertEqual((status, done["release_group"], done["title"], group()), (200, into, name, [into] * 3 + [None]))
                self.assertEqual((await self.request("POST", f"{path}/album", {"undo": done["undo"]}))[0], 200)
                self.assertEqual([a["release_group"] for a in self.store.list()], [GROUP])
            # Two screens at once: the album was saved for the first one, so taking the second one back keeps it.
            both = await asyncio.gather(*(self.request("POST", f"/page/plays/{play}/album", {"release_group": number}) for play in plays[:2]))
            self.assertEqual([status for status, _ in both], [200, 200])
            second = max(both, key=lambda one: list(self.api.moves).index(one[1]["undo"]))[1]
            self.assertEqual((await self.request("POST", f"/page/plays/{plays[0]}/album", {"undo": second["undo"]}))[0], 200)
            self.assertTrue(self.store.get(number))
            self.store.forget(number)
            # Ten copies are all there can be.
            self.store.rows("DELETE FROM pressings")
            self.store.set_copies(GROUP, [{"kind": "record", "sides": [1, n]} for n in range(1, 11)])
            before = self.store.pressings(), self.store.sides(GROUP)
            status, answer = await self.request("POST", f"{path}/album", {"release_group": album_id(7), "all": True})
            self.assertEqual((status, answer["error"]), (400, "That album already has 10 copies. Remove one first."))
            self.assertEqual((self.store.pressings(), self.store.sides(GROUP)), before)  # and then nothing is kept of it
            self.store.set_copies(GROUP, [{"kind": "record", "sides": [n, 2]} for n in range(1, 11)])  # one of them is this one
            self.assertEqual((await self.request("POST", f"{path}/album", {"release_group": album_id(7), "all": True}))[0], 200)
            self.assertEqual((len(self.store.copies[GROUP][0]), [number for _, number in self.store.pressings()]), (10, [7]))
            await self.request("POST", f"{path}/album", {"release_group": None})
            self.assertIsNone(self.discogs_error(await self.request("GET", f"{path}/albums?discogs={album_id(3)}")))
            self.assertEqual((await self.request("GET", f"{path}/albums?discogs={number[:-4]}abcd"))[0], 404)
            self.discogs.fail = 429
            status, answer = await self.request("POST", f"{path}/album", {"release_group": number})
            self.assertEqual((status, answer["error"]), (400, "Discogs is busy. Try again in a minute."))
            self.api.settings.discogs.kept = None
            self.assertFalse((await self.request("GET", f"{path}/albums?q=x&known=1"))[1]["discogs"])

    def discogs_error(self, answer):
        """What a window that has no place for them says about sides, if anything."""
        return answer[1]["error"] if "Enter its sides" in answer[1]["error"] else None

    async def test_adding_what_is_saved_already_adds_its_sides(self):
        await self.ready()
        self.discogs.releases = {"1": release(1, *(track(at, title) for at, title in zip(("A1", "B1", "B2", "B3"), ("One", "Two", "Three", "Four")))) | {"artists": [{"name": "Ella"}]}}
        status, answer = await self.request("POST", f"/page/albums/{album_id(1)}")
        self.assertEqual((status, answer["release_group"], len(self.store.list())), (200, GROUP, 1))
        self.assertEqual([len(songs) for _, songs in self.store.sides(GROUP)[0]], [1, 3])
        self.assertEqual(self.store.list()[0]["discogs"], ["https://www.discogs.com/release/1"])

    async def test_someones_own_picture(self):
        await self.ready(connect=False)
        path, first, second = f"/page/albums/{GROUP}/picture", b"\xff\xd8\xff" + b"1" * 300_000, b"\xff\xd8\xff2"
        for sent, more, status in ((b"\x89PNG", {}, 400), (first, {"cookie": False}, 401), (first, {"origin": False}, 403), (b"", {}, 400)):
            self.assertEqual((await self.request("POST", path, sent, **more))[0], status)
        self.assertEqual((await self.request("POST", path.replace("a0", "b0", 1), first))[0], 404)
        self.assertEqual((await self.request("GET", path))[0], 404)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"POST {path} HTTP/1.1\r\nContent-Length: 2000001\r\n\r\n".encode())  # turned down before any of it is read
        self.assertIn(b" 413 ", await asyncio.wait_for(reader.readline(), 5))
        writer.close()
        self.assertEqual(self.store.list()[0]["saved_cover"], None)
        kept = []
        for image in (first, second):
            self.assertEqual((await self.request("POST", path, image))[0], 200)
            one = self.store.list()[0]
            self.assertEqual((one["cover"], saved.OWN_COVER in one["saved_cover"]), (None, True))
            self.assertEqual(((await self.request("GET", one["saved_cover"]))[1], "image/jpeg" in self.head), (image, True))
            kept.append(one["saved_cover"])
        front = lambda source: self.store.set_picture(GROUP, second) and "https://archive.org/new.jpg"
        with self.store.open() as db:
            db.execute("UPDATE saved_albums SET art = 'https://archive.org/old.jpg', source = 'release/1'")
        self.store.renew(mock.Mock(front=front), GROUP)  # uploaded while the archive was asked
        self.assertEqual(self.store.list()[0]["saved_cover"], kept[1])
        self.assertNotEqual(*kept)  # a page would show the old one from its cache
        # It stays when the album is saved once more, and comes back with an album that was unsaved.
        for method, body in (("POST", None), ("DELETE", None), ("POST", {"undo": True})):
            self.assertEqual((await self.request(method, f"/page/albums/{GROUP}", body))[0], 200)
        self.assertEqual(self.store.list()[0]["saved_cover"], kept[1])

    async def test_another_recording_is_another_album(self):
        """1989 (Taylor's Version), added from Discogs, went into the 1989 saved before."""
        await self.ready()
        four = [track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))]
        titles = ("Songbook (Ella's Version)", "Songbook (Live)", "Songbook (Original Motion Picture Soundtrack)", "Songbook (Super Deluxe Version)", "Songbook (Original Broadway Cast)", "The Songbook")
        self.discogs.releases = {str(n): release(n, *four) | {"title": title, "artists": [{"name": "Ella"}]} for n, title in enumerate(titles, 1)}
        added = [(await self.request("POST", f"/page/albums/{album_id(n)}"))[1]["release_group"] for n in range(1, 7)]
        self.assertEqual(added, [album_id(1), album_id(2), *[GROUP] * 4])

    async def test_detected_again_discogs_is_asked_again(self):
        await self.ready()
        at = lambda *places: [track(place, title) for place, title in zip(places, ("One", "Two", "Three", "Four"))]
        self.discogs.releases = {"1": release(1, *at("A1", "A2", "A3", "B1")), "2": release(2, *at("A1", "A2", "B1", "B2"))}
        self.discogs.results = {"Songbook": [{"id": 1, "community": {"have": 9}}, {"id": 2, "community": {"have": 5}}]}
        with mock.patch("backend.sides.look_up", return_value=[]):
            self.assertEqual((await self.sought())[1], [[3, 1], [2, 2]])
            button, copies = (f"/page/albums/{GROUP}/disc", {"disc": None}), (f"/page/albums/{GROUP}/copies", {"copies": []})
            for (picked, left), ask in itertools.product((({"kind": "record", "sides": [2, 2]}, [[2, 2]]), ({"kind": "cd", "sides": []}, [])), (button, copies)):
                self.assertEqual((await self.request("POST", copies[0], {"copies": [picked]}))[0], 200)
                self.assertEqual(await self.sought(), ([], left))
                self.assertEqual((await self.request("POST", *ask))[0], 200)
                self.discogs.fail = 429
                self.assertEqual((await self.sought())[1], left)  # what there is stays while it is away
                self.discogs.fail, self.api.sought = None, {}
                self.assertEqual((await self.sought())[1], [[3, 1], [2, 2]])
                self.assertEqual((await self.sought())[0], [])
            await self.request("DELETE", f"/page/albums/{GROUP}")
            self.assertNotIn(GROUP, self.api.sought)

    async def test_a_version_that_lacks_songs_and_changing_ones_mind(self):
        await self.ready()
        four = [track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))]
        shelf = lambda: self.api.shelf()[0]
        async def take(number):
            status, answer = await self.request("POST", PATH, {"id": number})
            if status == 200:
                await self.request("POST", f"/page/albums/{GROUP}/copies", {"copies": [{"kind": "record", "sides": answer["sides"]}]})
            return answer
        self.discogs.releases = {"1": release(1, four[0], *four[2:]), "2": release(2, *four),
                                 "3": release(3, *four[:3], track("B2", "Bonus\t"), track("B3", "Ev`ry  Time")), "4": release(4, track("A1", "Three"), track("B1", "One"), track("B2", "Two"))}
        await take(3)  # nothing to compare it with yet
        self.printed([2, 2])
        self.assertEqual((shelf()["songs"], shelf()["tracks"], len(shelf()["discogs"])), (["One", "Two", "Three", "Bonus", "Ev\u2019ry Time"], 5, 1))
        await take(2)  # the right one: the other no longer tells this album
        self.assertEqual((shelf()["songs"], shelf()["discogs"]), (["One", "Two", "Three", "Four"], ["https://www.discogs.com/release/2"]))
        self.assertEqual([len(edition) for edition in self.store.get(GROUP).listing], [4])
        self.assertIn("only 3 of the 4 songs", (await take(1))["error"])
        answer = await take(4)
        self.assertEqual(answer.get("sides"), [1, 2], answer)  # another record, not one that lacks songs

    def printed(self, *editions):
        """MusicBrainz has these vinyl editions, given as how many songs are on each side, or None: not looked up."""
        sides = [[[i // 2 + 1, [[title, None] for title in (["One", "Two", "Three", "Four"] + ["Bonus", "More"])[sum(counts[:i]):sum(counts[:i + 1])]]] for i in range(len(counts))] for counts in editions]
        with self.store.open() as db:
            db.execute("INSERT OR REPLACE INTO sides VALUES (?, ?)", (GROUP, json.dumps(sides)))

    async def test_musicbrainz_lists_stay_as_they_are(self):
        await self.ready()
        longer = [*SONGS, ["Bonus", "Ella", 90]]
        with self.store.open() as db:
            db.execute("UPDATE saved_albums SET editions = ?", (json.dumps([SONGS, longer]),))
        printed = lambda: json.loads(self.store.rows("SELECT editions FROM saved_albums")[0][0])
        four = lambda *songs: discogs.split(release(1, *(track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), songs))))
        found = {"number": 1, "title": "Songbook", "artist": "Ella", "sides": four("One", "Two", "Three", "Four")}  # without lengths: just as on the first edition
        self.assertTrue(self.store.add_pressing(GROUP, found))
        self.assertFalse(self.store.update_pressing(GROUP, found))
        self.assertEqual(self.store.get(GROUP).listing, [SONGS, longer])
        self.assertTrue(self.store.update_pressing(GROUP, found | {"sides": four("One", "Vandal", "Three", "Four")}))
        self.assertEqual([[t[0] for t in e] for e in self.store.get(GROUP).listing], [["One", "Two", "Three", "Four"], ["One", "Two", "Three", "Four", "Bonus"], ["One", "Vandal", "Three", "Four"]])
        for copies in ([{"kind": "record", "sides": [2, 2]}], [{"kind": "cd", "sides": []}]):
            self.store.set_copies(GROUP, copies)
        self.assertEqual((self.store.pressings(), printed(), self.store.get(GROUP).listing), ([], [SONGS, longer], [SONGS, longer]))
        self.assertEqual(self.store.list()[0]["songs"], ["One", "Two", "Three", "Four"])

    async def test_the_last_pick_counts_also_after_a_refresh(self):
        await self.ready()
        sides = lambda *songs: [[1, [[song, None, None] for song in songs[:2]]], [1, [[song, None, None] for song in songs[2:]]]]
        wrong = {"number": 900, "title": "", "artist": "", "sides": sides("One", "Two", "Three", "Live Four")}
        right = {"number": 100, "title": "", "artist": "", "sides": sides("Two", "One", "Three", "Four")}
        more = {"number": 50, "title": "", "artist": "", "sides": [[1, [["One", None, None]]], [1, [[song, None, None] for song in ("Two", "Three", "Four")]]]}
        for one in (wrong, right, more):
            self.assertTrue(self.store.add_pressing(GROUP, one))
        self.assertEqual(self.store.pressings(), [(GROUP, 50), (GROUP, 100)])  # one for each number of songs on a side
        before = self.store.sides(GROUP)
        for one in (more, right):
            self.assertFalse(self.store.update_pressing(GROUP, one))
        self.assertEqual((self.store.sides(GROUP), self.store.songs(GROUP, [2, 2])), (before, ["Two", "One", "Three", "Four"]))

    async def test_the_original_is_not_taken_for_an_incomplete_reissue(self):
        await self.ready()
        four = [track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))]
        self.discogs.releases = {"1": release(1, *four), "2": release(2, *four, track("B3", "Bonus"))}
        pick = lambda number: self.request("POST", PATH, {"id": number})
        self.printed([2, 3])
        self.assertIn("only 4 of the 5 songs", (await pick(1))[1]["error"])
        for editions in ([2, 3], [2, 2]), ([2, 2], [2, 3]):
            self.printed(*editions)
            self.assertEqual((await pick(1))[0], 200)
        self.printed()
        self.assertEqual([(await pick(number))[0] for number in (2, 1)], [200, 200])  # nor after the wrong one was picked

    async def test_an_album_removed_and_saved_again_has_its_copies_still(self):
        await self.ready()
        self.discogs.releases = {"9": release(9, track("A1", "Dawn", "3:00"), track("A2", "Noon", "4:00"), track("B1", "Dusk"), track("B2", "Night", "5:00")) | {
            "title": "Rare One", "artists": [{"name": "The Group (3)"}], "year": 1976, "master_id": 77}}
        path, copies = f"/page/albums/{album_id(9)}", [{"kind": "record", "sides": [2, 2]}, {"kind": "record", "sides": [3, 3]}, {"kind": "stream", "sides": []}]
        await self.request("POST", path)
        await self.request("POST", path + "/copies", {"copies": copies})
        await self.request("DELETE", path)
        self.assertEqual((await self.request("POST", path))[0], 200)
        self.assertCountEqual(self.store.copies[album_id(9)][0], copies)

    async def test_adding_another_record_of_a_saved_album_adds_a_copy(self):
        await self.ready()
        cd, lp = {"kind": "cd", "sides": []}, {"kind": "record", "sides": [1, 3]}
        await self.request("POST", f"/page/albums/{GROUP}/copies", {"copies": [cd]})
        self.discogs.releases = {"1": release(1, *(track(at, title) for at, title in zip(("A1", "B1", "B2", "B3"), ("One", "Two", "Three", "Four")))) | {"artists": [{"name": "Ella"}]}}
        for _ in range(2):
            self.assertEqual((await self.request("POST", f"/page/albums/{album_id(1)}"))[1]["release_group"], GROUP)
            self.assertEqual((self.store.copies[GROUP][0], self.store.pressings()), ([cd, lp], [(GROUP, 1)]))
        self.store.set_copies(GROUP, [cd, lp], 0)  # the other one plays
        self.assertEqual(self.store.pressings(), [(GROUP, 1)])

    async def test_musicbrainz_is_asked_for_sides_also_after_a_pick(self):
        await self.ready()
        with self.store.open() as db:
            db.execute("DELETE FROM sides")
        self.store.add_pressing(GROUP, {"number": 1, "sides": [[1, [["One", None, None]]], [1, [["Two", None, None], ["Three", None, None], ["Four", None, None]]]]})
        vinyl = [[[1, [["One", 100], ["Two", 110]]], [1, [["Three", 120], ["Four", 130]]]]]
        with mock.patch("backend.sides.look_up", return_value=vinyl) as look_up:
            answer = (await self.request("GET", f"/page/albums/{GROUP}/copies"))[1]
        self.assertEqual((look_up.call_count, answer["asked"], [c["sides"] for c in answer["copies"]]), (1, True, [[2, 2], [1, 3], []]))  # until that copy is ticked

    async def test_only_its_own_release_names_an_album_from_discogs(self):
        await self.ready()
        rare = lambda number, title, *songs: release(number, *(track(at, song, "3:00") for at, song in zip(("A1", "B1"), songs))) | {"title": title, "artists": [{"name": "Various"}]}
        self.discogs.releases = {"9": rare(9, "Rare One", "Dawn", "Gren")}  # by several artists, and nobody says by whom
        number, now = album_id(9), self.hub.clock()
        self.hub.clock = lambda: now
        self.assertEqual((await self.request("POST", f"/page/albums/{number}"))[0], 200)
        self.discogs.releases = {"9": rare(9, "Rare One", "Dawn", "Green"), "10": rare(10, "Rare One (Club Edition)", "Dawn", "Green")}
        self.assertEqual((await self.request("POST", f"/page/albums/{number}/pressings", {"id": 10}))[0], 200)
        for _ in range(2):
            now += api.FRESH
            self.assertEqual((await self.renewed())[0], ["/releases/9", "/releases/10"])
            album = self.store.get(number)
            self.assertEqual((album.title, [[t[:2] for t in e] for e in album.listing]), ("Rare One", [[["Dawn", "Various Artists"], ["Green", "Various Artists"]]]))
        self.store.set_copies(number, [{"kind": "cd", "sides": []}])
        self.assertEqual(self.store.pressings(), [(number, 9)])
        # Somebody has filled in who sings what.
        self.assertFalse(self.store.get(number).several)
        songs = [track(at, song, "3:00", artists=[{"name": name}]) for at, song, name in (("A1", "Dawn", "Ella"), ("B1", "Green", "Louis"))]
        self.discogs.releases = {"9": release(9, *songs) | {"title": "Rare One", "artists": [{"name": "Various"}]}}
        now += api.FRESH
        await self.renewed()
        self.assertEqual((self.store.get(number).several, [t[1] for t in self.store.get(number).listing[0]]), (True, ["Ella", "Louis"]))

    def test_a_song_and_its_reprise(self):
        track = lambda *names: [[name, i] for i, name in enumerate(names, 1)]
        for names, tracks, found in ((("Town", "Eyes", "Town (Reprise)"), ("Town", "Eyes", "Town (reprise)"), (1, 2, 3)), (("Town", "Town (Reprise)"), ("Town (Reprise)", "Town"), (2, 1)),
                                     (("Town", "Town (Reprise)"), ("Town (Reprise)",), (None, 1)), (("Intro", "One", "Intro"), ("Intro", "One", "Intro"), (1, 2, 3)), (("One (Live)",), ("One",), (1,)), (("One",), (), (None,))):
            self.assertEqual([at and at[1] for at in saved.placed(names, track(*tracks))], list(found))

    async def test_the_cover_comes_from_musicbrainz(self):
        await self.ready()
        number, other, plain, lp = album_id(9), "c" * 8 + GROUP[8:], "d" * 8 + GROUP[8:], "e" * 8 + GROUP[8:]
        self.discogs.releases = {"9": release(9, track("A1", "Dawn", "3:00"), track("B1", "Dusk", "3:00")) | {"title": "Rare One", "artists": [{"name": "The Group"}]}}
        edition = lambda id_, front: {"id": id_, "title": "Rare One", "cover-art-archive": {"front": front}, "media": [{"format": "CD", "tracks": [{"title": t, "length": 180000} for t in ("Dawn", "Dusk")]}]}
        def get(path, fresh=False, **query):
            if path == "release-group":
                return {"release-groups": [{"id": other, "title": "Rare One", "artist-credit": [{"name": "The Group"}]}]}
            self.assertEqual(query["release-group"], other)
            return {"releases": [edition(plain, False), edition(lp, True)]}
        self.store.urlopen = lambda request, timeout: test_saved.Image(test_saved.JPEG, request.full_url, "image/jpeg")
        async def look():
            self.api.filled.clear()
            self.api.filling = None
            await self.request("GET", "/page/albums")
            if self.api.filling:
                await self.api.filling
            return next(a for a in self.store.list() if a["release_group"] == number)["cover"]
        with mock.patch.object(self.library, "aside", return_value=mock.Mock(get=get)), mock.patch.object(self.library, "get", get), \
                mock.patch.object(self.library, "front", lambda source: "" if number in source else f"https://ia.invalid/{source}/front-250.jpg"):
            await self.request("POST", f"/page/albums/{number}")
            # All that can be picked, without "MusicBrainz's pick", which goes by an id it doesn't know.
            covers = (await self.request("GET", f"/page/albums/{number}/covers"))[1]["covers"]
            self.assertEqual([c["id"] for c in covers], [lp])
            self.assertEqual(await look(), f"https://ia.invalid/release-group/{other}/front-250.jpg")
            self.assertTrue(self.store.get(number).local_cover)
            self.assertEqual((await self.request("POST", f"/page/albums/{number}", {"cover": lp}))[0], 200)
            picked = f"https://ia.invalid/release/{lp}/front-250.jpg"
            self.assertEqual((await look(), self.api.filling, self.store.get(number).listing), (picked, None, [[["Dawn", "The Group", 180], ["Dusk", "The Group", 180]]]))
            # Neither someone's own picture nor the cover it showed while playing is replaced.
            await self.request("POST", f"/page/albums/{number}/picture", b"\xff\xd8\xffmine")
            await look()
            self.assertTrue(self.store.get(number).art.startswith(saved.OWN))
            self.store.forget(number)
            self.hub.history.add(dict(started="2026-03-30T10:00:00Z", heard="2026-03-30T10:02:00Z", track_id="1", title="Dawn", artist="The Group", album="Rare One",
                                      isrc=None, artwork=None, cover="https://is.invalid/x.jpg", release_group=number), began=1.0)
            await self.request("POST", f"/page/albums/{number}")
            self.assertEqual((await look(), self.api.filling), ("https://is.invalid/x.jpg", None))
            self.assertFalse(self.store.find_cover(self.library, number, f"release-group/{other}"))  # a play that came while it was looked up

    async def test_a_slow_or_failing_cover_holds_nothing_up(self):
        await self.ready()
        number, group = album_id(9), {"id": "c" * 8, "title": "Rare One", "artist-credit": [{"name": "The Group"}]}
        self.discogs.releases = {"9": release(9, track("A1", "Dawn"), track("B1", "Dusk")) | {"title": "Rare One", "artists": [{"name": "The Group"}]}}
        get = lambda path, fresh=False, **query: {"release-groups": [group]} if path == "release-group" else {"releases": [{"media": [{"tracks": [{"title": t, "length": 180000} for t in ("Dawn", "Dusk")]}]}]}
        await self.request("POST", f"/page/albums/{number}")
        asked, go = threading.Event(), threading.Event()
        def front(source):
            asked.set()
            self.assertTrue(go.wait(10))
            raise urllib.error.URLError("busy")
        with mock.patch.object(self.library, "aside", return_value=mock.Mock(get=get)), mock.patch.object(self.library, "front", front), mock.patch.object(self.api, "tell_now") as told:
            await self.request("GET", "/page/albums")
            self.assertTrue(await asyncio.to_thread(asked.wait, 10))
            try:  # the cover is still being looked up: the lengths are there and shown, and the album's card opens
                self.assertEqual(([t[2] for t in self.store.get(number).listing[0]], told.call_count), ([180, 180], 1))
                self.assertEqual((await asyncio.wait_for(self.request("GET", f"/page/albums/{number}/copies"), 5))[0], 200)
            finally:
                go.set()
            await self.api.filling
        self.assertTrue(self.store.bare(self.store.get(number)))
        # An address without a picture there: tried again later.
        self.store.urlopen = mock.Mock(side_effect=urllib.error.URLError("busy"))
        with mock.patch.object(self.library, "front", lambda source: "https://ia.invalid/front-250.jpg"):
            self.assertFalse(self.store.find_cover(self.library, number, "release-group/x"))
        self.assertTrue(self.store.bare(self.store.get(number)))

    def test_finding_the_same_album_at_musicbrainz(self):
        songs = ["Dawn", "Dusk"]
        def twin(title, artist, year, groups, busy=(), one_side=()):
            self.asked = []
            def get(path, fresh=False, **query):
                if path == "release-group":
                    self.query = query["query"]
                    return {"release-groups": [dict(id=i, title=title, count=count, **{"first-release-date": date, "artist-credit": [{"name": artist}]}) for i, date, count, _ in groups]}
                self.asked.append(query["release-group"])
                if query["release-group"] in busy:
                    raise urllib.error.URLError("busy")
                there = next(has for i, _, _, has in groups if i == query["release-group"])
                numbers = ("A1", "A2") if query["release-group"] in one_side else ("A1", "B1")
                return {"releases": [{"media": [{"format": "12\" Vinyl", "tracks": [{"title": t, "number": n, "length": 180000} for t, n in zip(there, numbers)]}]}]}
            album = saved.Album("x", title, artist, year)
            album.listing = [[[song, artist, None] for song in songs]]
            return regroup.twin(mock.Mock(get=get), album, [1, 1])
        found = lambda i: (i, [180, 180])
        # Punctuation as it is printed, and no word of a name taken for a command.
        self.assertEqual(twin("A Hard Day\u2019s \"Night\" (Remastered)", "NOT Waving", "1964", [("a", "1964", 1, songs)]), found("a"))
        self.assertEqual(self.query, "releasegroup:\"A Hard Day's Night\" AND artist:(not waving)")
        # Many of the same name: that of the same year first, and no more are asked for once all is known.
        many = [("a", "1977", 40, ["x", "y"]), ("b", "1978", 50, ["x", "y"]), ("c", "", 1, ["x", "y"]), ("d", "1982-09", 9, songs)]
        self.assertEqual((twin("Peter Gabriel", "Peter Gabriel", "1982", many), self.asked), (found("d"), ["d"]))
        self.assertEqual((twin("Peter Gabriel", "Peter Gabriel", "", many), self.asked), (found("d"), ["b", "a", "d"]))
        # Two with the same songs: the one with the same sides, unless one is of the same year.
        again = [("a", "2012", 5, songs), ("b", "1975", 1, songs)]
        self.assertEqual((twin("Rare One", "The Group", "1975", again, one_side="b"), self.asked), (found("b"), ["b"]))
        self.assertEqual((twin("Rare One", "The Group", "1980", again), self.asked), (found("a"), ["a"]))
        self.assertEqual((twin("Rare One", "The Group", "1980", again, one_side="a"), self.asked), (found("b"), ["a", "b"]))
        self.assertRaises(urllib.error.URLError, twin, "Rare One", "The Group", "1975", again, busy="b")  # tried again later
        # A busy one is passed over, unless nothing else is found.
        self.assertEqual(twin("Peter Gabriel", "Peter Gabriel", "", many, busy="b"), found("d"))
        self.assertRaises(urllib.error.URLError, twin, "Peter Gabriel", "Peter Gabriel", "", many[:3], busy="b")

    async def test_the_lengths_come_from_musicbrainz(self):
        await self.ready()
        self.library.saved.bare = lambda album: False  # its cover is another matter
        names, now = ["Town", "Eyes", "Night", "Town (Reprise)"], self.hub.clock()
        self.hub.clock = lambda: now
        self.discogs.releases = {"9": release(9, *(track(at, t) for at, t in zip(("A1", "A2", "B1", "B2"), names))) | {"title": "At The Sands", "artists": [{"name": "Frank With The Band"}]}}
        number = album_id(9)
        def edition(*lengths, songs=names, sides_="AABB"):
            return {"status": "Official", "media": [{"format": "12\" Vinyl", "tracks": [{"title": t, "number": f"{s}{i}", "length": n and n * 1000} for i, (t, n, s) in enumerate(zip(songs, lengths, sides_), 1)]}]}
        groups = [{"id": "b" * 8, "title": "At the Sands", "artist-credit": [{"name": "Other"}]}, {"id": "c" * 8, "title": "At the Sands", "artist-credit": [{"name": "Frank"}]}]
        releases, asked = [], []
        def get(path, fresh=False, **query):
            asked.append(path)
            if isinstance(releases, Exception):
                raise releases
            return {"release-groups": groups} if path == "release-group" else {"releases": releases}
        async def look():
            asked.clear()
            await self.request("GET", "/page/albums")
            if self.api.filling:
                await self.api.filling
            return [t[2] for t in self.store.get(number).listing[0]], len(asked)
        with mock.patch.object(self.api.musicbrainz, "aside", return_value=mock.Mock(get=get)):
            releases = urllib.error.URLError("busy")
            self.assertEqual((await self.request("POST", f"/page/albums/{number}"))[0], 200)
            self.assertEqual(await look(), ([None] * 4, 1))
            releases = []
            self.assertEqual(await look(), ([None] * 4, 0))  # not again within the hour
            now += 3601
            self.assertEqual(await look(), ([None] * 4, 2))  # there without its songs; the other artist's is not looked at
            now += 3601
            # The edition with the most lengths, and of those the one with the same sides; not one with other songs.
            releases = [edition(None, None, None, None), edition(1, 1, 1, 1, songs=["Town", "x", "y", "z"]), edition(181, 171, 161, 51, sides_="ABBB"), edition(180, 170, 160, 50), edition(9, None, 9, 9),
                        edition(*[7] * 8, songs=names + list("abcd"), sides_="AABBCCDD")]
            self.assertEqual(await look(), ([180, 170, 160, 50], 2))
            self.assertEqual([[t[1] for t in side] for _, side in self.store.sides(number)[0]], [[180, 170], [160, 50]])
            for _ in range(2):  # Discogs still has none
                now += api.FRESH
                self.assertEqual((await self.renewed())[0], ["/releases/9"])
            self.assertEqual(await look(), ([180, 170, 160, 50], 0))
            # Gone or changed since they were looked up: nothing is written.
            self.assertFalse(self.store.measure(number, names[:3], [1, 1, 1]))
            self.store.forget(number)
            self.assertFalse(self.store.measure(number, names, [1, 1, 1, 1]))
            self.assertEqual(self.store.pressings(), [])

    async def test_an_album_whose_saving_was_cut_short(self):
        await self.ready()
        self.discogs.releases = {"9": release(9, track("A1", "Dawn"), track("B1", "Dusk")) | {"artists": [{"name": "The Group"}]}}
        with mock.patch.object(self.store, "keep", side_effect=OSError):
            self.assertEqual((await self.request("POST", f"/page/albums/{album_id(9)}"))[0], 502)
        self.assertEqual((self.store.get(album_id(9)), self.store.sides(album_id(9))), (None, []))
        self.assertEqual((await self.request("POST", f"/page/albums/{album_id(9)}"))[0], 200)
        self.assertEqual((self.store.pressings(), self.store.copies[album_id(9)][0]), ([(album_id(9), 9)], [{"kind": "record", "sides": [1, 1]}]))

    async def test_a_name_that_is_a_number_and_one_with_a_dash(self):
        await self.ready()
        self.discogs.results = {"1989": [{"id": 5, "title": "Miles Davis - Kind Of Blue - Legacy Edition"}]}
        status, answer = await self.request("GET", "/page/albums/find?discogs=1&q=1989")
        self.assertEqual([sorted(set(query) & {"release_title", "catno", "q"}) for _, query in self.discogs.calls], [["release_title"], ["catno"]])
        self.assertEqual([(a["artist"], a["title"]) for a in answer["albums"]], [("Miles Davis", "Kind Of Blue - Legacy Edition")])

    async def test_a_picture_that_trickles_in_without_the_sign_in(self):
        await self.ready(connect=False)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        wait_for = asyncio.wait_for
        with mock.patch("backend.api.asyncio.wait_for", lambda work, limit: wait_for(work, .3 if limit == 10 else limit)):
            writer.write(f"POST /page/albums/{GROUP}/picture HTTP/1.1\r\nHost: 192.168.1.20:8080\r\nContent-Length: 100000\r\n\r\n".encode())
            async def trickle():
                with self.assertRaises(ConnectionError):
                    while True:
                        writer.write(b"x")
                        await writer.drain()
                        await asyncio.sleep(.05)
            await wait_for(trickle(), 3)

    async def renewed(self, path="/page/albums"):
        """What Discogs was asked for by a page that opened."""
        self.discogs.calls.clear()
        with mock.patch.object(api, "PAUSE", 0):
            answer = (await self.request("GET", path))[1]
            if self.api.renewing:
                await self.api.renewing
        return [call[0] for call in self.discogs.calls], answer

    async def test_what_was_picked_is_brought_up_to_date(self):
        await self.ready()
        now = self.hub.clock()
        self.hub.clock = lambda: now
        four = [track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Tow", "Three", "Bonus"))]
        self.discogs.releases = {"1": release(1, *four), "2": release(2, *four[:3])}
        lp = lambda *sides: self.request("POST", f"/page/albums/{GROUP}/copies", {"copies": [{"kind": "record", "sides": sides}]})
        await self.request("POST", PATH, {"id": 1})
        await lp(2, 2)
        songs = lambda: self.api.shelf()[0]["songs"]
        self.discogs.releases["1"] = release(1, four[0], track("A2", "Two", "1:00"), *four[2:])
        now += api.FRESH - 1
        self.assertEqual((await self.renewed(), songs()[1]), (([], mock.ANY), "Tow"))
        now += 1
        self.cookie = None  # whoever looks
        self.assertEqual((await self.renewed(), songs()[1]), ((["/releases/1"], mock.ANY), "Two"))
        self.assertEqual([[t[0] for t in e] for e in self.store.get(GROUP).listing], [["One", "Two", "Three", "Four"], ["One", "Two", "Three", "Bonus"]])
        self.assertEqual((await self.renewed())[0], [])  # once, however often it is opened
        # Kept as it is: with other sides by now, gone from there, or while Discogs is away. It is not asked again before its time.
        for found, fail in ((release(1, *four[:2], track("B1", "Three")), None), (release(1), None), (None, None), (None, 500), (None, 429)):
            self.discogs.releases["1"], self.discogs.fail = found, fail
            now += api.FRESH
            self.assertEqual((await self.renewed(), songs()), ((["/releases/1"], mock.ANY), ["One", "Two", "Three", "Bonus"]))
            self.assertEqual((await self.renewed())[0], [])
        # A look never takes anything away, such as one picked a moment ago whose copy is not ticked yet.
        self.discogs.fail = None
        self.store.add_pressing(GROUP, {"number": 2, "sides": discogs.split(release(2, *four[:3]))})
        now += api.FRESH
        self.assertEqual((await self.renewed())[0], ["/releases/1", "/releases/2"])
        self.assertEqual(self.store.pressings(), [(GROUP, 1), (GROUP, 2)])
        await self.sign_in()
        # Turned down, it is left alone until someone connects anew.
        now += api.FRESH
        self.discogs.fail = 401
        self.assertEqual((await self.renewed())[0], ["/releases/1"])
        self.discogs.fail = None
        self.assertEqual((await self.renewed())[0], [])
        await self.act("connect", {"service": "discogs", "token": TOKEN})
        self.assertEqual((await self.renewed())[0], ["/releases/1", "/releases/2"])
        await self.act("disconnect", {"service": "discogs"})
        now += api.FRESH
        self.assertEqual((await self.renewed())[0], [])

    async def test_an_album_only_discogs_has_is_brought_up_to_date(self):
        await self.ready()
        now, number = self.hub.clock(), album_id(9)
        self.hub.clock = lambda: now
        rare = lambda title, by, *songs: release(9, *(track(at, song, "3:00") for at, song in zip(("A1", "B1"), songs))) | {"title": title, "artists": [{"name": by}]}
        self.discogs.releases = {"9": rare("Rare On", "The Gruop", "Dawn", "Dsuk")}
        self.assertEqual((await self.request("POST", f"/page/albums/{number}"))[0], 200)
        for i, title in enumerate(("Dawn", "Dsuk"), 1):
            self.hub.history.add(dict(started=f"2026-03-30T10:0{i}:00Z", heard=f"2026-03-30T10:0{i}:50Z", track_id=str(i), title=title, artist="The Group", album="Rare On",
                                      isrc=None, artwork=None, cover="https://is.invalid/x.jpg", release_group=number), began=float(i))
        self.discogs.releases = {"9": rare("Rare One", "The Group", "Dawn", "Dusk")}
        now += api.FRESH
        asked, answer = await self.renewed("/page/timeline")
        self.assertEqual((asked, answer["items"][0]["discogs"]), (["/releases/9"], ["https://www.discogs.com/release/9"]))
        album = self.store.get(number)
        self.assertEqual((album.title, album.artist, album.listing), ("Rare One", "The Group", [[["Dawn", "The Group", 180], ["Dusk", "The Group", 180]]]))
        shelf = next(a for a in self.api.shelf() if a["release_group"] == number)
        self.assertEqual((shelf["title"], shelf["cover"], shelf["songs"]), ("Rare One", "https://is.invalid/x.jpg", ["Dawn", "Dusk"]))
        self.discogs.releases = {"9": rare("Something Else", "Others", "Rain", "Snow")}  # another record under that number
        now += api.FRESH
        self.assertEqual(((await self.renewed())[0], self.store.get(number).title), (["/releases/9"], "Rare One"))

    async def test_songs_are_found_by_both_names_of_an_artist(self):
        """The one Discogs has and the one on the sleeve: "The Bill Evans Trio" is "Bill Evans Trio" to Shazam, and "Sinatra" is "Frank Sinatra"."""
        await self.ready()
        now, number = self.hub.clock(), album_id(9)
        self.hub.clock = lambda: now
        four = [track("A1", "One"), track("A2", "Two", artists=[{"name": "Louis Armstrong", "anv": "Satchmo"}]), track("B1", "Three"), track("B2", "Four")]
        ours = lambda who: release(9, *four) | {"title": "Waltz", "artists": who}
        self.discogs.releases = {"9": ours([{"name": "Bill Evans Trio"}])}  # as it was kept until now
        await self.request("POST", f"/page/albums/{number}")
        found = lambda title, who: [a.group_id for a in self.store.find(song(title, who))]
        self.assertEqual((found("One", "The Bill Evans Trio"), found("One", "Bill Evans")), ([], [number]))
        self.discogs.releases["9"] = ours([{"name": "The Bill Evans Trio", "anv": "Bill Evans Trio"}])
        now += api.FRESH
        await self.renewed()
        for title, who in (("One", "The Bill Evans Trio"), ("One", "Bill Evans Trio"), ("One", "Bill Evans"), ("Two", "Louis Armstrong"), ("Two", "Satchmo")):
            self.assertEqual(found(title, who), [number], who)
        self.assertEqual((found("One", "Satchmo"), found("One", "Oscar Peterson")), ([], []))
        self.assertEqual((self.store.get(number).artist, self.store.get(number).listing[0][1][1]), ("The Bill Evans Trio", "Louis Armstrong"))  # what is shown
        # Another pressing that prints a name of its own is the same album; forgotten and put back, both names are there.
        self.discogs.releases["10"] = release(10, *four) | {"title": "Waltz", "artists": [{"name": "William Evans", "anv": "Bill Evans Trio"}]}
        self.assertEqual((await self.request("POST", f"/page/albums/{album_id(10)}"))[1]["release_group"], number)
        self.store.forget(number)
        self.assertEqual((found("Two", "Satchmo"), self.store.undo(number).group_id, found("Two", "Satchmo")), ([], number, [number]))

    async def test_the_same_record_under_another_name(self):
        await self.ready()
        four = [track(at, title) for at, title in zip(("A1", "A2", "B1", "B2"), ("One", "Two", "Three", "Four"))]
        by_her = {"title": "The Book", "artists": [{"name": "Ella"}]}
        self.discogs.releases = {"1": release(1, *four) | by_her, "2": release(2, *four[:2], track("B1", "Other"), track("B2", "Song")) | by_her}
        added = [(await self.request("POST", f"/page/albums/{album_id(n)}"))[1]["release_group"] for n in (1, 2)]
        self.assertEqual(added, [GROUP, album_id(2)])

    async def test_a_song_by_someone_unknown_does_not_tell_a_compilation(self):
        await self.ready()
        with self.store.open() as db:
            db.execute("UPDATE saved_albums SET several = 1")
        found = [[1, [["One", None, None], ["Two", None, None]]], [1, [["Three", None, None], ["New", None, None]]]]
        self.assertTrue(self.store.add_pressing(GROUP, {"number": 1, "sides": found}))
        self.assertEqual((len(self.store.get(GROUP).editions), len(self.store.sides(GROUP))), (1, 1))

    async def test_only_with_the_sign_in(self):
        await self.ready()
        self.cookie = None
        for method in ("GET", "POST"):
            self.assertEqual((await self.request(method, PATH, {"id": 1} if method == "POST" else None))[0], 401)
        self.assertEqual((await self.request("GET", f"/api/albums/{GROUP}/pressings"))[0] in (401, 403, 404), True)
        self.assertEqual(self.discogs.calls, [])


if __name__ == "__main__":
    unittest.main()
