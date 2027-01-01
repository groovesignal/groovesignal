"""Song recognition from what the microphone tells.

The sound stays in the microphone. It sends how loud each frame was, and the fingerprint of a stretch (a Clip, 12 seconds at
most) when asked. That goes to the provider and is dropped. Providers are replaceable: anything with a name and
recognize(fingerprint, seconds) -> Match | None that raises ProviderError on failure.

When to look (Scheduler): soon after music starts or resumes after a gap, using only audio from after the
gap; every few seconds while searching; every 30 seconds while a confirmed song plays, and just after the song
should end when its length is known (tracks that run into each other leave no gap to hear). What counts as a play
(Recognizer): a song becomes a play once two answers agree, or at once when it continues the artist of the
play before it; a single stray answer only moves the cover.
"""
import asyncio
import base64
import json
import math
import os
import random
import re
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field, replace

from . import fetch
from .albums import alike, norm, titles
from .protocol import FPS

# Audio-time cadence, counted in frames so it follows the stream rather than the clock.
# The codec's first second after each start is a warm-up transient, never music.
WARMUP_FRAMES = FPS
MIN_CLIP = 5 * FPS  # shortest clip worth a lookup
FAST = 5 * FPS  # between checks while searching or confirming
FAST_TRIES = 6  # fast misses before searching slows down (about 30 s: soft openings and lead-in grooves)
MEDIUM = 15 * FPS  # between checks after the fast misses, for songs whose openings are hard to place
MEDIUM_TRIES = 12  # misses (fast and medium) before searching slows to SLOW, about 2 minutes in
SLOW = 60 * FPS  # between checks once a song stays unknown
# After this many misses in a row, gaps or not, what is heard is likely no music: a click in a quiet room started six
# fast checks each time, until Shazam refused (155 lookups, no match, 29 refused).
IDLE_MISSES = 12
# Between lookups from then on, at least: talk or a TV has a pause every few seconds, each a new start. Not until this
# long after the last song: a song Shazam does not know misses as often, and the next one must not wait.
IDLE = 30 * FPS
IDLE_AFTER = 10 * 60 * FPS
MAX_PAUSE = 120  # seconds without lookups after errors, at most: a record put on meanwhile waits that long
# Between checks while a confirmed song plays. A skip often leaves no gap to hear and no length predicts it, so this is
# how long a new song can go unnoticed (at 60 s, seen live: 49 and 54 s into skipped-to songs).
STEADY = 30 * FPS
# This much quiet, then sound, is a new start (a track gap, needle drop or skip). Quiet passages in jazz
# ballads ran about 1.5 s live; record gaps 2.4-2.9 s.
GAP_FRAMES = 2 * FPS
RETRIGGER = 20 * FPS  # at most one gap start per 20 s, so quiet passages cannot multiply lookups
# The song's length (MusicBrainz) says when it should end: this long after that, search as after a gap. Editions of
# a recording differ by a few seconds.
END_MARGIN = 2 * FPS
RESTART_SLACK = 5  # seconds a song that started over may be further in than the time since it was last heard
LIKELY_WAIT = 30  # seconds after which a likely song counts, when nothing spoke against it
SAME_START = 3  # seconds apart that two titles may have begun and still be one piece of music (0 to 2 live)
LENGTH_WAIT = 3  # seconds an answer waits for the song's length


@dataclass(frozen=True)
class Match:
    provider: str
    track_id: str
    title: str
    artist: str
    album: str | None = None
    isrc: str | None = None
    artwork: str | None = None
    offset: float | None = None  # track position in seconds: where the clip starts, then (Recognizer) where it ends
    provider_ids: dict = field(default_factory=dict)
    also: set = field(default_factory=set, compare=False)  # names an album prints for this recording (MusicBrainz.learn)

    @property
    def song(self):
        """The recording's identity. Shazam lists some recordings under several keys, so prefer the ISRC,
        then the Apple Music ID, then the provider's own key."""
        if self.isrc:
            return ("isrc", self.isrc.upper())
        if self.provider_ids.get("apple_music"):
            return ("apple_music", self.provider_ids["apple_music"])
        return (self.provider, self.track_id)


def base_title(title):
    """A title without bracketed qualifiers such as "(2006 Remaster)" or "[Live]", case folded."""
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title).strip().casefold()


class ProviderError(Exception):
    pass


class Clip:
    """A stretch of what the microphone heard, up to the frame `last`: how loud it was, and its fingerprint for the asking."""

    def __init__(self, last, levels, ask):
        self.last, self.frames, self.ask = last, len(levels), ask
        self.seconds = self.frames / FPS
        self.rms = math.sqrt(math.sumprod(levels, levels) / len(levels))

    async def fingerprint(self, frames=None):
        """Of its last `frames`, or of all; None when the microphone has none."""
        return await self.ask(self.last, frames or self.frames)


class SongRecProvider:
    """SongRec's way to ask Shazam (https://github.com/marin-m/SongRec, by Marin Moulinier, GPL-3.0-or-later), with the standard
    library only."""

    name = "songrec"
    URL = ("https://amp.shazam.com/discovery/v5/en/US/android/-/tag/{}/{}?sync=true&webv3=true"
           "&sampling=true&connected=&shazamapiversion=v3&sharehub=true&video=v3")
    USER_AGENT = "Dalvik/2.1.0 (Linux; U; Android 14; Pixel 8 Build/AP2A.240805.005)"

    def __init__(self, timeout=10, urlopen=urllib.request.urlopen):
        self.timeout = timeout
        self.urlopen = urlopen
        # Random per process, like a fresh app install: nothing derived from this host.
        self.ids = (str(uuid.uuid4()).upper(), str(uuid.uuid4()))

    def lookup(self, uri, sample_ms):
        now = int(time.time() * 1000)
        # Like SongRec, report a random location rather than a real one.
        body = dict(geolocation=dict(altitude=random.uniform(100, 500), latitude=random.uniform(-90, 90),
                                     longitude=random.uniform(-180, 180)),
                    signature=dict(samplems=sample_ms, timestamp=now, uri=uri),
                    timestamp=now, timezone="Europe/Paris")
        request = urllib.request.Request(self.URL.format(*self.ids), data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": self.USER_AGENT,
                                                  "Content-Language": "en_US"})
        try:
            with self.urlopen(request, timeout=self.timeout) as response:
                return json.loads(fetch.read(response, 2_000_000, self.timeout))
        except urllib.error.HTTPError as error:
            raise ProviderError(f"HTTP {error.code}") from None
        except (OSError, ValueError) as error:
            raise ProviderError(type(error).__name__) from None

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            return None
        track = data.get("track")
        if not data.get("matches") or not isinstance(track, dict) or not track.get("key"):
            return None
        meta = {m["title"]: m["text"] for section in track.get("sections") or []
                for m in section.get("metadata") or [] if isinstance(m, dict) and "title" in m and "text" in m}
        images = track.get("images") or {}
        artwork = images.get("coverarthq") or images.get("coverart")
        offset = data["matches"][0].get("offset")
        ids = {"shazam": str(track["key"])}
        for action in (track.get("hub") or {}).get("actions") or []:
            if action.get("type") == "applemusicplay" and action.get("id"):
                ids["apple_music"] = str(action["id"])
        return Match(provider=cls.name, track_id=str(track["key"]), title=track.get("title") or "",
                     artist=track.get("subtitle") or "", album=meta.get("Album"), isrc=track.get("isrc"),
                     artwork=artwork if isinstance(artwork, str) and artwork.startswith("https://") else None,
                     offset=float(offset) if isinstance(offset, (int, float)) else None, provider_ids=ids)

    def recognize(self, fingerprint, seconds):
        uri = "data:audio/vnd.shazam.sig;base64," + base64.b64encode(fingerprint).decode()
        return self.parse(self.lookup(uri, round(seconds * 1000)))


class Recognizer:
    """Turns the provider's answers into plays. Runs on the event loop; only provider.recognize runs in a
    worker thread, and never two at once."""

    def __init__(self, provider, report, min_rms=60.0, play_gap=90.0, replay_rewind=20.0,
                 clock=time.monotonic, listeners=(), probe_seconds=0, lengths=None):
        self.provider = provider
        self.lengths = lengths  # match -> the song's length in seconds, or None (MusicBrainz); None to skip
        self.left = None  # seconds of the confirmed play left after the last clip, when its length is known
        self.ends = None  # when the confirmed play should be over; None when that is not known, or after a gap
        self.length_for = None  # (song, length) last reported
        self.measuring = None  # the length lookup under way
        self.listeners = list(listeners)  # objects with play(match): told of candidates and plays
        self.report = report
        self.min_rms = min_rms
        self.quiet = False  # the last clip offered was quiet
        self.play_gap = play_gap  # seconds without a match after which the same track counts as a new play
        self.replay_rewind = replay_rewind  # an offset this far behind the last one means the track restarted
        self.clock = clock
        # Measurement only: also look up the last few seconds of each new song's first clip and log whether
        # the shorter clip gives the same answer.
        self.probe_frames = int(probe_seconds * FPS)
        self.task = None
        self.not_before = 0.0
        self.failures = 0
        self.current = None  # the confirmed play
        self.matched_at = None
        self.jump = None  # (match, when, whether it can have started over): the confirmed song, but further back
        self.pending = None  # a song heard once, not yet a play
        self.pending_at = None
        self.likely = False  # the song heard once is by the artist of the confirmed play: it counts unless something speaks against it

    @property
    def busy(self):
        return self.task is not None

    def offer(self, clip, alive, done=None):
        """Consider one clip. alive() says whether its stream is still the active one; done(outcome) is
        called with the outcome, at once for busy, backoff and quiet."""
        was_quiet, self.quiet = self.quiet, False
        if self.busy:
            outcome = "busy"
            self.report(event="recognition", outcome=outcome)
        elif self.clock() < self.not_before:
            outcome = "backoff"
            self.settle_late(self.clock())
            self.report(event="recognition", outcome=outcome)
        elif (level := round(clip.rms, 1)) < self.min_rms:
            outcome, self.quiet = "quiet", True
            self.settle_late(self.clock())
            if not was_quiet:  # log the start of a quiet stretch, not every free check during it
                self.report(event="recognition", outcome=outcome, rms=level)
        else:
            self.task = asyncio.create_task(self.run(clip, alive, done))
            return
        if done:
            done(outcome)

    async def run(self, clip, alive, done=None):
        outcome = "error"
        try:
            started = self.clock()
            fingerprint = await clip.fingerprint()
            if fingerprint is None and alive():
                outcome = "no_fingerprint"  # it began anew a moment ago: asked again soon
                self.report(event="recognition", outcome=outcome)
                return
            try:
                # Muted or gone meanwhile: nothing more is sent.
                match = await asyncio.to_thread(self.provider.recognize, fingerprint, clip.seconds) if alive() else None
            except Exception as error:  # a provider bug must not stop recognition for good
                self.pause(error)
                return
            if match is not None and match.offset is not None:
                # The provider gives the track position where the clip starts. Clips after a gap all start
                # at the gap, so use the position at the clip's end: it moves with the music whatever the
                # clip length.
                match = replace(match, offset=round(match.offset + clip.seconds, 2))
                if self.ahead(match, started):
                    await self.measure()  # may be known by now: past_end needs it
            took = round(self.clock() - started, 2)
            if not alive():
                # The stream ended (mute or disconnect) while the lookup ran; drop the answer.
                outcome = "discarded"
                self.report(event="recognition", outcome=outcome, seconds=took)
                return
            self.failures = 0
            outcome = self.handle(match, took)
            self.left = None
            if outcome in ("new", "same"):
                await self.measure()
            if outcome == "candidate" and alive() and self.probe_frames and clip.frames >= self.probe_frames + 2 * FPS:
                await self.probe(clip, match)
        finally:
            self.task = None
            if done:
                done(outcome)

    def pause(self, error):
        """No lookups for a while after an error, longer each time in a row."""
        self.failures += 1
        delay = min(30 * 2 ** (self.failures - 1), MAX_PAUSE)
        self.not_before = self.clock() + delay
        detail = str(error) if isinstance(error, ProviderError) else type(error).__name__
        self.report(event="recognition", outcome="error", error=detail[:80], retry_in=delay)

    async def measure(self):
        """How much of the confirmed play is left, from its length; reports the length once per play."""
        play = self.current
        if self.lengths is None or play is None or play.offset is None:
            return
        # Listening never waits long for a slow MusicBrainz: a late length is remembered there for the next answer.
        if self.measuring is not None and not self.measuring.done():
            return
        self.measuring = asyncio.create_task(asyncio.to_thread(self.lengths, play))
        self.measuring.add_done_callback(lambda task: task.cancelled() or task.exception())
        try:
            length = await asyncio.wait_for(asyncio.shield(self.measuring), LENGTH_WAIT)
        except TimeoutError:
            return
        except Exception as error:  # a lookup failure only costs the end-of-song check
            self.report(event="length", outcome="error", error=type(error).__name__)
            return
        if not length:
            return
        self.left = length - play.offset
        self.ends = self.matched_at + self.left
        if self.length_for != (play.song, length):
            self.length_for = (play.song, length)
            self.report(event="length", track_id=play.track_id, seconds=round(length, 1))

    async def probe(self, clip, match):
        seconds = self.probe_frames / FPS
        try:
            fingerprint = await clip.fingerprint(self.probe_frames)
            if fingerprint is None:
                return
            other = await asyncio.to_thread(self.provider.recognize, fingerprint, seconds)
        except Exception as error:
            self.report(event="probe", seconds=seconds, outcome="error", error=type(error).__name__)
            return
        if other is None:
            outcome = "no_match"
        elif other.song == match.song or base_title(other.title) == base_title(match.title):
            outcome = "agree"
        else:
            outcome = "differ"
        self.report(event="probe", seconds=seconds, outcome=outcome, track_id=match.track_id)

    def continues(self, match, ref, ref_at, now):
        """Whether match is the song ref still playing, and the match to keep for it."""
        if ref is None:
            return False, match
        # How much further the song is than the time since then explains, or None when a track position is missing.
        elapsed = now - ref_at
        drift = None if None in (match.offset, ref.offset) else match.offset - ref.offset - elapsed
        other = match.song != ref.song
        # A different recording with the same title is a cover version Shazam confused with the one
        # playing (seen live with a Christmas standard, also misspelled): keep the play's identity.
        if other and base_title(match.title) != base_title(ref.title) and not alike(titles(match.title), titles(ref.title)):
            # A new song cannot have begun when this one did: it is the same music, which Shazam knows under two titles
            # (the main title of "Home Alone" and "The House" took turns). Keep the confirmed
            # title; a song heard once may be a stray answer, which can name the right place too. Nor can it be the same once
            # that song is over: minutes later the place fits by chance ("Mule" at 510 s, "Midnight Blue" of 243 s before it).
            song, length = self.length_for or (None, None)
            over = song == ref.song and match.offset is not None and match.offset > length + self.replay_rewind
            same = ref is self.current and drift is not None and abs(drift) <= SAME_START and not over
        elif drift is None:
            same = elapsed <= self.play_gap
        else:
            # The track position says it all: moving with the clock is the same play, however long the
            # misses in between; jumping back means the record restarted the track.
            same = abs(drift) <= self.replay_rewind or (drift > 0 and elapsed <= self.play_gap)
        return same, replace(ref, offset=match.offset) if same and other else match

    def ahead(self, match, now):
        """Whether the match is the confirmed song, but further on than the time since then explains."""
        ref = self.current
        return ref is not None and None not in (match.offset, ref.offset) \
            and match.offset - ref.offset - (now - self.matched_at) > self.replay_rewind \
            and (match.song == ref.song or alike(titles(match.title), titles(ref.title)))

    def past_end(self, match, now):
        """Whether the match jumps past the end of the confirmed song: it names a longer recording, in which the next song follows
        ("Mule" at 467 s, of 419, all through "Soul Lament"). A song that is only longer than its length says goes on without a jump."""
        if self.length_for is None or not self.ahead(match, now):
            return False
        song, length = self.length_for
        return song == self.current.song and self.current.offset <= length < match.offset

    def went_back(self, match, now):
        """What to make of the confirmed song at an earlier place than it should be: "new" when it started over, else the
        match to go on with; None when this is not that case. A part that repeats exactly also answers with its first place
        ("Snowman" at 131.6 s, then at 86.2 s half a minute later, was stored twice; so were four other
        songs on that album), so it takes a second answer that goes on from there. And a song that started over since it was
        last heard cannot be further in than that time, so anything later is the same play."""
        ref, ref_at = self.current, self.matched_at
        if ref is None or match.song != ref.song or None in (match.offset, ref.offset):
            return None
        elapsed = now - ref_at
        if match.offset - ref.offset >= elapsed:
            return None  # ahead, not back
        could_restart = match.offset <= elapsed + RESTART_SLACK
        if could_restart and elapsed > self.play_gap:
            return "new"
        if self.jump is not None:
            first, first_at, restarted = self.jump
            if abs((match.offset - first.offset) - (now - first_at)) <= self.replay_rewind:
                # It does go on from there: played again, or someone moved the needle back.
                self.jump = None
                return "new" if restarted else match
        self.jump = (match, now, could_restart)
        return replace(match, offset=round(ref.offset + elapsed, 2))

    def tell(self, match):
        for listener in self.listeners:
            listener.play(match)

    def confirm(self, match, now, took):
        self.current, self.matched_at = match, now
        self.pending = self.pending_at = self.jump = self.ends = self.length_for = None
        self.likely = False
        self.tell(match)
        self.report(event="recognition", outcome="new", provider=match.provider, track_id=match.track_id,
                    title=match.title, artist=match.artist, album=match.album, isrc=match.isrc,
                    artwork=match.artwork, offset=match.offset, provider_ids=match.provider_ids, seconds=took)
        return "new"

    def drop(self):
        """The song heard once was a stray answer."""
        self.report(event="recognition", outcome="dropped", track_id=self.pending.track_id,
                    title=self.pending.title, artist=self.pending.artist)
        self.pending = self.pending_at = None
        self.likely = False

    def room(self, match, now):
        """Whether match began after the song heard once was heard, so that both can have played."""
        return match.offset is None or now - match.offset >= self.pending_at - SAME_START

    def settle(self):
        """A likely song nothing spoke against is a play, from when it was heard. Shazam knows some quiet songs only once in
        their whole length: of about 750 plays, 23 would be lost if each needed a second answer."""
        song, self.matched_at = self.pending, self.pending_at
        self.current, self.pending, self.pending_at, self.jump, self.ends, self.likely = song, None, None, None, None, False
        self.report(event="recognition", outcome="counted", track_id=song.track_id, title=song.title, artist=song.artist,
                    album=song.album, isrc=song.isrc, artwork=song.artwork, offset=song.offset)

    def settle_late(self, now):
        if self.likely and now - self.pending_at >= LIKELY_WAIT:
            self.settle()

    def stream_ended(self):
        """Nothing more is heard that could speak against a likely song. (Seen three times: a mute or a lost connection right after
        the only answer for a song. All three were real.)"""
        self.ends = None
        if self.likely:
            self.settle()

    def go_on(self, kept, match, now, took):
        """The confirmed play continues, as kept; match is the answer that said so."""
        if self.pending is not None:
            self.drop()
        self.current, self.matched_at = kept, now
        self.tell(kept)
        self.report(event="recognition", outcome="same", track_id=kept.track_id, offset=kept.offset,
                    seconds=took, **({"heard_at": match.offset} if kept.offset != match.offset else {}),
                    **({"heard_as": match.title} if match.song != kept.song else {}))
        return "same"

    def handle(self, match, took=None):
        """Fold one answer into the plays; returns no_match, candidate, new or same."""
        now = self.clock() - (took or 0)  # when the clip ended, as its position is of then; an answer can take 14 s
        if match is None or self.past_end(match, now):
            self.settle_late(now)
            self.report(event="recognition", outcome="no_match", seconds=took)
            return "no_match"
        # The candidate heard again: now it is a play.
        same, kept = self.continues(match, self.pending, self.pending_at, now)
        if same:
            return self.confirm(kept, now, took)
        # The confirmed play continues; a candidate heard in between was a stray answer.
        same, kept = self.continues(match, self.current, self.matched_at, now)
        if same:
            self.jump = None
        elif self.likely and match.offset is not None and match.song == self.current.song and self.room(match, now):
            kept = "new"  # after the likely song, from the start
        else:
            kept = self.went_back(match, now)
        if kept and kept != "new":
            return self.go_on(kept, match, now, took)
        same_artist = self.current is not None and norm(match.artist) == norm(self.current.artist)
        if self.likely:
            # The next song on the record was already playing when the likely one was "heard": that was a stray answer. One by
            # someone else tells nothing, as it may be a stray itself.
            if same_artist and not self.room(match, now):
                self.drop()
            else:
                self.settle()
        if kept == "new":
            return self.confirm(match, now, took)
        # The same artist as the play before (the next track, the other side, a replay) is likely right; a stray answer is
        # nearly always someone else. Not always (another recording of the poem Louis Armstrong was reading).
        self.likely = same_artist and now - self.matched_at <= 30 * 60
        self.pending, self.pending_at = match, now
        # The cover changes at once, and only the play waits for a second answer. But another artist while the song before should
        # go on, without a gap, is mostly a stray answer: then the cover waits too (a dance single in "Halloween").
        early = not self.likely and self.ends is not None and now < self.ends
        if not early:
            self.tell(match)
        self.report(event="recognition", outcome="candidate", track_id=match.track_id, title=match.title,
                    artist=match.artist, album=match.album, isrc=match.isrc, artwork=match.artwork,
                    offset=match.offset, seconds=took, **({"likely": True} if self.likely else {}), **({"early": True} if early else {}))
        return "candidate"


class Scheduler:
    """When to look, for one stream. Counts frames, so timing follows the audio, not the clock."""

    def __init__(self, recognizer, report, ask, gap_rms=100.0):
        self.recognizer = recognizer
        self.report = report
        self.ask = ask  # (last frame, number of frames) -> their fingerprint
        self.gap_rms = gap_rms
        self.start = None  # first frame of the music now playing (after warm-up or a gap)
        self.next_check = None
        self.mode = "search"  # search, confirm or steady
        self.tries = 0
        self.misses = 0  # in a row, also across gaps
        self.quiet_run = 0
        self.last_gap = -RETRIGGER
        self.asked_at = None
        self.missed_at = None  # when the last lookup without a match was asked (a quiet clip is no lookup)
        self.heard_at = -IDLE_AFTER  # when the last lookup with a match was asked
        self.end_at = None  # frame just after the confirmed song should end, when its length is known
        self.overran = False  # the song played on past its expected end once already

    def search(self, sequence, tries=0):
        """Look for another song, with audio from this frame on."""
        self.start, self.next_check = sequence, sequence + MIN_CLIP
        self.mode, self.tries, self.end_at = "search", tries, None

    def frame(self, sequence, loudness, levels, alive):
        """levels: the loudness of each of the last frames, this one included."""
        if self.start is None:
            self.start = sequence + WARMUP_FRAMES
            self.next_check = self.start + MIN_CLIP
        if sequence < self.start:
            return
        idle = self.misses >= IDLE_MISSES
        if loudness < self.gap_rms:
            self.quiet_run += 1
        else:
            if self.quiet_run >= GAP_FRAMES and sequence - self.last_gap >= RETRIGGER:
                # Music after a gap: a new track, needle drop or skip. Search with audio from here on.
                self.report(event="gap", seconds=round(self.quiet_run / FPS, 1))
                self.last_gap = sequence
                self.recognizer.ends = None  # whatever comes now may be another record
                # One quick check finds a record that was put on; when nothing has matched for long, no more than that.
                self.search(sequence, tries=FAST_TRIES if idle else 0)
            self.quiet_run = 0
        if self.end_at is not None and sequence >= self.end_at:
            # The song should be over: search for the next one with audio from here on, as after a gap.
            self.report(event="track_end")
            self.search(sequence)
        if sequence < self.next_check or self.recognizer.busy:
            return
        if idle and self.quiet_run >= GAP_FRAMES:
            self.next_check = sequence + FAST  # it was only a noise, and it is over
            return
        if idle and sequence < self.missed_at + IDLE and sequence >= self.heard_at + IDLE_AFTER:
            self.next_check = self.missed_at + IDLE
            return
        length = min(len(levels), sequence - self.start + 1)
        if length < MIN_CLIP:
            self.next_check = sequence + MIN_CLIP - length
            return
        self.asked_at = sequence
        self.next_check = sequence + FAST  # until the answer says otherwise
        self.recognizer.offer(Clip(sequence, list(levels)[-length:], self.ask), alive, self.answered)

    def answered(self, outcome):
        asked = self.asked_at
        if outcome in ("new", "same", "candidate"):
            self.misses, self.heard_at = 0, asked
        elif outcome == "no_match":
            self.misses += 1
            self.missed_at = asked
        if asked < self.start:
            # A gap came while this clip was out, so it heard the last track: keep the new track's search as the
            # gap set it. (Seen live: a minute check sent just before a gap answered "same" and pushed the
            # next track's first check a minute out, 51 s into the song.)
            return
        if outcome in ("new", "same"):
            if outcome == "new":
                self.overran = False
            self.mode, self.tries = "steady", 0
            self.next_check = asked + STEADY
            self.end_at = None
            left = self.recognizer.left
            if left is not None:
                end = asked + int(left * FPS) + END_MARGIN
                if left > 0 and end < self.next_check:
                    self.end_at = end  # checked from there on (frame), before the steady check is due
                elif left <= 0 and not self.overran:
                    # Still the same song past its expected end (a longer edition): one more look soon, then
                    # back to the steady pace.
                    self.overran = True
                    self.next_check = asked + FAST
        elif outcome == "candidate":
            self.mode, self.end_at = "confirm", None  # the end was that of the song before
            self.next_check = asked + FAST
        elif outcome == "no_match":
            if self.mode == "steady":
                self.mode, self.tries = "search", 0  # the song may have changed without a gap
            self.tries += 1
            self.next_check = asked + (FAST if self.tries < FAST_TRIES
                                       else MEDIUM if self.tries < MEDIUM_TRIES else SLOW)
        else:
            # backoff, busy, error, discarded, no_fingerprint or quiet: look again soon. A backoff costs nothing, nor does a quiet clip,
            # which is never sent; music that starts within 20 s of the last gap (a quiet record change) would otherwise
            # wait a whole minute.
            self.next_check = asked + FAST


def from_env(report, listeners=(), lengths=None):
    name = os.getenv("GROOVESIGNAL_RECOGNITION") or "songrec"  # on by default; "off" for local tests that must not contact Shazam
    if name == "off":
        return None
    if name != "songrec":
        raise SystemExit(f"Unknown GROOVESIGNAL_RECOGNITION provider: {name}")
    return Recognizer(SongRecProvider(), report, min_rms=float(os.getenv("GROOVESIGNAL_MIN_RMS", "60")),
                      listeners=listeners, probe_seconds=float(os.getenv("GROOVESIGNAL_PROBE_SECONDS", "0")),
                      lengths=lengths)


def scheduler_from_env(recognizer, report, ask):
    return Scheduler(recognizer, report, ask, gap_rms=float(os.getenv("GROOVESIGNAL_GAP_RMS", "100")))
