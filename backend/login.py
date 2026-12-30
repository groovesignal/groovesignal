"""The password for changing things on the web pages. Set it with `python -m backend.control password` (only its hash is
kept, in the history file) or as GROOVESIGNAL_PASSWORD. A sign-in is a signed cookie, so it survives restarts; a new
password ends every sign-in. Also the key of the API, for other programs: made on the settings page, which shows it once (only its
hash is kept), or set as GROOVESIGNAL_API_KEY."""
import contextlib
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time

ROUNDS = 600_000
DAYS = 90
COOKIE = "groovesignal"


def hashed(password, salt=None, rounds=ROUNDS):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), rounds).hex()
    return f"pbkdf2:{rounds}:{salt}:{digest}"


def digest(key):
    """Enough for a key: it is random and long, where a password is not."""
    return hashlib.sha256(key.encode()).hexdigest()


def matches(password, stored):
    try:
        kind, rounds, salt, _ = stored.split(":")
        return kind == "pbkdf2" and hmac.compare_digest(hashed(password, salt, int(rounds)), stored)
    except ValueError:
        return False


class Login:
    def __init__(self, path=None, password=None, clock=time.time, api_key=None):
        self.path, self.clock = path, clock
        self.key = secrets.token_hex(32)
        self.names = ()  # of the internet, under which somebody signed in here: api.py lets others look there
        self.stored = api = ""
        if path:
            with self.open() as db:
                db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)")
                db.execute("INSERT OR IGNORE INTO settings VALUES ('session_key', ?)", (self.key,))
                values = dict(db.execute("SELECT name, value FROM settings"))
            self.key, self.stored = values["session_key"], values.get("password", "")
            api, self.names = values.get("api_key", ""), tuple(values.get("names", "").split())
        self.fixed = password or None  # from the environment; it wins over a stored one
        self.welcoming = False  # whether a page may set the first password: not where someone configured a key
        self.api_fixed = bool(api_key)
        self.api_key = digest(api_key) if api_key else api

    @contextlib.contextmanager
    def open(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            yield db

    def keep(self, name, value):
        with self.open() as db:
            db.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT DO UPDATE SET value = excluded.value", (name, value))

    def trust(self, names):
        """Remember names somebody signed in under. The last few: every device tells them again."""
        new = [name for name in names if name not in self.names and re.fullmatch(r"[\w.-]{1,253}", name)]
        if new:
            self.names = (*self.names, *new)[-20:]
            if self.path:
                with contextlib.suppress(sqlite3.Error):
                    self.keep("names", " ".join(self.names))

    @property
    def ready(self):
        return bool(self.fixed or self.stored)

    @property
    def first(self):
        """Whether whoever opens the welcome page now chooses the password."""
        return bool(self.welcoming and self.path and not self.ready)

    def store(self, stored):
        """Keep a new password's hash. False when it is not one, or there is no file or a fixed password."""
        parts = stored.split(":")
        if not self.path or self.fixed or len(parts) != 4 or parts[0] != "pbkdf2" or len(parts[3]) != 64:
            return False
        self.keep("password", stored)
        self.stored = stored
        return True

    def new_api_key(self):
        """A new key for the API; the one before stops working."""
        key = secrets.token_urlsafe(24)
        if self.path:
            self.keep("api_key", digest(key))
        self.api_key = digest(key)
        return key

    def has_key(self, given):
        return bool(self.api_key) and hmac.compare_digest(digest(given), self.api_key)

    def renew(self):
        """End every sign-in."""
        key = secrets.token_hex(32)
        if self.path:
            self.keep("session_key", key)
        self.key = key

    def check(self, password):
        """Slow on purpose; run in a worker thread."""
        if self.fixed:
            return hmac.compare_digest(password.encode(), self.fixed.encode())
        return bool(self.stored) and matches(password, self.stored)

    def sign(self, until):
        return hmac.new((self.key + (self.fixed or self.stored)).encode(), str(until).encode(), hashlib.sha256).hexdigest()

    def cookie(self, secure=False):
        until = int(self.clock()) + DAYS * 86400
        return (f"{COOKIE}={until}.{self.sign(until)}; Path=/; Max-Age={DAYS * 86400}; HttpOnly; SameSite=Strict"
                + ("; Secure" if secure else ""))

    def signed_in(self, headers):
        for part in headers.get("cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            until, _, signature = value.partition(".")
            if name == COOKIE and self.ready and until.isascii() and until.isdigit() and int(until) > self.clock():
                return hmac.compare_digest(signature.encode(), self.sign(until).encode())
        return False


def from_env(report):
    path, password = os.getenv("GROOVESIGNAL_HISTORY") or None, os.getenv("GROOVESIGNAL_PASSWORD")
    api_key = os.getenv("GROOVESIGNAL_API_KEY", "").strip()
    if password and len(password) < 8:
        raise SystemExit("GROOVESIGNAL_PASSWORD needs at least 8 characters. If it has a $, a # or a space, put it in single quotes.")
    if api_key and len(api_key) < 16:
        raise SystemExit("GROOVESIGNAL_API_KEY needs at least 16 characters.")
    try:
        return Login(path, password, api_key=api_key)
    except sqlite3.Error as error:
        report(event="login", outcome="error", error=type(error).__name__)
        return Login(None, password, api_key=api_key)
