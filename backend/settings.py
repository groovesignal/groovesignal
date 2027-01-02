"""What the settings page can change. A value in the environment (.env) wins over a stored one and locks it on the page, so
everything can also be set without the page. Stored values are in the history file, next to the password's hash."""
import contextlib
import os
import re
import secrets
import sqlite3
import urllib.parse

from .albums import PUBLIC


def choice(*allowed):
    def parse(text):
        text = text.lower()
        if text not in allowed:
            raise ValueError(f"must be {' or '.join(allowed)}")
        return text
    return parse


def switch(text):
    text = text.lower()
    if text not in ("on", "off"):
        raise ValueError("must be on or off")
    return text == "on"


def address(path=""):
    """A web address as people type it: without http:// it gets that, and without a path the one the service has."""
    def parse(text):
        text = text.strip()
        if not text:
            return ""
        parts = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
        try:
            good = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0 and not parts.username \
                and not any(c.isspace() or ord(c) < 32 for c in text) and parts.hostname not in ("http", "https")  # http//192... is a typo
        except ValueError:  # a port that is no number
            good = False
        if not good or len(text) > 200:
            raise ValueError("must look like http://192.168.1.50")
        return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/') or path}"
    return parse


def topic(text):
    """An ntfy topic: its name alone is one on ntfy.sh, else its whole address."""
    text = text.strip()
    if not text:
        return ""
    if "/" not in text and "." not in text:
        text = "https://ntfy.sh/" + text
    found = address()(text if "://" in text else "https://" + text) if len(text) <= 200 else ""
    if not re.fullmatch(r"https?://[^/]+/[-_A-Za-z0-9]{1,64}", found):
        raise ValueError("must look like https://ntfy.sh/my-topic")
    return found


def hold(text):
    if not text.isascii() or not text.isdigit() or not 30 <= int(text) <= 3600:
        raise ValueError("must be 30 to 3600 seconds")
    return int(text)


def megabytes(text):
    if not text.isascii() or not text.isdigit() or not 100 <= int(text) <= 100_000:
        raise ValueError("must be 100 to 100000 MB")
    return int(text)


def minutes(text):
    """0 for never."""
    if text.lower() in ("off", "0"):
        return 0
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= 1440:
        raise ValueError("must be off or 1 to 1440 minutes")
    return int(text)


DISCS = ("record", "cd", "stream", "cassette", "minidisc")  # what an album can be shown as


def discs(text):
    """The ones someone plays, in the order above; at least one."""
    names = {name.strip() for name in text.lower().split(",")}
    if not names <= set(DISCS):
        raise ValueError(f"must be one or more of {', '.join(DISCS)}")
    return [name for name in DISCS if name in names]


# name -> (environment variable, default, parse)
FIELDS = {
    "mute_after": ("GROOVESIGNAL_MUTE_AFTER", "off", minutes),  # without music
    "spinning_after": ("GROOVESIGNAL_SPINNING_AFTER", "10", minutes),  # in a record's last groove, until it says so
    "phone": ("GROOVESIGNAL_NTFY", "", topic),  # and tells it to a phone. Like a password: whoever knows it can read along
    "phone_on": (None, "off", switch),
    "mode": ("GROOVESIGNAL_MODE", "albums", choice("albums", "songs")),
    "musicbrainz": ("GROOVESIGNAL_MUSICBRAINZ", PUBLIC, address("/ws/2")),
    "mirror": (None, "", address("/ws/2")),  # the last MusicBrainz of one's own, kept while the public one is used
    "open_albums": ("GROOVESIGNAL_OPEN_ALBUMS", "off", switch),
    "discs": ("GROOVESIGNAL_DISCS", "record,cd,stream", discs),  # the ones to choose from
    "disc": ("GROOVESIGNAL_DISC", DISCS[0], choice(*DISCS)),  # for albums without one of their own
    # The now-playing page: the cover alone, or with a disc that slides out of it: each album's own, or always the same one.
    "watch": ("GROOVESIGNAL_WATCH", "cover", choice("cover", "album", *DISCS)),
    # When to flip the record. Off: it is only right with a real record or CD, which cannot be heard.
    "flip": ("GROOVESIGNAL_FLIP", "off", switch),
    "seasonal": ("GROOVESIGNAL_SEASONAL", "on", switch),  # snow around New Year
    "winter": ("GROOVESIGNAL_WINTER", "off", switch),  # and on until the end of February
    "lockscreen": ("GROOVESIGNAL_LOCKSCREEN", "on", switch),  # the song on the lock screen of a phone that shows /watch
    "tuneshine": ("GROOVESIGNAL_TUNESHINE", "", address()),
    "tuneshine_on": (None, "off", switch),
    "receiver_covers": (None, "on", switch),
    "url": ("GROOVESIGNAL_URL", "", address()),  # the receiver's own address, for the Tuneshine
    "hold": ("GROOVESIGNAL_TUNESHINE_HOLD", "90", hold),
    "covers_limit": ("GROOVESIGNAL_COVERS_LIMIT", "5000", megabytes),  # for stored covers and answers of MusicBrainz (cache.py)
    # Who sees what. The settings page itself is always there, and always asks for the password.
    "pages": ("GROOVESIGNAL_PAGES", "on", switch),
    "ask_password": ("GROOVESIGNAL_ASK_PASSWORD", "off", switch),  # on every page, not only to change something
    "api": ("GROOVESIGNAL_API", "off", choice("off", "on", "open")),  # for other programs: on needs the key, open does not (.env only)
    "api_control": ("GROOVESIGNAL_API_CONTROL", "off", switch),  # the key also mutes, unmutes and changes albums and plays
}
# Switches that are on, and locked, when the environment has the address they are about.
FOLLOWS = {"tuneshine_on": "tuneshine", "phone_on": "phone", "receiver_covers": "url"}


class Settings:
    def __init__(self, path=None, report=lambda **fields: None):
        self.path, self.report = path, report
        self.fixed, self.stored = {}, {}
        for name, (variable, _, parse) in FIELDS.items():
            text = os.getenv(variable, "").strip() if variable else ""
            if text:
                try:
                    self.fixed[name] = parse(text)
                except ValueError as error:
                    raise SystemExit(f"{variable} {error}. Write only the value: no quotes, and no comment after it.") from None
        for name, other in FOLLOWS.items():
            if other in self.fixed:
                self.fixed[name] = True
        if path:
            try:
                os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # the first to open the history's file, which is private
                with self.open() as db:
                    db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)")
                    kept = dict(db.execute("SELECT name, value FROM settings"))
            except (sqlite3.Error, OSError) as error:
                report(event="settings", outcome="error", error=type(error).__name__)
                self.path, kept = None, {"ask_password": "on"}  # it may have been on, and nobody can tell now
            for name, (_, _, parse) in FIELDS.items():
                with contextlib.suppress(KeyError, ValueError):  # not set, or by another version
                    self.stored[name] = parse(kept[name])
            if "mirror" not in self.stored and self.stored.get("musicbrainz") not in (None, "", PUBLIC):
                self.stored["mirror"] = self.stored["musicbrainz"]  # chosen before mirrors were remembered

    @contextlib.contextmanager
    def open(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            yield db

    def own_key(self):
        """The microphone's key when none is configured: made at the first start, and kept. Never another one because the file
        cannot be used: the microphone would not get in, and anyone could choose the password."""
        try:
            with self.open() as db:
                db.execute("INSERT OR IGNORE INTO settings VALUES ('microphone_key', ?)", (secrets.token_hex(32),))
                (key,), = db.execute("SELECT value FROM settings WHERE name = 'microphone_key'")
            return key
        except (sqlite3.Error, TypeError):  # no path, when it could not be opened before
            raise SystemExit("The file with your plays, settings and the microphone's key can't be used. Check for a full disk, a damaged file or "
                             "missing permissions, then start GrooveSignal again. Nothing in it was changed. To restore a backup: https://groovesignal.app/updates.html") from None

    def get(self, name):
        for values in (self.fixed, self.stored):
            if name in values:
                return values[name]
        _, default, parse = FIELDS[name]
        return parse(default)

    def locked(self):
        """name -> the environment variable that sets it."""
        return {name: FIELDS[FOLLOWS.get(name, name)][0] for name in self.fixed}

    def change(self, values):
        """Store new values, all or none. ValueError says what is wrong with them."""
        parsed = {}
        for name, value in values.items():
            if name not in FIELDS or not isinstance(value, (str, int)):
                raise ValueError(f"{name[:40]}: unknown setting")
            if name in self.fixed:
                raise ValueError(f"{name}: set by {self.locked()[name]}")
            text = ("on" if value else "off") if isinstance(value, bool) else str(value)
            parsed[name] = text, FIELDS[name][2](text)
        used = parsed.get("musicbrainz", (None, None))[1] or PUBLIC
        if used != PUBLIC:
            parsed["mirror"] = parsed["musicbrainz"]
        elif "musicbrainz" in parsed and "mirror" not in parsed and self.get("mirror"):
            parsed["mirror"] = (self.get("mirror"),) * 2
        if self.path:
            with self.open() as db:
                db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value",
                               [(name, text) for name, (text, _) in parsed.items()])
        self.stored.update({name: value for name, (_, value) in parsed.items()})

    def disc(self, kind=None):
        """This kind of disc, or the usual one while it is turned off, or the first that is not."""
        on = self.get("discs")
        return next(d for d in (kind, self.get("disc"), *on) if d in on)

    @property
    def musicbrainz(self):
        return self.get("musicbrainz") or PUBLIC

    @property
    def device(self):
        """The Tuneshine's address, or "" without one."""
        return self.get("tuneshine") if self.get("tuneshine_on") else ""

    @property
    def phone(self):
        """The ntfy topic for messages to a phone, or ""."""
        return self.get("phone") if self.get("phone_on") else ""

    @property
    def receiver(self):
        """The address the Tuneshine loads the receiver's covers from, or None to use the internet."""
        # The Tuneshine cannot sign in.
        return self.get("receiver_covers") and not self.get("ask_password") and self.get("url") or None
