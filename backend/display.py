"""The album and cover of each play: picked with MusicBrainz and reported for the now-playing page (Covers), and
put up on a Tuneshine when there is one.

On a Tuneshine, every play (new or continuing) re-posts the cover with a self-clear timer, so the device itself returns to
its idle clock once matches stop: after the music ends, the Atom is muted or the receiver dies. GrooveSignal
only clears an image it put up, recognized by the itemId prefix in the device's /state.
"""
import asyncio
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request

from . import cache, fetch, saved
from .albums import RESUMES, MusicBrainz, norm, shares_artist
from .recognition import Match
from .settings import Settings

PREFIX = "groovesignal:"
# Each song keeps one cover from start to finish (covers changing mid-song are distracting). So a
# new song waits this long for its album's cover, then Shazam's goes up and stays; an album found later serves the next
# song. Long enough for a mirror and one Cover Art Archive lookup (6-10 s when it is busy); the public MusicBrainz
# service can take a minute.
COVER_WAIT = 12
NEAR = 3  # seconds the Tuneshine may take to load a cover from the receiver
CONTINUES = 20 * 60  # seconds after which a song no longer follows the one before it


def item_id(match):
    return PREFIX + ":".join(match.song)


class Covers:
    """Picks each play's album and cover and reports them, with no display attached."""
    name = "off"

    def __init__(self, report, albums=None, clock=time.monotonic):
        self.report = report
        self.turn = threading.RLock()  # one change of the display at a time
        self.shown = None  # (song item id, image URL, artist, album) of the cover GrooveSignal put up
        self.label = ""  # the album name on show, as sent to the device
        self.album = None  # the MusicBrainz album on screen, when known
        self.library = albums  # an albums.MusicBrainz, or None
        self.albums = albums  # the same, or None to use Shazam's album and art as given
        self.cache = getattr(albums, "cache", None)  # a cache.Cache that keeps the covers shown, or None
        self.clock = clock
        self.latest = None  # (match, time) of the song now playing, for the album-order check
        self.before = None  # (match, time) of the song heard before it
        self.quiet = None  # seconds from when that one was last heard to the start of this one
        self.placed = (None, None)  # (song, id of the saved album the timeline or the user put it on), for the last one put there
        self.title = ""  # the title of the song it was last put up for
        self.provisional = False  # the last song's cover stays up while the album of a new one by the artist is sought
        self.borrowed = False  # the album had no cover yet, so the one up is what came with its song
        self.yielded = False  # someone else's image is on the display
        self.pending = None
        self.task = None

    def restore(self, plays, ago):
        """Go on with the record that was playing before a restart. plays: the last stored ones, newest first; ago(play):
        seconds since it was last heard. Seen live: without this, a restart in the middle of a record showed another
        album for two songs and stored it over the right one."""
        plays, songs = self.sitting(plays, ago)
        if not plays:
            return
        album = self.albums.restore(songs[::-1], plays, ago(plays[0]))
        if ago(plays[0]) < CONTINUES:  # after a longer rest, only when it goes on where it stopped (MusicBrainz.resumed)
            heard = [(song, self.clock() - ago(p)) for song, p in zip(songs, plays)]
            self.latest, self.before = heard[0], heard[1] if len(heard) > 1 else None
            self.album = album

    def sitting(self, plays, ago):
        """The plays the next song may go on with, and their songs: none when albums are off or the last one is too long ago."""
        if not plays or self.albums is None or ago(plays[0]) > RESUMES:
            return [], []
        plays = [p for p in plays if ago(p) - ago(plays[0]) < CONTINUES]
        return plays, [Match("history", p["track_id"], p["title"], p["artist"], isrc=p["isrc"]) for p in plays]

    # Event loop side: the newest play wins; device calls run one at a time in a worker thread.
    def play(self, match):
        self.pending = match
        if self.task is None:
            self.task = asyncio.create_task(self.drain())

    async def drain(self):
        try:
            while self.pending is not None:
                match, self.pending = self.pending, None
                known = self.albums.expected(match) if self.albums else None
                if known is not None:  # the next song of the album playing: no need to wait for its lookup
                    await asyncio.to_thread(self.show, match, known)
                lookup = asyncio.create_task(asyncio.to_thread(self.resolve, match))
                newer = lambda: self.pending is not None and self.pending.song != match.song
                until = asyncio.get_running_loop().time() + COVER_WAIT
                while not lookup.done() and not newer() and (left := until - asyncio.get_running_loop().time()) > 0:
                    await asyncio.wait({lookup}, timeout=min(left, .5))
                if newer():
                    # A stray answer between two songs ("Intro (Blooming)"), or a song skipped: its cover
                    # never goes up, so the next song still finds the cover of its album there.
                    continue
                if not lookup.done():
                    await asyncio.to_thread(self.show, match, waiting=True)
                    # A newer song does not wait for this one's lookup.
                    while not lookup.done() and not newer():
                        await asyncio.wait({lookup}, timeout=1)
                    if not lookup.done():
                        continue
                await asyncio.to_thread(self.show, match, lookup.result())
        finally:
            self.task = None

    # Worker side. A display overrides these.
    def ours(self):
        return True

    def put(self, match, item, album_name, url, own=None):
        """own: the path of the receiver's copy of the cover, or None."""

    def clear(self):
        pass

    def release(self):
        pass

    def previous(self, match):
        """The song heard just before this one, if it ended less than 20 minutes ago."""
        now = self.clock()
        if self.latest is not None and now - self.latest[1] > CONTINUES:
            # Last night's record says nothing about this song, unless it goes on where it stopped (MusicBrainz.resumed).
            self.album = self.shown = None
        if self.latest is None or self.latest[0].song != match.song:
            self.quiet = now - (match.offset or 0) - self.latest[1] if self.latest else None
            self.before, self.latest = self.latest, (match, now)
            if self.placed[0] != match.song:
                self.placed = (None, None)
        else:
            self.latest = (match, now)
        if self.before is not None and now - self.before[1] < CONTINUES:
            return self.before[0]
        return None

    def resolve(self, match):
        """The play's album from MusicBrainz, or None (not configured, unknown, or unreachable)."""
        previous, albums = self.previous(match), self.albums
        if albums is None:
            return None
        try:
            return albums.resolve(match, self.album, previous, quiet=self.quiet)
        except (OSError, ValueError) as error:
            self.report(event="album", outcome="error", error=type(error).__name__)
            return None

    def apply(self, match):
        self.show(match, self.resolve(match))

    def length(self, match):
        """The song's length in seconds, or None."""
        return self.albums.length(match) if self.albums else None

    def show(self, match, album=None, waiting=False):
        with self.turn:
            self._show(match, album, waiting)

    def _show(self, match, album, waiting):
        """Choose the play's cover, tell the pages and put it up: the album's, else Shazam's; waiting means MusicBrainz has not
        answered in time. What was chosen stays, also when the display is off or shows someone else's image."""
        item = item_id(match)
        song, group_id = self.placed
        if song == match.song and self.albums and (album is None or album.group_id != group_id):
            album = self.library.saved.get(group_id) or album  # a lookup was still running when it was put there
        if album is not None and album is not self.album:
            artwork = album.art or match.artwork
            self.report(event="album", outcome=album.reason, title=album.title, artist=album.artist,
                        release_group=album.group_id, first_release=album.first_release,
                        art="shazam" if artwork and artwork == match.artwork else
                        "coverartarchive" if artwork else None)
        album, outcome, shown, label, provisional = self.choose(match, item, album, waiting)
        if shown is None:
            self.report(event="display", outcome="no_cover", item=item, track_id=match.track_id, isrc=match.isrc, cover=None)
            if self.shown is not None:
                # A new song with no usable cover: take down the old one rather than mislabel it.
                self.shown = self.album = None
                self.on_device(self.clear)
            return
        url = shown[1]
        # The album on screen, for the tracklist check of the next song.
        on_show = album if album is not None or outcome == "cover" else self.album
        local = on_show and on_show.local_cover and on_show.art == url
        own = saved.cover_path(on_show.group_id, url) if local else self.cache.path(url) if self.cache else None
        self.shown, self.label, self.provisional = shown, label, provisional
        self.borrowed = on_show is not None and not on_show.art or outcome != "cover" and self.borrowed
        self.title, self.album = match.title, on_show
        self.report(event="display", outcome=outcome, item=item, album=label or None,
                    track_id=match.track_id, isrc=match.isrc, cover=saved.public(url) or match.artwork,  # the history keeps one that also others can load
                    release_group=on_show.group_id if on_show else None,
                    saved_cover=own)
        self.on_device(lambda: self.put(match, item, label, url, own))
        if self.cache and not local:
            self.cache.want(url)

    def on_device(self, change):
        """Change what the display shows, unless someone else's image is up."""
        try:
            theirs = self.ours() is False
            if not theirs:
                change()
            elif not self.yielded:
                self.report(event="display", outcome="yielded")
            self.yielded = theirs
        except (OSError, ValueError) as error:
            refused = isinstance(error, urllib.error.HTTPError)
            if refused:  # it may be the cover: the next match chooses anew
                self.shown = None
                if self.album is not None and self.album.saved:
                    self.library.saved.stale.add(self.album.group_id)
            self.report(event="display", outcome="error", error=f"HTTP {error.code}" if refused else type(error).__name__)

    def choose(self, match, item, album, waiting):
        """(the album, "cover" for another cover or "track" or "kept" for the one showing, what to remember as shown or None
        without a cover, the album name, whether the cover is provisional)."""
        if album is not None:
            label, artwork = album.title, album.art or match.artwork
        else:
            label, artwork = match.album or "", match.artwork
        artist, outcome, provisional = norm(match.artist), "cover", False
        if self.shown is not None:
            shown_item, shown_url, shown_artist, shown_album = self.shown
            # Shazam sometimes answers with a bare entry for a song on the record (no album, no cover, another
            # spelling: "Santa Claus Is Coming To Town" on Tony Bennett's Snowfall). From the same artist as the
            # cover showing, it is far more likely that record than another, so the cover stays.
            bare = album is None and not match.album and not artwork
            # So does a new song by that artist while its album is being looked up: usually the next track. Only that
            # choice may still change mid-song, when the song turns out to be on another album.
            by_same = shares_artist(shown_artist, match.artist)
            # Shazam can switch between two entries for one song ("Santa Baby"), so the title counts as well.
            settled = not self.provisional and (shown_item == item or by_same and norm(self.title) == norm(match.title))
            keep = settled or (bare or waiting) and by_same
            if keep:
                label, artist, provisional = self.label, shown_artist, waiting and not settled
            # The last song's album may have been found too late for its own cover: then this one gets that album's, not
            # the last song's again (a single's cover stayed for the rest of an album).
            late = keep and not settled and self.album is not None and self.album.art not in (None, "", shown_url)
            if late:
                album, label, artwork = self.album, self.album.title, self.album.art
            # A saved album's cover goes up with the next song at the latest, also when the user just changed it.
            # So does the cover of an album that had to borrow one while the archive was down, but not a few seconds into a song.
            replaced = album is not None and (album.saved or self.borrowed and not self.provisional) and album.art \
                and shown_url != album.art and not settled
            # An album without a cover of its own keeps the first one it got, also with its next singer: each song brings
            # the cover of some other record (Christmas Together With Ella & Louis had three).
            borrowed = album is not None and not album.art and self.album is not None and self.album.group_id == album.group_id
            same_album = keep or borrowed or label and (artist, norm(label)) == (shown_artist, shown_album)
            if same_album and not replaced and not late:
                artwork = shown_url
                outcome = "kept" if shown_item == item and label == self.label else "track"
        return album, outcome, (item, artwork, artist, norm(label)) if artwork else None, label, provisional


class Tuneshine(Covers):
    """The same with a Tuneshine; without an address it has none, until the settings give it one."""

    def __init__(self, base_url, report, hold=90, timeout=10, urlopen=urllib.request.urlopen, albums=None,
                 clock=time.monotonic, receiver=None):
        super().__init__(report, albums, clock)
        self.base = base_url.rstrip("/")
        self.receiver = receiver  # this receiver's own web address, for the covers it has, or None to use the internet
        self.sent = (None, None)  # (cover, the address the device was given for it)
        self.unreachable = None  # when the device last failed to load a cover from the receiver
        self.hold = hold  # seconds the cover stays up after the last good match
        self.timeout = timeout
        self.urlopen = urlopen

    @property
    def name(self):
        return "tuneshine" if self.base else "off"

    def configure(self, settings):
        """Take over the settings, also while music plays. It may call the device, so not on the event loop."""
        with self.turn:
            if self.library:
                self.library.use(settings.musicbrainz)
            self.albums = self.library if settings.get("mode") == "albums" else None
            if self.albums is None:
                self.album = None
            self.hold = settings.get("hold")
            base, receiver = settings.device, settings.receiver
            if (base, receiver) == (self.base, self.receiver):
                return
            if base != self.base and self.shown:
                self.take_down()
            self.base, self.receiver, self.unreachable, self.yielded = base, receiver, None, False
            self.again()

    def playing(self):
        """Whether the cover up is that of the last song, and has not run out."""
        return (self.shown is not None and self.latest is not None and self.shown[0] == item_id(self.latest[0])
                and self.clock() - self.latest[1] <= self.hold)

    def again(self):
        """Put the cover of the song playing up anew."""
        with self.turn:
            self.sent = (None, None)
            if self.playing():
                self._show(self.latest[0], self.album, False)

    def adopt(self, plays, ago):
        """The last plays were moved to another album by hand: go on with that one, and show it now when the song is still
        playing. plays: newest first, as for restore. It may call the device, so not on the event loop."""
        with self.turn:
            plays, songs = self.sitting(plays, ago)
            if not plays:
                return
            self.album = self.albums.adopt(songs[::-1], plays, ago(plays[0]))
            self.placed = (self.latest[0].song, self.album.group_id) if self.album and self.album.saved and self.latest else (None, None)
            if not self.playing():
                return
            self.shown = None
            self._show(self.latest[0], self.album, False)

    def check(self, base):
        """Whether a Tuneshine answers there, and whether it may show a test image: no other sender's is up."""
        state = self.call("GET", "/state", base=base)
        if not is_tuneshine(state):
            raise ValueError("not a Tuneshine")
        item = (state.get("localMetadata") or {}).get("itemId")
        return not item or str(item).startswith(PREFIX)

    def trial(self, base, image):
        """Show a test image for a few seconds."""
        self.call("POST", "/image", dict(imageUrl=image, trackName="Test", artistName="GrooveSignal", albumName="Test",
                                         serviceName="GrooveSignal", contentType="track", itemId=PREFIX + "test",
                                         expiresIn=8, timeoutMs=5000), base=base)

    def call(self, method, path, body=None, base=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request((base or self.base) + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"} if data else {})
        try:
            with self.urlopen(request, timeout=self.timeout) as response:
                raw = fetch.read(response, 1_000_000, self.timeout)
        except http.client.HTTPException as error:  # something else answers there, or only half
            raise OSError(type(error).__name__) from None
        return json.loads(raw) if raw else None

    def ours(self):
        """True when the device's local image is GrooveSignal's, False when another sender's, None when
        there is no local image."""
        if not self.base:
            return True
        local = (self.call("GET", "/state") or {}).get("localMetadata")
        if not isinstance(local, dict):
            self.sent = (None, None)
            return None
        ours = str(local.get("itemId", "")).startswith(PREFIX)
        # After an image it could not load, the device keeps the error and nothing else: no image is up.
        blank = not any(value for name, value in local.items() if name != "lastImageError")
        if (ours or blank) and local.get("lastImageError") and self.receiver and (self.sent[1] or "").startswith(self.receiver):
            # A firewall between the two, say. The internet's copy goes up now, and serves the next hour.
            self.sent, self.unreachable = (None, None), self.clock()
            self.report(event="display", outcome="receiver_unreachable", error="it could not load the image")  # its own words can have an address
        return None if blank else ours

    def put(self, match, item, album_name, url, own=None):
        if not self.base:
            return
        cover, address = self.sent
        if cover != url:  # another address for the cover showing would load it again
            near = self.receiver and own and (self.unreachable is None or self.clock() - self.unreachable > 3600)
            address = self.receiver + own if near else saved.public(url) or match.artwork  # Shazam's instead of someone's own picture
            if not address:
                return self.clear()
        self.call("POST", "/image", dict(imageUrl=address, trackName=match.title, artistName=match.artist,
                                         albumName=album_name, serviceName="GrooveSignal",
                                         contentType="track", itemId=item, expiresIn=self.hold,
                                         timeoutMs=(NEAR if self.receiver and address.startswith(self.receiver) else self.timeout) * 1000))
        self.sent = (url, address)

    def clear(self):
        self.sent = (None, None)
        if self.base:
            self.call("DELETE", "/image", {"preserveImage": False})

    def release(self):
        """Clear GrooveSignal's cover at shutdown; leave any other image alone."""
        with self.turn:
            self.take_down()
            self.shown = self.album = None

    def take_down(self):
        try:
            if self.base and self.ours():
                self.clear()
                self.report(event="display", outcome="released")
        except (OSError, ValueError) as error:
            self.report(event="display", outcome="error", error=type(error).__name__)


def is_tuneshine(state):
    return isinstance(state, dict) and bool({"localMetadata", "hardwareId"} & set(state))


def from_env(report, settings=None):
    """The covers as the settings say, with the saved albums and the stored covers of the history file."""
    interval = os.getenv("GROOVESIGNAL_MUSICBRAINZ_INTERVAL")
    library = MusicBrainz(contact=os.getenv("GROOVESIGNAL_MUSICBRAINZ_CONTACT", ""), interval=float(interval) if interval else None,
                          saved=saved.from_env(report), cache=cache.from_env(report))
    covers, settings = Tuneshine("", report, albums=library), settings or Settings()
    if library.cache:
        library.cache.allow(settings.get("covers_limit") * 1_000_000)
    covers.configure(settings)
    return covers
