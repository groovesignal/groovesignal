"""What the settings page asks of the receiver: GET /page/settings and POST /page/settings/<action>. Everything needs the
page's sign-in, and changes only come from the receiver's own pages (api.Api checks both). A hard mute set with the
microphone's button stays: this uses the same command as the control socket, which cannot lift it."""
import asyncio
import contextlib
import http.client
import ipaddress
import json
import math
import os
import secrets
import sqlite3
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from . import AGENT, fetch, logfile, nearby, push
from .backup import PASSING
from .display import is_tuneshine
from .login import hashed
from .discogs import Discogs
from .scrobble import Lastfm, ListenBrainz
from .settings import FIELDS
from .spinning import send

ACTIONS = ("change", "mute", "unmute", "test-musicbrainz", "test-tuneshine", "find-tuneshine", "test-phone", "push-on", "push-off", "push-test", "update-microphone", "clear-covers", "log", "live-log", "password", "sign-out-others", "api-key",
           "connect", "finish", "disconnect", "backup", "backup-file", "backup-look", "backup-restore", "backup-drop")
# The others go one at a time. These change nothing, and some take long; the search has a limit of its own. Muting waits for nothing.
AT_ONCE = ("find-tuneshine", "test-musicbrainz", "test-phone", "log", "live-log", "mute", "unmute", "backup-file")
ARTIST = "89ad4ac3-39f7-470e-963a-56509c546377"  # MusicBrainz's own entry "Various Artists", in every copy
TROUBLE = (OSError, ValueError, http.client.HTTPException)  # what a request to another address can end in
LOADS = 6  # seconds a Tuneshine gets to fetch the test image
PROBLEMS = {"recognition": "Shazam", "album": "MusicBrainz", "length": "MusicBrainz", "display": "Tuneshine",
            "history": "Storage", "cache": "Storage", "saved_album": "Storage", "settings": "Storage", "login": "Storage", "backup": "Backup", "lastfm": "Last.fm", "listenbrainz": "ListenBrainz", "phone": "Phone alert"}


def test_image(size=64):
    """A small record as a PNG, for the Tuneshine's test."""
    rows = b""
    for y in range(size):
        rows += b"\0"
        for x in range(size):
            r = ((x + .5 - size / 2) ** 2 + (y + .5 - size / 2) ** 2) ** .5 / (size / 2)
            rows += bytes((11, 11, 12) if r > .94 or r < .06 else (34, 197, 94) if r < .36 else
                          (70, 70, 78) if int(r * 16) % 3 == 0 else (39, 39, 42))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def failure(error):
    """What went wrong with a request, in words for the page."""
    if isinstance(error, urllib.error.HTTPError):
        return f"That address answered with an error (HTTP {error.code})."
    if isinstance(error, ValueError | http.client.HTTPException):
        return "Something else answered at that address."
    return "Nothing answered at that address."


def mute_status(reply):
    """The HTTP status for what the microphone answered to mute or unmute."""
    if reply["ok"]:
        return 200
    return {"hard_muted": 409, "timeout": 504}.get(reply.get("error"), 503)


def own_address(headers):
    """The address this page was opened with, which a Tuneshine can use too, or None (localhost)."""
    parts = urllib.parse.urlsplit(headers.get("origin", ""))
    host = parts.hostname or "localhost"
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost" or host.endswith(".localhost")
    return None if local else f"{parts.scheme}://{parts.netloc}"


def proxied(headers):
    """Whether the page came through a proxy: the receiver itself speaks no HTTPS."""
    return "x-forwarded-for" in headers or headers.get("origin", "").startswith("https:")


class SettingsApi:
    def __init__(self, api, settings, covers, urlopen=urllib.request.urlopen):
        self.api, self.settings, self.covers, self.urlopen = api, settings, covers, urlopen
        self.changing = asyncio.Lock()
        self.scrobblers = {kind.name: kind(settings, api) for kind in (ListenBrainz, Lastfm)}
        self.discogs = Discogs(settings)
        self.rested = 0  # when the next search for a Tuneshine may start
        self.uploading = False  # a backup
        self.started = secrets.token_hex(4)  # another one after every start, for a page that waits for it
        self.trial = None  # (name of the test image, event set when the Tuneshine fetches it)

    async def handle(self, request, action):
        api, writer = self.api, request.writer
        if action == "backup-file" and request.method == "GET" and api.login.signed_in(request.headers):
            await self.download(request)
        elif action and action not in ACTIONS:
            await api.send(writer, 404, {"error": "not found"})
        elif not api.login.signed_in(request.headers):
            await api.send(writer, 401, {"error": "sign in first"})
        elif request.method != ("POST" if action else "GET"):
            await api.send(writer, 405, {"error": "method not allowed"})
        elif not action:
            await api.send(writer, 200, await asyncio.to_thread(self.view) | self.live())
        elif not request.same_site:
            await api.send(writer, 403, {"error": "change settings from the receiver's own page"})
        else:
            try:
                data = json.loads(request.body or b"{}")
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                await api.send(writer, 400, {"error": "bad request"})
                return
            cookie = None
            try:
                async with self.changing if action not in AT_ONCE else contextlib.nullcontext():
                    if not api.login.signed_in(request.headers):  # signed out while it waited
                        await api.send(writer, 401, {"error": "sign in first"})
                        return
                    answer = await getattr(self, action.replace("-", "_"))(data, request)
                if answer is None:
                    return  # answered already
                status, answer, cookie = (*answer, None)[:3]
            except ValueError as error:
                status, answer = 400, {"error": str(error)}
            except (sqlite3.Error, OSError) as error:
                status, answer = 503, {"error": f"could not store it: {type(error).__name__}"}
            if action != "live-log":  # asked every two seconds: it would fill the log with itself
                api.report(event="api_command", command=f"settings {action}", client=request.client, ok=status == 200,
                           **({"changed": sorted(data)} if action == "change" and status == 200 else {}))
            await api.send(writer, status, answer, cookie=cookie)
        if request.unread:
            await request.drop()

    # What the page shows. live(): from the event loop only.
    def view(self):
        cache, saved = self.api.cache, self.api.saved
        try:
            key = self.api.push and self.api.push.key()
        except (OSError, subprocess.SubprocessError, sqlite3.Error):  # no openssl, or nowhere to keep it
            key = None
        return {"push_key": key, "covers": cache and {"used": cache.total(), "limit": cache.limit},
                "albums": len(saved.list()) if saved else 0, "backups": self.backed_up(), "restored": bool(self.api.backups and self.api.backups.restored)}

    def backed_up(self):
        backups, downloaded = self.api.backups, None
        if not backups:
            return None
        with contextlib.suppress(sqlite3.Error):  # a damaged file, which is what the copies are for
            downloaded = backups.downloaded()
        return {"copies": backups.copies(), "downloaded": downloaded}

    def live(self):
        api, settings = self.api, self.settings
        status, history = api.status(), api.hub.history
        problems = [e for e in api.hub.log if e.get("event") in PROBLEMS and e.get("outcome") in ("error", "receiver_unreachable")]
        last = problems[-1] if problems else None
        return {"values": {name: settings.get(name) for name in FIELDS}, "locked": settings.locked(),
                "kept": settings.path is not None, "history": history.state, "history_file": os.getenv("GROOVESIGNAL_HISTORY") or None, "receiver": settings.receiver,
                "password_fixed": bool(api.login.fixed), "api_key": "fixed" if api.login.api_fixed else "kept" if api.login.api_key else None, "recognition": self.covers is not None,
                "phones": api.push.known() if api.push else [],
                "scrobblers": {name: service.view() for name, service in self.scrobblers.items()}, "discogs": self.discogs.view(),
                "microphone": status["microphone"] | api.receiver.firmware.view(status["microphone"]["online"]), "revision": status["revision"], "uptime": status["uptime"], "started": self.started,
                "memory_mb": status["memory_mb"], "plays": history.count(), "plays_today": history.since(86400),
                "recent": logfile.recent(api.hub.log),
                "problems": {"count": len(problems), "last": last and {
                    "what": PROBLEMS[last["event"]], "time": last["time"],
                    "error": "could not load a cover from the receiver" if last["outcome"] == "receiver_unreachable"
                    else str(last.get("error"))[:80]}}}

    def reachable(self, headers):
        """The address for the Tuneshine to load covers from: the one this page was opened with, or the one the microphone knows, or None. A proxy's address may
        be out of a Tuneshine's reach, so it does not replace one that is known."""
        page, known = own_address(headers), self.settings.get("url")
        if not page and self.api.receiver.own_address:  # on the computer itself, as localhost: the port is the same for others
            page = f"http://{self.api.receiver.own_address}:{urllib.parse.urlsplit(headers.get('origin', '')).port or 80}"
        return known if known and ("url" in self.settings.fixed or proxied(headers)) else page

    # The actions: (status, answer[, cookie]), or None when answered already.
    async def change(self, data, request):
        if {"tuneshine", "tuneshine_on", "receiver_covers"} & set(data) and "url" not in data and "url" not in self.settings.fixed:
            url = self.reachable(request.headers)
            data = data | ({"url": url} if url else {})
        if str(data.get("api")).strip().lower() == "open":
            raise ValueError("api: open can only be set in the .env file")
        await asyncio.to_thread(self.settings.change, data)
        if self.covers:
            await asyncio.to_thread(self.covers.configure, self.settings)
        if "covers_limit" in data and self.api.cache:
            await asyncio.to_thread(self.api.cache.allow, self.settings.get("covers_limit") * 1_000_000)
        if "mute_after" in data and self.api.quiet:
            self.api.quiet.left()  # starts counting now
        if {"watch", "disc", "discs", "flip", "seasonal", "winter", "lockscreen"} & set(data):
            self.api.tell_now()
        if {"pages", "ask_password", "api"} & set(data):
            self.api.close_streams()
        return 200, self.live() | (await asyncio.to_thread(self.view) if "covers_limit" in data else {})

    async def api_key(self, data, request):
        if self.api.login.api_fixed:
            raise ValueError("The key is set by GROOVESIGNAL_API_KEY.")
        key = await asyncio.to_thread(self.api.login.new_api_key)
        self.api.close_streams()
        return 200, {"key": key}

    async def connect(self, data, request, step="connect"):
        """{"service": its name} and what that needs (scrobble.py, discogs.py)."""
        step = getattr((self.scrobblers | {"discogs": self.discogs}).get(str(data.get("service"))), step, None)
        if not step:
            raise ValueError("unknown service")
        await step(data)
        return 200, self.live()

    async def finish(self, data, request):
        return await self.connect(data, request, "finish")

    async def disconnect(self, data, request):
        return await self.connect(data, request, "disconnect")

    async def mute(self, data, request, command="mute"):
        reply = await self.api.receiver.command(command)
        return mute_status(reply), reply

    async def update_microphone(self, data, request):
        problem = await self.api.receiver.update_microphone()
        return (409, {"error": problem}) if problem else (200, self.live())

    async def unmute(self, data, request):
        return await self.mute(data, request, "unmute")

    def ask(self, url):
        request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json"})
        with self.urlopen(request, timeout=10) as response:
            return json.loads(fetch.read(response, 1_000_000))

    async def test_musicbrainz(self, data, request):
        base = FIELDS["musicbrainz"][2](str(data.get("address", "")))
        if not base:
            raise ValueError("Enter an address.")
        started = time.monotonic()
        try:
            found = await asyncio.to_thread(self.ask, f"{base}/artist/{ARTIST}?fmt=json")
            if not isinstance(found, dict) or found.get("id") != ARTIST:
                raise ValueError
        except TROUBLE as error:
            return 200, {"ok": False, "error": failure(error)}
        took = round(time.monotonic() - started, 2)
        try:  # a copy can lack the search, which finds songs Shazam gives no recording code for
            found = await asyncio.to_thread(self.ask, f"{base}/recording?query=recording:help&limit=1&fmt=json")
            search = bool(found.get("recordings"))
        except (*TROUBLE, AttributeError):
            search = False
        return 200, {"ok": True, "seconds": took, "search": search, "address": base}

    async def test_tuneshine(self, data, request):
        base = FIELDS["tuneshine"][2](str(data.get("address", "")))
        if not base:
            raise ValueError("Enter an address.")
        if self.covers is None:
            raise ValueError("Recognition is off, so there are no covers to show.")
        try:
            free = await asyncio.to_thread(self.covers.check, base)
        except TROUBLE as error:
            return 200, {"ok": False, "error": failure(error)}
        receiver = self.reachable(request.headers)
        if not free or not receiver or self.settings.get("ask_password") or not self.settings.get("receiver_covers"):
            return 200, {"ok": True, "busy": not free, "loads": None}
        # Whether the device can reach the receiver shows here: it fetches the image or it does not.
        self.trial = (secrets.token_hex(16), asyncio.Event())
        loads = False
        try:
            await asyncio.to_thread(self.covers.trial, base, f"{receiver}/api/covers/{self.trial[0]}")
            await asyncio.wait_for(self.trial[1].wait(), LOADS)
            loads = True
        except TROUBLE:  # TimeoutError is an OSError
            pass
        finally:
            self.trial = None
        if base == self.covers.base:
            asyncio.get_running_loop().call_later(5, self.restore)
        return 200, {"ok": True, "busy": False, "loads": loads, "receiver": receiver}

    async def push_on(self, data, request):
        """{"address": what the browser gave, "name": what to call it}: this device gets the alerts, and one now to see that it works."""
        if not self.api.push:
            raise ValueError("Alerts are not available.")
        self.api.push.add(data.get("address"), data.get("name"))
        return await self.push_test(data, request)

    async def push_test(self, data, request):
        address, phones = data.get("address"), self.api.push
        if not phones or address not in phones.phones:
            raise ValueError("This device doesn't get alerts yet.")
        phones.add(address, data.get("name"))
        error, gone = None, False
        try:
            await phones.test(address)
        except (OSError, http.client.HTTPException, subprocess.SubprocessError) as problem:
            gone = push.gone(problem)
            if gone:
                phones.remove(address)
            error = ("This device's address for alerts doesn't work any more. Press Alert again." if gone
                     else f"The push service said no (HTTP {problem.code})." if isinstance(problem, urllib.error.HTTPError)
                     else "The receiver can't reach the push service. Check its internet connection.")
        return 200, self.live() | {"sent": error is None, "why": error, "gone": gone}

    async def push_off(self, data, request):
        """{"id": one from the list}"""
        for address in list(self.api.push.phones) if self.api.push else ():
            if push.Push.id(address) == data.get("id"):
                self.api.push.remove(address)
        return 200, self.live()

    async def test_phone(self, data, request):
        address = FIELDS["phone"][2](str(data.get("address", "")))
        if not address:
            raise ValueError("Enter a topic.")
        try:
            await asyncio.to_thread(send, address, "GrooveSignal", "It works. You'll get a message here when a record is left spinning.", self.urlopen)
        except TROUBLE as error:
            return 200, {"ok": False, "error": failure(error)}
        return 200, {"ok": True}

    async def find_tuneshine(self, data, request):
        if time.monotonic() < self.rested:
            return 429, {"error": "Wait a few seconds, then press Find again."}
        self.rested = math.inf
        try:
            page, microphone = urllib.parse.urlsplit(request.headers["origin"]).hostname, self.api.receiver.microphone_address
            addresses = await asyncio.to_thread(lambda: nearby.networks(
                page, os.getenv("GROOVESIGNAL_HOST_BIND"), os.getenv("GROOVESIGNAL_BIND"),
                microphone if microphone != nearby.gateway() else None))
            return 200, {"found": await nearby.search(addresses, is_tuneshine)}
        finally:
            self.rested = time.monotonic() + 10

    def restore(self):
        """The cover of the song playing, back after the test image."""
        task = asyncio.create_task(asyncio.to_thread(self.covers.again))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())

    def fetched(self, name):
        """The test image, when that is what the Tuneshine asks for."""
        if self.trial is None or name != self.trial[0]:
            return None
        self.trial[1].set()
        return test_image(), "image/png"

    async def log(self, data, request):
        """A file that is safe to share; {"songs": false} leaves out what played."""
        return 200, {"name": time.strftime("groovesignal-log-%Y-%m-%d.txt", time.gmtime()), "text": logfile.text(self.api, self.settings, data.get("songs") is not False)}

    async def live_log(self, data, request):
        """{"since": the last id the page has, or 0}: the events after it; restarted: these begin anew, as the receiver did."""
        last, hub = data.get("since", 0), self.api.hub
        if type(last) is not int:
            raise ValueError("since: must be a number")
        restarted = last >= hub.next_id
        return 200, {"lines": logfile.since(hub.log, 0 if restarted else last, self.settings), "restarted": restarted}

    async def clear_covers(self, data, request):
        cache = self.api.cache
        if cache is None:
            raise ValueError("No covers are stored.")
        await asyncio.to_thread(cache.clear)
        return 200, {"ok": True, "used": await asyncio.to_thread(cache.total)}

    async def password(self, data, request):
        api, old, new = self.api, data.get("old"), data.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or len(new) < 8:
            raise ValueError("The new password needs at least 8 characters.")
        if api.login.fixed:
            raise ValueError("The password is set by GROOVESIGNAL_PASSWORD.")
        async with api.signing:
            if await api.locked(request):
                return None
            stored = api.login.stored
            made = await asyncio.to_thread(lambda: api.login.check(old) and hashed(new))
            if not made or api.login.stored != stored:  # or another one was set meanwhile
                await api.refuse(request, "settings password", "wrong password")
                return None
            api.failures.pop(api.tries(request), None)
            if not api.login.store(made):
                raise ValueError("Set GROOVESIGNAL_HISTORY first. The password is kept there.")
        api.close_streams()
        return 200, {"ok": True}, self.api.login.cookie(request.secure)

    def backups(self):
        if not self.api.backups:
            raise ValueError("Nothing is kept here, so there is nothing to back up.")
        return self.api.backups

    async def backup(self, data, request):
        """Make a copy now, for the page to download."""
        backups = self.backups()
        try:
            return 200, {"name": await asyncio.to_thread(backups.make, name=backups.passing("download"))}
        except sqlite3.OperationalError:  # a full disk, or a busy file
            raise
        except sqlite3.DatabaseError:
            raise ValueError("The receiver's file is damaged, so there's nothing good to download. " + (
                "Restore one of the copies below." if await asyncio.to_thread(backups.copies) else "Restore a backup if you have one.")) from None

    async def download(self, request):
        """GET .../backup-file?name=: one of the copies."""
        name = (request.params.get("name") or [""])[0]
        try:
            file = self.backups().file(name)
            await self.api.file(request.writer, file)
        except (ValueError, FileNotFoundError):
            await self.api.send(request.writer, 404, {"error": "There is no such backup."})
            return
        self.api.report(event="api_command", command="settings backup-file", client=request.client, ok=True)
        with contextlib.suppress(sqlite3.Error):
            await asyncio.to_thread(self.api.backups.downloaded, time.time())

    async def backup_file(self, data, request):
        """POST with a backup: kept for an hour, for backup-restore, and what is in it."""
        backups = self.backups()
        if self.uploading:
            raise ValueError("Another backup is on its way. Try again in a minute.")
        self.uploading, name = True, backups.passing("upload")
        try:
            file = await asyncio.to_thread(backups.new, name)
            backups.room(request.unread)
            with open(file, "wb") as opened:
                while request.unread > 0 and (piece := await asyncio.wait_for(request.reader.read(min(request.unread, 65536)), 30)):
                    request.unread -= len(piece)
                    await asyncio.to_thread(opened.write, piece)
            if request.unread:
                raise ValueError("The backup didn't arrive whole. Try again.")
            return await self.backup_look({"name": name}, request)
        except BaseException as error:  # also when the page was closed
            backups.drop(name)
            if isinstance(error, TimeoutError):
                raise ValueError("The backup didn't arrive whole. Try again.") from None
            raise
        finally:
            self.uploading = False

    async def backup_look(self, data, request):
        """{"name": one of the copies}: what is in it."""
        backups, name = self.backups(), data.get("name")
        found = await asyncio.to_thread(backups.look, name)
        away = self.api.own_key is not None and not self.api.receiver.microphone_address
        return 200, found | {"other_key": away and await asyncio.to_thread(backups.other_key, name), "connects": await asyncio.to_thread(backups.connects, name)}

    async def backup_drop(self, data, request):
        """{"name": what backup-file answered}: they don't want it after all."""
        if PASSING.fullmatch(str(data.get("name"))):
            self.backups().drop(data["name"])
        return 200, {"ok": True}

    async def backup_restore(self, data, request):
        """{"name": one of the copies, or what backup-file answered}: put it back, for which the receiver starts anew. The microphone keeps
        the key it has if it is connected, and the Tuneshine gets this receiver's address, or none: the backup's may be another computer's."""
        backups, url = self.backups(), self.reachable(request.headers)
        if not self.api.restart:
            raise ValueError("Restart GrooveSignal yourself for this.")
        stays = [*(["microphone_key"] if self.api.receiver.microphone_address else []), ("url", url or self.settings.get("url") or "")]
        await asyncio.to_thread(backups.prepare, data.get("name"), stays)
        asyncio.get_running_loop().call_later(.5, self.api.restart)  # after the answer
        return 200, {"ok": True, "started": self.started}

    async def sign_out_others(self, data, request):
        await asyncio.to_thread(self.api.login.renew)
        self.api.close_streams()
        return 200, {"ok": True}, self.api.login.cookie(request.secure)
