import http.client
import io
import json
import re
import unittest
from unittest import mock
import urllib.error
import urllib.parse

from backend import albums
from backend.albums import Album, alike, MusicBrainz, norm, titles
from backend.display import Covers as Display, Tuneshine
from backend.recognition import Match

GROUPS = {
    "snow": dict(title="Snowfall: The Tony Bennett Christmas Album", artist="Tony Bennett", date="1968",
                 types=("Album", []), tracks=["Snowfall", "The Christmas Song (Merry Christmas to You)",
                                              "Christmasland",
                                              "I Love the Winter Weather / I've Got My Love to Keep Me Warm"]),
    "eve": dict(title="Christmas Eve", artist="Tony Bennett", date="2008", types=("Album", []),
                tracks=["Christmasland"]),
    "party": dict(title="A Christmas Party With the Stars", artist="Various Artists", date="1993",
                  types=("Album", ["Compilation"]), tracks=["The Christmas Song"]),
    "awca": dict(title="The Andy Williams Christmas Album", artist="Andy Williams", date="1963",
                 types=("Album", []), tracks=["White Christmas", "It\u2019s the Most Wonderful Time of the Year"]),
    "hits": dict(title="Christmas Hits", artist="Andy Williams", date="1960", types=("Album", ["Compilation"]),
                 tracks=["It's the Most Wonderful Time of the Year"]),
    # Seen live: Shazam filed this record's songs under a big compilation of the same singles.
    "decca": dict(title="The Decca Singles 1949-1958", artist="Louis Armstrong", date="2017",
                  types=("Album", ["Compilation"]),
                  tracks=["Winter Wonderland (Single Version)", "Zat You, Santa Claus?", "That Lucky Old Sun",
                          "Blueberry Hill", "La Vie en Rose", "Cool Yule"]),
    "yule": dict(title="Louis Wishes You a Cool Yule", artist="Louis Armstrong", date="2022",
                 types=("Album", ["Compilation"]),
                 tracks=["Cool Yule", "Winter Wonderland (Single Version)", "I've Got My Love To Keep Me Warm",
                         "'Zat You, Santa Claus? (Single Version)"]),
    # An undated reissue of a 1958 album with "Cool Yule" added as a bonus track.
    "goodbook": dict(title="Louis and the Good Book", artist="Louis Armstrong", date="1958", release_date="",
                     types=("Album", []), tracks=["Nobody Knows the Trouble I've Seen", "Cool Yule"]),
    # A various-artists compilation with a playlist's two songs next to each other.
    "stars": dict(title="Christmas With the Stars", artist="Various Artists", date="2007",
                  types=("Album", ["Compilation"]),
                  tracks=["Christmasland", "It's the Most Wonderful Time of the Year"]),
    "pasadena": dict(title="Satchmo at Pasadena", artist="Louis Armstrong and His All Stars", date="1951",
                     types=("Album", ["Live"]), tracks=["Winter Wonderland"]),
    # A live bootleg MusicBrainz lists as an album, older than the studio album.
    "lap": dict(title="In the Lap of the Queen", artist="Queen", date="1974", status="Bootleg", types=("Album", []),
                tracks=["Bohemian Rhapsody"]),
    "opera": dict(title="A Night at the Opera", artist="Queen", date="1975", types=("Album", []),
                  tracks=["Bohemian Rhapsody"]),
    # Seen live: the 1960 album holds "The Christmas Song" only from a later edition; a 2007 collection is
    # listed in MusicBrainz as a plain album.
    "xmas60": dict(title="The Christmas Song", artist="Nat King Cole", date="1960", release_date="1963",
                   types=("Album", []), tracks=["The Christmas Song (Merry Christmas to You)"]),
    "defin": dict(title="The Definitive Christmas Collection", artist="Nat King Cole", date="2007",
                  types=("Album", []), tracks=["The Christmas Song (Merry Christmas to You)"]),
    # Seen live: Shazam's recording of the second song is not on the record, and the fourth has an accent there.
    "ultimate": dict(title="Ultimate Christmas", artist="Frank Sinatra", date="2017", types=("Album", ["Compilation"]),
                     tracks=["White Christmas (1954 single version)", "The Christmas Waltz (1954 single version)",
                             "Jingle Bells", "The First No\u00ebl"]),
    "jolly": dict(title="A Jolly Christmas From Frank Sinatra", artist="Frank Sinatra", date="1957", types=("Album", []),
                  tracks=["Jingle Bells", "Mistletoe and Holly", "The Christmas Waltz", "Silent Night", "Adeste Fideles",
                          "The First Noel"]),
    "cheap": dict(title="Christmas Hits", artist="Frank Sinatra & Dean Martin", date="2012", types=("Album", ["Compilation"]),
                  tracks=["Silent Night", "Adeste Fidelis"]),
    "again": dict(title="Ella and Louis Again", artist="Ella Fitzgerald & Louis Armstrong", date="1957",
                  types=("Album", []),
                  tracks=["Don't Be That Way", "Gee, Baby, Ain't I Good to You", "I've Got My Love to Keep Me Warm",
                          "Willow Weep for Me"]),
}
ISRCS = {"USSM16801013": ["eve", "snow", "stars"],  # Christmasland, filed by Shazam under Christmas Eve
         "USMC15385420": ["decca", "yule", "goodbook"],  # Cool Yule
         "USMC15283440": ["decca", "yule"],  # Winter Wonderland
         "USPR35612020": ["again", "yule"],  # I've Got My Love to Keep Me Warm
         "USMC15185043": ["pasadena"],  # Winter Wonderland, a live take Shazam named instead (as it did live)
         "USPR35612010": ["again"],  # Gee, Baby, Ain't I Good to You
         "USPR35612001": ["again"],  # Don't Be That Way
         "GBUM71029604": ["lap", "opera"],  # Bohemian Rhapsody
         "USCA29900565": ["ultimate"], "USCA29900566": ["jolly"],  # White Christmas, The Christmas Waltz (Sinatra)
         "USCA00000001": ["cheap"], "USCA29900545": ["jolly", "ultimate"], "USCA29900550": ["jolly", "ultimate"],  # Jingle Bells, The First Noel
         "USCA29100422": ["xmas60", "defin"]}  # The Christmas Song (Nat King Cole)
SEARCH = {("it's the most wonderful time of the year", "Andy Williams"): ["hits", "awca", "stars"],
          ("the christmas song", "Tony Bennett"): ["party", "snow"]}
NO_ART = {"eve"}
# Recording lengths in milliseconds, by ISRC or by (title, artist) search.
LENGTHS = {"USCA29100422": 191000, ("the christmas song", "Tony Bennett"): 178000}


def credits(g):
    """A group's credit; "own" is the artist's own name, where the record prints another."""
    return [{"name": g["artist"]} | ({"artist": {"id": "own", "name": g["own"]}} if "own" in g else {})]


def rel(gid):
    g = GROUPS[gid]
    return {"id": f"rel-{gid}", "date": g.get("release_date", g["date"]), "status": g.get("status", "Official"),
            "artist-credit": credits(g),
            "release-group": {"id": gid, "title": g["title"], "primary-type": g["types"][0],
                              "secondary-types": g["types"][1],
                              "first-release-date": g["date"]}}


class Response(io.BytesIO):
    def __init__(self, body=b"", url=""):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url


COUNTS = {}  # title -> recordings on collections in all, when a search returns only some
PLAYERS = {}  # title -> the artist of its recording, where the track names the composer
COLLECTIONS = {}  # (title, artist id or name) -> release groups found only by searching collections


def brief(gid):
    g = GROUPS[gid]
    return {"id": gid, "title": g["title"], "artist-credit": credits(g), "first-release-date": g["date"], "secondary-types": g["types"][1]}


class FakeMusicBrainz:
    def __init__(self):
        self.paths, self.queries = [], []

    def __call__(self, request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        self.paths.append(url.path)
        self.queries.append(query.get("query", ""))
        assert request.get_header("User-agent").startswith("GrooveSignal/")
        if url.netloc == "coverartarchive.org":
            gid = url.path.split("/")[2]
            if gid in NO_ART:
                raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
            return Response(url=f"https://ia.invalid/{gid}-front-250.jpg")
        kind, _, key = url.path.removeprefix("/ws/2/").partition("/")
        if kind == "isrc":
            if key not in ISRCS:
                raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
            body = {"recordings": [{"id": f"rec-{key}", "length": LENGTHS.get(key),
                                    "artist-credit": [{"name": "x", "artist": {"id": f"artist-{key}"}}]}]}
        elif kind == "release" and not key and "recording" in query:
            assert query["limit"] == "100"
            body = {"releases": [rel(g) for g in ISRCS[query["recording"].removeprefix("rec-")]]}
        elif kind == "recording" and "secondarytype" in query["query"]:
            title = query["query"].split('"')[1].lower()
            who = re.search(r'arid:([\w-]+)|artist:"([^"]*)"', query["query"])
            body = {"count": COUNTS.get(title, 1), "recordings": [{"title": title.title() + " (radio edit)", "releases": [
                rel(g) | {"media": [{"position": 1, "track-offset": next((i for i, t in enumerate(GROUPS[g]["tracks"]) if norm(t) == norm(title)), 1)}]}
                for g in COLLECTIONS.get((title, who[1] or who[2]), [])]}]}
        elif kind == "recording":
            title = query["query"].split('"')[1].lower()
            artist = query["query"].split('"')[3]
            gids = SEARCH.get((title, artist), [])
            body = {"recordings": [{"score": 100, "title": title.title(), "artist-credit": [{"name": PLAYERS.get(title, artist)}],
                                    "length": LENGTHS.get((title, artist)),
                                    "releases": [rel(g) for g in gids]}] if gids else []}
        elif kind == "release-group" and not key:
            words = re.findall(r'releasegroup:"(\w+)"', query["query"])
            body = {"release-groups": [brief(i) | {"count": len(g.get("editions", "1"))} for i, g in GROUPS.items() if all(w.lower() in (g["title"] + g["artist"]).lower() for w in words)]}
        elif kind == "release-group":
            g = GROUPS[key]
            body = {"title": g["title"], "primary-type": g["types"][0], "secondary-types": g["types"][1],
                    "first-release-date": g["date"], "artist-credit": credits(g)}
        elif kind == "release" and not key:
            g = GROUPS[query["release-group"]]
            editions = g.get("editions", [g["tracks"]]) if query.get("inc", "").startswith("recordings") else [None]
            body = {"releases": [{"id": f"rel-{query['release-group']}", "status": "Official"}
                                 | ({"media": [{"tracks": [{"title": t, "length": 180000, "recording": {"id": g.get("recordings", {}).get(t)}, "artist-credit": [
                                     {"name": g.get("by", {}).get(t, g["artist"])}]} for t in e]}]} if e else {})
                                 for e in editions]}
        elif kind == "release":
            gid = key.removeprefix("rel-")
            body = {"release-group": brief(gid), "media": [{"tracks": [{"title": t, "recording": {"id": GROUPS[gid].get("recordings", {}).get(t)}}
                                          for t in GROUPS[gid]["tracks"]]}]}
        else:
            raise AssertionError(url.path)
        return Response(json.dumps(body).encode())


def song(title, artist, isrc=None, album=None, artwork=None):
    return Match(provider="songrec", track_id=title, title=title, artist=artist, isrc=isrc, album=album,
                 artwork=artwork)


class Resolve(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMusicBrainz()
        self.mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=self.fake)

    def test_isrc_picks_the_earliest_original_album(self):
        album = self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="USSM16801013", album="Christmas Eve"))
        self.assertEqual((album.title, album.first_release, album.reason),
                         ("Snowfall: The Tony Bennett Christmas Album", "1968", "original album"))
        self.assertEqual(album.art, "https://ia.invalid/snow-front-250.jpg")

    def test_song_length_comes_with_the_album_lookup(self):
        nat = song("The Christmas Song (Merry Christmas to You)", "Nat \"King\" Cole", isrc="USCA29100422")
        self.assertEqual(self.mb.length(nat), 191.0)
        self.assertEqual(self.mb.length(song("The Christmas Song", "Tony Bennett")), 178.0)  # by title
        self.assertIsNone(self.mb.length(song("Christmasland", "Tony Bennett", isrc="USSM16801013")))  # none listed
        lookups = len(self.fake.paths)
        self.mb.resolve(nat)  # the album check reuses the recordings already fetched
        self.assertEqual(self.mb.length(nat), 191.0)
        self.assertFalse(any("isrc" in p for p in self.fake.paths[lookups:]))

    def test_a_code_that_leads_to_no_album_is_looked_up_by_title(self):
        # It is only on a single, a bootleg or nothing there: the song had no album then.
        with mock.patch.dict(GROUPS, single=dict(GROUPS["snow"], title="Christmasland", types=("Single", [])),
                             tape=dict(GROUPS["snow"], title="Live", status="Bootleg")), \
                mock.patch.dict(SEARCH, {("christmasland", "Tony Bennett"): ["snow"]}), \
                mock.patch.dict(LENGTHS, {"X": 200000, ("christmasland", "Tony Bennett"): 100000}):
            for led_to in (["single"], ["tape"], []):
                with mock.patch.dict(ISRCS, X=led_to):
                    self.setUp()
                    match = song("Christmasland", "Tony Bennett", isrc="X")
                    self.assertEqual(self.mb.resolve(match).title, GROUPS["snow"]["title"], led_to)
                    self.assertEqual(self.mb.length(match), 200)  # that of the recording heard
            # Not a concert or a record of many artists, though: the single's own cover is better.
            for other in (dict(types=("Album", ["Live"])), dict(types=("Album", ["Compilation"]), artist="Various Artists")):
                with mock.patch.dict(GROUPS, other=dict(GROUPS["snow"], **other)), mock.patch.dict(ISRCS, X=["single"]), \
                        mock.patch.dict(SEARCH, {("christmasland", "Tony Bennett"): ["other"]}):
                    self.setUp()
                    self.assertIsNone(self.mb.resolve(match))

    def test_a_code_known_only_on_a_collection_does_not_hide_the_album_shazam_names(self):
        # Seen live: "Meat Wave" on Easy Walker, whose code MusicBrainz has only on Blue 'n Groovy, showed that collection.
        with mock.patch.dict(GROUPS, groovy=dict(GROUPS["stars"], title="Blue 'n Groovy"), older=dict(GROUPS["snow"], title="Older", date="1960")), \
                mock.patch.dict(ISRCS, X=["groovy"]), mock.patch.dict(SEARCH, {("christmasland", "Tony Bennett"): ["older", "eve"]}):
            for named, shown in (("Christmas Eve (Deluxe Edition)", "Christmas Eve"), ("Blue 'N Groovy", "Blue 'n Groovy"),
                                 ("Not There", "Blue 'n Groovy"), (None, "Blue 'n Groovy")):
                self.setUp()
                self.assertEqual(self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="X", album=named)).title, shown, named)
            # The same after an answer without the name, and when the search fails once.
            self.setUp()
            named = song("Christmasland", "Tony Bennett", isrc="X", album="Christmas Eve")
            self.assertEqual(self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="X")).title, "Blue 'n Groovy")
            with mock.patch.object(self.mb, "by_title", side_effect=OSError):
                self.assertEqual(self.mb.resolve(named).title, "Blue 'n Groovy")
            self.assertEqual(self.mb.resolve(named).title, "Christmas Eve")
            # After a break, a collection that begins with the song wins, unless the album Shazam names begins with it as well.
            with mock.patch.dict(GROUPS, opener=dict(GROUPS["stars"], title="Opener", artist="Tony Bennett")), \
                    mock.patch.dict(COLLECTIONS, {("christmasland", "artist-X"): ["opener"]}):
                for named, shown in (("Older", "Opener"), ("Christmas Eve", "Christmas Eve")):
                    self.setUp()
                    self.assertEqual(self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="X", album=named)).title, shown)

    def test_shazams_album_counts_with_the_song_on_a_later_edition(self):
        nat = "Nat \"King\" Cole"
        album = self.mb.resolve(song("The Christmas Song (Merry Christmas to You)", nat, isrc="USCA29100422",
                                     album="The Christmas Song (Expanded Edition)"))
        self.assertEqual((album.title, album.reason), ("The Christmas Song", "shazam's album"))
        # Without Shazam's naming it, the 1960 album does not count (the song was not on its first edition).
        mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=FakeMusicBrainz())
        album = mb.resolve(song("The Christmas Song (Merry Christmas to You)", nat, isrc="USCA29100422"))
        self.assertEqual(album.title, "The Definitive Christmas Collection")

    def test_a_song_inside_a_medley_is_on_the_album(self):
        # Seen live: Shazam named "I Love the Winter Weather" (a 2011 compilation recording); on Snowfall it
        # is the first half of a medley. It is on the album showing, and it follows Christmasland there.
        snowfall = self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="USSM16801013"))
        self.assertEqual(snowfall.title, "Snowfall: The Tony Bennett Christmas Album")
        weather = song("I Love The Winter Weather", "Tony Bennett", isrc="USSM11104862",
                       album="The Classic Christmas Album")
        self.assertIs(self.mb.resolve(weather, snowfall), snowfall)
        self.assertIs(self.mb.resolve(weather, snowfall, song("Christmasland", "Tony Bennett")), snowfall)
        self.assertEqual(snowfall.reason, "album order")

    def test_bootlegs_never_count(self):
        album = self.mb.resolve(song("Bohemian Rhapsody", "Queen", isrc="GBUM71029604"))
        self.assertEqual(album.title, "A Night at the Opera")

    def test_song_on_the_album_showing_keeps_it(self):
        snowfall = self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="USSM16801013"))
        calls = len(self.fake.paths)
        # Shazam filed this one under a 20-artist compilation, with an ISRC MusicBrainz does not know.
        album = self.mb.resolve(song("The Christmas Song (Chestnuts Roasting On an Open Fire)", "Tony Bennett",
                                     isrc="USSM19913232", album="The Christmas Album"), snowfall)
        self.assertIs(album, snowfall)
        self.assertEqual(album.reason, "on the album showing")
        self.assertEqual(len(self.fake.paths), calls)  # the tracklist was already known

    def test_without_isrc_searches_and_skips_compilations(self):
        album = self.mb.resolve(song("It's the Most Wonderful Time of the Year", "Andy Williams"))
        self.assertEqual(album.title, "The Andy Williams Christmas Album")
        album = self.mb.resolve(song("The Christmas Song", "Tony Bennett"))
        self.assertEqual(album.title, "Snowfall: The Tony Bennett Christmas Album")

    def test_playlist_song_from_another_album_moves_on(self):
        snowfall = self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="USSM16801013"))
        album = self.mb.resolve(song("It's the Most Wonderful Time of the Year", "Andy Williams"), snowfall)
        self.assertEqual(album.title, "The Andy Williams Christmas Album")

    def test_album_order_reads_the_albums_of_the_song_before_too(self):
        white = song("White Christmas (1954 Single Version)", "Frank Sinatra", "USCA29900565")
        waltz = song("The Christmas Waltz (1954 Single Version)", "Frank Sinatra", "USCA29900566")
        album = self.mb.resolve(waltz, None, white)
        self.assertEqual((album.title, album.reason), ("Ultimate Christmas", "album order"))

    def test_accents_do_not_matter(self):
        self.assertEqual(norm("The First No\u00ebl"), norm("The First Noel"))
        self.assertEqual(norm("The First Noe\u0308l"), norm("The First Noel"))  # the accent as a character of its own
        bells = song("Jingle Bells", "Frank Sinatra", "USCA29900545")
        album = self.mb.resolve(song("The First Noel", "Frank Sinatra", "USCA29900550"), None, bells)
        self.assertEqual(album.title, "Ultimate Christmas")

    def test_a_misspelled_title_and_a_wrong_answer_do_not_end_the_album(self):
        # Seen live: Shazam's "Adeste Fidelis" took A Jolly Christmas to a budget compilation with the same typo,
        # then named a choir; the next song came back under another Sinatra album.
        album = previous = None
        shown = []
        for title, artist, isrc in (("Jingle Bells", "Frank Sinatra", "USCA29900545"), ("Mistletoe and Holly", "Frank Sinatra", None),
                                    ("The Christmas Waltz", "Frank Sinatra", "USCA29900566"), ("Silent Night", "Frank Sinatra", None),
                                    ("Adeste Fidelis", "Frank Sinatra", "USCA00000001"), ("Something Else", "Julesanger", None),
                                    ("The First Noel", "Frank Sinatra", "USCA29900550")):
            match = song(title, artist, isrc)
            album, previous = self.mb.resolve(match, album, previous), match
            shown.append(album and album.title)
        jolly = "A Jolly Christmas From Frank Sinatra"
        self.assertEqual(shown[2:], [jolly, jolly, jolly, None, jolly])

    def test_right_behind_each_other_beats_a_gap(self):
        # Svenska favoriter, from the 1,000 random albums: the original album has the two songs further apart.
        songs = [song("First Song", "Singer", "ONE"), song("Second Song", "Singer", "TWO")]
        lp = dict(title="The LP", artist="Singer", date="1960", types=("Album", []), tracks=["First Song", "Filler", "Second Song"])
        best = dict(title="The Best", artist="Singer", date="1995", types=("Album", ["Compilation"]), tracks=["First Song", "Second Song"])
        shown = lambda **lps: [album.title for album in [self.mb.resolve(songs[0])] for album in (album, self.mb.resolve(songs[1], album, songs[0]))]
        with mock.patch.dict(GROUPS, lp=lp, best=best), mock.patch.dict(ISRCS, ONE=["lp", "best"], TWO=["lp", "best"]):
            self.assertEqual(shown(), ["The LP", "The Best"])
        # But another edition of the LP may have them together.
        self.setUp()
        both = lp | dict(editions=[lp["tracks"], ["Filler", "First Song", "Second Song"]])
        with mock.patch.dict(GROUPS, lp=both, best=best), mock.patch.dict(ISRCS, ONE=["lp", "best"], TWO=["lp", "best"]):
            self.assertEqual(shown(), ["The LP", "The LP"])

    def three_collections(self, **changes):
        """Songs A to D, and collections of one singer: Early has B and C in its middle, Late begins with them."""
        kind = dict(artist="Singer", types=("Album", ["Compilation"]))
        groups = dict(early=dict(kind, title="Early", date="1970", tracks=["Song X", "Song B", "Song C"]),
                      late=dict(kind, title="Late", date="1990", tracks=["Song B", "Song C", "Song D"]),
                      lp=dict(title="The LP", artist="Singer", date="1960", types=("Album", []), tracks=["Song A", "Song B"]))
        groups = {g: about | changes.get(g, {}) for g, about in groups.items()}
        on = lambda title: [g for g, about in groups.items() if title in about["tracks"]]
        for patch in (mock.patch.dict(GROUPS, groups), mock.patch.dict(ISRCS, {name[-1]: on(name) for name in ("Song A", "Song B", "Song C", "Song D")}),
                      mock.patch.dict(COLLECTIONS, {(name.lower(), f"artist-{name[-1]}"): on(name) for name in ("Song A", "Song B", "Song C", "Song D")})):
            patch.start()
            self.addCleanup(patch.stop)

    def played(self, letters, quiet=5, current=None, previous=None):
        for n, letter in enumerate(letters):
            match = song(f"Song {letter}", "Singer", letter)
            current, previous = self.mb.resolve(match, current, previous, quiet=5 if n else quiet), match
        return current

    def test_two_songs_on_several_collections_are_from_the_one_nearest_its_start(self):
        self.three_collections()
        songs = [song("Song B", "Singer", "B"), song("Song C", "Singer", "C")]
        self.assertEqual(self.mb.by_order(songs[1], songs[0]).title, "Late")
        # With more than three it takes one that begins with them and has a date.
        more = {f"more{n}": GROUPS["early"] | dict(title=f"More {n}") for n in range(3)}
        codes = {code: ISRCS[code] + list(more) for code in "BC"}
        for date, shown in (("1990", "Late"), ("", None)):
            self.setUp()
            with mock.patch.dict(GROUPS, more | dict(late=GROUPS["late"] | dict(date=date))), mock.patch.dict(ISRCS, codes):
                album = self.mb.by_order(songs[1], songs[0])
            self.assertEqual(album and album.title, shown)

    def test_a_mix_of_one_artists_songs_is_not_a_collection(self):
        """Shazam names another album for each: then a collection has them as its first two, or three of them in order."""
        best = dict(title="The Best", artist="Singer", date="1995", types=("Album", ["Compilation"]), tracks=["Else", "Song A", "Song B", "Song C"])
        lps = {f"lp{x}": dict(title=f"The {x}", artist="Singer", date="1960", types=("Album", []), tracks=[f"Song {x}"]) for x in "ABC"}
        songs = [song(f"Song {x}", "Singer", x, f"The {x}") for x in "ABC"]
        def shown(*heard):
            album, out = None, []
            for before, match in zip((None, *heard), heard):
                album = self.mb.resolve(match, album, before, quiet=5)
                out.append(album.title)
            return out
        with mock.patch.dict(GROUPS, lps, best=best), mock.patch.dict(ISRCS, {x: [f"lp{x}", "best"] for x in "ABC"}):
            self.assertEqual(shown(*songs), ["The A", "The B", "The Best"])
            self.setUp()
            best["tracks"] = best["tracks"][1:]
            self.assertEqual(shown(*songs[:2]), ["The A", "The Best"])

    def test_a_record_starts_with_its_first_song(self):
        # The LP has song B too, but nobody starts there.
        self.three_collections()
        first = self.played("B")
        self.assertEqual((first.title, first.reason), ("Late", "first track"))
        # When Shazam names the LP as well, it is that: a single song, or a 45.
        self.assertEqual(self.mb.resolve(song("Song B", "Singer", "B", "The LP"), quiet=None).title, "The LP")
        # Song A opens the LP; without a pause, a song in a playlist gets its original album.
        self.assertEqual(self.played("A").title, "The LP")
        self.assertEqual(self.mb.resolve(song("Song B", "Singer", "B"), None, song("Else", "Someone"), quiet=5).title, "The LP")

    def test_after_its_last_song_and_a_pause_another_record_starts(self):
        # Early ends with song B. It has song C as well, but Late begins with that.
        self.three_collections(early=dict(tracks=["Song X", "Song C", "Song Y", "Song B"]), late=dict(tracks=["Song C", "Song D"]),
                               lp=dict(tracks=["Song A", "Song C", "Song B"]))
        early = self.mb.group("early")
        self.mb.editions(early)
        early.reason = "album order"
        ended = dict(current=early, previous=song("Song B", "Singer", "B"))
        self.assertEqual(self.played("C", quiet=90, **ended).title, "Late")
        self.assertEqual(self.played("C", quiet=5, **ended).title, "Early")  # no time to change records

    def test_an_artist_filed_under_another_credit(self):
        # Neil Young & Crazy Horse are "Neil Young with Crazy Horse" in MusicBrainz.
        self.mb.resolve(song("Cinnamon Girl", "Neil Young & Crazy Horse"))
        self.assertTrue(albums.shares_artist("Neil Young with Crazy Horse", "Neil Young & Crazy Horse"))
        self.assertTrue(albums.same_artist("Jay-Z", "Jay Z"))
        self.assertTrue(any('OR artist:"Neil Young"' in query for query in self.fake.queries))

    def test_a_classical_record_belongs_to_its_composer_and_its_performers(self):
        # MusicBrainz credits them "composer; performers"; Shazam names one or the other.
        lp = dict(title="Toccaten und Fugen", artist="Bach; Helmut Walcha", own="Johann Sebastian Bach", date="1967", types=("Album", []), tracks=["Toccata"])
        sets = {f"set{n}": dict(title=f"Set {n}", artist="Various Artists", date="1960", types=("Album", ["Compilation"]), tracks=["Toccata"]) for n in range(4)}
        with mock.patch.dict(GROUPS, lp=lp, **sets), mock.patch.dict(ISRCS, TOCCATA=["lp", *sets]):
            for artist in ("Helmut Walcha", "Johann Sebastian Bach"):
                self.setUp()
                self.assertEqual(self.mb.resolve(song("Toccata", artist, "TOCCATA")).title, "Toccaten und Fugen")
        # "His Orchestra" is no name they share.
        self.assertFalse(albums.shares_artist("John Scott Trotter & His Orchestra", "Percy Faith & His Orchestra"))
        self.assertTrue(albums.shares_artist("Bing Crosby & John Scott Trotter & His Orchestra", "Bing Crosby"))
        for joined in ("Stan Getz / Jo\u00e3o Gilberto", "Stan Getz + Jo\u00e3o Gilberto", "Stan Getz Vs. Jo\u00e3o Gilberto", "Stan Getz Meets Jo\u00e3o Gilberto", "Stan Getz \u2022 Jo\u00e3o Gilberto", "Stan Getz \u00b7 Jo\u00e3o Gilberto", "Stan Getz Featuring Jo\u00e3o Gilberto"):
            for who in ("Stan Getz", "Jo\u00e3o Gilberto", "Jo\u00e3o Gilberto & Stan Getz"):
                self.assertTrue(albums.shares_artist(joined, who), (joined, who))
        # Seen live: It Might as Well Be Swing was left out for its bullet, and a box set showed.
        self.assertTrue(albums.shares_artist("Frank Sinatra \u2022 Count Basie and His Orchestra", "Frank Sinatra & Count Basie and His Orchestra"))
        self.assertEqual((albums.names("AC/DC"), albums.names("Little Feat"), albums.names("Elvis")), ({"acdc"}, {"little"}, {"elvis"}))

    def test_a_song_credited_to_its_composer_is_found_by_title(self):
        # The recording is credited to those who play it, so a search for the composer's recordings misses it.
        lp = dict(title="Symphonie fantastique", artist="Hector Berlioz; Berliner Philharmoniker", date="1975", types=("Album", []), tracks=["Un bal"])
        other = lp | dict(title="Another Bal", artist="Someone Else", date="1960")
        with mock.patch.dict(GROUPS, lp=lp, other=other), mock.patch.dict(SEARCH, {("un bal", "Hector Berlioz"): ["other", "lp"]}), \
                mock.patch.dict(PLAYERS, {"un bal": "Berliner Philharmoniker"}):
            self.assertEqual(self.mb.resolve(song("Un bal", "Hector Berlioz")).title, "Symphonie fantastique")
        self.assertIn(' (artist:"Hector Berlioz")', self.fake.queries[0])  # asked for, not required
        self.assertNotIn("AND", self.fake.queries[0])

    def test_an_album_that_had_the_song_from_the_start_comes_before_a_later_box(self):
        lp = dict(title="Missa solemnis", artist="Otto Klemperer", date="1966", types=("Album", []), tracks=["Sanctus"])
        box = dict(title="The Remastered Edition", artist="Otto Klemperer", date="2023", types=("Album", ["Compilation"]), tracks=["Sanctus"])
        with mock.patch.dict(GROUPS, lp=lp, box=box), mock.patch.dict(ISRCS, SANCTUS=["lp", "box"]):
            self.assertEqual(self.mb.resolve(song("Sanctus", "Philharmonia Orchestra", "SANCTUS")).title, "Missa solemnis")

    def test_album_order_knows_a_recording_the_album_prints_under_another_title(self):
        # Tchaikovsky's symphonies: "Symphony No.5 in E minor" on the record, "Symphonie no. 5 e-Moll" to Shazam.
        songs = [song(title, "Karajan", code) for title, code in (("Symphonie Nr. 4: Finale", "ONE"), ("Symphonie Nr. 5: Andante", "TWO"),
                                                                  ("Symphonie Nr. 5: Valse", "THREE"))]
        printed = ["Symphony No.4: 4. Finale", "Symphony No.5: 1. Andante", "Symphony No.5: 3. Valse"]
        both = dict(title="Symphonies 4 & 5", artist="Karajan", date="2019", types=("Album", ["Compilation"]), tracks=printed,
                    recordings=dict(zip(printed, ("rec-ONE", "rec-TWO", "rec-THREE"))))
        fourth, fifth = (dict(title=title, artist="Karajan", date="1985", types=("Album", []), tracks=tracks) for title, tracks in (
            ("Symphonie Nr. 4", ["Symphonie Nr. 4: Finale"]), ("Symphonie Nr. 5", ["Symphonie Nr. 5: Andante"])))
        sets = {f"set{n}": dict(title=f"Set {n}", artist="Various Artists", date="1990", types=("Album", ["Compilation"]), tracks=["Else"]) for n in range(4)}
        for artist, needed in (("Karajan", 2), ("Various Artists", 3)):
            self.setUp()
            shown = []
            with mock.patch.dict(GROUPS, both=both | dict(artist=artist), fourth=fourth, fifth=fifth, **sets), \
                    mock.patch.dict(ISRCS, ONE=["fourth", "both", *sets], TWO=["fifth", "both", *sets], THREE=["both", *sets]):
                for previous, match in zip([None] + songs, songs[:needed]):
                    shown.append(self.mb.resolve(match, shown[-1] if shown else None, previous))
            self.assertEqual(shown[-1].title, "Symphonies 4 & 5")

    def test_one_letter_may_differ_but_not_the_part(self):
        same = lambda a, b: albums.alike(titles(a), titles(b))
        self.assertTrue(same("Adeste Fidelis (O Come All Ye Faithful)", "Adeste Fideles"))
        self.assertTrue(same("Snow Angel", "Snow Angels"))
        for a, b in (("Another Brick in the Wall, Part One", "Another Brick in the Wall, Part Two"), ("Echoes Part I", "Echoes Part II"),
                     ("Moonlight Sonata Part 1", "Moonlight Sonata Part 2"), ("Theme Music A", "Theme Music B"), ("Halo", "Hallo")):
            self.assertFalse(same(a, b), (a, b))

    def test_album_order_finds_the_compilation_on_the_turntable(self):
        cool = song("Cool Yule (feat. The Commanders)", "Louis Armstrong", isrc="USMC15385420",
                    album="The Decca Singles 1949-1958")
        # Two compilations and an undated reissue hold it: the earliest, until the next song tells more.
        self.assertEqual(self.mb.resolve(cool).title, GROUPS["goodbook"]["title"])
        winter = song("Winter Wonderland (Single Version)", "Louis Armstrong", isrc="USMC15283440",
                      album="The Decca Singles 1949-1958")
        album = self.mb.resolve(winter, None, cool)
        self.assertEqual((album.title, album.reason), ("Louis Wishes You a Cool Yule", "album order"))
        self.assertEqual(album.art, "https://ia.invalid/yule-front-250.jpg")
        # Track 3 is an Ella and Louis duet whose original album is Ella and Louis Again; on this record
        # it follows Winter Wonderland, so the record keeps its own cover.
        love = song("I've Got My Love To Keep Me Warm", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612020",
                    album="Ella and Louis Again")
        self.assertIs(self.mb.resolve(love, album, winter), album)
        # Track 4, with an ISRC MusicBrainz does not link to this album and other punctuation: the album
        # showing has both songs in order, so it stays without any lookup.
        calls = len(self.fake.paths)
        zat = song("\u2019Zat You Santa Claus", "Louis Armstrong", isrc="USMC10000000")
        self.assertIs(self.mb.resolve(zat, album, love), album)
        self.assertEqual((album.reason, len(self.fake.paths)), ("album order", calls))

    ELLA = ["Have Yourself a Merry Little Christmas", "Sleigh Ride", "The Christmas Song", "Christmas Night in Harlem", "Let It Snow",
            "Frosty the Snowman"]

    def ella(self, *heard, album=None, previous=None):
        """The albums shown for these songs with two collections that share most of a run of songs, as seen live."""
        kind = dict(artist="Ella Fitzgerald & Louis Armstrong", types=("Album", ["Compilation"]))
        groups = dict(together=dict(kind, title="Together", date="2008", tracks=["Cool Yule"] + self.ELLA[1:] + self.ELLA[:1]),
                      christmas=dict(kind, title="Ella & Louis", date="2016", tracks=self.ELLA),
                      wishes=dict(title="Ella Wishes", artist="Ella Fitzgerald", date="1960", types=("Album", []), tracks=self.ELLA[:3]))
        singer = lambda t: "Louis Armstrong" if t in ("Christmas Night in Harlem", "Cool Yule") else "Ella Fitzgerald"
        both = {(t.lower(), singer(t)): [g for g in groups if t in groups[g]["tracks"]] for t in self.ELLA + ["Cool Yule"]}
        shown = []
        with mock.patch.dict(GROUPS, groups), mock.patch.dict(SEARCH, both), mock.patch.dict(COLLECTIONS, both):
            for title in heard:
                match = song(title, singer(title))
                album, previous = self.mb.resolve(match, album, previous), match
                shown.append(album and album.title)
        self.last = dict(album=album, previous=previous)
        return shown

    def test_the_first_song_tells_two_collections_with_the_same_songs_apart(self):
        # Both have songs 2 to 4 in a row; the older collection won.
        self.assertEqual(self.ella(*self.ELLA), ["Ella Wishes"] * 3 + ["Ella & Louis"] * 3)

    def test_looking_back_corrects_the_album_showing(self):
        # Found from three songs, an album stayed as long as the next ones fitted, though it lacks the song before them.
        with mock.patch.object(self.mb, "longest", return_value=None), mock.patch.object(self.mb, "look_back", return_value=None):
            self.assertEqual(self.ella(*self.ELLA[:4])[-1], "Together")
        before = self.last
        with mock.patch.object(self.mb, "collections", side_effect=OSError):
            self.assertEqual(self.ella(self.ELLA[4], **before), ["Together"])  # MusicBrainz unreachable: it stays
        self.assertEqual(self.ella(*self.ELLA[4:], **before), ["Ella & Louis"] * 2)

    def test_a_song_it_does_not_have_does_not_end_the_record(self):
        # Seen live: track 9 had another name, the second answer for track 10 chose another album, and so on.
        odd = self.ELLA[:4] + ["Some Other Name"] + self.ELLA[4:]
        shown = self.ella(*odd)
        self.assertEqual(shown[3:4] + shown[5:], ["Ella & Louis"] * 3)
        wishes = self.mb.groups["wishes"]
        found = self.mb.look_back(wishes, self.last["previous"])  # another check chose another album
        self.assertEqual(found.title, "Ella & Louis")

    def test_the_album_goes_on_after_stray_answers_without_a_lookup(self):
        # Seen live: "Intro (Blooming)" and "Que Mundo Tan Maravilloso" in the pause sent the next song off as a single.
        self.ella(*self.ELLA[:4])
        album, last = self.last["album"], self.last["previous"]
        strays = [song("Intro (Blooming)", "J. Lynn"), song("Que Mundo Tan Maravilloso", "Sounds Unlimited Singers")]
        self.mb.run = self.mb.run + strays
        following = song(self.ELLA[4], "Louis Armstrong")
        self.assertIs(self.mb.expected(following), album)
        for other in (last, song("Some Other Name", "Louis Armstrong"), song(self.ELLA[0], "Ella Fitzgerald")):
            self.assertIsNone(self.mb.expected(other))
        with mock.patch.object(self.mb, "clock", return_value=self.mb.clock() + 200):
            self.assertIsNone(self.mb.expected(following))  # time for other music
        with mock.patch.object(self.mb, "albums_with", side_effect=AssertionError("looked up")), \
                mock.patch.object(self.mb, "collections", side_effect=AssertionError("looked up")):
            self.assertIs(self.mb.resolve(following, None, strays[-1]), album)
        self.assertNotIn(strays[0], self.mb.run)  # nor do they get in the way of the songs after it

    def test_a_record_by_several_artists_turned_over_to_side_one(self):
        # Seen in a replay: after its last song, "White Christmas" opened a box set instead of side one of this record.
        side_one, side_two = ["White Christmas", "Frosty", "Bells"], ["Mommy", "Rudolph", "Winter Wonderland", "Silent Night"]
        singer = {t: f"Singer {i}" for i, t in enumerate(side_one + side_two)}
        kind = dict(artist="Various Artists", types=("Album", ["Compilation"]))
        groups = dict(gift=dict(kind, title="Gift", date="1963", tracks=side_one + side_two),
                      tale=dict(kind, title="Tale", date="2013", tracks=side_one + ["Jingle Bells"]))
        both = {(t.lower(), singer[t]): [g for g in groups if t in groups[g]["tracks"]] for t in singer}
        with mock.patch.dict(GROUPS, groups), mock.patch.dict(SEARCH, both), mock.patch.dict(COLLECTIONS, both):
            for pause in (60, 2700):
                album = previous = None
                for title in side_two:
                    match = song(title, singer[title])
                    album, previous = self.mb.resolve(match, album, previous), match
                self.assertEqual(album.title, "Gift")
                first = song(side_one[0], singer[side_one[0]])
                self.assertIs(self.mb.expected(first), album)  # its cover goes up at once
                self.assertIsNone(self.mb.expected(song(side_one[1], singer[side_one[1]])))
                now = self.mb.clock() + pause
                with mock.patch.object(self.mb, "clock", return_value=now):
                    # After more than 20 minutes the song before is no longer given.
                    turned = self.mb.resolve(first, album if pause < 1200 else None, previous if pause < 1200 else None, quiet=pause)
                self.assertEqual(turned.title, "Gift")

    def test_another_answer_for_the_song_does_not_change_the_album(self):
        self.ella(*self.ELLA[:4])
        with mock.patch.object(self.mb, "by_order", side_effect=AssertionError("asked again")):
            self.assertEqual(self.ella(self.ELLA[3], **dict(self.last, previous=song("Some Other Name", "Louis Armstrong"))), ["Ella & Louis"])

    def test_a_record_just_put_on_is_not_looked_back_on(self):
        # A set that repeats whole records also has the end of the last one right before the first song of this one.
        self.ella(*self.ELLA)
        new = Album("new", "New", "Ella Fitzgerald", editions=(tuple(map(titles, self.ELLA[3:])),), reason="saved album")
        self.mb.settled, self.mb.looked = (None, None), {}
        with mock.patch.object(self.mb, "collections", side_effect=AssertionError("looked up")):
            self.assertIsNone(self.mb.look_back(new, self.last["previous"]))

    def test_looking_back_takes_three_songs(self):
        # The album showing has songs 2 and 3, but not the one before them; another record has all three in a row.
        a, b, c = (song(name, "Singer", code) for name, code in (("One", "A"), ("Two", "B"), ("Three", "C")))
        lp = dict(title="The LP", artist="Singer", date="1960", types=("Album", []), tracks=["Two", "Three", "Four"])
        best = dict(title="The Best", artist="Singer", date="1995", types=("Album", ["Compilation"]), tracks=["One", "Two", "Three"])
        with mock.patch.dict(GROUPS, lp=lp, best=best), mock.patch.dict(ISRCS, A=["best"], B=["lp", "best"], C=["lp", "best"]):
            self.mb.run = [a, b, c]
            found = self.mb.look_back(self.mb.group("lp"), c)
        self.assertEqual(found and found.title, "The Best")

    def test_looking_back_forgives_a_letter_of_the_album_playing(self):
        # Nat King Cole's The Christmas Song (1960): one edition prints "Deck the Hall", and a reissue took its place.
        a, b, c = (song(name, "Singer", code) for name, code in (("Deck the Halls", "A"), ("Two", "B"), ("Three", "C")))
        lp = dict(title="The LP", artist="Singer", date="1960", types=("Album", []), tracks=["Deck the Hall", "Two", "Three"])
        again = dict(lp, title="The Reissue", date="2016", tracks=["Deck the Halls", "Two", "Three"])
        both = ["lp", "again"]
        with mock.patch.dict(GROUPS, lp=lp, again=again), mock.patch.dict(ISRCS, A=both, B=both, C=both):
            self.mb.run = [a, b, c]
            album = self.mb.group("lp")
            self.mb.editions(album)
            self.assertIsNone(self.mb.look_back(album, c))

    def test_skipping_around_on_a_record_keeps_it(self):
        # Another record has the songs before and after the skip right behind each other.
        names = [f"Song {n}" for n in "ABCDEFGHIJ"]
        songs = [song(name, "Singer", isrc=name) for name in names]
        lp = dict(title="The LP", artist="Singer", date="1960", types=("Album", []), tracks=names)
        best = dict(title="The Best", artist="Singer", date="1995", types=("Album", ["Compilation"]), tracks=["Song C", "Song I"])
        codes = {name: ["lp", "best"] if name in best["tracks"] else ["lp"] for name in names}
        for quiet, shown in ((5, "The LP"), (90, "The Best")):  # in 90 seconds there was time to put on the other one
            self.setUp()
            with mock.patch.dict(GROUPS, lp=lp, best=best), mock.patch.dict(ISRCS, codes):
                current = previous = None
                for i in (0, 1, 2, 8):
                    current, previous = self.mb.resolve(songs[i], current, previous, quiet=quiet if i == 8 else 5), songs[i]
            self.assertEqual(current.title, shown, quiet)

    def test_another_recording_of_the_song_before_still_counts(self):
        # Shazam named a live take of track 2 that is not on the record; track 3 still finds the album by
        # looking for "Winter Wonderland" by title on the albums that hold track 3.
        live = song("Winter Wonderland (Live At Pasadena Civic Auditorium 1951)", "Louis Armstrong and His All Stars",
                    isrc="USMC15185043")
        love = song("I've Got My Love To Keep Me Warm", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612020")
        album = self.mb.resolve(love, None, live)
        self.assertEqual((album.title, album.reason), ("Louis Wishes You a Cool Yule", "album order"))

    def test_the_same_duet_on_its_own_album(self):
        gee = song("Gee, Baby, Ain't I Good to You", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612010")
        again = self.mb.resolve(gee)
        self.assertEqual((again.title, again.reason), ("Ella and Louis Again", "original album"))
        love = song("I've Got My Love To Keep Me Warm", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612020")
        self.assertIs(self.mb.resolve(love, again, gee), again)
        # Heard on its own, the duet goes to its original album, not the 2022 compilation.
        self.assertEqual(MusicBrainz("http://mirror.invalid/ws/2", urlopen=self.fake).resolve(love).title,
                         "Ella and Louis Again")

    def test_a_skipped_track_still_counts_but_far_apart_does_not(self):
        first = song("Don't Be That Way", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612001")
        love = song("I've Got My Love To Keep Me Warm", "Ella Fitzgerald & Louis Armstrong", isrc="USPR35612020")
        self.assertEqual(self.mb.resolve(love, None, first).reason, "album order")  # track 2 skipped
        # Winter Wonderland then Cool Yule: both on the two compilations, but never in that order.
        cool = song("Cool Yule", "Louis Armstrong", isrc="USMC15385420")
        winter = song("Winter Wonderland (Single Version)", "Louis Armstrong", isrc="USMC15283440")
        self.assertIsNone(self.mb.by_order(cool, winter))

    def test_playlist_neighbors_are_not_an_album(self):
        # Neighbors on a various-artists compilation, too: those records fall back to the other checks.
        christmasland = song("Christmasland", "Tony Bennett", isrc="USSM16801013")
        album = self.mb.resolve(song("It's the Most Wonderful Time of the Year", "Andy Williams"), None,
                                christmasland)
        self.assertEqual((album.title, album.reason), ("The Andy Williams Christmas Album", "original album"))

    def test_display_passes_the_song_heard_before(self):
        now = [0.0]
        tune = Tuneshine("http://tuneshine.invalid", lambda **e: None, clock=lambda: now[0])
        a, b, c = song("A", "X"), song("B", "X"), song("C", "X")
        self.assertIsNone(tune.previous(a))
        now[0] += 60
        self.assertIsNone(tune.previous(a))  # the same song again has no "before"
        now[0] += 120
        self.assertIs(tune.previous(b), a)
        now[0] += 60
        self.assertIs(tune.previous(b), a)
        now[0] += 21 * 60  # a long break: the record was changed or the music stopped
        self.assertIsNone(tune.previous(c))

    def singer(self, albums):
        """Albums by one singer, with each song's title as its code: a way to play them."""
        now = [0.0]
        self.mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=self.fake, clock=lambda: now[0])
        covers = Display(lambda **e: None, self.mb, clock=lambda: now[0])
        codes = {t: [g for g in albums if t in albums[g]] for g in albums for t in albums[g]}
        for patch in (mock.patch.dict(GROUPS, {g: dict(title=g, artist="Singer", date=f"19{60 + n}", types=("Album", ["Compilation"]), tracks=t)
                                               for n, (g, t) in enumerate(albums.items())}), mock.patch.dict(ISRCS, codes)):
            patch.start()
            self.addCleanup(patch.stop)

        def play(title, pause=5, answers=2):
            now[0] += pause
            for _ in range(answers):
                now[0] += 60
                covers.apply(song(title, "Singer", isrc=title, artwork="https://shazam.invalid/x.jpg"))
            return covers.album and covers.album.title
        return play

    def test_a_record_after_a_long_break_does_not_show_the_last_one(self):
        # Looking back still saw the songs from before the break, so the first song of the next record got the old cover.
        for count in (3, 5):
            play = self.singer({"Old": ["A", "B", "C", "D", "E", "F"], "New": ["U", "V", "W"]})
            self.assertEqual([play(t) for t in "ABCDE"[:count]], ["Old"] * count)
            self.assertEqual([play("U", 2400), play("V")], ["New"] * 2)

    def test_more_albums_than_are_remembered(self):
        # The album of a song heard long ago had made room for others: a KeyError, so its cover never came up again.
        play = self.singer({"Old": ["A", "B"]})
        self.assertEqual(play("A"), "Old")
        self.mb.groups.clear()
        self.assertEqual(play("A", 3600), "Old")

    def test_a_title_twice_counts_where_the_next_song_follows(self):
        self.singer({"One": ["A", "X", "Y", "Z", "A", "B"], "Two": ["X", "A", "B"]})
        self.assertEqual(self.mb.by_order(song("B", "Singer", "B"), song("A", "Singer", "A")).title, "Two")

    def test_musicbrainz_changed_since_the_pair_was_looked_up(self):
        self.singer({"One": ["A", "B"], "Two": ["A", "B"]})
        self.mb.by_order(song("B", "Singer", "B"), song("A", "Singer", "A"))
        self.mb.known.clear()
        with mock.patch.dict(ISRCS, A=["Two"], B=["Two"]):  # the other one was merged into it; this was a KeyError
            self.assertEqual(self.mb.by_order(song("B", "Singer", "B"), song("A", "Singer", "A")).title, "Two")

    def test_the_album_is_right_while_the_cover_archive_is_down(self):
        cool, down = song("Christmasland", "Tony Bennett", isrc="USSM16801013", artwork="https://shazam.invalid/x.jpg"), []

        def fetch(request, timeout):
            if down and "coverartarchive" in request.full_url:
                raise down[0]
            return self.fake(request, timeout)
        # Only "not found" says that there is no cover: a busy answer (503) left the album without one for six hours.
        for error in (urllib.error.URLError("down"), urllib.error.HTTPError("x", 503, "busy", {}, None)):
            self.setUp()
            self.mb.urlopen, down[:] = fetch, [error]
            album = self.mb.resolve(cool)
            self.assertEqual((album.title, album.art), ("Snowfall: The Tony Bennett Christmas Album", None))
            down.clear()
            self.assertEqual(self.mb.resolve(cool, album).art, "https://ia.invalid/snow-front-250.jpg")

    def test_titles_all_in_brackets(self):
        # They were all the same empty name, so "(Intro)" was also "[silence]".
        self.assertFalse(titles("(Intro)") & titles("[silence]"))
        self.assertEqual(titles("[Untitled]"), titles("Untitled"))

    def test_unknown_song_is_none_and_remembered(self):
        self.assertIsNone(self.mb.resolve(song("Drive Drive Drive", "Shoko Mizuno")))
        calls = len(self.fake.paths)
        self.assertIsNone(self.mb.resolve(song("Drive Drive Drive", "Shoko Mizuno")))
        self.assertEqual(len(self.fake.paths), calls)

    def test_missing_cover_art_is_none(self):
        self.mb.songs[(("isrc", "X"), "")] = ("eve", "original album")
        self.mb.group("eve")
        album = self.mb.resolve(song("Christmasland", "Tony Bennett", isrc="X"))
        self.assertFalse(album.art)
        self.assertIsNone(self.mb.art(album, song("Christmasland", "Tony Bennett")))

    def test_shazams_cover_serves_the_whole_album_when_it_names_that_album(self):
        """Seen live: the Cover Art Archive took 6-10 s to answer."""
        self.mb.songs[(("isrc", "X"), "eve")] = ("eve", "original album")
        title = self.mb.group("eve").title
        self.mb.songs[(("isrc", "X"), norm(title))] = self.mb.songs[(("isrc", "Y"), "")] = ("eve", "original album")
        calls = [p for p in self.fake.paths if "coverart" in p]
        named = song("Christmasland", "Tony Bennett", isrc="X", album=title, artwork="https://art.invalid/s.jpg")
        self.assertEqual(self.mb.resolve(named).art, "https://art.invalid/s.jpg")
        other = song("Another", "Tony Bennett & Guest", isrc="Y", artwork="https://art.invalid/other.jpg")
        self.assertEqual(self.mb.resolve(other).art, "https://art.invalid/s.jpg")
        self.assertEqual([p for p in self.fake.paths if "coverart" in p], calls)

    def test_public_service_is_paced_and_identified(self):
        now = [0.0]
        waits = []
        mb = MusicBrainz(contact="owner@example.invalid", urlopen=self.fake, clock=lambda: now[0],
                         sleep=lambda s: (waits.append(s), now.__setitem__(0, now[0] + s)))
        self.assertIn("owner@example.invalid", mb.agent)
        self.assertEqual(mb.interval, 1.0)
        mb.resolve(song("Christmasland", "Tony Bennett", isrc="USSM16801013"))
        self.assertTrue(waits and all(abs(w - 1.0) < 1e-9 for w in waits))
        self.assertEqual(MusicBrainz("http://mirror.invalid/ws/2").interval, 0.0)

    def test_titles_of_a_medley(self):
        self.assertEqual(titles("I Love the Winter Weather / I've Got My Love to Keep Me Warm"),
                         {"ilovethewinterweatherivegotmylovetokeepmewarm", "ilovethewinterweather",
                          "ivegotmylovetokeepmewarm"})
        self.assertEqual(titles("AC/DC"), {"acdc"})
        # Yessongs, as different editions print it.
        for parts in ("a. The Solid Time of Change / b. Total Mass Retain", "I. The Solid Time of Change / II. Total Mass Retain",
                      "a. The Solid Time of Change b. Total Mass Retain", "The Solid Time of Change / Total Mass Retain"):
            self.assertIn("closetotheedge", titles("Close to the Edge: " + parts))
        self.assertIn("closetotheedge", titles("Close to the Edge (A. The Solid Time of Change / B. Total Mass Retain)"))
        self.assertNotIn("symphonyno5", titles("Symphony no. 5: I. Allegro con brio"))

    def test_a_track_with_all_parts_of_a_song(self):
        # Seen live: track 9 of Ella & Louis Christmas went to another album.
        shazam = titles("Baby, It's Cold Outside (Live At Pasadena Civic Auditorium 1951)")
        for printed in ("Baby, It\u2019s Cold Outside, Pts. 1 & 2 (live)", "Baby, It's Cold Outside (Parts 1 and 2)", "Baby It's Cold Outside, Pt. I-II"):
            self.assertTrue(shazam & titles(printed), printed)
        for printed in ("Baby, It's Cold Outside, Pt. 2", "Baby, It's Cold Outside, Part 1"):
            self.assertFalse(alike(shazam, titles(printed)), printed)
        self.assertEqual((titles("Parts 1 & 2"), titles("Spare Parts")), ({"parts1and2"}, {"spareparts"}))

    def test_norm(self):
        self.assertEqual(norm("It\u2019s the Most Wonderful Time (Remastered) [Live]"), "its the most wonderful time")
        self.assertEqual(norm("Baby, It\u2019s Cold Outside"), norm("Baby It's Cold Outside (Single Version)"))
        self.assertEqual(norm("\u2019Zat You, Santa Claus?"), norm("Zat You Santa Claus"))


class SeveralArtists(unittest.TestCase):
    """Seen live: Phil Spector's A Christmas Gift for You showed each artist's own compilation."""
    SONGS = [("White Christmas", "Darlene Love"), ("Frosty the Snowman", "The Ronettes"),
             ("The Bells of St. Mary", "Bob B. Soxx & The Blue Jeans"), ("Santa Claus Is Coming to Town", "The Crystals")]

    def setUp(self):
        tracks = [title for title, _ in self.SONGS]
        record = dict(artist="Various Artists", types=("Album", ["Compilation"]), tracks=tracks)
        groups = {"spector": dict(record, title="A Christmas Gift for You", date="1963-11-22"),
                  "reissue": dict(record, title="A Christmas Tale", date="2017")}
        # Hits: each is on other collections too, so the song alone says little (FEW).
        others = {f"{title} {n}": dict(record, title=f"Hits {n}", date="1999", tracks=[title]) for title in tracks for n in (1, 2)}
        for patch in (mock.patch.dict(GROUPS, groups | others), mock.patch.dict(SEARCH, {
                (title.lower(), artist): ["reissue", "spector", f"{title} 1", f"{title} 2"] for title, artist in self.SONGS})):
            patch.start()
            self.addCleanup(patch.stop)
        self.fake = FakeMusicBrainz()
        self.mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=self.fake)

    def play(self, *order):
        """The album chosen for each song, asked twice as while a song plays on."""
        current = previous = None
        chosen = []
        for i in order:
            match = song(*self.SONGS[i])
            for _ in range(2):
                current = self.mb.resolve(match, current, previous)
            chosen.append(current.title if current else None)
            previous = match
        return chosen

    def test_three_songs_in_order_find_the_record_and_it_stays(self):
        self.assertEqual(self.play(0, 1, 2, 3), [None, None] + ["A Christmas Gift for You"] * 2)

    def test_a_song_on_hardly_any_other_album_is_enough(self):
        # A film score, a label's own record: 1,000 random albums. The first one, not its reissue.
        with mock.patch.dict(SEARCH, {(title.lower(), artist): ["reissue", "spector"] for title, artist in self.SONGS}):
            self.assertEqual(self.play(0, 2, 1), ["A Christmas Gift for You"] * 3)

    def test_four_songs_in_order_with_some_missed_find_the_record(self):
        songs = [song for pair in zip(self.SONGS, [(f"Missed {i}", "Someone") for i in range(4)]) for song in pair]
        with mock.patch.dict(GROUPS, {g: GROUPS[g] | dict(tracks=[title for title, _ in songs]) for g in ("spector", "reissue")}):
            self.assertEqual(self.play(0, 1, 2, 3), [None] * 3 + ["A Christmas Gift for You"])

    def test_an_edition_with_its_own_track_order_counts(self):
        # Judgment Night's LP runs in another order than its CD.
        tracks = GROUPS["spector"]["tracks"]
        with mock.patch.dict(GROUPS, spector=GROUPS["spector"] | dict(editions=[tracks, tracks[::-1]])):
            self.assertEqual(self.play(3, 2, 1, 0), [None, None] + ["A Christmas Gift for You"] * 2)

    def test_one_song_that_does_not_match_does_not_lose_the_record(self):
        tracks = GROUPS["spector"]["tracks"]
        odd = tracks[:3] + ["Marshmallow World", "Parade of the Wooden Soldiers", "Here Comes Santa Claus"]
        songs = self.SONGS[:3] + [("Some Other Name", "Darlene Love"), ("Parade of the Wooden Soldiers", "The Crystals"),
                                  ("Here Comes Santa Claus", "Bob B. Soxx & The Blue Jeans")]
        with mock.patch.dict(GROUPS, spector=GROUPS["spector"] | dict(tracks=odd)), mock.patch.object(self, "SONGS", songs):
            self.assertEqual([bool(a) for a in self.play(0, 1, 2, 3, 4, 5)], [False, False, True, False, True, True])

    def test_a_leading_article_does_not_count(self):
        # Seen live: the record was lost at this song.
        self.assertEqual(titles("A Marshmallow World"), titles("(It\u2019s a) Marshmallow World"))
        self.assertEqual((titles("The The"), titles("A"), titles("Theme")), ({"the"}, {"a"}, {"theme"}))

    def test_a_collection_with_its_own_recordings_and_credits(self):
        # Seen live: the first US NOW has radio edits, and Janet Jackson as "Janet"; Shazam names the originals.
        songs = [("Together Again", "Janet Jackson", "JANET"), ("As Long as You Love Me", "Backstreet Boys", "BSB"),
                 ("The Way", "Fastball", None)]
        now = dict(title="NOW", artist="Various Artists", types=("Album", ["Compilation"]), date="1998-10-27",
                   tracks=[title for title, _, _ in songs])
        with mock.patch.dict(GROUPS, now=now), mock.patch.dict(ISRCS, JANET=["eve"], BSB=["eve"]), \
                mock.patch.dict(COLLECTIONS, {("together again", "artist-JANET"): ["now"], ("the way", "Fastball"): ["now"],
                                              ("as long as you love me", "artist-BSB"): ["now"]}):
            previous = None
            for title, artist, isrc in songs:
                match = song(title, artist, isrc=isrc)
                album = self.mb.resolve(match, None, previous)
                previous = match
            self.assertEqual((album.title, album.reason), ("NOW", "album order"))

    def test_much_collected_songs(self):
        # The songs are on ten more collections, in another order.
        tracks = GROUPS["spector"]["tracks"]
        more = {f"hits{i}": dict(GROUPS["spector"], title=f"Hits {i}", date="2001", tracks=tracks[::-1]) for i in range(10)}
        both = {k: v + list(more) for k, v in SEARCH.items() if "spector" in v}
        with mock.patch.dict(GROUPS, more), mock.patch.dict(SEARCH, both):
            self.assertEqual(self.play(0, 1, 2, 3), [None] * 2 + ["A Christmas Gift for You"] * 2)

    def test_a_song_with_too_many_recordings_to_list_does_not_rule_the_record_out(self):
        # Seen live: NOW's "Never Ever" was the 88th of 130 recordings.
        with mock.patch.dict(SEARCH, {("frosty the snowman", "The Ronettes"): []}):
            self.assertIsNone(self.play(0, 1, 2)[-1])
            self.mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=self.fake)
            with mock.patch.dict(COUNTS, {"frosty the snowman": 130}):
                self.assertEqual(self.play(0, 1, 2)[-1], "A Christmas Gift for You")

    def test_spaces_do_not_count(self):
        self.assertEqual(titles("MMMBop"), titles("Mmm Bop"))

    def test_the_album_shazam_names_decides_between_two_that_fit(self):
        # Two Nat King Cole records have the same songs in the same order; the collection showed.
        songs = [f"Carol {n}" for n in "ABCDE"]
        both = dict(artist="Nat King Cole", types=("Album", ["Compilation"]))
        named = dict(both, title="The Christmas Song", date="1999", tracks=["Opener", "Other", *songs])
        other = dict(both, title="Christmas With Nat", date="1988", tracks=["Opener", *songs])

        def play(album):
            self.setUp()
            shown, current, previous = [], None, None
            for title in songs:
                heard = song(title, "Nat King Cole", isrc=title, album=album)
                current, previous = self.mb.resolve(heard, current, previous, 5), heard
                shown.append(current and current.title)
            return shown
        with mock.patch.dict(GROUPS, named=named, other=other), mock.patch.dict(ISRCS, {title: ["named", "other"] for title in songs}):
            self.assertEqual(play(None)[1:], ["Christmas With Nat"] * 4)
            self.assertEqual(play("Something Else")[1:], ["Christmas With Nat"] * 4)
            self.assertEqual(play("The Christmas Song (Expanded Edition)")[2:], ["The Christmas Song"] * 3)

    def test_every_recording_and_every_page_of_its_releases_is_read(self):
        # "The Christmas Song" by Nat King Cole: 7 recordings in no order, one of them on 153 releases. With five recordings and
        # one page, the 1960 album was missing at times, and another record's cover showed.
        def get(path, **query):
            if path.startswith("isrc/"):
                return {"recordings": [{"id": f"r{n}"} for n in range(7)]}
            if query["recording"] != "r6":
                return {"release-count": 0, "releases": []}
            page = query.get("offset", 0) // 100
            return {"release-count": 153, "releases": [{"date": "1960", "release-group": {
                "id": f"album{page}", "title": "x", "primary-type": "Album", "first-release-date": "1960"}}]}
        with mock.patch.object(self.mb, "get", side_effect=get):
            self.assertEqual(sorted(self.mb.albums_with(song("The Christmas Song", "Nat King Cole", "X"))), ["album0", "album1"])

    def test_a_song_playing_on_is_not_looked_up_again(self):
        self.play(1, 0, 2)
        calls = len(self.fake.paths)
        self.mb.resolve(song(*self.SONGS[2]), None, song(*self.SONGS[0]))
        self.assertEqual(len(self.fake.paths), calls)

    def test_songs_out_of_order_or_with_one_skipped_do_not(self):
        self.assertEqual(self.play(1, 0, 2), [None] * 3)
        self.assertEqual(self.play(0, 1, 3), [None] * 3)


class Busy(unittest.TestCase):
    """The public service turns lookups away when it is busy."""

    def lookup(self, base, failures):
        self.pauses, left = [], list(failures)

        def opener(request, timeout):
            if left:
                raise left.pop(0)
            return Response(b'{"ok": true}')
        clock = iter(range(0, 1000, 10))
        mb = MusicBrainz(base, urlopen=opener, clock=lambda: next(clock), sleep=self.pauses.append)
        return mb, lambda: mb.get("isrc/X")

    def error(self, code):
        return urllib.error.HTTPError("http://mb.invalid", code, "x", {}, None)

    def test_busy_answers_are_retried_further_and_further_apart(self):
        _, get = self.lookup(albums.PUBLIC, [self.error(503), urllib.error.URLError("eof"), TimeoutError()])
        self.assertEqual((get(), self.pauses), ({"ok": True}, [1, 2, 4]))

    def test_gives_up_after_three_more_tries(self):
        _, get = self.lookup(albums.PUBLIC, [self.error(503)] * 5)
        self.assertRaises(urllib.error.HTTPError, get)
        self.assertEqual(self.pauses, [1, 2, 4])

    def test_no_more_tries_once_nobody_waits(self):
        mb, _ = self.lookup(albums.PUBLIC, [self.error(503)] * 5)
        self.assertRaises(OSError, mb.aside(lambda: len(self.pauses) < 2).get, "isrc/X")
        self.assertEqual(self.pauses, [1, 2])

    def test_the_other_names_of_artists_are_not_read(self):
        sent = {"a": [{"aliases": [{"name": 'Say "x]" \\'}, {"name": "\u30af", "begin": None}], "title": 'The "aliases":[1] and'}, {"aliases": []}]}
        mb = MusicBrainz("http://mirror.invalid/ws/2", urlopen=lambda *a, **k: Response(json.dumps(sent, separators=(",", ":")).encode()))
        self.assertEqual(mb.get("x"), {"a": [{"aliases": [], "title": sent["a"][0]["title"]}, {"aliases": []}]})

    def test_an_answer_cut_short_is_retried_too(self):
        _, get = self.lookup(albums.PUBLIC, [http.client.IncompleteRead(b"{")])
        self.assertEqual((get(), self.pauses), ({"ok": True}, [1]))

    def test_no_retry_for_a_refusal_a_mirror_or_at_shutdown(self):
        _, get = self.lookup(albums.PUBLIC, [self.error(400)] * 5)
        self.assertRaises(urllib.error.HTTPError, get)
        _, get = self.lookup("http://mirror.invalid/ws/2", [urllib.error.URLError("down")] * 5)
        self.assertRaises(urllib.error.URLError, get)
        mb, get = self.lookup(albums.PUBLIC, [])
        mb.stopped = True
        self.assertRaises(OSError, get)
        self.assertEqual(self.pauses, [])


class CoverDevice:
    def __init__(self):
        self.posts = []

    def __call__(self, request, timeout):
        if request.get_method() == "POST":
            self.posts.append(json.loads(request.data))
        return io.BytesIO(json.dumps({"localMetadata": {"itemId": "groovesignal:x"}}).encode())


class Covers(unittest.TestCase):
    def test_record_keeps_its_cover_through_shazam_detours(self):
        device = CoverDevice()
        events = []
        tuneshine = Tuneshine("http://192.0.2.9", lambda **e: events.append(e), urlopen=device,
                              albums=MusicBrainz("http://mirror.invalid/ws/2", urlopen=FakeMusicBrainz()))
        tuneshine.apply(song("Christmasland", "Tony Bennett", isrc="USSM16801013", album="Christmas Eve",
                             artwork="https://shazam.invalid/christmas-eve.jpg"))
        tuneshine.apply(song("The Christmas Song", "Tony Bennett", isrc="USSM19913232",
                             album="The Christmas Album (20 Great Christmas Favorites)",
                             artwork="https://shazam.invalid/compilation.jpg"))
        tuneshine.apply(song("Drive Drive Drive", "Shoko Mizuno", album="Drive", artwork="https://shazam.invalid/d.jpg"))
        first, second, third = device.posts
        self.assertEqual((first["imageUrl"], first["albumName"]),
                         ("https://ia.invalid/snow-front-250.jpg", "Snowfall: The Tony Bennett Christmas Album"))
        self.assertEqual((second["imageUrl"], second["albumName"], second["trackName"]),
                         (first["imageUrl"], first["albumName"], "The Christmas Song"))
        # MusicBrainz does not know it: Shazam's album and art, as before.
        self.assertEqual((third["imageUrl"], third["albumName"]), ("https://shazam.invalid/d.jpg", "Drive"))
        albums = [e for e in events if e["event"] == "album"]
        self.assertEqual([(e["outcome"], e["art"]) for e in albums], [("original album", "coverartarchive")])
        self.assertEqual([e["outcome"] for e in events if e["event"] == "display"], ["cover", "track", "cover"])

    def test_someones_own_picture(self):
        # Only the receiver has it: a Tuneshine that cannot load it there gets Shazam's, and so does the history.
        shazam, album = "https://shazam.invalid/1.jpg", Album("group", "Songbook", "Ella", art="own:12345678", saved=True, local_cover=True)
        for receiver, address in (("http://192.0.2.1:8080", "http://192.0.2.1:8080/api/albums/group/cover?v=own"), (None, shazam)):
            device, events = CoverDevice(), []
            library = MusicBrainz("http://mirror.invalid/ws/2")
            library.resolve = lambda *a, **k: album
            covers = Tuneshine("http://192.0.2.9", lambda **e: events.append(e), urlopen=device, albums=library, receiver=receiver)
            covers.apply(song("One", "Ella", album="Hits", artwork=shazam))
            self.assertEqual((len(device.posts), device.posts[0]["imageUrl"].startswith(address)), (1, True))
            shown = [e for e in events if e["event"] == "display"][0]
            self.assertEqual((shown["cover"], shown["saved_cover"][:33]), (shazam, "/api/albums/group/cover?v=own" + shown["saved_cover"][29:33]))

    def test_an_album_without_a_cover_keeps_the_first_one(self):
        # Seen live: the cover changed with each singer, and the timeline showed another one than the now-playing page.
        events = []
        library = MusicBrainz("http://mirror.invalid/ws/2")
        album, other = (Album(g, g.title(), "Ella Fitzgerald & Louis Armstrong", art=art) for g, art in (("bare", ""), ("other", "https://ia.invalid/o.jpg")))
        covers = Tuneshine("", lambda **e: events.append(e), albums=library)
        for n, (singer, found) in enumerate((("Louis Armstrong", album), ("Ella Fitzgerald", album), ("Louis Armstrong", album),
                                             ("Ella Fitzgerald", other), ("Louis Armstrong", album))):
            library.resolve = lambda *a, **k: found
            covers.apply(song(f"Song {n}", singer, album=f"Hits {n}", artwork=f"https://shazam.invalid/{n}.jpg"))
        shown = [(e["outcome"], e["cover"]) for e in events if e["event"] == "display"]
        self.assertEqual(shown, [("cover", "https://shazam.invalid/0.jpg")] + [("track", "https://shazam.invalid/0.jpg")] * 2
                         + [("cover", "https://ia.invalid/o.jpg"), ("cover", "https://shazam.invalid/4.jpg")])

    def test_the_right_cover_comes_with_the_next_song_once_the_archive_answers(self):
        events, down, fake = [], [True], FakeMusicBrainz()

        def fetch(request, timeout):
            if down[0] and "coverartarchive" in request.full_url:
                raise urllib.error.HTTPError("x", 503, "busy", {}, None)
            return fake(request, timeout)
        covers = Tuneshine("", lambda **e: events.append(e), albums=MusicBrainz("http://mirror.invalid/ws/2", urlopen=fetch))
        for title, isrc in (("Christmasland", "USSM16801013"), ("Christmasland", "USSM16801013"),
                            ("The Christmas Song", "USSM19913232"), ("The Christmas Song", "USSM19913232")):
            covers.apply(song(title, "Tony Bennett", isrc=isrc, album="Hits", artwork="https://shazam.invalid/hits.jpg"))
            down[0] = False
        self.assertEqual([(e["outcome"], e["cover"]) for e in events if e["event"] == "display"],
                         [("cover", "https://shazam.invalid/hits.jpg"), ("kept", "https://shazam.invalid/hits.jpg"),
                          ("cover", "https://ia.invalid/snow-front-250.jpg"), ("kept", "https://ia.invalid/snow-front-250.jpg")])

    def test_a_borrowed_cover_does_not_change_a_few_seconds_into_a_song(self):
        events = []
        covers = Tuneshine("", lambda **e: events.append(e), albums=MusicBrainz("http://mirror.invalid/ws/2"))
        album = Album("snow", "Snowfall", "Tony Bennett")
        songs = [song(f"Song {n}", "Tony Bennett", album="Hits", artwork="https://shazam.invalid/hits.jpg") for n in range(3)]
        covers.show(songs[0], album)
        covers.show(songs[1], waiting=True)  # its lookup takes long, and meanwhile the archive answers again
        album.art = "https://ia.invalid/snow.jpg"
        covers.show(songs[1], album)
        covers.show(songs[2], album)
        self.assertEqual([e["cover"][8:10] for e in events if e["event"] == "display"], ["sh", "sh", "sh", "ia"])

    def test_musicbrainz_failure_falls_back_to_shazam(self):
        def down(request, timeout):
            raise urllib.error.URLError("unreachable")

        device = CoverDevice()
        events = []
        tuneshine = Tuneshine("http://192.0.2.9", lambda **e: events.append(e), urlopen=device,
                              albums=MusicBrainz("http://mirror.invalid/ws/2", urlopen=down))
        tuneshine.apply(song("Snowfall", "Tony Bennett", isrc="Y", album="Snowfall", artwork="https://shazam.invalid/s.jpg"))
        self.assertEqual(device.posts[0]["imageUrl"], "https://shazam.invalid/s.jpg")
        self.assertEqual([e["outcome"] for e in events], ["error", "cover"])


if __name__ == "__main__":
    unittest.main()
