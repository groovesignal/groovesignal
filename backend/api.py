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

from . import cache, login, regroup, saved, settings_api, sides, timeline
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
ALBUM = re.compile(rf"/api/albums/({saved.ID.pattern.replace('(', '(?:')})(?:/(covers?|disc|copies))?")
COVER = re.compile(rf"/api/covers/({cache.KEY.pattern})")
PLAY = re.compile(r"/api/plays/(\d{1,18}(?:,\d{1,18})*)(?:/(albums?))?")  # one play, or an album's
NO_MOVE = "needs an album's release_group, or an undo key that is still known"
STUCK = 30  # seconds a live listener may take nothing of what waits for it
MOST = 300  # plays moved to another album at once
MOST_COPIES = 10  # that someone has of one album
# (method, what of an album or of plays) -> what that is called in the log; with any other method there is nothing to do
ALBUM_ACTIONS = {("POST", None): "save_album", ("DELETE", None): "forget_album", ("GET", "covers"): "covers", ("POST", "disc"): "set_disc",
                 ("GET", "copies"): "list_copies", ("POST", "copies"): "set_copies"}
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


def right(copy, songs):
    """Whether this is a copy an album with these numbers of songs can have. A CD needs none: its songs tell which one it is."""
    counts = copy["sides"]
    if counts == [] and copy["kind"] == "cd":
        return True
    return isinstance(counts, list) and all(type(n) is int and n > 0 for n in counts) and sum(counts) in songs and (
        copy["kind"] == "record" and len(counts) > 1 or copy["kind"] == "cd" and len(counts) == 1)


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
        self.own_key = None  # the microphone's key, when this receiver made it
        self.musicbrainz = musicbrainz  # its .saved holds the saved albums, when there is a history file
        self.saved = getattr(musicbrainz, "saved", None)
        self.cache = getattr(musicbrainz, "cache", None)
        self.saving, self.signing = asyncio.Lock(), asyncio.Lock()
        self.finding = None  # the newest album search
        self.moves = {}  # what songs moved by hand were on before, for undo: key -> (play id -> fields, album saved with it or None)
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
        self.dated = {}  # {album id: when its first release was looked up}, for saved ones without
        self.dating = None  # the last of these lookups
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
        if length > 1024:
            await self.send(writer, 413, {"error": "body too large"})
            return None
        body = await asyncio.wait_for(reader.readexactly(length), 5) if length > 0 else b""
        path, _, query = target.partition("?")
        path = path.rstrip("/") or "/"
        ours = path.startswith("/page/")
        if ours:
            path = "/api/" + path[len("/page/"):]
        client = (writer.get_extra_info("peername") or ("?",))[0]
        return Request(reader, writer, client, method, path, ours, urllib.parse.parse_qs(query, keep_blank_values=True), headers, body)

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
        await self.write(writer, status, [
            *more, "Connection: close", f"Cache-Control: {keep}", "X-Content-Type-Options: nosniff", f"Content-Type: {kind}",
            f"Content-Security-Policy: {policy}", "Referrer-Policy: no-referrer", f"Content-Length: {len(data)}"], data)

    @staticmethod
    async def write(writer, status, head, data):
        writer.write(("\r\n".join([f"HTTP/1.1 {status} {STATUS_TEXT[status]}", *head]) + "\r\n\r\n").encode() + data)
        await writer.drain()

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
        if album and (method not in ("GET", "OPTIONS") or album[2] in ("covers", "copies")):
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
            return {"albums": await asyncio.to_thread(self.shelf) if self.saved else [], "flip": self.flips(), **self.offered()}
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
        GET .../copies lists the copies there are, POST sets the ones someone has ({"copies": [...]}) or which plays ({"playing": 1})."""
        action = ALBUM_ACTIONS.get((request.method, part))
        if not await self.may_change(request, action, self.saved is not None and part != "cover"):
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
        if action == "list_copies" and self.saved.get(group_id) and self.saved.sides(group_id) is None:
            await self.look_up_sides(group_id)  # slow, so it keeps nobody waiting who saves

        async def work():
            if action == "covers":  # slow too, and changes nothing
                return {"covers": await asyncio.to_thread(saved.choices, self.musicbrainz, group_id)}
            async with self.saving:
                if action == "list_copies":
                    return self.saved.get(group_id) and self.list_copies(group_id)
                if action == "set_copies":
                    return self.saved.get(group_id) and self.set_copies(group_id, sent)
                if action == "set_disc":
                    if disc:
                        await asyncio.to_thread(self.saved.set_disc, group_id, disc)
                    else:
                        self.saved.set_disc(group_id, None)  # not in a thread, as with set_copies
                        self.again()
                    self.tell_now()
                    return {"ok": True, "disc": disc}
                if action == "forget_album":
                    result = {"ok": True} if await asyncio.to_thread(self.saved.forget, group_id) else None
                else:
                    if sent.get("undo") is True:
                        album = await asyncio.to_thread(self.saved.undo, group_id)
                    else:
                        album = await asyncio.to_thread(self.saved.save, self.musicbrainz, group_id, choice)
                    result = album and {"ok": True, "title": album.title, "artist": album.artist, "cover": album.art,
                                        "saved_cover": album.local_cover}
                self.again()
                self.tell_now()  # its year comes or goes
                return result
        await self.finish(request, action, work(), "unknown album", release_group=group_id)

    def list_copies(self, group_id):
        ticked, _ = self.ticked(group_id)
        known, songs = self.saved.known_copies(group_id)
        out = known + [copy for copy in ticked if copy not in known]  # typed ones
        editions = self.saved.sides(group_id)
        return {"copies": [copy | {"have": copy in ticked} for copy in sorted(out, key=lambda copy: copy["kind"] == "cd")],
                "songs": songs, "asked": editions is not None, "chosen": group_id in self.saved.discs(),
                "detected": self.detected(group_id, editions, self.saved.names())}

    def detected(self, group_id, editions, names):
        """What the plays of a saved album say about the record someone has (sides.detected)."""
        kept, pairs = self.saved.get(group_id), [self.known_as(pair, names) for pair in self.saved.pairs(group_id)]
        return kept and sides.detected(editions or [], self.known_as(self.saved.played(group_id), names), pairs, kept.listing)

    def guess(self, group_id, plays, names):
        """How many songs are on each side of a record nobody picked, None when not known. Worked out again only after something new
        was heard, as a page shows all albums."""
        editions = self.saved.sides(group_id)
        told = editions is None, plays, len(names)
        if self.guessed.get(group_id, (None,))[0] != told:
            found = self.detected(group_id, editions, names)
            self.guessed[group_id] = told, found and found["sides"]
        return self.guessed[group_id][1]

    def ticked(self, group_id):
        """(the copies someone has of an album, the number of the one that played last)."""
        return self.saved.copies.get(group_id, ([], 0))

    def set_copies(self, group_id, sent):
        ticked, last = self.ticked(group_id)
        copies, playing = sent.get("copies"), sent.get("playing")
        if copies is None:
            if type(playing) is not int or not 0 <= playing < len(ticked):
                return {"ok": False, "error": "playing must be the number of one of its copies"}
            newest = self.newest()[0]
            self.picked = newest and (group_id, newest["id"])
            copies = ticked
        else:
            _, songs = self.saved.known_copies(group_id)
            copies = [{"kind": c.get("kind"), "sides": c.get("sides")} if isinstance(c, dict) else None for c in copies] if isinstance(copies, list) else [None]
            if len(copies) > MOST_COPIES or not all(c and right(c, songs) for c in copies):
                return {"ok": False, "error": f"a copy is a record of two or more sides or a cd, with {' or '.join(map(str, songs))} songs"}
            copies = [c for i, c in enumerate(copies) if c not in copies[:i]]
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
            album["copies"] = self.ticked(group_id)[0]
            album["disc"] = self.shown(discs.get(group_id))
            album["sides"] = self.guess(group_id, plays.get(group_id), names) if album["disc"] == "record" and not album["copies"] else None
        return out

    async def find_albums(self, request):
        """GET ?q= searches MusicBrainz for albums to save, also ones never played; &wide=1 for what comes near, singles and bootlegs too."""
        action = "find_albums" if request.method == "GET" else None
        if not await self.may_change(request, action, self.can_save):
            return
        self.finding = mine = object()  # as in find_for
        await self.finish(request, action, asyncio.to_thread(
            regroup.to_save, self.musicbrainz, request.search, lambda: self.finding is mine, request.params.get("wide") == ["1"]))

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
        them; ?known=1 leaves out MusicBrainz). POST .../album {"release_group": id, "save": true} puts them on that one; songs it does not list stay on their
        own, unless "all" is true; without a release_group (null) all do. {"undo": key}, with the key it answered, takes that back."""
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
            if part == "albums":
                return await self.find_for(plays, around, request.search, "known" in request.params)
            async with self.saving:
                if key:
                    return await self.move_back(key)
                return await self.move(plays, group_id, bool(sent.get("save")), bool(sent.get("all")))
        await self.finish(request, action, work(), "unknown play or album", plays=play_ids, release_group=group_id)

    async def find_for(self, plays, around, text, known):
        mine = object()
        if not known:
            self.finding = mine  # typing on starts another search; the ones before it stop asking
        return {"albums": await asyncio.to_thread(regroup.find, self.musicbrainz, self.known_as(plays), self.known_as(around), text,
                                                  known, lambda: known or self.finding is mine)}

    async def move(self, plays, group_id, save, everything):
        if group_id:
            found = await asyncio.to_thread(regroup.move, self.musicbrainz, self.saved, self.known_as(plays), group_id, save, everything)
        else:
            found = regroup.loosen(plays), False
        fields, kept = found or ({}, False)
        result = found and {"ok": True, "undo": secrets.token_hex(8), "saved": bool(group_id and self.saved.get(group_id)),
                            "moved": sum(f["release_group"] == group_id for f in fields.values())}
        if found:
            before = {p["id"]: {k: p[k] for k in ("release_group", "album", "cover", "chosen")} for p in plays if p["id"] in fields}
            self.moves = dict([*self.moves.items(), (result["undo"], (before, group_id if kept else None))][-20:])
        await self.moved(fields)
        return result

    async def move_back(self, key):
        if key not in self.moves:  # used while this one waited
            return {"ok": False, "error": NO_MOVE}
        fields, kept = self.moves[key]
        if kept:
            await asyncio.to_thread(self.saved.forget, kept)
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
        return self.setting("seasonal", False)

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
        if any(song.get(k) != v for k, v in fields.items()):
            other = any(song.get(k) != fields[k] for k in ("release_group", "cover"))
            song.update(fields, saved_cover=album["saved_cover"])
            for name in ("held", "cover_group"):
                song.pop(name, None)
            self.hub.history.update(song["play"], **fields)
            told = song["play"], fields["release_group"], fields["cover"]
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
                known = [sides.of(c, self.sides_of(group) or [], album.listing, plays) for c in ticked]
                playing = last
                if all(known) and self.picked not in [(group, p["id"]) for p in plays]:
                    playing = sides.choose(known, plays, last)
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
        if copy and copy.sides and disc == copy.copies[copy.number]["kind"]:  # else someone chose to show it as something else
            if self.sided.key != self.latest.key:
                self.sided = Kept(self.latest.key, sides.playing([copy.sides], self.listen()[1], known=True))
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
            kept = self.saved.get(group)
            self.sided = Kept(self.latest.key, kept and sides.playing(
                editions, self.listen()[1], [self.known_as(pair) for pair in self.saved.pairs(group)], kept.listing))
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
        if editions is None and self.asked != self.latest.key:  # once per song, should MusicBrainz not answer
            self.asked = self.latest.key
            self.learning = asyncio.get_running_loop().create_task(self.look_up_sides(group))
        return editions

    async def look_up_sides(self, group):
        try:
            await asyncio.to_thread(self.saved.look_up_sides, self.musicbrainz, group)
        except (urllib.error.URLError, OSError, ValueError, sqlite3.Error) as error:
            self.report(event="saved_album", outcome="error", error=f"sides: {type(error).__name__}: {error}"[:120])
        else:
            self.owned = Kept()
            self.tell_now()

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
            if not more or len(items) > 1 or limit >= 1000:
                return {"items": items, "next": following, **self.offered(), "open": self.setting("open_albums", False),
                        "seasonal": self.seasonal(), "history": self.hub.history.state, "microphone": self.microphone()["microphone"]}
            limit *= 2  # one album fills the page: read on to where it began

    def grouped(self, plays, more, older=False, want=True):
        store = self.saved
        if self.songs_only:
            plays = [play | {"release_group": None} for play in plays]
        names = store.names() if store else {}
        plays = [play | {"also": names[play["isrc"]]} if play["isrc"] in names else play for play in plays]
        kept = {}
        for album in store.list() if store else ():
            copies, playing = self.ticked(album["release_group"])
            kept[album["release_group"]] = album | {"copy": sum(copies[playing]["sides"]) if copies else None}  # songs on the copy that plays
        items, following = timeline.page(plays, more, functools.cache(store.seen if store else lambda group_id: None), kept,
                                         lambda a, b: seconds(b["started"]) - seconds(a["heard"] or a["started"]),
                                         over=older or bool(plays) and ago(plays[0]) > CONTINUES)
        discs = store.discs() if store else {}
        for item in items:
            if item["type"] == "album":
                item["disc"] = self.shown(discs.get(item["release_group"]))
                for times, names in ((item, ("ends",)), (item["upcoming"] or {}, ("starts", "ends"))):
                    times.update({k: iso(times[k]) for k in names if times.get(k)})
            if self.cache and not item.get("saved_cover"):
                item["saved_cover"] = self.cache.path(item["cover"])
                if want:
                    self.cache.want(item["cover"])
        return items, following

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
