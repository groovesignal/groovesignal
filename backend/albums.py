"""Album resolution with MusicBrainz, so the cover shows the album a song came from.

Shazam often files a song under a compilation or a reissue. Three checks correct that:
1. Album order: if the previous song and this one sit in that order (at most three tracks apart) on an album
   credited to an artist of both songs, compilations included, that album is the record playing. Albums come
   from this song's recording, and the previous song is matched by title, whichever recording Shazam named. Two songs in a row from a playlist almost never
   do. When several albums hold the pair, the album showing wins, then a single original album; otherwise the
   next song decides among them.
2. If the song is on the album already showing (its MusicBrainz tracklist), that album stays.
3. Otherwise the song's original album is chosen: the earliest album release group credited to the artist
   themselves, with no secondary type (compilation, live, soundtrack and so on), on which the song was on the
   first edition (a bonus track on a later reissue does not count). Bootleg releases never count. The album
   Shazam names joins the choice when MusicBrainz has it as such an album with the song on any edition (edition
   notes such as "(Expanded Edition)" ignored), so a true original reissued with the song as a bonus beats a
   later collection that MusicBrainz lists as a plain album.
   After a pause, a collection that begins with the song goes before an album that has it further on.
Covers come from the Cover Art Archive. Works with the public MusicBrainz service (keep the default
one-request-per-second pace and send a contact) or a private mirror.
"""
import http.client
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

from . import AGENT, fetch

PUBLIC = "https://musicbrainz.org/ws/2"
DISCOGS = "d15c0650-0000-4000-8000-"  # what the id of an album from Discogs begins with (discogs.py), which MusicBrainz knows nothing of
MAX_GROUPS = 25  # release groups checked per song, to bound lookups on public MusicBrainz
RETRIES = 3  # more tries for a lookup the public service turned away, after 1, 2 and 4 seconds
MAX_KNOWN = 300  # release groups remembered per song for the album-order check
MAX_RECORDINGS = 10  # of one code; MusicBrainz gives them in no order, so with fewer the best known one was left out at times
FEW = 3  # a song on no more albums than this is no hit that collections share by accident
MAX_ORDER = 8  # tracklists read for one album-order check on public MusicBrainz (one request a second)
MAX_ORDER_MIRROR = 60  # the same on a private mirror, where lookups are free
REACH = 3  # the previous song may be up to this many tracks before this one (a skipped track or two)
RESUMES = 12 * 3600  # seconds a record may rest and still go on where it stopped: after dinner, or the next morning
STRAY = 180  # seconds since the album playing was last heard, within which other answers in between count as strays (lookups included)
SWAP = 35  # seconds from when a song was last heard (checked every 30) to the next one's start: too short to change records
PROVED = "album order", "saved album"  # the reasons that say which record plays, not only where a song is from


def album_id(number):
    """The id an album gets that is saved from a release on Discogs."""
    return f"{DISCOGS}{number:012d}"


def norm(text):
    """Comparable form of a title or name: no bracketed qualifiers, no punctuation, no accents, case folded. Releases of
    one album spell titles differently ("Baby, It's Cold Outside" and "Baby It\u2019s Cold Outside"), and Shazam's "The
    First Noel" is MusicBrainz's "The First No\u00ebl"."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))
    text = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", text) or text  # "(Intro)" and "[Untitled]" are all there is
    text = re.sub(r"[^\w\s]", "", text.replace("&", " and "))
    return re.sub(r"\s+", " ", text).strip().casefold()


# Every name an artist ever had, in all scripts, comes with each album of a search and is not used: 100 albums for "christmas"
# took 18 MB to read, too much for a receiver allowed 64.
ANSWER = 40_000_000  # bytes MusicBrainz may answer with
ALIASES = re.compile(rb'"aliases":\[[^"\]]*+(?:"(?:[^"\\]|\\.)*+"[^"\]]*+)*+\]')


def title_words(title):
    """The words of a title, those in brackets too: "My Kind of Town (Reprise)" is not "My Kind of Town"."""
    return frozenset(norm(re.sub(r"[()\[\]]", " ", title or "")).split())


# Words that make a track another recording than the one without them, unlike "Remastered 2009" or "At the Sands".
OTHER_TAKE = frozenset("reprise demo instrumental vocal acoustic alternate alternative edit intro outro remix take part".split())


def distance(title, printed):
    """How far apart two titles of a song are: by the words that say which recording it is, by those that may only be about the whole
    album, then by all of them."""
    number = lambda text: frozenset(re.findall(r"\b(?:take|part|pt)\b\W*(\w+)", text.casefold()))  # not the one in "Live at Studio 54"
    apart = title_words(title) ^ title_words(printed)
    return len(apart & OTHER_TAKE) + len(number(title) ^ number(printed)), len(apart & {"live", "mix"}), len(apart)


def credit(entity):
    return "".join(a.get("name", "") + a.get("joinphrase", "") for a in entity.get("artist-credit") or [])


def credited(entity):
    """credit() with the artists' own names after it, for comparing: a record by "Mozart; Karl B\u00f6hm" is by "Wolfgang Amadeus
    Mozart" too, as its tracks say."""
    own = {(a.get("artist") or {}).get("name") or a.get("name") for a in entity.get("artist-credit") or []}
    return ", ".join([credit(entity), *sorted(own - {a.get("name") for a in entity.get("artist-credit") or []})])


def spaced(name):
    """A name with its hyphens as spaces: "Jay-Z" is also "Jay Z"."""
    return re.sub(r"[-\u2010-\u2015\u05be]", " ", name or "")


def same_artist(a, b):
    a, b = norm(spaced(a)), norm(spaced(b))
    return bool(a and b) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


def names(credit_text):
    parts = re.split(r"\s*(?:&|\+|,|;|\s[/\u2022\u00b7]\s|\band\b|\bfeat(?:uring)?\b\.?|\bft\b\.?|\bwith\b|\bx\b|\bvs\b\.?|\bmeets\b)\s*", spaced(credit_text).casefold())
    # "His Orchestra" is no name: Percy Faith's and John Scott Trotter's are two.
    return {norm(n) for n in parts if norm(n) and not re.match(r"(?:his|her|their) ", norm(n))}


def shares_artist(a, b):
    """True when two credits name a common artist ("Louis Armstrong" and "Ella Fitzgerald & Louis Armstrong")."""
    return same_artist(a, b) or bool(names(a) & names(b))


def album_by(credit_text, artist):
    """Whether an album is the artist's own. Classical ones are credited "composer; performers", and any of these will do."""
    return same_artist(credit_text, artist) or ";" in credit_text and shares_artist(credit_text, artist)


# ", Pts. 1 & 2", " (Parts 1 and 2)", ", Pt. I-III": from the first part on, more than one.
PARTS = re.compile(r"[\s,:;(\[-]*\b(?:pts?|parts?)\b\.?\s*(?:1|i|one)\s*(?:&|\+|,|/|-|\u2013|and|to)\s*(?:\d+|[ivx]+|two|three)\s*[)\]]?\s*$", re.I)


# "Close to the Edge: a. The Solid Time of Change / b. Total Mass Retain", with or without the slashes: a work with several of its
# parts. A single one ("Symphony no. 5: I. Allegro") is not the work.
SUITE = re.compile(r"(.+?):\s+(?=.*\s/\s|a\.\s.*\sb\.\s)", re.I)


# The timeline asks for the same titles over and over: 18,678 times for 92 titles, 1.65 s on a small server.
@lru_cache(4096)
def titles(text):
    """The names a track goes by: its whole title and, for a medley, each song in it. Snowfall's "I Love the
    Winter Weather / I've Got My Love to Keep Me Warm" is the "I Love the Winter Weather" Shazam names. A leading
    article does not count, nor do spaces: "A Marshmallow World" is also listed as "Marshmallow World", and "MMMBop"
    as "Mmm Bop". A track with all parts of a song ("Baby, It's Cold Outside, Pts. 1 & 2") is also the song
    without them; a single part is not. A work listed with all its parts goes by its own name too."""
    text = (text or "")[:500]  # SUITE takes minutes for a title of several thousand letters
    parts = [text] + re.split(r"\s+/\s+", text)  # " / " only: "AC/DC" stays whole
    parts += SUITE.findall(parts[0])[:1]
    parts += [whole for whole in (PARTS.sub("", re.sub(r"\s*[(\[][^)\]]*[)\]]\s*$", "", part)) for part in parts) if whole]
    return frozenset(re.sub(r"^(?:an?|the) (?=.)", "", norm(part)).replace(" ", "")
                     for part in parts if norm(part)) or frozenset([""])


@lru_cache(8192)
def alike(names, others):
    """Whether two songs share a name, give or take one letter: Shazam has an "Adeste Fidelis". Short names
    match only exactly, and the parts of a work ("Part 1", "Part II", "Part B") stay apart."""
    part = lambda name: re.sub(r"\D", "", name) + "/" + re.search(r"[ivx]*$", name).group()
    return bool(names & others) or any(
        min(len(a), len(b)) > 7 and abs(len(a) - len(b)) < 2 and part(a) == part(b) and (len(a) != len(b) or a[-1] == b[-1])
        and sum(m.size for m in SequenceMatcher(None, a, b, False).get_matching_blocks()) >= max(len(a), len(b)) - 1
        for a in names for b in others)


def called(song):
    """The names of a song heard: its title's, and those printed for its recording on an album (MusicBrainz.learn)."""
    return titles(song.title) | getattr(song, "also", frozenset())


def nearly_in_order(order, previous, match, reach=REACH):
    """in_order for an album already known to be playing, which allows for a misspelled title."""
    before, after = called(previous), called(match)
    return not alike(before, after) and any(alike(before, a) and alike(after, b)
                                            for i, a in enumerate(order) for b in order[i + 1:i + 1 + reach])


def in_order(order, previous, match, reach=REACH):
    """True when previous comes before match, at most reach tracks earlier, in a running order of tracks."""
    before, after = called(previous), called(match)
    spots = [j for j, names in enumerate(order) if names & after]
    return not before & after and any(0 < j - i <= reach for j in spots
                                      for i, names in enumerate(order) if names & before)


def near(order, last, match):
    """Whether a record goes on about where it stopped: with the last song again, or one at most REACH tracks from it."""
    return any(alike(called(last), names) for names in order) and (
        alike(called(last), called(match)) or nearly_in_order(order, last, match) or nearly_in_order(order, match, last))


def turns(order, last, match):
    """Whether a record goes on with its first song after its last one, or the one before that: started on side
    two and turned over to side one, or played again."""
    return len(order) > REACH and alike(called(match), order[0]) and any(alike(called(last), names) for names in order[-2:])


def live(title):
    return bool(re.search(r"[(\[-].*\blive\b", (title or "").casefold()))


def track_lists(musicbrainz, group_id, **more):
    """An album's releases with their track lists. Playing, saving and the sides all ask this one question, so that the answer kept
    from the first is there for the others: saving failed for hours while the service was busy."""
    return musicbrainz.get("release", **{"release-group": group_id, "inc": "recordings+artist-credits", "limit": 25}, **more) or {}


def length(track):
    """A MusicBrainz track's length in seconds, or None."""
    return round(track["length"] / 1000) if track.get("length") else None


@dataclass
class Album:
    group_id: str
    title: str
    artist: str
    first_release: str = ""
    tracks: frozenset = field(default_factory=frozenset)  # every name of every track (titles())
    order: tuple = ()  # each track's names (titles()) in running order, sides one after another
    editions: tuple = ()  # the order on each edition (CD, vinyl, web), read once the album is known to be playing
    shown: tuple = ()  # the track titles as printed, for each of editions (or for order), for the timeline
    lengths: tuple = ()  # seconds per track, or None, for each of shown
    original: bool | None = False  # an album release group with no secondary type; None: not known (put back after a restart)
    art: str | None = None  # resolved Cover Art Archive URL ("" when the album has no front art)
    art_checked: float = -1e9
    by: str = ""  # the credit with the artists' own names (credited()), for comparing
    reason: str = ""
    saved: bool = False  # saved by the user (saved.py)
    several: bool = False  # saved: most tracks are by other artists than the album's
    listing: list = field(default_factory=list)  # saved: [title, artist, seconds] per track, per edition
    printed: dict = field(default_factory=dict)  # saved: {artist there: [what sleeves call them]}, where that differs
    local_cover: bool = False  # saved: the receiver has its own copy of the cover

    @property
    def orders(self):
        """The running orders known: of each edition, else the one there is."""
        return self.editions or (self.order,)

    def follows(self, previous, match, reach=REACH, check=in_order):
        """Whether an edition has previous before match, at most reach tracks earlier."""
        return any(check(order, previous, match, reach) for order in self.orders)

    def turns(self, last, match):
        return any(turns(order, last, match) for order in self.orders)

    def begins(self, match):
        """Whether an edition begins with this song."""
        return any(order and order[0] & called(match) for order in self.orders)

    def ends(self, match):
        return any(order and order[-1] & called(match) for order in self.orders)


class MusicBrainz:
    def __init__(self, base=PUBLIC, contact="", interval=None, timeout=10, urlopen=urllib.request.urlopen,
                 clock=time.monotonic, sleep=time.sleep, saved=None, cache=None):
        self.saved = saved  # a saved.SavedAlbums, or None
        self.cache = cache  # a cache.Cache, or None
        self.home = (None, None, 0)  # the last album that proved itself by the order of its songs or is saved, its last song, when
        self.sure = None  # the id of the saved album that is certainly playing (staying)
        self.placed = (None, None)  # (id of the saved album the timeline or the user put a song on, that song)
        self.noted = set()  # release groups whose track list went to the history file since the start
        self.pause = interval  # seconds between requests; None: as the service needs
        self.use(base)
        self.agent = f"{AGENT} ( {contact or 'https://github.com/groovesignal/groovesignal'} )"
        self.timeout = timeout
        self.urlopen = urlopen
        self.clock = clock
        self.sleep = sleep
        self.last = -1e9
        self.lock = threading.Lock()
        self.groups = {}  # release group id -> Album (tracks and art filled when it is chosen)
        self.songs = {}  # (song key, Shazam's album) -> (release group id, reason) or None
        self.titles = {}  # release group id -> title, from the release lookups
        self.known = {}  # song key -> {release group id: (first release date, original type)}
        self.durations = {}  # song key -> typical length in seconds of its recordings, or None
        self.stopped = False  # set at shutdown, so a chain of slow lookups ends with the one under way
        self.busy = threading.RLock()  # the display and the recognizer may ask about the same song at once
        self.orders = {}  # (previous song key, song key) -> release group ids holding the pair in order
        self.run = []  # the last five songs heard, for the checks for records by several artists and looking back
        self.settled = (None, None)  # the record looking back found, the last song heard on it (key)
        self.looked = {}  # keys of the songs looked back on -> the release group id that has them all, or None
        self.recordings = {}  # song key -> the ids of the recordings with its ISRC
        self.codes = {}  # release group id -> {recording id: its title as printed there}
        self.artists = {}  # song key -> MusicBrainz artist ids
        self.compiled = {}  # song key -> ({release group id: first date} of the collections holding it, whole list read)
        self.openers = {}  # song key -> {release group id: releases} of the artist's collections it is the first track of
        self.record = (None, None)  # the last record by several artists, the last song heard on it (key)

    def use(self, base):
        """Ask this service from now on."""
        self.base = base.rstrip("/")
        # MusicBrainz asks public clients for at most one request per second; a mirror needs no pause.
        self.interval = (1.0 if self.base.startswith(PUBLIC) else 0.0) if self.pause is None else self.pause

    def aside(self, wanted=lambda: True):
        """One for looking albums up by hand: the same service, pace and stored answers, but nothing it finds has a say in what
        plays now. wanted: false once nobody waits for the answers anymore, which ends its lookups."""
        other = MusicBrainz(self.base, interval=self.pause, clock=self.clock, urlopen=self.urlopen, timeout=self.timeout, cache=self.cache)
        other.ask, other.agent = lambda path, query, **more: self.ask(path, query, wanted, **more), self.agent
        return other

    def get(self, path, fresh=False, **query):
        """One lookup, from the cache when it was asked before; fresh: asked again in any case, for something added since."""
        if DISCOGS in path or DISCOGS in str(query.get("release-group")):
            return {}
        name = f"{path}?{urllib.parse.urlencode(sorted(query.items()))}"
        known, recent = self.cache.answer(name) if self.cache and not fresh else (None, False)
        if recent:
            return known
        try:
            answer = self.ask(path, query, **({"tries": 2} if fresh else {} if known is None else {"tries": 1}))
        except (OSError, ValueError):
            if known is None:
                raise
            return known  # an old answer beats none
        if self.cache:
            self.cache.keep(name, answer)
        return answer

    def ask(self, path, query, wanted=lambda: True, tries=RETRIES + 1):
        """One request. The public service often answers "busy" (503) or drops a connection however slowly it is asked
        (about half the requests), so there each lookup gets RETRIES more tries, further apart; not with an old answer at
        hand: known music took minutes to get its cover while the service was down."""
        for attempt in range(tries):
            if not wanted():
                raise OSError("no longer wanted")
            try:
                return self.fetch(path, query)
            except OSError as error:
                busy = not isinstance(error, urllib.error.HTTPError) or error.code in (429, 502, 503, 504)
                if not self.interval or not busy or self.stopped or attempt == tries - 1:
                    raise
            self.sleep(2 ** attempt)

    def fetch(self, path, query):
        if self.stopped:
            raise OSError("stopping")
        url = f"{self.base}/{path}?{urllib.parse.urlencode(dict(query, fmt='json'))}"
        with self.lock:
            wait = self.last + self.interval - self.clock()
            if wait > 0:
                self.sleep(wait)
            self.last = self.clock()
        request = urllib.request.Request(url, headers={"User-Agent": self.agent, "Accept": "application/json"})
        try:
            with self.urlopen(request, timeout=self.timeout) as response:
                return json.loads(ALIASES.sub(b'"aliases":[]', fetch.read(response, ANSWER, 60)))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
        except http.client.HTTPException as error:  # an answer cut short, which urllib does not count as a network error
            raise OSError(type(error).__name__) from error

    @staticmethod
    def remember(cache, key, value, limit=1000):
        if len(cache) >= limit:
            cache.pop(next(iter(cache)))
        cache[key] = value

    def about(self, group_id):
        return self.get(f"release-group/{group_id}", inc="artist-credits") or {}

    @staticmethod
    def plain(g):
        return g.get("primary-type") == "Album" and not g.get("secondary-types")

    def so_far(self, group_id):
        """What is known of an album without asking: nothing when it was never looked at, or made room for others since."""
        return self.groups.get(group_id) or Album(group_id, "", "")

    def group(self, group_id):
        known = self.groups.get(group_id)
        if known is None or not known.title:  # the album-order check may have stored only a tracklist
            g = self.about(group_id)
            album = Album(group_id, g.get("title", ""), credit(g), g.get("first-release-date") or "", original=self.plain(g),
                          by=credited(g))
            if known is not None:
                album.tracks, album.order, album.editions, album.shown, album.lengths = (
                    known.tracks, known.order, known.editions, known.shown, known.lengths)
            self.remember(self.groups, group_id, album)
        return self.groups[group_id]

    @staticmethod
    def key(match):
        return ("isrc", match.isrc) if match.isrc else ("title", norm(match.title), norm(match.artist))

    def albums_with(self, match):
        """Album release groups holding this song, compilations included: {id: (first date, original, artist
        credit)}. By ISRC, else by title and artist."""
        key = self.key(match)
        with self.busy:
            if key not in self.known:
                self.look_up(match, key)
            return self.known[key]

    def length(self, match):
        """The song's length in seconds: the median of its recordings' lengths (editions differ by a few seconds),
        or None. Comes with the album lookup, so it costs no extra requests; a saved album has its own."""
        with self.busy:
            for album in self.saved.find(match) if self.saved else ():
                # A collection may hold a shorter edit, so it counts only while it plays.
                if (not album.several or self.record[0] == album.group_id) and (seconds := self.saved_length(album, match)):
                    return seconds
            self.albums_with(match)
            return self.durations.get(self.key(match))

    @staticmethod
    def group_of(rel):
        """A release's group when it is an album, else None."""
        rg = rel.get("release-group") or {}
        # Bootlegs are albums in MusicBrainz too ("Bohemian Rhapsody" on a 1991 live bootleg); skip them.
        return rg if rg.get("id") and rg.get("primary-type") in (None, "Album") and rel.get("status") != "Bootleg" else None

    def by_title(self, match, theirs):
        """The recordings with this title, with their releases: [(recording, releases)]. theirs: only releases credited to the artist."""
        artist, found = match.artist.replace('"', ""), []
        if not norm(match.title) or not artist:
            return found
        # Also by the first name in the credit: "Neil Young & Crazy Horse" are "Neil Young with Crazy Horse" there.
        first = re.split(r"\s+(?:&|and|with|feat\.?|ft\.?|x|\+)\s+|\s*[,;/]\s+", artist, flags=re.I)[0].strip()
        who = f'artist:"{artist}"' + (f' OR artist:"{first}"' if first and first != artist else "")
        # The artist is asked for but not required, so theirs come first. A classical track may be credited to its composer
        # while the recording there is by those who play it: then a record credited to the composer counts.
        result = self.get("recording", query=f'+recording:"{self.words(match.title)}" +primarytype:album +status:official ({who})', limit=100) or {}
        for rec in result.get("recordings", []):
            if not titles(rec.get("title")) & titles(match.title):
                continue
            releases = rec.get("releases") or []
            if theirs or not shares_artist(credit(rec), match.artist):
                releases = [r for r in releases if shares_artist(credited(r), match.artist)]
            if theirs:  # a single: not a concert or a collection of many artists with another recording of the song
                releases = [r for r in releases if live(match.title) or "Live" not in ((r.get("release-group") or {}).get("secondary-types") or ())]
            if releases:
                found.append((rec, releases))
        return found

    def meant(self, match):
        """The id of the original album Shazam names, when it has the song in a recording without the song's code. Seen live: "Meat Wave"
        on Easy Walker, whose code MusicBrainz has only on Blue 'n Groovy."""
        if norm(match.album) and self.recordings.get(self.key(match)):  # without recordings, the title was searched already
            for _, releases in self.by_title(match, True):
                for rg in filter(None, map(self.group_of, releases)):
                    if self.plain(rg) and norm(rg.get("title")) == norm(match.album):
                        return rg["id"]
        return None

    def look_up(self, match, key):
        """What albums_with and length need to know of a song."""
        found, recordings, lengths, ids = {}, [], [], []  # recordings: the releases of each
        if match.isrc:
            for rec in (self.get(f"isrc/{match.isrc}", inc="artist-credits") or {}).get("recordings", [])[:MAX_RECORDINGS]:
                ids.append(rec["id"])
                if key not in self.artists:
                    self.remember(self.artists, key, [a["artist"]["id"] for a in rec.get("artist-credit") or []
                                                      if a.get("artist")], limit=200)
                if rec.get("length"):
                    lengths.append(rec["length"] / 1000)
                # Browsing returns up to 100 releases; a recording lookup stops at 25, which left out the
                # record on the turntable for a song reissued many times (Louis Armstrong's "Cool Yule").
                for page in range(3):  # "The Christmas Song" by Nat King Cole is on 153
                    result = self.get("release", recording=rec["id"], inc="release-groups+artist-credits", limit=100,
                                      **({"offset": 100 * page} if page else {})) or {}
                    recordings.append(result.get("releases") or [])
                    if result.get("release-count", 0) <= 100 * (page + 1):
                        break
        # A code may lead only to a single, or to a recording on nothing.
        if not any(self.group_of(rel) for releases in recordings for rel in releases):
            measured = bool(lengths)
            for rec, releases in self.by_title(match, bool(ids)):
                recordings.append(releases)
                if rec.get("length") and not measured:
                    lengths.append(rec["length"] / 1000)
        for releases in recordings:
            for rel in releases:
                rg = self.group_of(rel)
                if rg is None:
                    continue
                first = rg.get("first-release-date") or rel.get("date") or "9999"
                # Original: an album with no secondary type, and this release is a dated first edition (an
                # undated reissue with bonus tracks put "Cool Yule" on a 1958 album it was never on).
                original = not rg.get("secondary-types") and (rel.get("date") or "")[:4] == first[:4]
                self.remember(self.titles, rg["id"], rg.get("title") or "", limit=5000)
                date, was, who = found.get(rg["id"], ("9999", False, ""))
                found[rg["id"]] = (min(date, first), was or original, who or credited(rel))
        found = dict(sorted(found.items(), key=lambda kv: kv[1][0])[:MAX_KNOWN])
        lengths.sort()
        self.remember(self.durations, key, lengths[len(lengths) // 2] if lengths else None, limit=200)
        self.remember(self.recordings, key, ids, limit=200)
        self.remember(self.known, key, found, limit=200)

    def learn(self, match, album):
        """When an album has this song's recording under another title, the song goes by that one too. The ISRC Shazam gives
        names the recording. Seen live: "Baby, It's Cold Outside" is track 9 of Ella & Louis Christmas, with "Pts. 1 & 2"."""
        if album is None or not match.isrc or not album.tracks or called(match) & album.tracks:
            return
        try:
            self.albums_with(match)
            ids = self.recordings.get(self.key(match))
            if ids and album.group_id not in self.codes:
                self.read(album)
        except (OSError, ValueError):
            return  # with the next answer
        self.name(match, album)

    def name(self, match, album):
        """The titles an album prints for this song's recording, from its track lists already read."""
        printed = self.codes.get(album.group_id, {})
        for title in {printed[i] for i in self.recordings.get(self.key(match)) or () if i in printed}:
            if not titles(title) <= called(match):
                match.also.update(titles(title))
                if self.saved:
                    self.saved.call(match.isrc, title)  # for the timeline

    @staticmethod
    def words(title):
        """A title for a search: its own words and apostrophes; only the comparison ignores punctuation."""
        return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title or "").replace("\u2019", "'").replace('"', "").strip()

    def collections(self, match):
        """({release group id: first date} of the collections and soundtracks holding this song in any version, whether
        that is all of them: a much-recorded hit has more recordings than one search returns). They
        often carry a radio edit, a recording of its own, and another credit: on the first US Now That's What I Call
        Music!, Janet Jackson is "Janet", so the artist's id is searched where known."""
        key = self.key(match)
        if key not in self.compiled:
            known = self.albums_with(match)
            found = {g: date for g, (date, original, _) in known.items() if not original}
            whole, opens = True, {}
            words, ids = self.words(match.title), self.artists.get(key)
            artist = match.artist.replace('"', "")
            who = " OR ".join(f"arid:{i}" for i in ids) if ids else f'artist:"{artist}"'
            if words and (ids or artist):
                result = self.get("recording", query=f'recording:"{words}" AND ({who}) AND '
                                  "(secondarytype:compilation OR secondarytype:soundtrack)", limit=100) or {}
                whole = result.get("count", 0) <= 100
                for rec in result.get("recordings", []):
                    for rel in rec.get("releases") or [] if titles(rec.get("title")) & called(match) else []:
                        rg = rel.get("release-group") or {}
                        if rg.get("id") and rg.get("primary-type") == "Album" and rel.get("status") != "Bootleg":
                            found[rg["id"]] = min(found.get(rg["id"], "9999"), rel.get("date") or "9999")
                            if shares_artist(credit(rel), match.artist) and any(
                                    m.get("position") == 1 and m.get("track-offset") == 0 for m in rel.get("media") or []):
                                opens[rg["id"]] = opens.get(rg["id"], 0) + 1
            self.remember(self.openers, key, opens, limit=100)
            self.remember(self.compiled, key, (found, whole), limit=100)
        return self.compiled[key]

    def candidates(self, match):
        """Original album release group ids holding this song (no secondary type), earliest first."""
        return [g for g, (_, original, _) in self.albums_with(match).items() if original][:MAX_GROUPS]

    def named(self, match):
        """The release group of the album Shazam named, if MusicBrainz holds the song on it (any edition), credited to
        the artist."""
        want = norm(match.album or "")
        if not want:
            return None
        for group_id, (_, _, who) in self.albums_with(match).items():
            if norm(self.titles.get(group_id, "")) == want and album_by(who, match.artist):
                return group_id
        return None

    def three(self, album, n=3, check=in_order):
        """Whether an album has the last three songs in order, or the last n."""
        songs = self.run[-n:]
        return len(songs) == n and any(all(check(order, a, b) for a, b in zip(songs, songs[1:])) for order in album.orders)

    def look_back(self, album, match):
        """The one record with the last five songs, or four, or three, right behind each other, when the album chosen for this song
        lacks some of them; else None. Without it, an album found from two or three songs stayed for as long as they
        fitted, while the songs before had been put on another. It is also what finds a record by several
        artists: in shuffled Christmas hits two songs matched some collection 13-20% of the time, three in a row about 2%."""
        group_id, last = self.settled
        if group_id in self.groups and self.run:
            # What the songs settled stays while the record goes on, also when a saved album has the next song.
            earlier = next((song for song in self.run[-3:-1] if self.key(song) == last), None)
            if self.key(self.run[-1]) == last or earlier and self.groups[group_id].follows(earlier, self.run[-1]):
                self.settled = (group_id, self.key(self.run[-1]))
                return self.group(group_id)
        hinted = self.hinted(album, match)
        if hinted is not None:
            self.record = self.settled = (hinted.group_id, self.key(match))
            return hinted
        proved = album is not None and album.reason in PROVED
        for n in (5, 4, 3):
            songs = self.run[-n:]
            if len(songs) < n:
                continue
            if album is not None:
                # A title there may differ by a letter: one edition of Nat King Cole's The Christmas Song has "Deck the Hall".
                if self.three(album, n, nearly_in_order):
                    return None
                # Put on just now: a set that repeats whole records also has the end of the one before it.
                start = next((songs[-k] for k in range(n - 1, 0, -1) if self.three(album, k)))
                if proved and album.begins(start):
                    return None
            # Songs Shazam missed leave gaps: while no album is known by its order, four in order with some between them will do.
            reach = REACH if n == 4 and not proved else 1
            key = (reach, *map(self.key, songs))
            if key not in self.looked:
                found = []
                for song in songs:
                    groups, whole = self.collections(song)
                    found.append((groups | {g: date for g, (date, original, _) in self.albums_with(song).items() if original}, whole))
                # An original album already looked at comes before a set that repeats it; it may hold them on another edition.
                names = called(match)
                known = [g for g, a in list(self.groups.items()) if a.original and names & a.tracks and shares_artist(a.artist, match.artist)]
                chosen = self.holding(known + [g for g in self.shared(found) if g not in known], songs, reach)
                self.remember(self.looked, key, chosen, limit=100)
            if self.looked[key]:
                self.record = self.settled = (self.looked[key], key[-1])
                return self.group(self.looked[key])
        # Else the record before goes on when it explains the last songs better, though it lacks one of them. Seen live:
        # the songs that went to three other albums were the next tracks of the one before.
        best = self.home[0]
        if best is not None and self.explains(best) > max(3, self.explains(album) if album is not None else 0):
            return best
        return None

    def hinted(self, album, match):
        """The album Shazam names for this song, when it has as many of the last songs right behind each other as the album
        chosen, and at least three; else None. Seen live: Nat King Cole's The Christmas Song showed as
        a collection with the same songs in the same order, while Shazam named the right one again and again."""
        if album is None or album.saved or len(self.run) < 3 or norm(album.title) in {norm(song.album or "") for song in self.run}:
            return None
        group_id = self.named(match)
        if group_id is None or group_id == album.group_id or self.saved is not None and self.saved.get(album.group_id) is not None:
            return None  # that one is right, or was saved while it plays: the user knows
        named = self.group(group_id)
        self.editions(named)
        held = lambda a: next((n for n in (5, 4, 3) if self.three(a, n, lambda *pair: nearly_in_order(*pair, 1))), 0)
        return named if held(named) >= max(3, held(album)) else None

    def explains(self, album, songs=None):
        """How many of the last five songs an album has in order, up to and with this one; 0 when it does not have this one."""
        best, run = 0, self.run if songs is None else songs
        for order in album.orders:
            counts = []
            for i, song in enumerate(run):
                on = any(called(song) & names for names in order)
                counts.append(on and 1 + max((counts[j] for j in range(i) if counts[j] and in_order(order, run[j], song)), default=0))
            best = max(best, counts[-1] if counts else 0)
        return best

    def longest(self, hits):
        """The only one of these albums with the last four songs in order, else the last three, or None. Seen live:
        two Ella and Louis Christmas collections share tracks 2 to 4, and only the first song told them apart."""
        for n in (4, 3):
            fit = [g for g in hits if self.three(self.so_far(g), n)]
            if fit:
                return fit[0] if len(fit) == 1 else None
        return None

    def by_order(self, match, previous, current=None, doubt=False):
        """The album on which previous is followed, within REACH tracks, by this song, or None. Albums come from either
        song's recording; the other song is found by title on their tracklists, because Shazam often names another
        recording of it (a live take, an earlier single) that is not on the record. Seen live: only "White
        Christmas" led to Sinatra's Ultimate Christmas, not "The Christmas Waltz" after it. doubt: a saved album has the
        song, so it takes three songs in order. Box sets repeat whole records: Christmas Legends, with 249 tracks, took the
        place of A Jolly Christmas played twice."""
        pair, showing = (self.key(previous), self.key(match)), current.group_id if current is not None else None
        theirs, either = self.albums_with(previous), self.albums_with(match)
        mine = theirs | either
        if pair not in self.orders:
            # Only albums credited to an artist of both songs: a various-artists compilation holds many pairs a
            # playlist could play, so those records fall back to the other checks.
            # A song on a few albums only is no such hit: a film score, a label's own record.
            rare = previous.isrc and match.isrc and max(len(theirs), len(either)) <= FEW
            shared = sorted((g for g in mine if rare and g in theirs and g in either or not mine[g][2]
                             or shares_artist(mine[g][2], match.artist) and shares_artist(mine[g][2], previous.artist)),
                            key=lambda g: (g != showing, g not in theirs or g not in either, mine[g][0], not mine[g][1]))
            hits = []
            # By recording only side by side: a box of symphonies holds many a playlist's pair with a gap.
            for album in self.with_songs(shared, (previous, match), REACH, 1):
                hits.append(album.group_id)
                if album.group_id not in self.groups:  # at once: a lookup for the next one may fail
                    self.remember(self.groups, album.group_id, album)
            self.remember(self.orders, pair, hits, limit=200)
        hits = [g for g in self.orders[pair] if g in mine]  # MusicBrainz may have changed since
        if doubt:
            hits = [g for g in hits if self.three(self.so_far(g))]
        # Right behind each other beats a skip, unless the album showing had the song before those in order too.
        close = [g for g in hits if self.so_far(g).follows(previous, match, 1)]
        if close and not (showing in hits and self.three(current)):
            hits = close
        originals = [g for g in hits if mine[g][1]]
        if showing in hits:
            chosen = showing
        elif len(hits) == 1 or len(originals) == 1:
            chosen = hits[0] if len(hits) == 1 else originals[0]
        else:
            # None, or several albums hold the pair (the songs before or the next one can tell them apart). Still open: records
            # are played from their first song, so the one that has the pair nearest its start. Of many, only one that begins
            # with it, and not one without a date: those are mostly obscure reissues.
            chosen = self.longest(hits) or min(
                (g for g in hits if len(hits) <= FEW or self.spot(g, previous, match) == 0 and mine[g][0] < "9999"),
                key=lambda g: (self.spot(g, previous, match), mine[g][0]), default=None)
        # A mix of one artist's songs looks like one of their collections as soon as two songs are close together there. When Shazam names
        # other albums for the two, it takes the collection's first two songs, or three in order.
        if chosen and not mine[chosen][1] and chosen != showing and self.spot(chosen, previous, match) \
                and not self.three(self.so_far(chosen)):
            a, b = self.named(previous), self.named(match)
            if a and b and a != b and chosen not in (a, b):
                return None
        return self.group(chosen) if chosen else None

    def spot(self, group_id, previous, match):
        """How many tracks an album has before these two songs in a row."""
        return min((i for order in self.so_far(group_id).orders if in_order(order, previous, match) for i, names in enumerate(order)
                    if names & called(previous) and any(after & called(match) for after in order[i + 1:i + 1 + REACH])), default=999)

    def with_songs(self, groups, songs, reach, reach_by_recording):
        """Those of the first of these albums that have the songs in order on an edition: by the titles heard, else also by the
        titles they print for their recordings: "Symphony No.5 in E minor" on the album may be "Symphonie no. 5 e-Moll" to Shazam."""
        albums = [self.so_far(g) for g in groups[:MAX_ORDER if self.interval else MAX_ORDER_MIRROR]]
        found = False
        for by_recording in (False, True):
            for album in albums if not found else ():
                orders = self.editions(album)
                for song in songs if by_recording else ():
                    self.name(song, album)
                within = reach_by_recording if by_recording else reach
                if any(all(in_order(order, a, b, within) for a, b in zip(songs, songs[1:])) for order in orders):
                    found = True
                    yield album

    def holding(self, groups, songs, reach):
        """The first of these albums that has the songs in order, or None."""
        album = next(self.with_songs(groups, songs, reach, reach), None)
        if album is None:
            return None
        self.remember(self.groups, album.group_id, album)
        return album.group_id

    @staticmethod
    def shared(found):
        """The collections that may hold every song, earliest first: in each whole list, and in two lists at least (a
        list cut short cannot rule one out; the tracklist decides)."""
        dates = {}
        for groups, _ in found:
            for g, date in groups.items():
                dates.setdefault(g, []).append(date)
        return sorted((g for g, d in dates.items() if len(d) >= 2 and all(g in groups or not whole for groups, whole in found)),
                      key=lambda g: (-len(dates[g]), min(dates[g])))

    def read(self, album):
        """An album's releases with their track lists."""
        found = track_lists(self, album.group_id).get("releases", [])
        self.remember(self.codes, album.group_id, self.printed(found), limit=MAX_ORDER_MIRROR)
        return found

    @staticmethod
    def printed(releases):
        """{recording id: its title as printed there}."""
        return {t["recording"]["id"]: t.get("title") or "" for r in releases for medium in r.get("media", [])
                for t in medium.get("tracks", []) if (t.get("recording") or {}).get("id")}

    def editions(self, album):
        """The running order of each official edition: a record's CD, vinyl and web editions can differ."""
        if not album.editions:
            releases = self.read(album)
            official = [r for r in releases if r.get("status") == "Official"] or releases
            found = {}
            for r in official:
                tracks = [t for medium in r.get("media", []) for t in medium.get("tracks", [])]
                shown, lengths = tuple(t.get("title") or "" for t in tracks), tuple(map(length, tracks))
                order = tuple(map(titles, shown))
                if shown and (order not in found or None in found[order][1] and None not in lengths):
                    found[order] = shown, lengths
            album.editions = tuple(found)
            if found:
                album.shown, album.lengths = zip(*found.values())
            if album.editions:
                album.order = album.order or album.editions[0]
                album.tracks = frozenset().union(*(names for order in album.editions for names in order))
        return album.editions

    def tracks(self, album):
        if not album.tracks:
            self.editions(album)
        return album.tracks

    def art(self, album, match):
        # The archive redirects to a storage node that can change, so recheck after a few hours.
        if album.art is None or self.clock() - album.art_checked > 6 * 3600:
            album.art_checked = self.clock()
            if match.artwork and norm(match.album or "") == norm(album.title):
                album.art = match.artwork  # Shazam names the same album, so its cover will do: no slow lookup
            else:
                try:
                    album.art = self.front(f"release-group/{album.group_id}")
                except OSError:
                    pass  # the archive is down, which does not make it another album; with the next answer
        return album.art or None

    def front(self, source):
        """The address of a front cover in the Cover Art Archive, or ""."""
        if DISCOGS in source:
            return ""
        # The archive's lookup can take seconds; the server it named last time tells sooner that the file is still there.
        name = f"front/{source}"
        known, recent = self.cache.answer(name) if self.cache else (None, False)
        if recent:
            request = urllib.request.Request(known["front"][0], method="HEAD", headers={"User-Agent": self.agent})
            try:
                with self.urlopen(request, timeout=3) as response:
                    return response.geturl()
            except OSError:
                pass  # it moved
        request = urllib.request.Request(f"https://coverartarchive.org/{source}/front-250", method="HEAD",
                                         headers={"User-Agent": self.agent})
        try:
            with self.urlopen(request, timeout=self.timeout) as response:
                final = response.geturl()
            if not final.startswith("https://"):
                return ""
            if self.cache:
                self.cache.keep(name, {"front": [final]})
            return final
        except OSError as error:
            if isinstance(error, urllib.error.HTTPError) and error.code in (400, 404):
                return ""  # it has none
            if known is None:
                raise
            return known["front"][0]  # the archive is down or busy: most likely still there

    def resolve(self, match, current=None, previous=None, quiet=None):
        with self.busy:  # one song at a time, in the order heard
            album = self.staying(match, current, previous, quiet)
            if album is not None:
                if previous is not None:
                    self.follow(match, previous)
                self.record = (album.group_id, self.key(match))
                album.reason = "album order"
            else:
                album = self.sought(match, current, previous, quiet)
            if album is None:
                return None
            if not album.saved:
                self.art(album, match)
            if album.reason in PROVED or self.home[0] is not None and self.home[0].group_id == album.group_id:
                self.home = (album, match, self.clock())
                if album.group_id != self.sure:
                    self.sure = None
            if album.reason == "album order" and not album.editions:
                # The record is known, but not which edition: a CD goes on with bonus tracks where the LP ends.
                try:
                    self.editions(album)
                except (OSError, ValueError):
                    pass  # with the next song
            if album.reason in PROVED:
                for song in self.run:
                    self.learn(song, album)  # those heard before it was known, for the timeline
            if self.saved is None:
                return album
            if album.group_id in self.saved.stale:
                try:
                    self.saved.renew(self, album.group_id)
                except OSError:
                    pass  # with the next song: the display says again that the address is no good
            kept = self.saved.get(album.group_id)  # with the user's cover, whichever check chose it
            if kept is None:
                if album.saved:  # forgotten while it plays: the receiver's cover is gone, and the timeline needs its track list
                    album.saved = album.local_cover = False
                    album.shown, album.lengths = (tuple(tuple(t[i] for t in edition) for edition in album.listing) for i in (0, 2))
                # Once two of its songs came in order, also when it was already showing from its first song.
                if album.reason == "album order" and album.shown and album.group_id not in self.noted:
                    if self.saved.note(album) and album.editions:
                        self.noted.add(album.group_id)
                return album
            if current is not None and current.saved and (current.group_id, current.art) == (kept.group_id, kept.art):
                kept = current
            kept.reason = album.reason
            if self.home[0] is album:
                self.home = (kept, *self.home[1:])  # saved while it plays: from now on it is the user's
            return kept

    def staying(self, match, current, previous, quiet):
        """The saved album playing, when this song is on it: then the cover stays, whatever Shazam and MusicBrainz say: a firm
        rule. It is playing once three songs came in its order, or when the user saved it while it showed: a shared song or two
        say little about which of two records was put on. None when it was over and there was time for another one, or when the
        song opens another saved one."""
        placed = self.placed_on(match)
        if placed is not None:
            return placed
        if self.saved is None or previous is None:
            self.sure = None
            return None
        playing, last, _ = self.home
        if playing is None or playing is not current and self.key(last) not in [self.key(song) for song in self.run[-3:]]:
            return None
        kept = self.saved.get(playing.group_id)
        if kept is None:
            return None
        if not playing.saved or self.three(kept):
            self.sure = kept.group_id
        if self.sure != kept.group_id or not self.on(kept, match):
            return None
        if quiet is None or quiet > SWAP:
            others = [a for a in self.saved.find(match) if not a.several and a.group_id != kept.group_id]
            if others and kept.ends(previous):
                self.sure = None  # any of the user's own may be next
            if kept.ends(previous) or not kept.follows(previous, match) and any(a.order and a.order[0] & called(match) for a in others):
                return None
        return kept

    def placed_on(self, match):
        """The saved album the timeline or the user put this song on, or None."""
        group_id, song = self.placed
        if song != self.key(match):
            self.placed = (None, None)  # another song came: the next time it may play on another album
            return None
        return self.saved.get(group_id) if group_id else None

    def on(self, album, match):
        """Whether a saved album has this song, also under another title."""
        if not self.saved_track(album, match):
            self.learn(match, album)
        return self.saved_track(album, match) is not None

    def sought(self, match, current, previous, quiet):
        """The album this play belongs to when no saved one settles it, or None."""
        album, reason = self._resolve(match, current, previous, quiet)
        if album is not None:
            album.reason = reason
        try:
            better = self.look_back(album, match)
        except (OSError, ValueError):
            better = None  # the album found stays; with the next song
        if better is not None and (album is None or better.group_id != album.group_id):
            album = better
            album.reason = "album order"
        sure = self.sure and self.saved.get(self.sure)
        if sure and album is not None and album.group_id != self.sure and self.saved_track(sure, match):
            self.sure = None  # another record was put on
        return album

    @staticmethod
    def saved_track(album, match):
        """The saved album's entry for this song, [title, artist, seconds], or None. The artist must agree: "White
        Christmas" is on thousands of records."""
        return next(MusicBrainz.saved_tracks(album, match), None)

    @staticmethod
    def saved_tracks(album, match):
        """All its entries for this song: editions differ, and a reprise goes by the same name in titles()."""
        names = called(match)
        return (t for edition in album.listing for t in edition if names & titles(t[0])
                and any(shares_artist(name, match.artist) for name in (t[1], *album.printed.get(t[1], ()))))

    @staticmethod
    def saved_length(album, match):
        """The seconds a saved album gives this song, or None: of the entry whose title is closest to the one heard."""
        def rank(track):
            other, version, apart = distance(match.title, track[0])
            return other, version, not track[2], apart
        return min(MusicBrainz.saved_tracks(album, match), key=rank, default=(None, None, None))[2]

    @staticmethod
    def opened(match, previous, current, showing, own, quiet=None):
        """The record this song opens, or None: the album showing played again, or a saved one just put on. Seen
        live: "White Christmas" opens Sinatra's Ultimate Christmas and is also on A Jolly Christmas."""
        saved = next((a for a in own if a.order and a.order[0] & called(match)), None)
        if current is None or previous is None:
            return saved
        ended = current.ends(previous)
        if current.follows(previous, match):
            # The next track there. After the last track of one edition it can be a longer one's bonus track or another
            # record: changing records takes time. Seen live: "White Christmas" is track 13 of A Jolly Christmas on CD.
            return saved if ended and (quiet is None or quiet > SWAP) else None
        again = showing or (current if not current.saved and current.reason == "album order"
                            and shares_artist(current.artist, match.artist) else None)
        # After its last track it starts again with its first.
        return saved or (again if ended and current.begins(match) else None)

    def from_saved(self, match, previous, current, holders):
        """The saved album on which this song follows the last one, or None: directly for a record by several artists,
        since a playlist can hold any two of its songs, else within REACH tracks. After one song that did not match,
        the record heard before it goes on."""
        keys = [self.key(song) for song in self.run]
        # First the album that had the song before in order too, then those with the two right next to each other, then the
        # one showing: saved records overlap.
        last = self.record if self.record[1] == self.key(previous) else (None, None)
        for album in sorted(holders, key=lambda a: (a.group_id != last[0], not a.follows(previous, match, 1),
                                                    current is None or a.group_id != current.group_id)):
            earlier = [(previous, 1 if album.several else REACH)]
            if self.record[0] == album.group_id and self.record[1] in keys[-3:-1]:
                earlier.append((self.run[keys.index(self.record[1])], REACH))
            if any(self.saved_track(album, song) and album.follows(song, match, reach) for song, reach in earlier):
                self.record = (album.group_id, self.key(match))
                return album
        return None

    def resumed(self, match):
        """The last album that proved itself when it goes on about where it stopped, or None: hours later, after other
        music, or a track back. Seen live: Songs for Swingin' Lovers! stopped in its track 8 and went on with it 2.5
        hours later, as The Hits: 75 Greatest Songs for two songs."""
        album, last, when = self.home
        if album is None or self.clock() - when > RESUMES:
            return None
        # On a record by several artists the next song has another one; the same song does not.
        if (shares_artist(album.artist, last.artist) or alike(called(last), called(match))) \
                and not shares_artist(last.artist, match.artist):
            return None
        return album if any(near(order, last, match) for order in album.orders) or album.turns(last, match) else None

    def expected(self, match):
        """The album playing when this is the song it goes on with, or None; from its track list alone, whatever Shazam said in
        between. Seen live: two stray answers in the pause sent the next song of a known album
        off to be looked up, and it showed as a single."""
        album, last, when = self.home
        keys = [self.key(song) for song in self.run]
        if album is None or self.clock() - when > STRAY or self.key(last) == self.key(match) or self.key(last) not in keys:
            return None
        heard = self.run[:len(keys) - keys[::-1].index(self.key(last))]
        if not album.saved and self.explains(album, heard) < 2:
            return None
        # A song by someone else only right behind the last one.
        reach = REACH if shares_artist(album.by or album.artist, match.artist) else 1
        return album if album.follows(last, match, reach) or album.turns(last, match) else None

    def restore(self, heard, plays, ago=0):
        """The album showing before a restart, from what the history file keeps, without lookups; None when it does not
        have the album's track list and cover. heard: the last songs, oldest first; plays: the same as stored, newest first;
        ago: seconds since the last one was heard."""
        names = self.saved.names() if self.saved else {}
        for song in heard:
            song.also.update(names.get(song.isrc, ()))
        self.run = heard[-5:]
        group_id = plays[0]["release_group"]
        seen = self.saved.seen(group_id) if self.saved and group_id else None
        if seen is None:
            return None
        title, artist, orders, several, _ = seen
        album = self.saved.get(group_id)
        if album is None:
            art = next((p["cover"] for p in plays if p["release_group"] == group_id and p["album"] == title and p["cover"]), None)
            if not art or not orders:
                return None
            album = Album(group_id, title, artist, order=orders[0], art=art, art_checked=self.clock(), original=None,
                          tracks=frozenset().union(*(names for order in orders for names in order)))
            if several or len(orders) > 1:  # a single order may be all there is, or all an older version kept
                album.editions = orders
                self.remember(self.groups, group_id, album)
        if album.editions:
            self.record = (group_id, self.key(heard[-1]))
        album.reason = "album order"
        self.home = (album, heard[-1], self.clock() - ago)
        same = [song for song, play in zip(heard[::-1], plays) if play["release_group"] == group_id][::-1]
        self.sure = group_id if album.saved and len(same) > 2 else None
        return album

    def adopt(self, heard, plays, ago=0):
        """Go on with the album the last plays were moved to by hand (regroup.py), as after a restart; returns it, or None."""
        with self.busy:
            album = self.restore(heard, plays, ago)
            if album is None:
                self.home, self.settled, self.record, self.sure = (None, None, 0), (None, None), (None, None), None
                self.placed = (None, None)
                return None
            self.placed = (album.group_id, self.key(heard[-1])) if album.saved else (None, None)
            self.sure = album.group_id if album.saved else None  # the user says so
            album.editions = album.orders
            self.remember(self.groups, album.group_id, album)
            self.settled = (album.group_id, self.key(heard[-1]))
            return album

    def follow(self, match, previous):
        """Adds a song to the last five."""
        if norm(previous.title) != norm(match.title) and (not self.run or self.key(self.run[-1]) != self.key(match)):
            follows = self.run and self.key(self.run[-1]) == self.key(previous)
            self.run = (self.run if follows else [previous])[-4:] + [match]

    def _resolve(self, match, current, previous, quiet=None):
        """(the Album this play belongs to, why), or (None, "") when MusicBrainz cannot tell. previous is the song heard
        just before this one, if any; quiet: the seconds from when it was last heard to the start of this one."""
        playing, last, _ = self.home
        if self.saved and match.isrc:
            match.also.update(self.saved.names().get(match.isrc, ()))
        if previous is not None and playing is not None and self.key(previous) != self.key(last) and self.expected(match) is not None:
            # As if the stray answers had never come: they would send the next songs off to be looked up as well.
            while self.key(self.run[-1]) != self.key(last):
                self.run.pop()
            previous, current = last, playing
        moved = previous is not None and norm(previous.title) != norm(match.title)
        if previous is None:
            # The songs before a long break say nothing about this one, or a new record would show the last one's cover.
            self.run, self.settled = [match], (None, None)
        elif moved:
            self.follow(match, previous)
        if self.run and match.album and not self.run[-1].album and self.key(self.run[-1]) == self.key(match):
            match.also.update(self.run[-1].also)
            self.run[-1] = match  # after a restart: the history does not have the album Shazam names, which hinted() wants
        self.learn(match, current)
        goes_on = playing is not None and current is not None and playing.group_id == current.group_id
        if not goes_on:
            self.learn(match, playing)
        holders = self.saved.find(match) if self.saved else []
        # The user's own copies by the artist; the one with the song nearest its start first, as records start there. A
        # live take is another recording, unless Shazam names that very album: a live album prints its songs without "live". Seen live:
        # Sinatra at the Sands began as a best-of that opens with its first song. "OK Computer (Live)" is not OK Computer.
        named = lambda a: norm(match.album) and norm(match.album) == norm(a.title) and live(match.album) == live(a.title)
        # Nor does it have to print it when Shazam says so. Seen live: "Fly Me to the Moon" from the studio went to Sinatra at the Sands.
        there = lambda a: live(self.saved_track(a, match)[0]) or self.saved.concert(a.group_id, match)
        own = sorted((a for a in holders if not a.several and (live(match.title) == there(a) or named(a))),
                     key=lambda a: next((i for i, names in enumerate(a.order) if names & called(match)), len(a.order)))
        showing = next((a for a in holders if current is not None and a.group_id == current.group_id), None)
        album = self.opened(match, previous, current, showing, own, quiet)
        if album is not None:
            return album, "saved album" if album.saved else "album order"
        # Turned over to side one, a record by several artists goes on too. Tried: side one of A Christmas Gift for
        # You From Phil Spector became A Christmas Tale, a box that also begins with its "White Christmas".
        if moved and playing is not None and self.key(previous) == self.key(last) and playing.turns(last, match):
            return playing, "album order"
        in_place = previous is not None and current is not None and current.follows(previous, match)
        # An album showing that already proved itself by its order stays, even when a saved one has the same pair.
        if moved and holders and not (in_place and not current.saved and current.reason == "album order"):
            album = self.from_saved(match, previous, current, holders)
            if album is not None:
                return album, "saved album"
        if in_place and (current.saved or self.three(current) or current.follows(previous, match, 1)):
            if current.editions:
                self.record = (current.group_id, self.key(match))
            return current, "album order"  # the album showing has both songs in order: no lookups needed
        # The album that proved itself goes on after a misspelled title, and after one song it does not have.
        if goes_on and self.key(last) == self.key(match):
            return current, current.reason  # another answer for the same song does not change the choice
        keys = [self.key(song) for song in self.run]
        if moved and playing is not None and self.key(last) in keys[-3:-1] and (
                playing.saved or self.explains(playing) != 2 or self.key(last) != keys[-2]) and playing.follows(last, match, check=nearly_in_order):
            return playing, "album order"
        # Skipping around on a record that had the last three songs in order: it stays, unless there was time to put on another one.
        if moved and goes_on and called(match) & playing.tracks and (quiet is None or quiet <= SWAP) \
                and self.explains(playing, self.run[:-1]) >= 3:
            return playing, "album order"
        # Another record the user has not saved can hold both songs in order, which only an artist's own songs suggest.
        begun = previous is None or (quiet or 0) > SWAP
        # The record showing was over and there was time for another one: the song before says nothing about this one.
        changed = begun and moved and current is not None and current.ends(previous)
        if moved and not changed and not ((own or showing) and not shares_artist(previous.artist, match.artist)):
            try:
                album = self.by_order(match, previous, current, bool(own or showing))
            except (OSError, ValueError):
                if not (own or showing):
                    raise
                album = None  # a saved album has the song: that needs no lookups
            if album is not None:
                return album, "album order"
        starts = lambda album: any(order[0] & called(match) for order in self.editions(album))
        here = current is not None and shares_artist(current.by or current.artist, match.artist) and bool(called(match) & self.tracks(current))
        if here and not (changed and not starts(current)):
            return current, "on the album showing"
        album = self.resumed(match) if showing is None else None
        if album is not None:
            return album, "album order"
        # A saved album by the artist has the song: that is enough, in a playlist too.
        if showing is not None:
            return showing, "on the album showing"
        if own:
            return own[0], "saved album"
        group_id, reason = self.original(match) or (None, "")
        album = self.group(group_id) if group_id else None
        # Records are played from their first song. So after a pause a collection that begins with this song is more likely
        # than an album with it further on: of those, the one released most often. But not than the album Shazam names, too: a famous
        # song on its own or a 45 is no best-of (a choice; a real one is right from its second song on).
        if begun and reason != "only album" and not (album is not None and (group_id == self.named(match) or starts(album))):
            compiled, _ = self.collections(match)
            opens = self.openers.get(self.key(match))
            if opens:
                album, reason = self.group(min(opens, key=lambda g: (-opens[g], compiled[g]))), "first track"
        if here and (album is None or not starts(album)):
            album, reason = current, "on the album showing"
        if album is not None:
            self.tracks(album)
        return album, reason

    def original(self, match):
        """(release group id, why) of the song's original album, or of the only one there is; None when there is neither."""
        key = (self.key(match), norm(match.album or ""))
        if key not in self.songs:
            chosen, sure, known, ids = None, True, self.albums_with(match), self.candidates(match)
            # Seen live: Nat King Cole's "The Christmas Song" is on the 1960 album only from a later edition,
            # so without Shazam's naming it, a 2007 collection MusicBrainz lists as a plain album won.
            named = self.named(match)
            more = [named] if named is not None and named not in ids else []
            for group_id in sorted(ids + more, key=lambda g: known[g][0]):
                album = self.group(group_id)
                if album.original is None:
                    album.original = self.plain(self.about(group_id))
                if album.original and album_by(album.by or album.artist, match.artist):
                    chosen = (group_id, "original album" if group_id in ids else "shazam's album")
                    break
            if chosen is None:
                try:
                    if (group_id := self.meant(match)) is not None:
                        chosen = (group_id, "shazam's album")
                        self.group(group_id)  # before it is remembered: this may fail
                except (OSError, ValueError):
                    chosen, sure = None, False  # go on with what is known, and ask again with the next answer
            if chosen is None and 0 < len(known) <= FEW:
                # No album of the artist's own, but a soundtrack, live record or collection, and hardly any others: the first.
                chosen = (next(iter(known)), "only album")
                self.group(chosen[0])  # before it is remembered: this may fail
            if not sure:
                return chosen
            self.remember(self.songs, key, chosen)
        return self.songs[key]
