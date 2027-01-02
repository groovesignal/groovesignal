"""What is playing, told from the receiver's events: the song on show, recent plays, a bounded log and live subscribers. No HTTP:
api.py serves it."""
import asyncio
import contextlib
import sys
import time
from collections import deque
from datetime import datetime
from statistics import median

from .albums import shares_artist
from .history import History
from .timeline import ending

LOOKUP_OUTCOMES = {"candidate", "new", "same", "no_match", "discarded", "error"}
NEAR_END = 75  # seconds before its end a song may have been heard last and still count as played to the end (a check every 30)
STEADY = 30  # seconds: Shazam is stumped only when at least 70% of them were loud. Changing a record is short noises, and
# the page blamed Shazam for them (seen live; in 42 stretches without a song it was nearly all of it or none).
GONE = 10  # seconds without the microphone before the pages are told: most dropouts are shorter, and the song goes on after them
FLIP_SHOWN = 300  # seconds "Time to flip the record" shows when nobody does
BREAK = 600  # seconds without a song that end a stretch of music; turning a record over does not
OVERDUE = 20  # seconds after a song's end from which the album's next one shows instead, as the best guess,
MISSED = 10  # and seconds without an answer: a song longer than its length says is missed once now and then
MID_SONG = 20  # a gap with more than this many seconds of the song left (its length known) is a quiet passage


def seconds(stamp):
    return int(datetime.fromisoformat(stamp).timestamp())


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Hub:
    """Folds receiver events into the current play, recent plays and a bounded log, and fans them out to
    live subscribers. Runs on the event loop; record() must never raise."""

    def __init__(self, clock=time.time, hold=90, log_size=500, max_subscribers=32,
                 covers_reported=False, history=None, loud=100.0):
        self.clock = clock
        # True when display.py (with or without a Tuneshine) picks each play's album and cover and reports it. Until it
        # does, a new song by the same artist keeps the cover showing and any other song has none, so no song flashes
        # Shazam's cover (often another edition) for a moment.
        self.covers_reported = covers_reported
        self.hold = hold  # seconds after the last match that a song still counts as playing
        self.log = deque(maxlen=log_size)
        self.history = history or History()
        # Per-minute counts of provider lookups for the last 24 hours: [minute, lookups, matched, no_match,
        # errors, rate_limited, plays]. In memory only, so they start over when the receiver restarts.
        self.minutes = deque()
        self.now = None  # the song on show: a candidate or the confirmed play
        self.confirmed = None
        self.listening = False  # a gap or the song's expected end came after the last answer
        self.level = None
        self.levels, self.loud_rms = deque(maxlen=STEADY), loud  # of the last seconds, and from which on one is loud
        self.quiet = False  # nothing to hear for a while, though a song counts as playing
        self.song_level = 0  # how loud the song was when it was last recognized
        self.network_gaps = 0
        self.subscribers = set()
        self.max_subscribers = max_subscribers
        self.next_id = 1
        self.failures = set()  # of record(), each told once
        self.started = clock()
        self.sound = None  # when a clip with something to hear was last looked up; None once it is quiet
        self.missed = None  # the first lookup without a match since a song was last heard
        self.unreachable = False  # the last lookup got no answer
        self.told = False  # whether open pages heard last that a song plays
        self.side_over = None  # when the record's side is over, as told last
        self.leaving = None  # the timer that tells them when the microphone stays away
        self.streaming = lambda: True  # whether the microphone sends (Api)
        self.microphone = lambda: {"microphone": None, "muted_after": None}  # for the pages (Api)
        self.settle = lambda: None  # makes the song on show agree with the timeline about its saved album (Api)
        self.album = lambda song: {}  # how far its album is, for a cassette's tape (Api)
        self.year = lambda group_id: None  # when its album first came out, for a saved one (Api)
        self.side = lambda: None  # when the record's side is over, and what comes then (Api)
        self.probably = lambda: None  # what plays most likely while no song is recognized (Api)
        self.spinning = lambda: None  # after how many minutes it was said that the record still turns, while it does (spinning.Spinning)
        self.music = None  # [when this stretch of music began, when a song was last heard]
        self.seasonal = lambda: False  # whether the pages may show seasonal effects, and how long (Api)
        self.lockscreen = lambda: True  # and the song on a phone's lock screen
        self.copies = lambda song: None  # the copies someone has of the album that plays (Api)
        self.disc = lambda song: None  # the disc the now-playing page shows with a song's cover, or None for none (Api)

    def loud(self):
        return [level >= self.loud_rms for level in self.levels]

    def steady(self):
        """Whether what is heard lasts, as music does and changing a record does not."""
        return 10 * sum(self.loud()) >= 7 * STEADY

    def stamp(self, fields):
        event = {"id": self.next_id, "time": iso(self.clock()), **fields}
        self.next_id += 1
        return event

    def record(self, fields):
        try:
            self._record(fields)
        except Exception as error:  # a bug here must never take down the receiver
            failure = f"could not handle {fields.get('event') if fields else None}: {type(error).__name__}"
            if failure not in self.failures:
                self.failures.add(failure)
                print(failure, file=sys.stderr, flush=True)

    def _record(self, fields):
        t, kind, outcome = self.clock(), fields.get("event"), fields.get("outcome")
        event = self.stamp({k: v for k, v in fields.items() if k not in ("loud", "sharp")})  # these are long, and only for Docker's log
        if kind == "level":
            self.level = {k: fields.get(k) for k in ("peak", "rms", "clipped")} | {"time": event["time"]}
            self.network_gaps = fields.get("gaps", 0)
            self.levels.append(fields.get("rms") or 0)
            self.publish(event, level=True)
            # The needle was lifted, say: far softer than the song, but for a noise or two. Not silent, as rooms are not (80
            # with music in another room, the record 1500). In the levels measured it was never wrong, a fixed limit 9 times.
            quiet = len(self.levels) == STEADY and sum(level >= self.song_level / 5 for level in self.levels) <= 3
            # Someone turns the record: the noises of that do not start it again, only music does. (Seen live: "Paused" came and went.)
            quiet = quiet or self.side_over is not None and 0 <= t - self.side_over < FLIP_SHOWN and not self.steady()
            over = self.told and self.over(t)  # by time: no other event says so
            if quiet != self.quiet or over:
                self.quiet = quiet
                self.publish_now()
            return
        if kind in ("mode", "disconnected"):
            self.levels.clear()
            self.quiet = False
        if kind == "recognition" and outcome in ("new", "same"):  # one answer alone may be from another room
            self.song_level = median(list(self.levels)[-12:] or [0])  # a clip's length
        if outcome != "kept":  # a routine refresh of the cover showing
            self.log.append(event)
        if kind == "recognition" and outcome in LOOKUP_OUTCOMES:
            self.count(t, fields)
        if kind in ("gap", "track_end", "disconnected") or outcome in ("new", "counted"):
            self.save_heard()
        changed = self.update(fields, t)
        self.publish(event)
        short = self.leaving and not self.streaming()  # it is away, perhaps only for a moment: left() tells if not
        if changed and self.streaming() or kind in ("spinning", "mode", "connected") or kind in ("control_connected", "control_disconnected") and not short:
            self.publish_now()
        elif kind == "disconnected":
            if self.leaving:
                self.leaving.cancel()
            with contextlib.suppress(RuntimeError):  # no loop: a test
                self.leaving = asyncio.get_running_loop().call_later(GONE, self.left)

    def left(self):
        self.leaving = None
        if not self.streaming():
            self.publish_now()

    def publish_now(self):
        self.publish(self.stamp({"event": "now", **self.snapshot(self.streaming())}))

    def save_heard(self):
        """Store how long the confirmed play was heard: when it may be over, not on every answer."""
        if self.confirmed:
            self.history.update(self.confirmed.get("play"), heard=iso(self.confirmed["heard"]))

    def save_cover(self):
        """Store the album and cover of the play on show."""
        song = self.now
        if song.get("play") is not None:
            self.history.update(song["play"], album=song["album"], cover=song["cover"],
                                release_group=song.get("release_group"))

    def is_now(self, fields):
        """Whether an event is about the song showing. Shazam lists some recordings under several track ids, so the
        same ISRC counts too (a cover reported under the first id was ignored for a minute)."""
        return bool(self.now) and (self.now["track_id"] == fields.get("track_id")
                                   or bool(fields.get("isrc")) and self.now.get("isrc") == fields["isrc"])

    def update(self, fields, t):
        """Fold an event into what shows. Whether that changed."""
        kind, outcome = fields.get("event"), fields.get("outcome")
        if kind == "recognition":
            return self.answered(fields, outcome, t)
        if kind == "display":
            return self.displayed(fields, outcome)
        if kind in ("gap", "track_end") and self.now and not self.listening and not self.mid_song(kind, t):
            # A gap or the song's expected end: the receiver is checking what plays now, so the song showing may
            # be over. Lifted by its next answer.
            self.listening = True
            return True
        if kind == "length" and self.confirmed and fields.get("seconds"):
            self.confirmed["length"] = fields["seconds"]
            self.history.update(self.confirmed.get("play"), length=fields["seconds"])
            return self.now is self.confirmed
        return False

    def answered(self, fields, outcome, t):
        """An answer about what plays."""
        if outcome == "no_match" and self.missed is None:
            self.missed = t
            self.save_heard()  # the song may be over, and the guess goes by how long it was heard
        elif outcome in ("candidate", "new", "same"):
            self.missed = None
        if outcome in LOOKUP_OUTCOMES | {"quiet"}:
            self.sound = None if outcome == "quiet" else t
            self.unreachable = outcome == "error"
        if outcome in ("candidate", "new", "same"):
            self.music = [self.music[0] if self.music and t - self.music[1] <= BREAK else t, t]
        if fields.get("early"):
            return False  # most likely a stray answer in the middle of a song: shown when a second one agrees
        if outcome in ("candidate", "new", "same", "dropped"):
            self.listening = False
        if outcome in ("candidate", "new"):
            self.show(fields, outcome, t)
            return True
        # "same" is the receiver's word that the confirmed play goes on, even when Shazam answered with another
        # catalogue entry for the recording ("O Holy Night" came back under a new track id
        # and the page fell to "Waiting for music" three minutes before the song ended).
        if outcome == "same" and self.confirmed:
            self.confirmed.update(offset=fields.get("offset"), heard=t)
            self.now = self.confirmed
            return True
        if outcome == "counted" and self.is_now(fields):  # no answer, but the song on show is a play after all, since it was heard
            self.show(fields, "new", self.now["heard"])
            if self.minutes:
                self.minutes[-1][6] += 1
            return True
        if outcome == "dropped":
            self.now = self.confirmed  # the candidate was a stray answer; the one that said so comes right after
        return False

    def show(self, fields, outcome, t):
        """Show the song of an answer, and store it as a play once it is confirmed."""
        keep = self.now if self.is_now(fields) else None
        # With covers reported, a new song has no cover until its own is chosen, so it never changes from Shazam's
        # to the album's; a song by the same artist keeps the one showing meanwhile (an album run).
        hold = not keep and self.covers_reported
        source = keep or (self.now if hold and self.now and (self.now.get("cover") or self.now.get("saved_cover")) and shares_artist(
            self.now.get("artist") or "", fields.get("artist") or "") else None)
        song = {k: fields.get(k) for k in ("track_id", "title", "artist", "album", "isrc", "artwork")}
        song.update(state="candidate" if outcome == "candidate" and not fields.get("likely") else "confirmed",
                    cover=source["cover"] if source else None if hold else fields.get("artwork"),
                    album=source["album"] if source and source.get("album") else fields.get("album"),
                    offset=fields.get("offset"), started=keep["started"] if keep else iso(t), heard=t)
        if keep and keep is self.confirmed and outcome == "new":  # played again: it has a start of its own
            began = t - max(0, song["offset"] or 0)
            song["started"] = iso(t if ending(began, t, keep.get("length")) else began)  # else nobody heard it start (timeline.false_start)
        if hold:
            song["held"] = fields.get("album")  # Shazam's album, shown if the display never reports
        elif keep and "held" in keep:
            song["held"] = keep["held"]  # confirmed before the display reported
        if keep:
            song.update(release_group=keep.get("release_group"), saved_cover=keep.get("saved_cover"), chosen=keep.get("chosen"))
        if source:  # which album the cover showing is of, before this song's own is known: for its record's label
            song["cover_group"] = source.get("release_group") or source.get("cover_group")
            song["saved_cover"] = source.get("saved_cover")  # it may be someone's own picture
        self.now = song
        if outcome == "new":
            self.confirmed = song
            # Until its cover is chosen it is listed with the one showing, an album's by the same artist, or else with Shazam's.
            song["play"] = self.history.add(
                song | dict(heard=iso(t), cover=song["cover"] or song["artwork"] if "held" in song else song["cover"]),
                began=t - song["offset"] if song["offset"] is not None else None)

    def displayed(self, fields, outcome):
        """What the display says about a song's album and cover."""
        if (outcome in ("cover", "track", "kept", "no_cover") or outcome == "error" and fields.get("cover")) and self.is_now(fields):
            if self.now.get("chosen") and fields.get("release_group") != self.now.get("release_group"):
                return False  # the user put this play on another album
            # The Tuneshine client resolved the album (MusicBrainz) and the cover it shows.
            self.now["cover"] = fields.get("cover")
            self.now.pop("cover_group", None)
            if fields.get("album"):
                self.now["album"] = fields["album"]
            self.now["release_group"] = fields.get("release_group")
            self.now["saved_cover"] = fields.get("saved_cover")
            self.now.pop("held", None)
        elif outcome in ("error", "yielded") and self.now and "held" in self.now:
            # The display failed or gave way: show Shazam's cover and album after all.
            self.now.update(cover=self.now["artwork"], album=self.now.pop("held"), cover_group=None, saved_cover=None)
        else:
            return False
        self.save_cover()
        return True

    def mid_song(self, kind, t):
        """Whether a gap came well before the song's expected end: a quiet passage, not a track change. (Seen
        live: "White Christmas" paused for 3-6 s three times and showed "Listening…" each time.)"""
        song = self.now
        if kind != "gap" or song is not self.confirmed or not song.get("length") or song.get("offset") is None:
            return False
        return song["length"] - (song["offset"] + t - song["heard"]) > MID_SONG

    def over(self, t):
        """Whether the song on show no longer plays: no answer for a while, or it is past its end and the album says what follows."""
        song = self.now
        if not song or t - song["heard"] > self.hold:
            return True
        missed = self.missed is not None and t - self.missed >= MISSED and not self.unreachable
        return song is self.confirmed and missed and bool(song.get("length")) and song.get("offset") is not None \
            and song["offset"] + t - song["heard"] > song["length"] + OVERDUE and self.steady() and self.probably() is not None

    def snapshot(self, streaming=True):
        self.settle()
        song, microphone, now = self.now, self.microphone(), self.clock()
        streaming = streaming and microphone["microphone"] in (None, "unmuted")  # its stream closes a moment later
        # Shazam not answering is asked less and less often, but the music goes on.
        searching = streaming and self.sound is not None and (now - self.sound <= self.hold or self.unreachable and any(self.loud()))
        stumped = searching and self.steady()
        ago = now - song["heard"] if song else None
        playing = streaming and not self.over(now)
        always = {"unreachable": self.unreachable, "seasonal": self.seasonal(), "lockscreen": self.lockscreen(),
                  "quiet": playing and self.quiet, "spinning": None if playing or not streaming else self.spinning(), **microphone}
        if song is None:
            return {"playing": False, "listening": searching, "probably": self.probably() if searching else None, "stumped": stumped, **always}
        out = {k: v for k, v in song.items() if k not in ("heard", "held", "play", "chosen")}
        out.update(playing=playing, heard=iso(song["heard"]), heard_ago=round(ago, 1),
                   music_since=iso(self.music[0]) if self.music else None,
                   listening=self.listening if playing else searching, stumped=stumped and not playing, disc=self.disc(song),
                   probably=self.probably() if searching and not playing else None, **always)
        # Between two songs of an album, the one whose cover and name still show.
        out["year"] = self.year(song.get("release_group") or song.get("cover_group"))
        if playing and song.get("offset") is not None:
            out["position"] = round(song["offset"] + ago, 1)  # estimated seconds into the track
        out["flip"] = self.flip(song, playing, out["probably"]) if streaming else None
        if out["flip"] and out["flip"]["left"] <= 0:
            # The needle in the last groove, or talk, is not side two's first song; steady sound may be.
            out["flip" if out["probably"] and stumped else "probably"] = None
        # The song stays, paused, while the record is due to be turned.
        waits = not playing and self.quiet and bool(out["flip"]) and out["flip"]["left"] <= 0
        out["quiet"] = out["quiet"] or waits
        side = (playing or waits) and song is self.confirmed and self.side()  # an unsure song has no place yet: the last one's would show
        out["place"] = side["place"] if side else None
        out["copies"] = self.copies(song) if playing or out["flip"] else None
        if playing and out["disc"] == "cassette":  # the timeline is read for it, so only when it shows
            out.update(self.album(song))
        return out

    def flip(self, song, playing, guess):
        """{left: seconds until the record's side is over, about, then, last_song, length: see sides.py}, or None. Once it is over, left is
        negative for as long as the reminder shows."""
        side = self.side()
        if not side or song["heard"] > side["ends"] + NEAR_END:  # it plays longer than MusicBrainz says
            return None
        left = round(side["ends"] - self.clock(), 1)
        if left > 0:
            shows = playing or guess
        else:
            # Only when the side was heard until near its end: someone stopped halfway, and was told to flip when it would have been over.
            shows = side["then"] in ("flip", "change") and "about" not in side and left > -FLIP_SHOWN and (song is self.confirmed or not playing) \
                and self.confirmed and self.confirmed["heard"] >= side["ends"] - NEAR_END
        return {"left": left} | {k: side[k] for k in ("about", "then", "last_song", "length") if k in side} if shows else None

    def plays(self, limit, before=None):
        return [{k: v for k, v in play.items() if k not in ("began", "length")} | {"time": play["started"]} for play in self.history.plays(limit, before)]

    def count(self, t, fields):
        minute = int(t // 60)
        if not self.minutes or self.minutes[-1][0] != minute:
            self.minutes.append([minute, 0, 0, 0, 0, 0, 0])
            self.trim(minute)
        bucket = self.minutes[-1]
        outcome = fields.get("outcome")
        bucket[1] += 1
        if outcome in ("candidate", "new", "same"):
            bucket[2] += 1
        elif outcome == "no_match":
            bucket[3] += 1
        elif outcome == "error":
            bucket[4] += 1
            if "429" in str(fields.get("error", "")):
                bucket[5] += 1  # the provider asked us to slow down
        if outcome == "new":
            bucket[6] += 1

    def trim(self, minute):
        """Let go of what is older than 24 hours."""
        while self.minutes and self.minutes[0][0] <= minute - 1440:
            self.minutes.popleft()

    def lookups(self):
        """Lookup counts for the last hour and the last 24 hours (in memory, since the receiver started)."""
        now = int(self.clock() // 60)
        self.trim(now)
        hour = sum(b[1] for b in self.minutes if b[0] > now - 60)
        day = [sum(b[i] for b in self.minutes) for i in range(1, 7)]
        return {"last_hour": hour, "last_day": day[0],
                "last_day_outcomes": dict(zip(("matched", "no_match", "errors", "rate_limited", "plays"), day[1:])),
                "counting_since": iso(max(self.started, self.clock() - 86400))}

    # Live subscribers: each gets a bounded queue; a subscriber that falls behind is cut off.
    def subscribe(self, level=False):
        if len(self.subscribers) >= self.max_subscribers:
            return None
        sub = (asyncio.Queue(maxsize=256), level)
        self.subscribers.add(sub)
        return sub

    def unsubscribe(self, sub):
        self.subscribers.discard(sub)

    def publish(self, event, level=False):
        if event.get("event") == "now":
            self.told, flip = event["playing"], event.get("flip")
            self.side_over = self.clock() + flip["left"] if flip and flip["then"] in ("flip", "change") and "about" not in flip else None
        for sub in list(self.subscribers):
            queue, wants_level = sub
            if level and not wants_level:
                continue
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self.drop(sub)

    def drop(self, sub):
        """Free a subscriber's place at once, and end its stream."""
        self.subscribers.discard(sub)
        while not sub[0].empty():
            sub[0].get_nowait()
        sub[0].put_nowait(None)
