"""Sends plays to someone's own ListenBrainz and Last.fm accounts, either or both. What proves who they are (a
token, or a key, a secret and a session) is in the history file, next to the password's hash, and never leaves through a page, an
answer, the log or an error: those get the few words of view(), or a number.

A play is sent once, WAIT after it was last heard: by then its album is known, and a wrong one may have been removed. Plays are
judged in the order they were stored, and each service keeps the last one it judged, so a restart sends nothing twice."""
import asyncio
import contextlib
import hashlib
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request

from . import AGENT, fetch
from .albums import DISCOGS
from .history import LONGEST_PAUSE, SAME_PLAY
from .hub import seconds

AGENT += " ( https://github.com/groovesignal/groovesignal )"
LOOK = 10  # seconds between looks at what plays. One request each at most: ListenBrainz takes one a second
WAIT = 600  # seconds after a play was last heard
BATCH = 50  # plays in one request, at most (Last.fm's limit)
SHORTEST, ENOUGH = 30, 240  # a song must be longer than the first, and be heard for half its length or the second
UNKNOWN = 90  # seconds heard that count when the length is not known: about half a song
AROUND = 150  # plays read to know the album, as for a page of the timeline


class Refused(Exception):
    """The service answered with an error. wait: the seconds it asks for before another try."""
    def __init__(self, code, wait=0):
        super().__init__(f"error {code}")
        self.code, self.wait = code, wait


class Account:
    """Someone's own account at a service (also Discogs, discogs.py): what proves who they are, kept with the settings."""
    WORDS = {}  # what errors mean while connecting

    def __init__(self, settings, urlopen=urllib.request.urlopen):
        self.settings, self.urlopen = settings, urlopen
        self.kept = {}  # user and the secrets, for a scrobbler also after (the last play judged); another dict for another connection
        if settings.path:
            with contextlib.suppress(sqlite3.Error), settings.open() as db:
                self.kept = {name.partition("_")[2]: value for name, value in
                             db.execute("SELECT name, value FROM settings WHERE name GLOB ?", (self.name + "_*",))}
        self.refused = None  # the error that ended the connection

    def store(self, values):
        if self.settings.path:
            with self.settings.open() as db:
                db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value",
                               [(f"{self.name}_{name}", value) for name, value in values.items()])

    def fetch(self, url, data=None, **headers):
        with self.urlopen(urllib.request.Request(url, data, {"User-Agent": AGENT} | headers), timeout=10) as response:
            return json.loads(fetch.read(response, 1_000_000))

    async def want(self, work):
        """What work gives; ValueError says in words why there is nothing."""
        try:
            return await asyncio.to_thread(work)
        except Refused as error:
            raise ValueError(self.WORDS.get(error.code, f"{self.title} said no (error {error.code}). Try again later.")) from None
        except Exception:  # no connection, or something else answered
            raise ValueError(f"Can't reach {self.title}. Try again.") from None

    async def disconnect(self, data=None):
        if self.settings.path:
            with self.settings.open() as db:
                db.execute("DELETE FROM settings WHERE name GLOB ?", (self.name + "_*",))
        self.kept, self.refused = {}, None

    def view(self):
        """What the settings page shows."""
        return {"user": self.kept.get("user"), "refused": self.refused}


class Scrobbler(Account):
    """What the two services share. Used from the event loop; only what talks to them, ask() and submit(), runs in a worker thread."""
    OLDEST = float("inf")  # seconds after which a play is refused
    # Errors to try again after, and those about what was sent. Any other is about the account, and ends in telling the user.
    RETRY, WRONG = set(), set()

    def __init__(self, settings, api, urlopen=urllib.request.urlopen):
        super().__init__(settings, urlopen)
        self.api = api
        self.failures = self.not_before = 0
        self.announced = None  # the play sent as playing now
        self.unsaved = False  # the last play judged could not be stored

    # Connecting.
    def connected(self, user, **secrets):
        # After the service ended a connection, the plays since then still go out. Otherwise only what plays from now on.
        newest = self.api.hub.history.plays(1)
        after = self.kept["after"] if self.kept.get("user") == user else str(newest[0]["id"] if newest else 0)
        kept = dict(user=user, after=after, **secrets)
        self.store(kept)
        self.kept = kept
        self.refused = self.announced = None
        self.failures = self.not_before = 0

    def view(self):
        return super().view() | {"waiting": self.failures > 0}

    # Sending.
    async def run(self):
        while True:
            await asyncio.sleep(LOOK)
            await self.look()

    async def look(self):
        kept = self.kept
        if not kept or self.refused or self.api.hub.clock() < self.not_before:
            return
        try:
            await self.announce(kept) or await self.scrobble(kept)
        except Exception as error:  # no connection, or a bug here, which must never stop the receiver
            code = error.code if isinstance(error, Refused) else None
            if self.kept is not kept or code in self.WRONG:
                return
            if code and code not in self.RETRY:
                self.refused = code
            else:
                self.failures += 1
                self.not_before = self.api.hub.clock() + max(min(60 * 2 ** (self.failures - 1), 3600), error.wait if code else 0)
            self.api.report(event=self.name, outcome="error", error=str(error) if code else type(error).__name__)

    async def send(self, kept, songs, now=False):
        await asyncio.to_thread(self.submit, kept, songs, now)
        if self.kept is kept:
            self.failures = 0

    async def announce(self, kept):
        """Tell what plays now, once per play, when its album is known: whether it did. There is no second try."""
        hub = self.api.hub
        song = hub.confirmed
        if not song or song is not hub.now or "held" in song or song.get("play") in (None, self.announced) or hub.clock() - song["heard"] > hub.hold:
            return False
        self.announced = song["play"]
        await self.send(kept, [{"release_group": None, "length": None} | song], now=True)
        return True

    def heard(self, play):
        """When a play was last heard. The one that plays is stored only when it may be over."""
        song = self.api.hub.confirmed
        return max(seconds(play["heard"] or play["started"]), song["heard"] if song and song.get("play") == play["id"] else 0)

    def counts(self, play, following):
        """The rule of both services, with what is known: a song was heard from its first answer to its last one."""
        started, heard, began, length = seconds(play["started"]), self.heard(play), play["began"], play["length"]
        if began and length and following and following["began"] and abs(following["began"] - began - length) < SAME_PLAY:
            heard = following["began"]  # the next song began when this one ends, so it was played to its end
        time = min(heard - started, heard - (began or started))  # its place in the song leaves out a pause
        return bool(play["title"] and play["artist"] and not play["removed"]) and (
            length > SHORTEST and time >= min(length / 2, ENOUGH) if length else time >= UNKNOWN)

    def due(self, after):
        """(plays to send, the last one judged)."""
        now = self.api.hub.clock()
        rows = self.api.hub.history.after(after - 3, BATCH + 4)
        batch, counted = [], []
        for play, following in zip(rows, rows[1:] + [None] * (len(rows) < BATCH + 4)):
            # A wrong song in the middle makes two plays of one, which began at the same moment.
            counts = self.counts(play, following) and not any(
                p["title"] == play["title"] and p["began"] and play["began"] and abs(p["began"] - play["began"]) < SAME_PLAY for p in counted)
            if counts:
                counted.append(play)
            if play["id"] <= after:
                continue
            if now - self.heard(play) < (WAIT if counts or following else LONGEST_PAUSE):  # a paused song may still go on
                break
            after = play["id"]
            if counts and now - self.heard(play) < self.OLDEST:
                batch.append(play)
                if len(batch) == BATCH:
                    break
        return batch, after

    async def scrobble(self, kept):
        batch, after = self.due(int(kept["after"]))
        if str(after) == kept["after"]:
            if self.unsaved:
                self.advance(kept, after)
                self.failures = 0
            return
        about = None
        if batch:
            albums = await self.albums(after)
            songs = [p | albums.get(p["id"], {}) | {"at": int(p["began"] or seconds(p["started"]))} for p in batch]
            try:
                await self.send(kept, songs)
                about = {"outcome": "sent"}
            except Refused as error:
                if error.code not in self.WRONG:
                    raise
                about = {"outcome": "error", "error": str(error)}  # the same again would fail again
        if self.kept is not kept:
            return  # disconnected meanwhile
        if about:
            self.api.report(event=self.name, plays=len(batch), **about)
        self.advance(kept, after)

    def advance(self, kept, after):
        """Remember the last play judged. When it can't be stored, that is tried again: after a restart they would go out twice."""
        kept["after"], self.unsaved = str(after), True
        self.store({"after": str(after)})
        self.unsaved = False

    async def albums(self, last):
        """play id -> its album on the timeline, for the plays up to this one and some after it."""
        plays = self.api.hub.history.plays(AROUND, before=last + BATCH, removed=False)
        items, _ = await asyncio.to_thread(self.api.grouped, plays, False, want=False)
        return {song["id"]: {"album": item["title"], "release_group": item["release_group"]}
                for item in items if item["type"] == "album" for song in item["songs"] if song["how"] != "other"}


class ListenBrainz(Scrobbler):
    """https://listenbrainz.readthedocs.io: a token that everyone finds in their settings there."""
    name, title = "listenbrainz", "ListenBrainz"
    URL = "https://api.listenbrainz.org/1/"
    TOKEN = re.compile(r"[\w-]{20,64}", re.ASCII)
    RETRY, WRONG = {429}, {400}
    WORDS = {401: "ListenBrainz doesn't know that token."}

    def ask(self, token, what, body=None):
        try:
            return self.fetch(self.URL + what, body and json.dumps(body).encode(),
                              **{"Authorization": f"Token {token}", "Content-Type": "application/json"})
        except urllib.error.HTTPError as error:
            with error:
                if error.code >= 500:
                    raise
                wait = error.headers.get("X-RateLimit-Reset-In") or ""
                raise Refused(error.code, int(wait) if wait.isdecimal() else 0) from None

    async def connect(self, data):
        token = str(data.get("token") or "").strip()
        if not self.TOKEN.fullmatch(token):
            raise ValueError("Copy the user token from your ListenBrainz settings.")

        def user():
            answer = self.ask(token, "validate-token")
            if not answer["valid"]:
                raise Refused(401)
            return answer["user_name"]
        self.connected(await self.want(user), token=token)

    def submit(self, kept, songs, now):
        listens = []
        for song in songs:
            ours = str(song["release_group"]).startswith(DISCOGS)  # the id of an album from Discogs, which is none of MusicBrainz's
            more = {"isrc": song["isrc"], "release_group_mbid": None if ours else song["release_group"], "duration_ms": round((song["length"] or 0) * 1000),
                    "media_player": "GrooveSignal", "submission_client": "GrooveSignal"}
            about = {"artist_name": song["artist"], "track_name": song["title"], "release_name": song["album"],
                     "additional_info": {k: v for k, v in more.items() if v}}
            listens.append(({} if now else {"listened_at": song["at"]}) | {"track_metadata": {k: v for k, v in about.items() if v}})
        self.ask(kept["token"], "submit-listens", {"listen_type": "playing_now" if now else "import" if len(songs) > 1 else "single",
                                                   "payload": listens})


class Lastfm(Scrobbler):
    """https://www.last.fm/api, with an API key of the user's own. They approve it on Last.fm's page, so their password is never here."""
    name, title = "lastfm", "Last.fm"
    URL = "https://ws.audioscrobbler.com/2.0/"
    KEY = re.compile(r"[0-9a-fA-F]{32}")
    OLDEST = 14 * 86400
    RETRY, WRONG = {8, 11, 16, 29}, {6, 7}  # it failed on their side, offline, a temporary error, too many requests
    WORDS = {10: "Last.fm doesn't know that API key.", 13: "The shared secret doesn't match the API key.",
             14: "Not approved yet. Open Last.fm first.", 15: "That took too long. Press Connect again."}
    asked = None  # (key, secret, token) while someone approves it on Last.fm's page

    def ask(self, key, secret, method, **params):
        params = {k: str(v) for k, v in params.items() if v} | {"method": method, "api_key": key}
        signed = "".join(name + params[name] for name in sorted(params)) + secret
        params |= {"api_sig": hashlib.md5(signed.encode(), usedforsecurity=False).hexdigest(), "format": "json"}
        try:
            answer = self.fetch(self.URL, urllib.parse.urlencode(params).encode())
        except urllib.error.HTTPError as error:  # with an answer in it, or not
            with error, contextlib.suppress(ValueError, TypeError, KeyError):
                raise Refused(int(json.loads(error.read(100_000))["error"])) from None
            raise
        if "error" in answer:
            raise Refused(int(answer["error"]))
        return answer

    async def connect(self, data):
        given = [str(data.get(name) or self.kept.get(name, "")).strip() for name in ("key", "secret")]
        if not all(self.KEY.fullmatch(text) for text in given):
            raise ValueError("Copy the API key and the shared secret from Last.fm. Each has 32 letters and numbers.")
        self.asked = None
        self.asked = (*given, await self.want(lambda: self.ask(*given, "auth.getToken")["token"]))

    async def finish(self, data):
        """After the user approved it."""
        if not self.asked:
            raise ValueError("Press Connect first.")
        key, secret, token = self.asked

        def session():
            try:
                found = self.ask(key, secret, "auth.getSession", token=token)["session"]
            except Refused as error:
                if error.code not in self.RETRY | {14}:
                    self.asked = None  # it has to start over
                raise
            return found["name"], found["key"]
        user, session_key = await self.want(session)
        self.connected(user, key=key, secret=secret, session=session_key)
        self.asked = None

    async def disconnect(self, data=None):
        await super().disconnect()
        self.asked = None

    def view(self):
        return super().view() | {"approve": self.asked and "https://www.last.fm/api/auth/?" + urllib.parse.urlencode(
            {"api_key": self.asked[0], "token": self.asked[2]})}

    def submit(self, kept, songs, now):
        params = {name + ("" if now else f"[{i}]"): value for i, song in enumerate(songs) for name, value in (
            ("artist", song["artist"]), ("track", song["title"]), ("album", song["album"]), ("duration", round(song["length"] or 0)),
            ("timestamp", None if now else song["at"]))}
        self.ask(kept["key"], kept["secret"], "track.updateNowPlaying" if now else "track.scrobble", sk=kept["session"], **params)
