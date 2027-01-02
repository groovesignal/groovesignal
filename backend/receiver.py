import asyncio
import contextlib
import errno
import json
import os
import signal
import socket
import sqlite3
import struct
import sys
import time
from collections import deque

from . import REVISION, api, backup, display, recognition
from .firmware import Firmware
from .protocol import (ANSWER, CONTROL, LEVEL_UNIT, LEVELS, LISTENING, MAX_FINGERPRINT, MODES, QUESTION, UPDATE, WELCOME,
                       WINDOW_FRAMES, configured_key, tls_context, whole)
from .quiet import Quiet
from .push import Push
from .runoff import RunOff
from .spinning import Spinning
from .settings import Settings


SINKS = []  # also told of every event, e.g. the API's hub


def report(**fields):
    if fields.get("event") != "level":  # one a second: gigabytes a year, and a record of when somebody is at home
        print(json.dumps(fields), flush=True)
    for sink in SINKS:
        sink(fields)


PAD_FRAMES = 25  # frames lost on the way that count as silence; a longer loss empties the window
ANSWER_WAIT = 10  # seconds for a fingerprint; the microphone needs a moment, scripts/send.py on a small computer a few seconds
OLDER = "The microphone's firmware is too old for this receiver. Update the microphone."
NEWER = "The microphone's firmware is too new for this receiver. Update the receiver."


class Window:
    """How loud each of the last 12 seconds' frames was."""

    def __init__(self):
        self.frames = deque(maxlen=WINDOW_FRAMES)
        self.expected = 0
        self.gaps = 0

    def append(self, sequence, loudness):
        if sequence < self.expected:
            raise ValueError("stale frame")
        if sequence != self.expected:
            missing = sequence - self.expected
            self.gaps += missing
            if missing <= PAD_FRAMES:
                # On a poor Wi-Fi link the Atom drops a few frames every second or two. Silence in their
                # place keeps the window long enough to recognize; emptying it would starve recognition.
                self.frames.extend([0.0] * missing)
            else:
                self.frames.clear()
        self.frames.append(loudness)
        self.expected = sequence + 1


class Questions:
    """Asks the microphone for fingerprints on one connection, one at a time."""

    def __init__(self, writer):
        self.writer = writer
        self.open = None  # (last frame, number of frames, future)

    async def ask(self, last, frames):
        """The fingerprint of the frames up to `last`, or None when the microphone has none or does not answer."""
        if self.writer.is_closing():
            return None
        future = asyncio.get_running_loop().create_future()
        self.open = last, frames, future
        self.writer.write(QUESTION.pack(last, frames))
        try:
            return await asyncio.wait_for(future, ANSWER_WAIT)
        except TimeoutError:
            return None
        finally:
            self.open = None

    def answered(self, last, frames, fingerprint):
        if fingerprint and not whole(fingerprint, frames):
            raise ValueError("damaged fingerprint")
        # Anything else was not asked for, or came too late.
        if self.open and self.open[:2] == (last, frames) and not self.open[2].done():
            self.open[2].set_result(fingerprint or None)

    def close(self):
        if self.open and not self.open[2].done():
            self.open[2].set_result(None)


HARD_MUTE_HINT = "Hard mute is on. Press the button on the microphone to lift it; nothing remote can."


class Receiver:
    def __init__(self, command_timeout=5, recognizer=None):
        self.recognizer = recognizer
        self.active = None
        self.refused_at = None
        self.runoff = RunOff(lambda **fields: report(**fields))
        self.control = None
        self.mode = None
        self.reports = 0  # how often a microphone told its mode
        self.unmuting = set()  # the control links on which an unmute has no answer yet
        self.command_timeout = command_timeout
        self.updates = asyncio.Condition()
        self.firmware = Firmware(lambda **fields: report(**fields))
        self.login = None  # login.Login, when the web pages are served
        self.signed_out = lambda: None  # ends the live connections of everyone a new password signs out

    async def accept(self, reader, writer):
        try:
            opening = await asyncio.wait_for(reader.readexactly(len(LISTENING)), 2)
        except (TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            writer.close()
            return
        if opening == CONTROL:
            await self.control_link(reader, writer)
        elif opening == LISTENING:
            await self.stream(reader, writer)
        elif opening == UPDATE:
            try:
                await self.firmware.send(reader, writer)
            except (OSError, asyncio.IncompleteReadError):  # TimeoutError is an OSError
                pass
            writer.close()
        else:  # firmware before version 2 begins with sound, which nothing here reads
            writer.close()
            if self.refused_at is None or time.monotonic() - self.refused_at > 600:  # it tries again every second
                self.refused_at = time.monotonic()
                report(event="refused", error=NEWER if opening.startswith(b"GRMIC") and opening > LISTENING else OLDER)

    async def stream(self, reader, writer):
        # A freshly authenticated stream supersedes the old one.
        if self.active:
            self.active.close()
        self.active = writer
        window, questions = Window(), Questions(writer)
        scheduler = recognition.scheduler_from_env(self.recognizer, report, questions.ask) if self.recognizer else None
        alive = lambda: self.active is writer
        problem = {}
        writer.write(WELCOME)
        report(event="connected")
        try:
            while alive():
                kind = await asyncio.wait_for(reader.readexactly(1), 2)
                if kind == b"F":
                    async with asyncio.timeout(5):
                        last, frames, size = ANSWER.unpack(await reader.readexactly(ANSWER.size))
                        if size > MAX_FINGERPRINT:
                            raise ValueError("fingerprint too long")
                        questions.answered(last, frames, await reader.readexactly(size))
                    continue
                if kind != b"L":
                    raise ValueError("unknown message")
                levels = await asyncio.wait_for(reader.readexactly(LEVELS.size), 2)
                sequence, loudness, sharpness, peak, clipped = LEVELS.unpack(levels)
                loudness, sharpness = loudness / LEVEL_UNIT, sharpness / LEVEL_UNIT
                window.append(sequence, loudness)
                if sequence % 25 == 0:
                    report(event="level", seq=sequence, buffered=len(window.frames),
                           gaps=window.gaps, peak=peak, rms=round(loudness, 1), clipped=clipped)
                self.runoff.frame(sequence, loudness, sharpness)
                if scheduler:
                    scheduler.frame(sequence, loudness, window.frames, alive)
        except ValueError as error:
            problem = dict(error=str(error))
        except (TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            window.frames.clear()
            if alive():
                self.active = None
                if self.recognizer:
                    self.recognizer.stream_ended()
            questions.close()
            writer.close()
            report(event="disconnected", buffered=0, frames_expected=window.expected, gaps=window.gaps, **problem)

    async def control_link(self, reader, writer):
        if self.control:
            self.control.close()
        self.control = writer
        report(event="control_connected")
        try:
            while self.control is writer:
                line = await asyncio.wait_for(reader.readuntil(b"\n"), 40)
                kind, *words = line.decode("ascii").split()
                if kind == "state":  # else it is something of a later microphone
                    if not words or words[0] not in MODES:
                        raise ValueError("invalid control line")
                    value, *more = words
                    self.firmware.heard(more)
                    if value != self.mode:
                        report(event="mode", mode=value)
                    async with self.updates:
                        if self.control is writer:
                            self.mode = value
                            self.reports += 1
                        self.updates.notify_all()
                writer.write(b"ok\n")
                await writer.drain()
        except (TimeoutError, ConnectionError, ValueError, UnicodeDecodeError,
                asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            if self.control is writer:
                async with self.updates:
                    self.control = self.mode = None
                    self.updates.notify_all()
            writer.close()
            report(event="control_disconnected")

    @property
    def microphone_address(self):
        """Where the microphone is, as it says itself, or else as this end sees it, or None. Docker can stand in between."""
        if self.control and self.firmware.addresses[0]:
            return self.firmware.addresses[0]
        link = self.control or self.active
        return (link.get_extra_info("peername") or (None,))[0] if link else None

    @property
    def own_address(self):
        """Where the microphone found this receiver, or None."""
        return self.firmware.addresses[1] if self.control else None

    async def update_microphone(self):
        """Tell the microphone to fetch its update. Returns why not, or None."""
        link = self.control
        if link is None:
            return "The microphone is not connected."
        problem = self.firmware.ask(self.mode)
        if problem is None:
            try:
                link.write(b"update\n")
                await asyncio.wait_for(link.drain(), self.command_timeout)
            except (TimeoutError, ConnectionError):
                self.firmware.until = 0
                return "The microphone didn't answer. Try again."
        return problem

    async def command(self, name):
        """Run status, mute or unmute against the Atom and return its reported mode."""
        if name == "status":
            return dict(ok=True, online=self.control is not None, mode=self.mode)
        if name not in ("mute", "unmute"):
            return dict(ok=False, error="unknown command")
        if self.control is None:
            return dict(ok=False, error="offline", online=False, mode=None)
        # The Atom answers every command with its mode; hard mute is its refusal to unmute.
        settled = ("muted", "hard_muted") if name == "mute" else ("unmuted", "hard_muted")
        link = self.control
        # A mute right after an unmute waits for what the microphone says next: that it is muted now says nothing.
        after = self.reports if name == "mute" and link in self.unmuting else -1
        if name == "unmute":
            self.unmuting.add(link)
        link.write(f"{name}\n".encode())
        try:
            await link.drain()
            async with self.updates:
                await asyncio.wait_for(
                    self.updates.wait_for(lambda: self.control is not link or self.mode in settled and self.reports > after),
                    self.command_timeout)
        except (TimeoutError, ConnectionError):
            if name == "unmute":  # it could still arrive, after somebody muted again: end the link, and drop what was not sent
                link.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                link.transport.abort()
                async with self.updates:
                    if self.control is link:  # what it said last is worth nothing now
                        self.control = self.mode = None
                        self.updates.notify_all()
            return dict(ok=False, error="timeout", online=self.control is not None, mode=self.mode)
        finally:
            if name == "unmute":
                self.unmuting.discard(link)
        if self.control is not link:
            return dict(ok=False, error="offline", online=False, mode=None)
        if name == "unmute" and self.mode == "hard_muted":
            return dict(ok=False, error="hard_muted", online=True, mode=self.mode, hint=HARD_MUTE_HINT)
        return dict(ok=True, online=True, mode=self.mode)

    async def local(self, reader, writer):
        """One command per connection on the local control socket, answered with one JSON line."""
        name = ""
        try:
            name, _, value = (await asyncio.wait_for(reader.readuntil(b"\n"), 5)).decode("ascii").strip().partition(" ")
            if name == "password":
                reply = dict(ok=True) if self.login and self.login.store(value) else dict(
                    ok=False, error="not stored: it needs GROOVESIGNAL_WEB and GROOVESIGNAL_HISTORY, and no GROOVESIGNAL_PASSWORD")
                if reply["ok"]:
                    self.signed_out()
            else:
                reply = await self.command(name)
        except (TimeoutError, ConnectionError, UnicodeDecodeError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError):
            reply = dict(ok=False, error="bad request")
        except sqlite3.Error:
            reply = dict(ok=False, error="could not store it")
        report(event="command", command=name[:16], ok=reply["ok"], error=reply.get("error"), mode=reply.get("mode"))
        try:
            writer.write((json.dumps(reply) + "\n").encode())
            await writer.drain()
        except ConnectionError:
            pass
        writer.close()


def checked_port():
    """The microphone's port. A wrong value in the environment ends in a sentence, before anything is opened."""
    for name in ("GROOVESIGNAL_WEB", "GROOVESIGNAL_API", "GROOVESIGNAL_RECOGNITION"):  # OFF is off
        if name in os.environ:
            os.environ[name] = os.environ[name].strip().lower()
    port, web = os.getenv("GROOVESIGNAL_PORT", "").strip() or "8765", os.getenv("GROOVESIGNAL_WEB", "")
    good = lambda text: text.isascii() and text.isdigit() and 0 < int(text) < 65536
    if not good(port):
        raise SystemExit("GROOVESIGNAL_PORT must be a number from 1 to 65535.")
    if web not in ("", "off") and not good(web.rpartition(":")[2]):
        raise SystemExit("GROOVESIGNAL_WEB must be off, or an address and a port such as 0.0.0.0:8080.")
    if os.getenv("GROOVESIGNAL_API", "").rpartition(":")[2].isdigit():
        raise SystemExit("GROOVESIGNAL_API is now on, off or open. Write the address and port of the web pages in GROOVESIGNAL_WEB.")
    configured_key(needed=not os.getenv("GROOVESIGNAL_HISTORY"))  # without one the receiver makes its own, and keeps it there
    return int(port)


@contextlib.contextmanager
def bound(host, port, address, number):
    """Says which setting is wrong when an address or port cannot be used."""
    try:
        yield
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise SystemExit(f"{number}: another program on this machine already uses port {port}.") from None
        if error.errno in (errno.EACCES, errno.EPERM):
            raise SystemExit(f"{number}: this user may not open port {port}. Choose one above 1023.") from None
        raise SystemExit(f"{address}: this machine does not have the address {host}.") from None


async def serve():
    port, kept, me, again = checked_port(), os.getenv("GROOVESIGNAL_HISTORY") or None, asyncio.current_task(), []
    said = []
    restored = bool(kept) and backup.take(kept, lambda **fields: said.append(fields))
    settings = Settings(kept, report)
    key = configured_key(needed=False)
    own = None if key else settings.own_key()
    covers = display.from_env(report, settings)
    recognizer = recognition.from_env(report, listeners=[covers], lengths=covers.length)
    receiver = Receiver(recognizer=recognizer)
    push = Push(settings)
    spinning = Spinning(receiver, settings, report, push=push)
    if recognizer:
        provider, quiet = recognizer.provider.name, Quiet(receiver, settings, report)
        quiet.wait = spinning.pending
        SINKS.append(quiet.record)
        SINKS.append(receiver.runoff.record)
    else:  # covers come only from recognized plays, and without them quiet would mute all music
        provider, quiet, covers = "off", None, None
    report(event="recognition_provider", provider=provider, display=covers.name if covers else "off",
           albums=covers.library.base if covers and covers.albums else "off")
    served = api.from_env(receiver, report, dict(
        recognition=provider, revision=REVISION), settings, covers, quiet)
    loop = asyncio.get_running_loop()
    if served:
        web = served[0]
        web.hub.spinning, web.push = lambda: spinning.minutes, push
        web.backups, web.restart = kept and backup.Backups(kept, report), lambda: (again.append(True), me.cancel())
        if web.backups:
            web.backups.restored = restored
        web.login.welcoming, web.own_key = own is not None, own
        receiver.login, receiver.signed_out = web.login, web.close_streams
        if covers:
            web.restore()
        # Covers report from a worker thread; the hub and its history belong to the event loop.
        SINKS.append(lambda fields: loop.call_soon_threadsafe(web.hub.record, fields))
    for fields in said:  # now that the log on the settings page hears it too
        report(**fields)
    # systemd stops the service with SIGTERM; turn it into a cancellation so the cover is released.
    loop.add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    muting = asyncio.create_task(quiet.run()) if quiet else None
    watching = asyncio.create_task(spinning.run())
    copying = asyncio.create_task(web.backups.run()) if served and web.backups else None
    scrobbling = asyncio.gather(*(service.run() for service in web.settings.scrobblers.values())) if served else None
    try:
        await run_servers(receiver, port, key or bytes.fromhex(own), served)
    except asyncio.CancelledError:
        pass
    finally:
        watching.cancel()
        for task in (muting, copying):
            if task:
                task.cancel()
        if served:
            scrobbling.cancel()
            await asyncio.gather(scrobbling, return_exceptions=True)  # or Python complains at every stop
            web.hub.save_heard()
            web.hub.history.close()  # first: a Tuneshine may take long to answer, and Docker ends this after 10 seconds
        if covers:
            covers.library.stopped = True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.to_thread(covers.release), 10 if again else None)
    if again:  # to put a backup back: the same program from the start, in the same process, as Docker watches that one
        sys.stdout.flush()
        os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])


async def run_servers(receiver, port, key, served=None):
    async with contextlib.AsyncExitStack() as servers:
        async def add(server):
            await servers.enter_async_context(server)
            # Leaving a server waits for its clients, and neither the microphone nor a page following the events ever hangs
            # up: the service then hung until it was killed, before it could store the song playing.
            servers.callback(server.abort_clients)
            servers.callback(server.close)
        host = os.getenv("GROOVESIGNAL_BIND", "").strip() or "127.0.0.1"  # empty would mean every address
        with bound(host, port, "GROOVESIGNAL_BIND", "GROOVESIGNAL_PORT"):
            await add(await asyncio.start_server(
                receiver.accept, host, port, ssl=tls_context(True, key), ssl_handshake_timeout=3, limit=8192))
        report(event="listening", port=port)
        socket_path = os.getenv("GROOVESIGNAL_CONTROL_SOCKET")
        if socket_path:
            # Only the service user and root may mute or unmute the Atom.
            old = os.umask(0o077)
            try:
                await add(await asyncio.start_unix_server(receiver.local, socket_path, limit=256))
            finally:
                os.umask(old)
            os.chmod(socket_path, 0o600)
            report(event="control_socket", path=socket_path)
        if served:
            web, host, web_port = served
            with bound(host, web_port, "GROOVESIGNAL_WEB", "GROOVESIGNAL_WEB"):
                await add(await asyncio.start_server(web.handle, host, web_port, limit=8192))
            report(event="web", host=host, port=web_port, pages=web.setting("pages", True), api=web.setting("api", "open"), control=web.controllable)
        await asyncio.Event().wait()  # until the service stops; Server.serve_forever would wait for the clients first

if __name__ == "__main__":
    asyncio.run(serve())
