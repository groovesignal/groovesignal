"""The web pages, and the HTTP API: what is playing, recent plays, receiver status, recent events and a live event stream,
for scripts and other people's displays (a Pico with an LCD, say).

The two are switched separately. The pages ask for their data under /page/: that is theirs alone and may change with any version. The
same answers under /api/ are for other programs: off until someone turns it on, and then with a key as a Bearer header.

It never serves audio, fingerprints or keys, and the read side changes nothing. Web pages on other sites may
read the API only when GROOVESIGNAL_API_CORS allows their origin; scripts and devices are not affected. Mute and unmute, and changing
albums and plays, need a switch of their own (or the token of a control token file), and go through the same receiver command as the
local control socket, so a hard mute set with the Atom's button still cannot be lifted remotely.

What is playing comes from the Hub (hub.py), which asks here for what depends on the saved albums and the settings.
"""
import asyncio
import contextlib
import functools
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from . import BRANCH, cache, login, regroup, saved, settings_api, sides, timeline
from .albums import DISCOGS, album_id, titles
from .backup import MOST as LARGEST_BACKUP
from .cache import MAX_COVER
from .display import CONTINUES
from .history import History
from .hub import NEAR_END, Hub, iso, seconds
from .settings import DISCS

ENDPOINTS = {
    "/api/now": "what is playing now",
    "/api/history": "plays, newest first (?limit=, at most 200, ?before=<id> for older ones)",
    "/api/albums": "albums you saved",
    "/api/timeline": "plays grouped into songs and albums, newest first (?before=<next> for older ones)",
    "/api/status": "microphone, recognition and receiver health",
    "/api/log": "recent receiver events, oldest first (?limit=, ?since=<id>)",
    "/api/events": "live Server-Sent Events: now, recognition, display, album, gap, mode... (?level=1 adds levels)",
    "/timeline": "your plays as a timeline, where you save albums",
    "/albums": "your saved albums, where you add and change them",
    "/settings": "the receiver's settings, after signing in",
    "/welcome": "the first steps: the password, the microphone, the first song",
    "/watch": "the now-playing page",
}
LOST = ("<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>GrooveSignal</title>"
        "<body style='background:#101014;color:#eee;font:18px system-ui;padding:12vh 8vw'><p>There is no page at this address."
        "<p>Try <a style=color:#9cf href=/watch>Now playing</a>, <a style=color:#9cf href=/timeline>Timeline</a> or "
        "<a style=color:#9cf href=/albums>Albums</a>.").encode()
NO_PAGES = LOST[:LOST.index(b"<p>")] + b"<p>GrooveSignal's pages are turned off in the <a style=color:#9cf href=/settings>settings</a>."
NO_PAGES = NO_PAGES.replace(b"<title>", b"<meta http-equiv=refresh content=60><title>")  # a TV comes back when they are on again
CONTROL = {"/api/mute": "mute", "/api/unmute": "unmute"}
# A bare now-playing page (cover, song, artist, album), for a TV or a phone. Same origin as the API, so
# it needs no CORS.
WATCH_PAGE = Path(__file__).with_name("static") / "watch.html"
WATCH_POLICY = ("default-src 'none'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; media-src data:; manifest-src 'self'")
# The settings page asks GitHub for the newest version, and may reach nothing else outside.
SETTINGS_POLICY = WATCH_POLICY.replace("connect-src 'self'", "connect-src 'self' https://api.github.com/repos/groovesignal/groovesignal/releases/latest")
# These hold nothing private themselves; they sign in when needed.
SIGNING = {path: WATCH_PAGE.with_name(path[1:] + ".html") for path in ("/timeline", "/albums", "/settings", "/welcome")}
SCRIPT = "text/javascript; charset=utf-8"
SHARED = {f"/{name}": (WATCH_PAGE.with_name(name), kind, keep) for name, kind, keep in (
    ("pages.js", SCRIPT, "no-store"), ("discs.js", SCRIPT, "no-store"),  # small helpers; what the pages draw the discs with
    ("pages.css", "text/css; charset=utf-8", "no-store"), ("signin.js", SCRIPT, "no-store"),  # all but the now-playing page
    ("season.js", SCRIPT, "no-store"), ("lockscreen.js", SCRIPT, "no-store"), ("fresh.js", SCRIPT, "no-store"), ("labels.js", SCRIPT, "no-store"),
    ("sw.js", SCRIPT, "no-store"),  # shows alerts on a phone
    # The tab's icon, and what a phone needs to offer the pages as an app (only over HTTPS)
    ("icon.svg", "image/svg+xml", "max-age=86400"), ("icon-192.png", "image/png", "max-age=86400"),
    ("icon-512.png", "image/png", "max-age=86400"), ("icon-mono.png", "image/png", "max-age=86400"),
    ("icon-muted.png", "image/png", "max-age=86400"),  # on a phone's lock screen
    ("app.webmanifest", "application/manifest+json", "no-store"))}
# Which pages this receiver has, so that open ones know when to load again after an update (fresh.js)
PAGES = hashlib.sha256(b"".join(f.read_bytes() for f in (WATCH_PAGE, *SIGNING.values(), *(file for file, _, _ in SHARED.values())))).hexdigest()[:12]
TIMELINE_PLAYS = 150  # plays read for one page of the timeline
ALBUM = re.compile(rf"/api/albums/({saved.ID.pattern.replace('(', '(?:')})(?:/(covers?|disc|copies|pressings|picture))?")
COVER = re.compile(rf"/api/covers/({cache.KEY.pattern})")
PLAY = re.compile(r"/api/plays/(\d{1,18}(?:,\d{1,18})*)(?:/(albums?))?")  # one play, or an album's
NO_MOVE = "needs an album's release_group, or an undo key that is still known"
FRESH = 6 * 3600  # seconds after which what someone picked on Discogs is asked for again (Api.renew)
AGAIN = 3600  # seconds after which an album is looked up again whose sides someone typed (Api.compare)
RETRY = 600  # seconds until Discogs is asked again for an album when it did not answer
SOON = 2  # seconds the page of an album waits for Discogs
PAUSE = 1  # seconds between two of those: Discogs answers 60 a minute
STUCK = 30  # seconds a live listener may take nothing of what waits for it
MOST = 300  # plays moved to another album at once
MOST_COPIES = 10  # that someone has of one album
FULL = f"That album already has {MOST_COPIES} copies. Remove one first."
# (method, what of an album or of plays) -> what that is called in the log; with any other method there is nothing to do
ALBUM_ACTIONS = {("POST", None): "save_album", ("DELETE", None): "forget_album", ("GET", "covers"): "covers", ("POST", "disc"): "set_disc",
                 ("GET", "copies"): "list_copies", ("POST", "copies"): "set_copies",
                 ("GET", "pressings"): "find_pressings", ("POST", "pressings"): "add_pressing", ("POST", "picture"): "set_picture"}
PLAY_ACTIONS = {("DELETE", None): "remove_play", ("POST", None): "restore_play", ("GET", "albums"): "find_albums", ("POST", "album"): "move_plays"}
STATUS_TEXT = {200: "OK", 204: "No Content", 302: "Found", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 502: "Bad Gateway",
               405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large", 429: "Too Many Requests",
               503: "Service Unavailable", 504: "Gateway Timeout"}


def ago(play):
    """Seconds since a stored play was last heard."""
    return time.time() - seconds(play["heard"] or play["started"])


def load_control_token(path):
    """Read the control token, creating a random one (readable only by this user) on first start."""
    path = Path(path)
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
    token = path.read_text().strip()
    if len(token) < 16:
        raise SystemExit(f"{path}: control token shorter than 16 characters")
    return token


def at_home(name):
    with contextlib.suppress(ValueError):
        return bool(ipaddress.ip_address(name))
    return bool(name) and ("." not in name or name.endswith((".local", ".localhost", ".localdomain", ".lan", ".home", ".internal", ".home.arpa")))


def which(copy):
    """What tells one copy of an album from another."""
    return copy["kind"], copy["sides"]


def right(copy, songs):
    """Whether this is a copy someone can have. A record can have any sides, as many versions are in no database. A CD has as many songs as one
    of the album's (songs), or like a stream none: what plays tells which one it is."""
    counts = copy["sides"]
    if counts == [] and copy["kind"] in ("cd", "stream"):
        return True
    return isinstance(counts, list) and all(type(n) is int and 0 < n < 100 for n in counts) and (
        copy["kind"] == "record" and 1 < len(counts) <= 26 or copy["kind"] == "cd" and len(counts) == 1 and counts[0] in songs)


def memory():
    """What the receiver uses, in MB, or None where the system does not tell."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    return None


class Kept(NamedTuple):
    """Something worked out for the last play, good while that has this key (Api.newest)."""
    key: list | None = None
    value: object = None


class Playing(NamedTuple):
    """The album that plays, when someone said which copies of it they have."""
    group: str
    copies: list
    number: int  # of the copy that plays
    sides: list | None  # of that one


@dataclass
class Request:
    """One request, as it came in."""
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    client: str  # its address
    method: str
    path: str  # what the receiver's own pages ask for under /page/ is here as under /api/
    ours: bool  # and this tells that it was asked for there
    params: dict
    headers: dict
    body: bytes
    unread: int = 0  # bytes of a picture or a backup that wait until it is known who sends it

    async def drop(self):
        """Read what still comes: a browser that is still sending would not see the answer."""
        async def rest():
            while self.unread > 0 and (piece := await self.reader.read(min(self.unread, 65536))):
                self.unread -= len(piece)
        await asyncio.wait_for(rest(), 10)

    def number(self, name, default, most):
        try:
            return max(0, min(int(self.params.get(name, [default])[0]), most))
        except ValueError:
            return default

    @property
    def search(self):
        """The text typed to search for."""
        return (self.params.get("q") or [""])[0].strip()[:200]

    @property
    def html(self):
        """Whether someone opened this in a browser, rather than a page or a program."""
        return "text/html" in self.headers.get("accept", "")

    @property
    def secure(self):
        """Whether a proxy in front of the receiver speaks HTTPS with the browser."""
        return self.headers.get("x-forwarded-proto") == "https"

    @property
    def same_site(self):
        """A browser names the page a change comes from; only the receiver's own pages may use the sign-in."""
        with contextlib.suppress(ValueError):  # no address at all
            origin = urllib.parse.urlsplit(self.headers.get("origin", ""))
            return bool(origin.netloc) and origin.netloc in (self.headers.get("host"), self.headers.get("x-forwarded-host"))
        return False

    @property
    def names(self):
        """The names this was opened under: the receiver's, and the one a proxy in front of it was asked for."""
        found = set()
        for host in {self.headers.get("host", ""), self.headers.get("x-forwarded-host", self.headers.get("host", ""))}:
            try:
                found.add(urllib.parse.urlsplit("//" + host).hostname or "")
            except ValueError:
                found.add("")
        return found

    @property
    def at_home(self):
        """Whether the page was opened under a name that nobody on the internet can hand out: an address, or a name of this network."""
        return all(at_home(name) for name in self.names)


class Api:
    def __init__(self, hub, receiver, report, control_token=None, info=None, clock=time.monotonic, keepalive=15, fail_delay=1.0,
                 idle_timeout=60, cors=(), musicbrainz=None, login=None, settings=None, covers=None, quiet=None):
        self.quiet = quiet  # the quiet.Quiet, or None without recognition
        self.settings = settings_api.SettingsApi(self, settings, covers) if settings and login else None
        self.covers = covers  # the display.Covers in use, or None without recognition
        self.login = login  # a login.Login, for the web pages
        self.push = None  # the push.Push, which alerts phones
        self.backups = self.restart = None  # the backup.Backups, when there is a file, and what starts the receiver anew
        self.own_key = None  # the microphone's key, when this receiver made it
        self.musicbrainz = musicbrainz  # its .saved holds the saved albums, when there is a history file
        self.saved = getattr(musicbrainz, "saved", None)
        self.cache = getattr(musicbrainz, "cache", None)
        self.saving, self.signing = asyncio.Lock(), asyncio.Lock()
        self.finding = None  # the newest album search
        self.moves = {}  # what songs moved by hand were on before, for undo: key -> (play id -> fields, album saved with it or None, names learned)
        self.hub = hub
        self.receiver = receiver
        self.report = report
        self.control_token = control_token
        self.info = info or {}
        self.clock = clock
        self.keepalive = keepalive
        self.fail_delay = fail_delay  # seconds before answering a bad control token
        self.idle_timeout = idle_timeout  # seconds a connection may wait before sending its request
        # Origins whose web pages may read the API from a browser: "*" for any, or exact origins such as
        # http://pi.local:3000. Empty (the default) sends no CORS headers, so other sites' pages cannot read
        # what is playing. Control endpoints never send them.
        self.cors = tuple(cors)
        self.failures = {}  # tries() -> (count, first failure time)
        self.latest = Kept()  # the album the last play is on, as the timeline has it
        self.sided = Kept()  # when its side is over (side)
        self.owned = Kept()  # which copy of it plays (copy)
        self.picked = None  # (album id, play id) for which someone said which copy plays
        self.last_disc = None  # what the album on the now-playing page is shown as
        self.asked = None  # the key of the play for which an album's sides were looked up last
        self.learning = None  # that lookup
        self.guessed = {}  # {album id: (what tells its sides, those sides)}, for saved albums whose copy nobody picked
        self.listed = {}  # {album id: (what tells its songs by side, those)}, the same for all with known sides
        self.compared = {}  # {album id: (when its sides were looked up again for a copy whose sides someone typed, that lookup)} (compare)
        self.dated = {}  # {album id: when its first release was looked up}, for saved ones without
        self.dating = None  # the last of these lookups
        self.filled, self.filling = {}, None  # the same for what an album from Discogs lacks
        self.renewed, self.stale = {}, []  # {number on Discogs: (when its release was last asked for, with which account)}, those to ask for now
        self.renewing = None  # the task that does
        self.sought, self.seeking = {}, {}  # by album id: (when Discogs may be asked for its sides again, the account it was asked with), the task that does (ask_sides)
        self.afresh = set()  # the albums for which it is asked though it told some: someone wants them detected again
        hub.disc, hub.side, hub.copies, hub.probably, hub.album = self.disc, self.side, self.copies, self.probably, self.album
        hub.year = self.year
        self.settled = None  # (play id, album id, cover) the display was last told to follow
        self.following = None  # that task
        hub.settle = self.settle
        hub.streaming = lambda: self.receiver is not None and self.receiver.active is not None
        hub.microphone, hub.seasonal = self.microphone, self.seasonal
        hub.lockscreen = lambda: self.setting("lockscreen", True)

    # HTTP plumbing: one request per connection, small headers only.
    async def handle(self, reader, writer):
        try:
            request = await self.read(reader, writer)
            if request:
                await self.route(request)
        except (TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            # Browsers open connections ahead of time and may send nothing for a while; an idle or
            # abandoned connection is closed quietly, because an error written to it would be read as
            # the answer to the browser's next request.
            pass
        finally:
            writer.close()

    async def read(self, reader, writer):
        """The request, or None when it was no good; that is answered already."""
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), self.idle_timeout)
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {}
            for line in lines[1:]:
                name, sep, value = line.partition(":")
                if sep:
                    headers[name.strip().lower()] = value.strip()
            length = int(headers.get("content-length", "0"))
        except (asyncio.LimitOverrunError, ValueError):
            await self.send(writer, 400, {"error": "bad request"})
            return None
        path, _, query = target.partition("?")
        path = path.rstrip("/") or "/"
        ours = path.startswith("/page/")
        if ours:
            path = "/api/" + path[len("/page/"):]
        album = ALBUM.fullmatch(path)
        picture, backup = method == "POST" and album and album[2] == "picture", method == "POST" and ours and path == "/api/settings/backup-file"
        large = picture or backup
        if length > (MAX_COVER if picture else LARGEST_BACKUP if backup else 1024):
            await self.send(writer, 413, {"error": "body too large"})
            return None
        body = await asyncio.wait_for(reader.readexactly(length), 5) if length > 0 and not large else b""
        client = (writer.get_extra_info("peername") or ("?",))[0]
        return Request(reader, writer, client, method, path, ours, urllib.parse.parse_qs(query, keep_blank_values=True), headers, body, max(0, length) if large else 0)

    async def send(self, writer, status, body, cors=None, cookie=None):
        data = (json.dumps(body, indent=1) + "\n").encode() if body is not None else b""
        head = ["Connection: close", "Cache-Control: no-store", "X-Content-Type-Options: nosniff", f"Content-Length: {len(data)}"]
        if body is not None:
            head.append("Content-Type: application/json; charset=utf-8")
        if cookie:
            head.append(f"Set-Cookie: {cookie}")
        if cors:
            head += [f"Access-Control-Allow-Origin: {cors}", "Access-Control-Allow-Methods: GET",
                     "Access-Control-Allow-Headers: Authorization", "Vary: Origin"]
        await self.write(writer, status, head, data)

    async def page(self, writer, data, kind="text/html; charset=utf-8", policy=WATCH_POLICY, keep="no-store", status=200, more=()):
        if BRANCH and kind.startswith("text/html"):
            data += (f'<div style="position:fixed;z-index:1;right:max(10px,env(safe-area-inset-right));bottom:max(8px,env(safe-area-inset-bottom));'
                     f'font:11px system-ui,sans-serif;color:#fff;opacity:.35;pointer-events:none">{html.escape(BRANCH)}</div>').encode()
        await self.write(writer, status, [
            *more, "Connection: close", f"Cache-Control: {keep}", "X-Content-Type-Options: nosniff", f"Content-Type: {kind}",
            f"Content-Security-Policy: {policy}", "Referrer-Policy: no-referrer", f"Content-Length: {len(data)}"], data)

    @staticmethod
    async def write(writer, status, head, data):
        writer.write(("\r\n".join([f"HTTP/1.1 {status} {STATUS_TEXT[status]}", *head]) + "\r\n\r\n").encode() + data)
        await writer.drain()

    async def file(self, writer, file):
        """A file to download, in pieces. The page's link names it."""
        with open(file, "rb") as opened:
            await self.write(writer, 200, ["Connection: close", "Cache-Control: no-store", "X-Content-Type-Options: nosniff", "Content-Type: application/octet-stream",
                                           "Content-Disposition: attachment", f"Content-Length: {os.fstat(opened.fileno()).st_size}"], b"")
            while piece := await asyncio.to_thread(opened.read, 65536):
                writer.write(piece)
                await asyncio.wait_for(writer.drain(), 60)

    def bearer(self, headers, change=False):
        """Whether the request has a key that may read, or change things too."""
        given = headers.get("authorization", "")
        given = given[7:].strip() if given.startswith("Bearer ") else ""
        return bool(given) and (self.control_token is not None and hmac.compare_digest(given.encode(), self.control_token.encode())
                                or (not change or self.setting("api_control", False)) and self.login is not None
                                and self.setting("api", "open") != "off" and self.login.has_key(given))

    def setting(self, name, default):
        return self.settings.settings.get(name) if self.settings else default

    @property
    def controllable(self):
        """Whether other programs may change things."""
        return self.setting("api", "open") != "off" and (self.control_token is not None or self.setting("api_control", False))

    def refusal(self, request, cover):
        """(status, error) for someone who may not see this, or None."""
        path, headers, api = request.path, request.headers, self.setting("api", "open")
        if self.login and self.login.signed_in(headers):
            self.login.trust(name for name in request.names if not at_home(name))
            if request.ours or cover or api != "off":
                return None
        private = self.setting("ask_password", False)
        if cover:  # also the Tuneshine's, which cannot send a key
            return (401, "sign in first" if request.ours else "key required") if private and not self.bearer(headers) else None
        # Any website can give its own name this receiver's address, and then read it in a browser at home (DNS rebinding). It can't
        # sign in, so a name of the internet is good once somebody did there. A browser always sends a name.
        private = private or not self.known(request)
        if request.ours:
            if path in ("/api/login", "/api/welcome") or path.startswith("/api/settings"):  # these check for themselves
                return None
            return (401, "sign in first") if private or not self.setting("pages", True) or path in ("/api/log", "/api/status") else None
        if api == "off":
            return 403, "the API is off: it can be turned on in the settings"
        return (401, "key required") if (api == "on" or private) and not self.bearer(headers) else None

    def known(self, request):
        """Whether it was opened under an address, a name of home, or one that somebody signed in under."""
        return all(not name or at_home(name) or self.login and name in self.login.names for name in request.names)

    def tries(self, request):
        """Where its wrong passwords count. Under a strange name apart, or a website could use up the tries of whoever lives here."""
        return request.client, bool(self.known(request))

    def close_streams(self):
        """End every live stream: who may still look asks again."""
        for sub in list(self.hub.subscribers):
            self.hub.drop(sub)

    def allowed_origin(self, headers):
        """The Access-Control-Allow-Origin value for this request's page, or None to let the browser refuse."""
        if "*" in self.cors:
            return "*"
        origin = headers.get("origin")
        return origin if origin and origin in self.cors else None

    async def route(self, request):
        writer, method, path, ours = request.writer, request.method, request.path, request.ours
        if path in SIGNING or path == "/watch":
            await self.open_page(writer, method, path)
            return
        if path == "/" and request.html:  # someone who typed the address
            await self.page(writer, LOST, status=302, more=["Location: " + ("/welcome" if self.login and self.login.first else "/timeline" if self.setting("pages", True) else "/settings")])
            return
        album, kept = ALBUM.fullmatch(path), COVER.fullmatch(path)
        cover = bool(kept or album and album[2] == "cover")
        cors = None if ours or path in CONTROL else self.allowed_origin(request.headers)
        changing = self.changing(request, album)
        if path in ("/", "/api") or path.startswith("/api/"):
            refused = self.refusal(request, cover)
            # Not here: a browser asks for OPTIONS without the key, and what changes things checks for itself, counting wrong keys.
            if refused and not (refused[0] == 401 and (method == "OPTIONS" or changing and not ours)):
                # An old page, open since before an update, only learns from this that there are others (fresh.js).
                await self.send(writer, refused[0], {"error": refused[1]} | ({"pages": PAGES} if path == "/api/now" else {}), cors)
                return
        if changing:
            await changing()
        elif method == "OPTIONS":
            await self.send(writer, 204, None, cors)
        elif ours and path == "/api/login":
            await self.sign_in(request)
        elif ours and path == "/api/welcome" and self.login:
            await self.welcome(request)
        elif ours and self.push and path == "/api/alert":  # sw.js asks what an alert is about
            await self.send(writer, 200, {"test": self.push.about(), "minutes": self.hub.spinning()})
        elif ours and self.settings and (path == "/api/settings" or path.startswith("/api/settings/")):
            await self.settings.handle(request, path[len("/api/settings/"):])
        elif path not in ENDPOINTS and path not in ("/", "/api") and path not in SHARED and not cover:
            if request.html and not path.startswith("/api"):
                await self.page(writer, LOST, status=404)
            else:
                await self.send(writer, 404, {"error": "not found"}, cors)
        elif method != "GET":
            await self.send(writer, 405, {"error": "read-only: use GET"}, cors)
        elif path in SHARED:
            file, kind, keep = SHARED[path]
            await self.page(writer, file.read_bytes(), kind, keep=keep)
        elif cover:
            image = await (self.stored_cover(kept[1]) if kept else self.saved_cover(album[1]))
            if image:
                await self.page(writer, image[0], image[1], "default-src 'none'", "private, max-age=604800")
            else:
                await self.send(writer, 404, {"error": "not found"}, cors)
        elif path == "/api/events":
            await self.stream(request, cors)
        else:
            await self.send(writer, 200, await self.look(request), cors)

    async def open_page(self, writer, method, path):
        if method != "GET":
            await self.send(writer, 405, {"error": "use GET"})
        elif path not in ("/settings", "/welcome") and not self.setting("pages", True):
            await self.page(writer, NO_PAGES, status=404)
        elif path == "/watch":
            await self.page(writer, WATCH_PAGE.read_bytes())
        else:
            await self.page(writer, SIGNING[path].read_bytes(), policy=(SETTINGS_POLICY if path == "/settings" else WATCH_POLICY) + "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

    def changing(self, request, album):
        """What handles a request that changes something, or shows what only those see who may; None for any other request."""
        method, path = request.method, request.path
        if path in CONTROL and not request.ours:
            return lambda: self.control(request, CONTROL[path])
        if album and (method not in ("GET", "OPTIONS") or album[2] in ("covers", "copies", "pressings")):
            return lambda: self.change_album(request, album[1], album[2])
        if method == "OPTIONS":
            return None
        if path == "/api/albums/find":
            return lambda: self.find_albums(request)
        play = PLAY.fullmatch(path)
        if not play:
            return None
        ids = [int(i) for i in play[1].split(",")]
        return lambda: self.move_plays(request, ids, play[2]) if play[2] else self.change_play(request, ids)

    async def look(self, request):
        """What there is to see at an address of the API."""
        path = request.path
        if path == "/api/now":
            return {**self.hub.snapshot(self.hub.streaming()), "pages": PAGES}
        if path == "/api/history":
            return {"plays": self.hub.plays(request.number("limit", 20, 200), request.number("before", 0, 2 ** 62))}
        if path == "/api/timeline":
            return await self.timeline(request.number("before", 0, 2 ** 62))
        if path == "/api/albums":
            albums = await asyncio.to_thread(self.shelf) if self.saved else []
            self.renew(album["release_group"] for album in albums if "discogs" in album)
            return {"albums": albums, "flip": self.flips(), **self.offered()}
        if path == "/api/status":
            return self.status()
        if path == "/api/log":
            since = request.number("since", 0, 2 ** 62)
            if since >= self.hub.next_id:  # from before a restart, after which the ids begin anew
                since = 0
            events = [e for e in self.hub.log if e["id"] > since]
            return {"events": events[max(0, len(events) - request.number("limit", 100, 500)):]}
        return {"name": "GrooveSignal", "endpoints": ENDPOINTS, "control": sorted(CONTROL) if self.controllable else []}

    async def saved_cover(self, group_id):
        return await asyncio.to_thread(self.saved.cover, group_id) if self.saved else None

    async def stored_cover(self, name):
        image = self.settings.fetched(name) if self.settings else None
        return image or (await asyncio.to_thread(self.cache.cover, name) if self.cache else None)

    def status(self):
        r, q = self.receiver, self.quiet
        return {"microphone": {"online": r.control is not None, "mode": r.mode, "streaming": r.active is not None,
                               "level": self.hub.level, "network_gaps": self.hub.network_gaps,
                               **({"muted_at": q.muted_at and iso(q.muted_at), "muted_after": q.muted_after,
                                   "mutes_in": q.left()} if q else {})},
                "recognition": {"provider": self.info.get("recognition", "off"),
                                "lookups": self.hub.lookups()},
                "display": self.covers.name if self.covers else "off",
                "albums": "musicbrainz" if self.covers and self.covers.albums else "off",
                "control": self.controllable,
                "history": {"saved": self.hub.history.state == "ok", "state": self.hub.history.state, "plays": self.hub.history.count()},
                "uptime": round(self.hub.clock() - self.hub.started), "revision": self.info.get("revision"),
                "memory_mb": memory()}

    async def stream(self, request, cors):
        reader, writer = request.reader, request.writer
        # Who only looks gets what plays, and that something happened, but not what the log says about it, nor how loud the room is.
        all_of_it = not request.ours or bool(self.login and self.login.signed_in(request.headers))
        sub = self.hub.subscribe(all_of_it and request.params.get("level", ["0"])[0] in ("1", "true", "yes"))
        if sub is None:
            await self.send(writer, 503, {"error": "too many live listeners"}, cors)
            return
        queue = sub[0]

        async def watch():
            # A page that was left frees its place at once. Found only at the next keepalive, going back and forth between
            # pages used up all places, and a browser does not ask again after a 503.
            try:
                while await reader.read(1024):
                    pass
            except OSError:
                pass
            self.hub.drop(sub)

        watching = asyncio.create_task(watch())
        try:
            allow = f"Access-Control-Allow-Origin: {cors}\r\nVary: Origin\r\n" if cors else ""
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
                         b"X-Content-Type-Options: nosniff\r\n" + allow.encode() + b"\r\nretry: 5000\n\n")
            writer.write(self.frame(self.now_event()))
            await asyncio.wait_for(writer.drain(), STUCK)
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), self.keepalive)
                except TimeoutError:
                    writer.write(b": keepalive\n\n")
                else:
                    if event is None:  # it left, or fell too far behind
                        return
                    writer.write(self.frame(event if all_of_it or event["event"] == "now" else {k: event[k] for k in ("event", "id", "time")}))
                await asyncio.wait_for(writer.drain(), STUCK)
        finally:
            watching.cancel()
            self.hub.unsubscribe(sub)
            writer.transport.abort()  # close() would wait for one that reads nothing

    @staticmethod
    def frame(event):
        return f"id: {event['id']}\nevent: {event.get('event', 'message')}\ndata: {json.dumps(event)}\n\n".encode()

    # Changing things.
    async def may_change(self, request, action, offered=True):
        """Whether the request has the pages' sign-in or a key that may change things; answers it when it does not go on. action: what
        it is called in the log, None for the wrong method. offered: whether there is such a thing here."""
        writer = request.writer
        if not offered or not (self.controllable or self.login and self.login.ready):
            await self.send(writer, 404, {"error": "not found"})
        elif not action:
            await self.send(writer, 405, {"error": "method not allowed"})
        elif not (self.login and self.login.signed_in(request.headers)):
            return await self.authorized(request, action)
        elif request.method != "GET" and not request.same_site:
            await self.send(writer, 403, {"error": "change this from the receiver's own page"})
        else:
            return True
        return False

    async def finish(self, request, action, work, unknown=None, **about):
        """Do the work, note it in the log and answer with what it gives; when that is nothing, it was about something unknown."""
        try:
            result = await work
            if result:
                status = 200 if result.get("ok", True) else 400
            else:
                status, result = 404, {"ok": False, "error": unknown}
        except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as error:
            what = f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else type(error).__name__
            status, result = 502, {"ok": False, "error": f"could not finish: {what}"}
        self.report(event="api_command", command=action, client=request.client, ok=status == 200, **about, error=result.get("error"))
        await self.send(request.writer, status, result)

    async def change_album(self, request, group_id, part):
        """POST saves an album or changes its cover ({"cover": "<id from /covers>"}), DELETE forgets it, POST {"undo": true} puts it back, and
        GET .../covers lists the covers to choose from. POST .../disc ({"disc": "cd"}) sets what the timeline shows it as; null forgets what was chosen.
        GET .../copies lists the copies there are, POST sets the ones someone has ({"copies": [...]}) or which plays ({"playing": 1}).
        GET .../pressings?q= looks for someone's record on Discogs, POST {"id": its number there} adds its sides to the copies there are.
        POST .../picture with a JPEG makes that the cover."""
        action = ALBUM_ACTIONS.get((request.method, part))
        if not await self.may_change(request, action, self.saved is not None and part != "cover"):
            await request.drop()
            return
        if action == "set_picture":
            image, request.unread = await asyncio.wait_for(request.reader.readexactly(request.unread), 30), 0
            await self.finish(request, action, self.set_picture(group_id, image), "unknown album", release_group=group_id)
            return
        try:
            sent = json.loads(request.body) if request.body else {}
            choice, disc = sent.get("cover"), sent.get("disc")
            if choice is not None and choice != "album" and not saved.ID.fullmatch(choice):
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            await self.send(request.writer, 400, {"error": "cover must be an id from /covers"})
            return
        if action == "set_disc" and disc not in DISCS and not ("disc" in sent and disc is None):
            await self.send(request.writer, 400, {"error": f"disc must be {', '.join(DISCS)} or null"})
            return
        if part == "pressings":
            await self.finish(request, action, self.pressings(group_id, action, request.search, sent.get("id")), "unknown album", release_group=group_id)
            return
        looked = False
        if action == "list_copies" and self.saved.get(group_id):
            known, wait = self.saved.vinyl(group_id), request.params.get("wait") == ["1"]
            if known is None:
                looked = await self.look_up_sides(group_id)  # slow, so it keeps nobody waiting who saves
            else:
                looked = await self.compare(group_id, wait)
            if looked is True:
                looked = bool(self.saved.vinyl(group_id))
            if seeking := self.ask_sides(group_id):
                if not (await asyncio.wait({seeking}, timeout=None if wait else SOON))[0]:
                    looked = None  # the page asks again, and waits then
                elif wait:
                    looked = True

        async def work():
            from_discogs = action == "save_album" and not sent.get("undo") and group_id.startswith(DISCOGS) and not self.saved.get(group_id)
            if from_discogs:
                try:
                    from_discogs = await self.settings.discogs.release(int(group_id[len(DISCOGS):]), whole=True) if self.settings else None
                except ValueError as error:
                    return {"ok": False, "error": str(error)}
            if action == "covers":  # slow too, and changes nothing
                return {"covers": await asyncio.to_thread(regroup.covers, self.musicbrainz, group_id)}
            async with self.saving:
                if action == "list_copies":
                    return self.saved.get(group_id) and self.list_copies(group_id) | ({} if looked is False else {"looked": looked})
                if action == "set_copies":
                    return self.saved.get(group_id) and self.set_copies(group_id, sent)
                if action == "set_disc":
                    if disc:
                        await asyncio.to_thread(self.saved.set_disc, group_id, disc)
                    else:  # "Detect automatically"
                        self.detect_again(group_id)
                        self.saved.set_disc(group_id, None)  # not in a thread, as with set_copies
                        self.again()
                    self.tell_now()
                    return {"ok": True, "disc": disc}
                if action == "forget_album":
                    result = {"ok": True} if await asyncio.to_thread(self.saved.forget, group_id) else None
                    self.sought.pop(group_id, None)
                else:
                    if sent.get("undo") is True:
                        album = await asyncio.to_thread(self.saved.undo, group_id)
                    elif from_discogs:
                        album = await self.add_release(group_id, from_discogs)
                        if not album:
                            return {"ok": False, "error": FULL}
                    else:
                        album = await asyncio.to_thread(self.saved.save, self.musicbrainz, group_id, choice)
                    result = album and {"ok": True, "title": album.title, "artist": album.artist, "cover": saved.public(album.art),
                                        "saved_cover": album.local_cover, "release_group": album.group_id}
                self.again()
                self.tell_now()  # its year comes or goes
                return result
        await self.finish(request, action, work(), "unknown album", release_group=group_id)

    async def add_release(self, group_id, found, strict=False):
        """Save an album from Discogs (discogs.release). It is the very one they have, next to those ticked before. strict: see Saved.saved_as.
        None, and nothing is saved, when that album has as many copies as there can be."""
        copy, album = {"kind": "record", "sides": saved.counted(found["sides"])}, await asyncio.to_thread(self.saved.saved_as, found, strict)
        ticked = self.ticked(album.group_id if album else group_id)[0]  # one removed and saved again has its copies still
        if len(ticked) >= MOST_COPIES and copy["sides"] not in [one["sides"] for one in ticked if one["kind"] == "record"]:
            if album:
                return None
            ticked = ticked[:MOST_COPIES - 1]
        album = await asyncio.to_thread(self.saved.add_release, self.musicbrainz, group_id, found, strict)
        self.renewed[found["number"]] = self.hub.clock(), self.settings.discogs.kept
        self.anew(album.group_id)
        self.set_copies(album.group_id, {"copies": [*ticked, copy]})  # a set of more than 26 sides is saved without
        return album

    async def set_picture(self, group_id, image):
        if not image.startswith(b"\xff\xd8\xff"):
            return {"ok": False, "error": "the picture must be a JPEG"}
        async with self.saving:
            if not await asyncio.to_thread(self.saved.set_picture, group_id, image):
                return None
            self.again()
            self.tell_now()
        return {"ok": True}

    async def pressings(self, group_id, action, text, number):
        album, discogs = self.saved.get(group_id), self.settings and self.settings.discogs
        if not album or not discogs:
            return None
        try:
            if action == "find_pressings":
                return {"pressings": await discogs.find(text, album.artist, album.title)}
            if type(number) is not int or number < 1:
                raise ValueError("id must be a release's number on Discogs")
            found = await discogs.release(number, instead=" Enter its sides instead.")
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        async with self.saving:
            lacks = await asyncio.to_thread(self.saved.lacks, group_id, found)
            if lacks:
                return {"ok": False, "error": f"Discogs lists only {lacks[0]} of the {lacks[1]} songs for that one. Pick another version, or search for the number on your sleeve."}
            if not await asyncio.to_thread(self.saved.add_pressing, group_id, found):
                return {"ok": False, "error": "That's a different album: most of its songs aren't on this one."}
            self.renewed[number] = self.hub.clock(), discogs.kept
            self.anew(group_id)
            self.again()
            self.tell_now()
        return {"ok": True, "sides": saved.counted(found["sides"])}

    def renew(self, group_ids):
        """Discogs wants nothing shown that is more than six hours behind its site. So what someone picked there is asked for again when a
        page shows it, once in six hours, whoever looks. What is kept stays when Discogs doesn't answer. From the event loop."""
        discogs, now, wanted = self.settings and self.settings.discogs, self.hub.clock(), {group_id for group_id in group_ids if group_id}
        self.fill_in(wanted)
        if not wanted or not self.saved or not discogs or not discogs.kept or discogs.refused:
            return
        due = [(group_id, number) for group_id, number in self.saved.pressings() if group_id in wanted and (
            number not in self.renewed or now - self.renewed[number][0] >= FRESH or self.renewed[number][1] is not discogs.kept)]  # connected anew
        self.renewed.update((number, (now, discogs.kept)) for _, number in due)
        self.stale += due
        if self.stale and (not self.renewing or self.renewing.done()):
            self.renewing = asyncio.get_running_loop().create_task(self.ask_discogs(discogs))

    async def ask_discogs(self, discogs):
        while self.stale:
            group_id, number = self.stale.pop(0)
            try:
                if discogs.refused or not discogs.kept:
                    self.stale.clear()
                    break
                if (group_id, number) not in self.saved.pressings():
                    continue
                found = await discogs.release(number)
                async with self.saving:
                    if await asyncio.to_thread(self.saved.update_pressing, group_id, found):
                        self.anew(group_id)
                        self.again()
                        self.tell_now()
            except ValueError:  # Discogs is away, or no longer has it
                self.renewed[number] = self.hub.clock() - FRESH + RETRY, discogs.kept
            except sqlite3.Error as error:
                self.report(event="saved_album", outcome="error", error=f"Discogs: {type(error).__name__}: {error}"[:120])
            await asyncio.sleep(PAUSE)

    def ask_sides(self, group_id):
        """MusicBrainz doesn't tell the sides of a saved record, or has none of it, and nobody picked theirs: Discogs is asked, as sides and a
        countdown have to be there without anyone's doing (Alexandria the Great). Once in six hours. Gives the task that did or does, or None."""
        discogs, now, running = self.settings and self.settings.discogs, self.hub.clock(), self.seeking.get(group_id)
        if running and not running.done():
            return running
        again, account = self.sought.get(group_id, (now, None))
        if not discogs or not discogs.kept or discogs.refused or now < again and account is discogs.kept:
            return running
        if not self.without_sides(group_id) or not self.saved.get(group_id) or self.ticked(group_id)[0] or self.shown(self.saved.discs().get(group_id)) != "record":
            return None
        self.sought[group_id] = now + FRESH, discogs.kept
        self.seeking[group_id] = asyncio.get_running_loop().create_task(self.find_sides(discogs, self.saved.get(group_id)))
        return self.seeking[group_id]

    def detect_again(self, group_id):
        """Before its copies go: what was picked may have taken away the sides Discogs told."""
        if self.ticked(group_id)[0]:
            self.sought.pop(group_id, None)
            self.afresh.add(group_id)

    def without_sides(self, group_id):
        """Whether an album's sides are known from nowhere, or only from Discogs and to be detected again."""
        return self.saved.sides(group_id) == [] or group_id in self.afresh and self.saved.vinyl(group_id) == [] and not group_id.startswith(DISCOGS)

    async def find_sides(self, discogs, album):
        group_id, told = album.group_id, lambda **more: self.report(event="discogs", release_group=album.group_id, album=album.title, **more)
        try:
            found = await discogs.divided(album.artist, album.title, lambda release: bool(release["sides"]) and self.saved.tells(group_id, release))
            async with self.saving:
                if self.ticked(group_id)[0] or not self.without_sides(group_id):  # someone was faster
                    return
                if found and await asyncio.to_thread(self.saved.add_pressing, group_id, *reversed(found)):  # the last one added comes first
                    self.renewed.update((release["number"], (self.hub.clock(), discogs.kept)) for release in found)
                self.afresh.discard(group_id)
            told(outcome="found" if found else "none", sides=[saved.counted(release["sides"]) for release in found])
            self.show_anew(group_id, found)
        except ValueError as error:  # Discogs is away
            self.sought[group_id] = self.hub.clock() + RETRY, discogs.kept
            told(outcome="error", error=str(error))
        except sqlite3.Error as error:
            self.report(event="saved_album", outcome="error", error=f"Discogs: {type(error).__name__}: {error}"[:120])

    def fill_in(self, group_ids):
        """Look up at MusicBrainz what albums saved from Discogs lack: how long the songs are, as there is no countdown without, and a
        cover. Once an hour, as MusicBrainz may not know, or not answer."""
        now = self.hub.clock()
        due = [group_id for group_id in group_ids if self.saved and now - self.filled.get(group_id, -FRESH) > 3600 and self.saved.lacking(group_id)]
        if due:
            self.filled.update(dict.fromkeys(due, now))
            with contextlib.suppress(RuntimeError):  # no loop: a test
                self.filling = asyncio.get_running_loop().create_task(self.ask_musicbrainz(due))

    async def ask_musicbrainz(self, group_ids):
        for group_id in group_ids:
            try:
                known = self.saved.lacking(group_id)
                other, lengths = known and await asyncio.to_thread(regroup.twin, self.musicbrainz.aside(), *known) or (None, [])
                if not other:
                    continue
                async with self.saving:
                    done = await asyncio.to_thread(self.saved.measure, group_id, [song[0] for song in known[0].listing[0]], lengths)
                self.show_anew(group_id, done)
                album = self.saved.get(group_id)  # gone by now, or someone picked a cover
                if album and self.saved.bare(album):  # not while saving: it can take a minute, and the pages wait for that
                    self.show_anew(group_id, await asyncio.to_thread(self.saved.find_cover, self.musicbrainz, group_id, f"release-group/{other}"))
            except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as error:
                self.report(event="saved_album", outcome="error", error=f"from MusicBrainz: {type(error).__name__}: {error}"[:120])

    def show_anew(self, group_id, changed):
        if changed:
            self.anew(group_id)
            self.again()
            self.tell_now()

    def list_copies(self, group_id):
        ticked, _ = self.ticked(group_id)
        known, songs = self.saved.known_copies(group_id)
        out = ticked + [copy for copy in known if which(copy) not in map(which, ticked)]
        order, editions = [*map(which, known)], self.saved.sides(group_id)
        out.sort(key=lambda copy: (copy["kind"] != "record", order.index(which(copy)) if which(copy) in order else len(order)))  # typed ones last
        changer = lambda copy: {"changer": sides.is_paired(copy, editions or [])} if sides.can_pair(copy) else {}
        names = self.saved.names()
        hint = self.hint(group_id, editions, names)
        typed = lambda copy: {"typed": True} if copy["kind"] == "record" and copy["sides"] and which(copy) not in order else {}  # in no edition
        return {"copies": [copy | changer(copy) | typed(copy) | {"have": copy in ticked} for copy in out],
                "songs": songs, "asked": self.saved.vinyl(group_id) is not None, "chosen": group_id in self.saved.discs(),
                "detected": self.detected(group_id, editions, names),
                "discogs": bool(self.settings and self.settings.discogs.kept)} | ({hint: True} if hint else {})

    def hint(self, group_id, editions, names):
        """What to say about the record someone picked: "misfit" when it was turned elsewhere (sides.misfit), "halved" when they typed the songs of each record (sides.by_record), "another" when the last listen says that it is another version (sides.another),
        "learning" while it has songs that only playing it can tell (sides.to_learn), else None."""
        (ticked, last), kept = self.ticked(group_id), self.saved.get(group_id)
        if not kept or not ticked or ticked[last]["kind"] != "record":
            return None
        plays, copy = self.known_as(self.saved.played(group_id), names), ticked[last]
        over = bool(plays) and time.time() - (plays[-1].get("began") or 0) > sides.LISTEN
        told = sides.learned(copy["sides"], kept.listing, editions or [], plays, sides.others_of(ticked, copy), over)
        if sides.misfit(copy, editions or [], kept.listing, plays, told=told):
            return "misfit"
        if sides.halved(copy, editions or [], told):
            return "halved"
        copy = sides.of(copy, editions or [], kept.listing, plays, plays, told=told)
        return "learning" if sides.to_learn(copy) else "another" if plays and sides.another(copy, plays) else None

    def detected(self, group_id, editions, names):
        """What the plays of a saved album say about the record someone has (sides.detected)."""
        kept, pairs = self.saved.get(group_id), [self.known_as(pair, names) for pair in self.saved.pairs(group_id)]
        return kept and sides.detected(editions or [], self.known_as(self.saved.played(group_id), names), pairs, kept.listing, self.unpicked(group_id, editions))

    def unpicked(self, group_id, editions):
        """Whether these are only from Discogs, and nobody said which one they have."""
        return bool(editions) and not self.saved.vinyl(group_id) and not self.ticked(group_id)[0]

    def guess(self, group_id, plays, names):
        """How many songs are on each side of a record nobody picked, None when not known. Worked out again only after something new
        was heard, as a page shows all albums."""
        editions = self.saved.sides(group_id)
        told = editions is None, plays, len(names)
        if self.guessed.get(group_id, (None,))[0] != told:
            found = self.detected(group_id, editions, names)
            self.guessed[group_id] = told, found and found["sides"]
        return self.guessed[group_id][1]

    def anew(self, group_id):
        """Its editions are others now."""
        self.guessed.pop(group_id, None)
        self.listed.pop(group_id, None)

    def by_side(self, album, copy, plays, names):
        """Saved.by_side for an album of the shelf, kept as in guess()."""
        group_id = album["release_group"]
        told = album["saved"], copy["kind"], copy["sides"], plays, len(names)
        if self.listed.get(group_id, (None,))[0] != told:
            self.listed[group_id] = told, self.saved.by_side(group_id, copy, self.known_as(self.saved.played(group_id), names))
        return self.listed[group_id][1]

    def ticked(self, group_id):
        """(the copies someone has of an album, the number of the one that played last)."""
        return self.saved.copies.get(group_id, ([], 0))

    def set_copies(self, group_id, sent):
        ticked, last = self.ticked(group_id)
        copies, playing, changer = sent.get("copies"), sent.get("playing"), sent.get("changer")
        if changer is not None:
            number = sent.get("copy")
            if type(changer) is not bool or type(number) is not int or not 0 <= number < len(ticked) or not sides.can_pair(ticked[number]):
                return {"ok": False, "error": "changer must be true or false, and copy the number of a record with four sides or more"}
            self.saved.set_changer(group_id, number, changer)
            self.again()
            self.tell_now()
            return {"ok": True, "copies": self.ticked(group_id)[0]}
        if copies is None:
            if type(playing) is not int or not 0 <= playing < len(ticked):
                return {"ok": False, "error": "playing must be the number of one of its copies"}
            newest = self.newest()[0]
            self.picked = newest and (group_id, newest["id"])
            copies = ticked
        else:
            _, songs = self.saved.known_copies(group_id)
            copies = [{"kind": c.get("kind"), "sides": c.get("sides")} if isinstance(c, dict) else None for c in copies] if isinstance(copies, list) else [None]
            copies = [c for i, c in enumerate(copies) if c not in copies[:i]]
            if len(copies) > MOST_COPIES or not all(c and right(c, songs) for c in copies):
                return {"ok": False, "error": f"a copy is a record of 2 to 26 sides with 1 to 99 songs each, a stream, or a cd (with {' or '.join(map(str, songs))} songs)"}
            had = {str(which(c)): c for c in ticked}  # one that stays keeps what was said about its records
            copies = [had.get(str(which(c)), c) for c in copies]
            before = ticked[last] if ticked else None
            stays = before in copies
            if not stays:
                self.picked = None  # the one picked is gone
            # A record ticked just now, else the one that played last: only a record tells by itself, where it is turned.
            new = [i for i, c in enumerate(copies) if c["kind"] == "record" and c not in ticked]
            if new and not (stays and before["kind"] == "record"):
                playing = new[0]
            else:
                playing = copies.index(before) if stays else 0
        if not copies:
            self.detect_again(group_id)
        self.saved.set_copies(group_id, copies, playing)  # not in a thread: copy() may do the same at that moment
        self.again()
        self.tell_now()
        return {"ok": True, "copies": copies}

    def shelf(self):
        """The saved albums, with what they are shown as, the copies someone has, when they were played, and for a record without a
        picked copy the sides it seems to have."""
        discs, heard, plays, names = self.saved.discs(), self.saved.heard(), self.saved.counts(), self.saved.names()
        out = self.saved.list()
        for album in out:
            group_id = album["release_group"]
            album["last"] = heard.get(group_id)
            album["copies"], playing = self.ticked(group_id)
            album["disc"] = self.shown(discs.get(group_id))
            album["sides"] = self.guess(group_id, plays.get(group_id), names) if album["disc"] == "record" and not album["copies"] else None
            copy = album["copies"][playing] if album["copies"] else {"kind": "record", "sides": album["sides"]}
            found = copy["sides"] is not None and self.by_side(album, copy, plays.get(group_id), names)
            if found:  # the songs on that copy: Ella's Cole Porter Song Book has 32, its most common edition 16
                by_side, others, inferred = found
                album["songs"] = [title for side in by_side for title in side]
                album["tracks"] = len(album["songs"])
                if album["copies"]:
                    album["songs_on"] = playing
                if copy["kind"] == "record":
                    album["on_sides"], album["others"], album["inferred"] = [len(side) for side in by_side], others, inferred
        return out

    async def find_albums(self, request):
        """GET ?q= searches MusicBrainz for albums to save, also ones never played; &wide=1 for what comes near, singles and bootlegs too, &discogs=1 for records on
        Discogs instead. discogs in the answer: whether it is connected."""
        action = "find_albums" if request.method == "GET" else None
        if not await self.may_change(request, action, self.can_save):
            return
        self.finding = mine = object()  # as in find_for
        discogs = self.settings and self.settings.discogs

        async def work():
            if request.params.get("discogs") != ["1"]:
                found = await asyncio.to_thread(regroup.to_save, self.musicbrainz, request.search, lambda: self.finding is mine, request.params.get("wide") == ["1"])
                return found | {"discogs": bool(discogs and discogs.kept)}
            try:
                found = await discogs.find(request.search, "", "") if discogs and request.search else []
            except ValueError as error:
                return {"ok": False, "error": str(error)}
            return {"albums": [self.on_discogs(one) for one in found], "loose": True, "more": False, "discogs": True}
        await self.finish(request, action, work())

    def on_discogs(self, one):
        """A release as the albums page lists it. Its title there is "Artist - Title"."""
        artist, _, title = one["title"].partition(" - ") if " - " in one["title"] else ("", "", one["title"])
        group_id = album_id(one["id"])
        kept = self.saved.get(group_id)
        return dict(release_group=group_id, title=title, artist=artist, year="", saved=bool(kept), url=one["url"], type="",
                    pressing=" \u00b7 ".join(filter(None, (one["catno"], one["label"], f"{one['country']} {one['year']}".strip(), one["format"]))), cover=kept and (saved.cover_path(group_id, kept.art) if kept.local_cover else kept.art) or None)

    async def change_play(self, request, play_ids):
        """DELETE takes a wrongly recognized song or all songs of an album off the timeline, POST puts them back."""
        action = PLAY_ACTIONS.get((request.method, None))
        if not await self.may_change(request, action):
            return
        done = self.hub.history.remove(*play_ids, removed=request.method == "DELETE")
        if done:
            self.again()
            self.tell_now()
        status, error = (200, None) if done else (404, "unknown play") if done is not None else (503, "could not store it")
        self.report(event="api_command", command=action, client=request.client, ok=status == 200, plays=play_ids, error=error)
        await self.send(request.writer, status, {"ok": True} if done else {"ok": False, "error": error})

    async def move_plays(self, request, play_ids, part):
        """GET .../albums lists albums these songs may be from, the best first (?q= searches instead, ?near= has the plays around
        them; ?known=1 leaves out MusicBrainz, ?discogs=1 searches there, and ?discogs=<id of one found> tells its songs). POST .../album {"release_group": id, "save": true} puts them on that one; songs it does not list stay on their
        own, unless "all" is true; without a release_group (null) all do. One from Discogs is always saved. {"undo": key}, with the key it answered, takes that back."""
        action = PLAY_ACTIONS.get((request.method, part))
        if not await self.may_change(request, action, self.can_save):
            return
        try:
            sent = json.loads(request.body) if request.body else {}
            group_id, key = sent.get("release_group"), sent.get("undo")
            near = [int(i) for i in (request.params.get("near") or [""])[0].split(",") if i]
            if len(play_ids) + len(near) > MOST:
                raise ValueError
            if part == "album" and not (key in self.moves if key else "release_group" in sent and (group_id is None or saved.ID.fullmatch(group_id))):
                raise ValueError
        except (ValueError, AttributeError, TypeError):
            await self.send(request.writer, 400, {"error": NO_MOVE})
            return
        plays, around = self.hub.history.some(play_ids), self.hub.history.some(near)

        async def work():
            if not plays:
                return None
            discogs, everything = self.settings and self.settings.discogs, bool(sent.get("all"))
            if part == "albums" and "discogs" not in request.params:
                return await self.find_for(plays, around, request.search, "known" in request.params) | {"discogs": bool(discogs and discogs.kept)}
            one = request.params["discogs"][0] if part == "albums" else group_id
            found = None
            if part == "albums" or one and one.startswith(DISCOGS) and not self.saved.get(one):
                try:
                    if one == "1":
                        found = await discogs.find(request.search, "", "") if discogs and request.search else []
                        return {"albums": [self.on_discogs(release) for release in found], "discogs": True}
                    if not discogs or not saved.ID.fullmatch(one) or not one.startswith(DISCOGS) or not one[len(DISCOGS):].isdecimal():
                        return None
                    found = await discogs.release(int(one[len(DISCOGS):]), whole=part == "album")
                except ValueError as error:
                    return {"ok": False, "error": str(error)}
            if part == "albums":
                return {"albums": [regroup.pressing(self.saved, self.known_as(plays), self.known_as(around), one, found)], "discogs": True}
            async with self.saving:
                if key:
                    return await self.move_back(key)
                if found and not self.saved.get(group_id):  # or another screen saved it meanwhile
                    # Or the one saved before that it is a copy of. They picked this one by its name.
                    album = await self.add_release(group_id, found, strict=True)
                    if not album:
                        return {"ok": False, "error": FULL}
                    return await self.move(plays, album.group_id, False, everything, around, added=album.group_id == group_id)
                return await self.move(plays, group_id, bool(sent.get("save")), everything, around)
        await self.finish(request, action, work(), "unknown play or album", plays=play_ids, release_group=group_id)

    async def find_for(self, plays, around, text, known):
        mine = object()
        if not known:
            self.finding = mine  # typing on starts another search; the ones before it stop asking
        return {"albums": await asyncio.to_thread(regroup.find, self.musicbrainz, self.known_as(plays), self.known_as(around), text,
                                                  known, lambda: known or self.finding is mine)}

    async def move(self, plays, group_id, save, everything, near=(), added=False):
        """added: it was saved for this, so taking it back forgets it."""
        if group_id:
            found = await asyncio.to_thread(regroup.move, self.musicbrainz, self.saved, self.known_as(plays), group_id, save, everything,
                                            self.known_as(near))
        else:
            found = regroup.loosen(plays), False, []
        fields, kept, named = found or ({}, False, [])
        result = found and {"ok": True, "undo": secrets.token_hex(8), "title": next((f["album"] for f in fields.values() if f["release_group"] == group_id), None), "saved": bool(group_id and self.saved.get(group_id)), "release_group": group_id,
                            "moved": sum(f["release_group"] == group_id for f in fields.values())}
        if found:
            before = {p["id"]: {k: p[k] for k in ("release_group", "album", "cover", "chosen")} for p in plays if p["id"] in fields}
            self.moves = dict([*self.moves.items(), (result["undo"], (before, group_id if kept or added else None, named))][-20:])
        await self.moved(fields)
        return result

    async def move_back(self, key):
        if key not in self.moves:  # used while this one waited
            return {"ok": False, "error": NO_MOVE}
        fields, kept, named = self.moves[key]
        if kept:
            await asyncio.to_thread(self.saved.forget, kept)
        for pair in named:
            self.saved.uncall(*pair)
        await self.moved(fields)
        del self.moves[key]
        return {"ok": True}

    def known_as(self, plays, names=None):
        """Plays with the names albums print for their recordings, as the timeline has them."""
        names = self.saved.names() if names is None else names
        return [p | {"also": names.get(p["isrc"], frozenset())} for p in plays]

    async def moved(self, fields):
        """Store the album of plays moved by hand; what plays now follows when it is one of them."""
        for play_id, values in fields.items():
            self.hub.history.update(play_id, **values)
        self.again()
        for song in (self.hub.now, self.hub.confirmed):
            if song and song.get("play") in fields:
                song.update(fields[song["play"]], saved_cover=None)
        last = self.hub.history.plays(5)
        if self.covers and last and last[0]["id"] in fields:
            await asyncio.to_thread(self.covers.adopt, last, ago)
        self.tell_now()

    @property
    def songs_only(self):
        return self.setting("mode", "albums") == "songs"

    @property
    def can_save(self):
        return self.saved is not None and not self.songs_only

    def microphone(self):
        """What the pages show of it. The synthetic sender has no control link, so its mode is not known."""
        r, q = self.receiver, self.quiet
        if r is None or r.control is None:
            return {"microphone": "offline" if r and r.active is None else None, "muted_after": None}
        return {"microphone": r.mode, "muted_after": q.muted_after if q and r.mode != "unmuted" else None}

    def now_event(self):
        return self.hub.stamp({"event": "now", **self.hub.snapshot(self.hub.streaming())})

    def tell_now(self):
        """Let open pages know at once that what they show has changed, without a new song."""
        self.hub.publish(self.now_event())

    def seasonal(self):
        """Whether the pages show the snow: False, True for the days around New Year, or "winter"."""
        return self.setting("seasonal", False) and ("winter" if self.setting("winter", False) else True)

    def flips(self):
        return self.setting("flip", False)

    def shown(self, kind):
        """What an album for which this kind of disc was picked, or none, is shown as."""
        return self.settings.settings.disc(kind) if self.settings else kind or DISCS[0]

    def offered(self):
        """What the pages with albums offer: saving them, and the kinds of disc to choose from."""
        return {"can_save": self.can_save, "discs": self.setting("discs", [DISCS[0]])}

    def disc(self, song):
        """What slides out of the cover on the now-playing page, or None when that shows the cover alone."""
        shown = self.setting("watch", "cover")
        if shown == "cover":
            return None
        if shown == "album":
            self.copy()  # it may be another one than last time
            # The next song keeps the disc showing until its album is known, or a CD would turn into a record for a moment.
            if self.last_disc is None or "held" not in song:
                group = song.get("release_group")
                self.last_disc = (self.saved.discs().get(group) if self.saved and group else None) or self.setting("disc", DISCS[0])
            shown = self.last_disc
        return self.shown(shown)

    def newest(self):
        """(the last play, the album it is on as the timeline has it, or None)."""
        last = self.hub.history.plays(1, removed=False)
        if not last or not self.saved or self.songs_only:
            return None, None
        # Read again for another song or album, not with every question; heard is stored when a song may be over.
        key = [last[0][k] for k in ("id", "began", "heard", "release_group")]
        if self.latest.key != key:
            item = self.grouped(self.hub.history.plays(TIMELINE_PLAYS, removed=False), False, want=False)[0][0]
            self.latest = Kept(key, item if item["type"] == "album" else None)
            self.renew([last[0]["release_group"], item.get("release_group")])
        return last[0], self.latest.value

    def settle(self):
        """The song on show is on the album the timeline has it on, with that cover, when that is a saved one; the display and the
        matching follow. Every page and event gets its song after this, so they cannot disagree."""
        song = self.hub.now
        if not song or song.get("play") is None:
            return
        last, album = self.newest()
        if not album or not album["saved"] or last["id"] != song["play"]:
            return
        fields = {"release_group": album["release_group"], "album": album["title"], "cover": album["cover"]}
        new = song.get("saved_cover") != album["saved_cover"] and saved.OWN_COVER in f"{song.get('saved_cover')} {album['saved_cover']}"
        if saved.OWN_COVER in (album["saved_cover"] or ""):
            del fields["cover"]  # each song keeps Shazam's, for others to load
        if new or any(song.get(k) != v for k, v in fields.items()):
            other = new or any(song.get(k) != fields.get(k, song.get(k)) for k in ("release_group", "cover"))
            song.update(fields, saved_cover=album["saved_cover"])
            for name in ("held", "cover_group"):
                song.pop(name, None)
            self.hub.history.update(song["play"], **fields)
            told = song["play"], fields["release_group"], fields.get("cover") or album["saved_cover"]
            if other and self.covers and self.settled != told:
                self.settled = told
                with contextlib.suppress(RuntimeError):  # no loop: a test
                    self.following = asyncio.get_running_loop().create_task(
                        asyncio.to_thread(self.covers.adopt, self.hub.history.plays(5), ago))

    def restore(self):
        """After a restart the display goes on with the album the timeline has the last song on."""
        last, album = self.newest()
        mine = album if album and album["saved"] else None
        if mine and last["release_group"] != mine["release_group"]:
            self.hub.history.update(last["id"], release_group=mine["release_group"], album=mine["title"], cover=mine["cover"])
        self.covers.restore(self.hub.history.plays(5), ago)
        if mine and self.covers.album and self.covers.album.group_id == mine["release_group"]:
            self.covers.library.sure = mine["release_group"]

    def album(self, song):
        """Seconds into the album this song is on, and its length, as if the rest plays without a break; {} when not known."""
        _, album = self.newest()
        if not album or not album["ends"] or album["release_group"] != song.get("release_group"):
            return {}
        left = max(0, seconds(album["ends"]) - self.hub.clock())
        return {"album_position": round(max(0, album["length"] - left), 1), "album_length": album["length"]}

    def again(self):
        """Work out anew what the pages show with the song that plays."""
        self.latest = self.sided = self.owned = Kept()
        self.last_disc = None

    @staticmethod
    def group_of(last, album):
        """The id of the album the last play is on, for what newest() gives."""
        return album["release_group"] if album else last and last["release_group"]

    def listen(self):
        """(album id, its plays of this listen, oldest first) for the last song, or (None, [])."""
        last, album = self.newest()
        group = self.group_of(last, album)
        if not group:
            return group, []
        ids = album["plays"] if album else [last["id"]]
        return group, self.known_as([p for p in self.hub.history.plays(TIMELINE_PLAYS, removed=False)[::-1] if p["id"] in ids])

    def copy(self):
        """The copy of the album that plays, as a Playing, or None when nobody said which ones they have. Which one it is
        comes from the songs and the pauses; one picked by hand stays for this listen."""
        if not self.saved or not self.saved.copies or not self.newest()[0]:
            return None
        if self.owned.key != self.latest.key:
            group, plays = self.listen()
            found, (ticked, last), album = None, self.ticked(group), group and self.saved.get(group)
            if ticked and album:
                before = self.known_as(self.saved.played(group))
                songs = sides.once(plays)
                known = [sides.of(c, self.sides_of(group) or [], album.listing, songs, before, sides.others_of(ticked, c)) for c in ticked]
                playing = last
                if all(known) and not any(sides.unsure(copy, songs) for copy in known) and self.picked not in [(group, p["id"]) for p in plays]:
                    playing = sides.choose(known, songs, last)
                if playing != last:
                    try:
                        self.saved.set_copies(group, ticked, playing)
                    except sqlite3.Error as error:  # a full disk must not take the page down
                        self.saved.failed(error)
                    self.again()
                    self.newest()
                found = Playing(group, ticked, playing, known[playing])
            self.owned = Kept(self.latest.key, found)
        return self.owned.value

    def copies(self, song):
        """What someone can switch between on the now-playing page: two or more copies of the album this song is on, or None."""
        found = self.copy()
        return {"release_group": found.group, "list": found.copies, "playing": found.number} if found and len(found.copies) > 1 else None

    def side(self):
        """When the side of the saved record that plays is over, and what comes then (sides.playing), or None when not known, or turned
        off. A CD has one side, over with the album (then: "end"), as the timeline has it."""
        if not self.flips():
            return None
        last, album = self.newest()
        group = self.group_of(last, album)
        if not group:
            return None
        copy = self.copy()  # first, as it may change what the album is shown as
        disc = self.saved.discs().get(group)
        if copy and disc == (kind := copy.copies[copy.number]["kind"]) and (kind == "stream" or kind == "record" and not copy.sides):
            return None  # nothing to turn, or a version nobody knows yet: never go by another one's sides
        if copy and copy.sides and disc == copy.copies[copy.number]["kind"]:  # else someone chose to show it as something else
            if self.sided.key != self.latest.key:
                before = None if sides.is_printed(copy.copies[copy.number], self.sides_of(group) or []) else self.known_as(self.saved.played(group))
                self.sided = Kept(self.latest.key, sides.playing([copy.sides], sides.once(self.listen()[1]), listings=self.saved.get(group).listing, known=True, before=before))
            return self.sided.value
        kind = self.shown(disc)
        if kind == "cd" and album and album["ends"]:
            return {"ends": seconds(album["ends"]), "then": "end", "last_song": not album["upcoming"], "length": album["length"],
                    "place": {"side": None, "track": album["songs"][0]["number"], "of": album["tracks"]}}
        if kind != "record":
            return None
        if self.sided.key != self.latest.key:
            editions = self.sides_of(group)
            if editions is None:
                return None
            if not editions:
                with contextlib.suppress(RuntimeError):  # no loop: a test
                    self.ask_sides(group)
            kept = self.saved.get(group)
            self.sided = Kept(self.latest.key, kept and sides.playing(
                editions, sides.once(self.listen()[1]), [self.known_as(pair) for pair in self.saved.pairs(group)], kept.listing,
                guess=self.unpicked(group, editions)))
        return self.sided.value

    def year(self, group):
        """The year a saved album first came out, whatever edition plays, or None."""
        first = self.saved.released(group) if self.saved and group else None
        if first == "" and self.hub.clock() - self.dated.get(group, 0) > 3600:  # MusicBrainz may not know, or not answer
            self.dated[group] = self.hub.clock()
            with contextlib.suppress(RuntimeError):  # no loop: a test
                self.dating = asyncio.get_running_loop().create_task(self.look_up_released(group))
        return int(first[:4]) if first and first[:4].isdecimal() else None

    async def look_up_released(self, group):
        try:
            found = await asyncio.to_thread(self.saved.look_up_released, self.musicbrainz, group)
        except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as error:
            self.report(event="saved_album", outcome="error", error=f"first release: {type(error).__name__}: {error}"[:120])
        else:
            if found:
                self.tell_now()

    def sides_of(self, group):
        """The sides of the album that plays, or None while they are looked up."""
        editions = self.saved.sides(group)
        if self.asked != self.latest.key and self.saved.vinyl(group) is None:  # once per song, should MusicBrainz not answer
            self.asked = self.latest.key
            self.learning = asyncio.get_running_loop().create_task(self.look_up_sides(group))
        return editions

    async def compare(self, group, wait):
        """Someone typed the sides of a record that no known edition has, or MusicBrainz had no record of it: it may have that one by now. It is asked in the
        background, as it can be slow and the page has all it needs. None: it is being asked (wait: that is waited for), else whether
        it had one."""
        wanted, (since, task) = self.saved.unlisted(group), self.compared.get(group, (-AGAIN, None))
        if not wait and (wanted or not self.saved.vinyl(group) and not self.ticked(group)[0]) and self.hub.clock() - since >= AGAIN:
            task = asyncio.get_running_loop().create_task(self.look_up_sides(group, wanted=wanted, fresh=True))
            self.compared[group] = self.hub.clock(), task
        if wait and task:
            return await asyncio.shield(task)
        return None if task and not task.done() else False

    async def look_up_sides(self, group, **more):
        """Whether MusicBrainz answered, and has one of those wanted (Saved.look_up_sides)."""
        try:
            if not await asyncio.to_thread(self.saved.look_up_sides, self.musicbrainz, group, **more):
                return False
        except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as error:
            self.report(event="saved_album", outcome="error", error=f"sides: {type(error).__name__}: {error}"[:120])
            return False
        self.anew(group)
        self.sided = self.owned = Kept()
        self.tell_now()
        return True

    def probably(self):
        """The next track of the album that played, while that is what Shazam most likely does not know, or None: only once the
        track before it was heard to its end, for as long as this one lasts (Mine's "Work I")."""
        last, album = self.newest()
        if not album or not album["upcoming"]:
            return None
        track, now = album["upcoming"], self.hub.clock()
        starts, ends = seconds(track["starts"]), seconds(track["ends"])
        if seconds(last["heard"]) < starts - NEAR_END or not starts <= now <= ends + NEAR_END:
            return None
        return {k: track[k] for k in ("number", "title", "artist")} | {k: album[k] for k in ("release_group", "cover", "saved_cover")} | {
            "album": album["title"], "year": self.year(album["release_group"]), "disc": self.disc(album)} | self.album(album)

    async def timeline(self, before):
        limit = TIMELINE_PLAYS
        while True:
            plays = self.hub.history.plays(limit + 1, before, removed=False)
            more = len(plays) > limit
            items, following = await asyncio.to_thread(self.grouped, plays[:limit], more, before > 0)
            self.renew(item["release_group"] for item in items if item.get("discogs"))
            if not more or len(items) > 1 or limit >= 1000:
                if items and not before:
                    items[0]["learning"] = self.still_learning(items[0])
                return {"items": items, "next": following, **self.offered(), "open": self.setting("open_albums", False),
                        "seasonal": self.seasonal(), "history": self.hub.history.state, "microphone": self.microphone()["microphone"]}
            limit *= 2  # one album fills the page: read on to where it began

    def still_learning(self, item):
        """Whether the timeline says that this, its newest item, is an album whose sides are being learned: there is no countdown yet,
        and typing them in would give one."""
        group = item["type"] == "album" and item["saved"] and item["disc"] == "record" and self.flips() and item["release_group"]
        if not group or self.side() or self.ticked(group)[0] or self.saved.sides(group) != []:
            return False
        return sides.learning(sides.once(self.listen()[1]), [self.known_as(pair) for pair in self.saved.pairs(group)], self.saved.get(group).listing)

    def grouped(self, plays, more, older=False, want=True):
        store = self.saved
        if self.songs_only:
            plays = [play | {"release_group": None} for play in plays]
        names = store.names() if store else {}
        plays = [play | {"also": names[play["isrc"]]} if play["isrc"] in names else play for play in plays]
        kept, here = {}, {play["release_group"] for play in plays}
        for album in store.list() if store else ():
            group_id = album["release_group"]
            copies, playing = self.ticked(group_id)
            counts = copies[playing]["sides"] if copies else None
            tracks = self.tracks_of(group_id, copies[playing], names) if counts and group_id in here else []  # what is on the copy that plays
            kept[group_id] = album | {"copy": tuple(titles(t[0]) if t[0] else frozenset() for t in tracks), "tracks_on": tracks}
        items, following = timeline.page(plays, more, functools.cache(store.seen if store else lambda group_id: None), kept,
                                         lambda a, b: seconds(b["started"]) - seconds(a["heard"] or a["started"]),
                                         over=older or bool(plays) and ago(plays[0]) > CONTINUES)
        discs = store.discs() if store else {}
        for item in items:
            if item["type"] == "album":
                item["disc"] = self.shown(discs.get(item["release_group"]))
                if "discogs" in kept.get(item["release_group"], {}):
                    item["discogs"] = kept[item["release_group"]]["discogs"]
                for times, names in ((item, ("ends",)), (item["upcoming"] or {}, ("starts", "ends"))):
                    times.update({k: iso(times[k]) for k in names if times.get(k)})
            if self.cache and not item.get("saved_cover"):
                item["saved_cover"] = self.cache.path(item["cover"])
                if want:
                    self.cache.want(item["cover"])
        return items, following

    def tracks_of(self, group_id, copy, names):
        """[title, artist, seconds] of each song on a copy someone has, in its order; a title is "" while nobody knows the song."""
        store, album = self.saved, self.saved.get(group_id)
        plays = self.known_as(store.played(group_id), names) if copy["kind"] == "record" else []
        found = copy["kind"] == "record" and sides.of(copy, store.sides(group_id) or [], album.listing, plays, plays, sides.others_of(self.ticked(group_id)[0], copy))
        artists = {name: track[1] for tracks in album.listing for track in tracks for name in titles(track[0])}
        by = lambda title: next((artists[name] for name in titles(title) if name in artists), None if album.several else album.artist)
        return [[title, by(title), long] for _, tracks in found for title, long in tracks] if found else [
            [title, by(title), None] for title in store.songs(group_id, copy["sides"])]

    # Who may change things.
    async def sign_in(self, request):
        """GET tells whether a password is set and this browser signed in, POST signs in, DELETE signs out."""
        writer, method, client = request.writer, request.method, request.client
        if self.login is None:
            await self.send(writer, 404, {"error": "not found"})
        elif method == "GET":
            await self.send(writer, 200, {
                "password": self.login.ready, "first": self.login.first, "signed_in": self.login.signed_in(request.headers),
                "docker": os.path.exists("/.dockerenv")})
        elif method not in ("POST", "DELETE"):
            await self.send(writer, 405, {"error": "method not allowed"})
        elif not request.same_site:
            await self.send(writer, 403, {"error": "sign in from the receiver's own page"})
        elif method == "DELETE":
            await self.send(writer, 200, {"signed_in": False}, cookie=f"{login.COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
        else:
            async with self.signing:  # one try at a time, so many at once do not slip past the limit
                if await self.locked(request):
                    return
                stored = self.login.stored
                try:
                    password = json.loads(request.body)["password"]
                    right = isinstance(password, str) and await asyncio.to_thread(self.login.check, password)
                except (ValueError, KeyError, TypeError):
                    right = False
                if not right or self.login.stored != stored:  # or another one was set meanwhile
                    await self.refuse(request, "login", "wrong password")
                    return
            self.failures.pop(self.tries(request), None)
            self.report(event="api_command", command="login", client=client, ok=True)
            await self.send(writer, 200, {"signed_in": True}, cookie=self.login.cookie(request.secure))

    async def welcome(self, request):
        """The first steps on a new receiver. GET tells how far they are, and the microphone's key to who is signed in. POST
        chooses the first password: whoever is at home and first may, and only on a receiver that made its own key."""
        writer, method = request.writer, request.method
        if method == "GET":
            answer = {"first": self.login.first, "password": self.login.ready, "signed_in": self.login.signed_in(request.headers)}
            if answer["signed_in"]:
                answer |= {"key": self.own_key if "key" in request.params else None, "own_key": bool(self.own_key), "address": self.receiver.own_address, "heard": bool(self.hub.plays(1)), **self.microphone()}
            await self.send(writer, 200, answer)
        elif method != "POST":
            await self.send(writer, 405, {"error": "method not allowed"})
        elif not request.same_site:
            await self.send(writer, 403, {"error": "choose it on the receiver's own page"})
        elif not request.at_home:  # another site could lead a browser here under its own name
            await self.send(writer, 403, {"error": "open this page at the receiver's address, such as http://192.168.1.20:8080"})
        else:
            try:
                password = json.loads(request.body)["password"]
                if not isinstance(password, str) or len(password) < 8:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                await self.send(writer, 400, {"error": "The password needs at least 8 characters."})
                return
            async with self.signing:
                hashed = self.login.first and await asyncio.to_thread(login.hashed, password)  # slow, so only when it is of use
                try:
                    stored = self.login.first and self.login.store(hashed)
                except sqlite3.Error as error:
                    await self.send(writer, 503, {"error": f"could not store it: {type(error).__name__}"})
                    return
            self.report(event="api_command", command="first password", client=request.client, ok=stored)
            if stored:
                await self.send(writer, 200, {"signed_in": True}, cookie=self.login.cookie(request.secure))
            else:
                await self.send(writer, 409, {"error": "the password can't be chosen here"})

    async def authorized(self, request, command):
        """Whether the request has a key that may change things; answers it when it does not."""
        # Without a key it is no guess. Any website can have a browser send that, and would lock its owner out.
        if "authorization" not in request.headers:
            await self.send(request.writer, 401, {"error": "needs a key that may change things"})
            return False
        if await self.locked(request):
            return False
        if not self.bearer(request.headers, change=True):
            await self.refuse(request, command, "needs a key that may change things")
            return False
        self.failures.pop(self.tries(request), None)
        return True

    async def locked(self, request):
        """Whether this client failed too often just now; answers it then."""
        t = self.clock()
        count, first = self.failures.get(self.tries(request), (0, t))
        if count >= 5 and t - first <= 60:
            await self.send(request.writer, 429, {"error": "too many failed attempts; wait a minute"})
            return True
        return False

    async def refuse(self, request, command, error):
        t, client, tries = self.clock(), request.client, self.tries(request)
        count, first = self.failures.get(tries, (0, t))
        if len(self.failures) > 256:  # not all: tries from many addresses must not end the wait of one that failed too often
            recent = [f for f in self.failures.items() if t - f[1][1] <= 60]
            self.failures = dict(sorted(recent, key=lambda f: f[1][0])[-256:])
        self.failures[tries] = (1, t) if t - first > 60 else (count + 1, first)
        self.report(event="api_command", command=command, client=client, ok=False, error="unauthorized")
        await asyncio.sleep(self.fail_delay)  # slow down guessing
        await self.send(request.writer, 401, {"error": error})

    async def control(self, request, command):
        if not self.controllable:
            await self.send(request.writer, 404, {"error": "not found"})
        elif request.method != "POST":
            await self.send(request.writer, 405, {"error": "use POST"})
        elif await self.authorized(request, command):
            reply = await self.receiver.command(command)
            self.report(event="api_command", command=command, client=request.client, ok=reply["ok"],
                        error=reply.get("error"), mode=reply.get("mode"))
            await self.send(request.writer, settings_api.mute_status(reply), reply)


def parse_bind(value):
    host, sep, port = value.rpartition(":")
    if not sep:
        host, port = "", value
    return host or "0.0.0.0", int(port)


def from_env(receiver, report, info, settings, covers=None, quiet=None):
    """An (Api, host, port) from GROOVESIGNAL_WEB=[host:]port, or None without web pages and API."""
    bind = os.getenv("GROOVESIGNAL_WEB", "")
    if not bind or bind == "off":
        return None
    host, port = parse_bind(bind)
    token_file = os.getenv("GROOVESIGNAL_API_CONTROL_TOKEN_FILE")
    control_token = load_control_token(token_file) if token_file else None
    hub = Hub(covers_reported=covers is not None,
              history=History(os.getenv("GROOVESIGNAL_HISTORY") or None, report),
              loud=float(os.getenv("GROOVESIGNAL_GAP_RMS", "100")))
    api = Api(hub, receiver, report,
              control_token=control_token, info=info,
              musicbrainz=covers.library if covers else None, login=login.from_env(report), settings=settings, covers=covers, quiet=quiet,
              cors=os.getenv("GROOVESIGNAL_API_CORS", "").replace(",", " ").split())
    return api, host, port
