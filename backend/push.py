"""Alerts on phones, straight from the pages as an app: web push (RFC 8030 and 8292), without another app or an account. The
browser gives an address at its maker's service (Apple, Google, Mozilla or Microsoft); a message to it is empty, so that
service only learns that there was one, and sw.js asks this receiver what it is about. Only over HTTPS, as browsers want."""
import asyncio
import base64
import hashlib
import json
import os
import sqlite3
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import AGENT

HOSTS = ("push.apple.com", "fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com")
CONTACT = "https://github.com/groovesignal/groovesignal"  # who sends it, as Apple wants to know
KEEP = 1800  # seconds the service keeps it for a phone that is off: later it would only be old news
MOST = 20  # devices
WAITS = (1, 2, 3, 4, 5)  # seconds between tries: Google calls a new address gone for up to 10 seconds (2 of 5 did)
TRYING = 60  # seconds in which a message is the one someone asked for with Test


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def openssl(*args, data=b""):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True, timeout=10).stdout


def sign(pem, data):
    """An ES256 signature: the two numbers of openssl's, 32 bytes each. The key goes through a pipe, never a file."""
    read, write = os.pipe()
    try:
        os.write(write, pem.encode())
        os.close(write)
        der = subprocess.run(["openssl", "dgst", "-sha256", "-sign", f"/dev/fd/{read}"], input=data, capture_output=True, check=True, timeout=10,
                             pass_fds=(read,)).stdout
    finally:
        os.close(read)
    first = der[4:4 + der[3]]
    return b"".join(int.from_bytes(n).to_bytes(32) for n in (first, der[6 + len(first):]))


def allowed(address):
    """Whether this is an address of a browser maker's push service. The receiver never sends to any other."""
    try:
        parts = urllib.parse.urlsplit(address)
        return parts.scheme == "https" and parts.port in (None, 443) and not parts.username and len(address) <= 1000 and address.isascii() \
            and not any(c.isspace() for c in address) and any(f".{parts.hostname}".endswith("." + host) for host in HOSTS)
    except ValueError:
        return False


class Push:
    """Used from the event loop, but for key() and send(), which a worker thread may run too."""

    def __init__(self, settings, urlopen=urllib.request.urlopen, clock=time.time):
        self.settings, self.urlopen, self.clock = settings, urlopen, clock
        self.phones, self.pem, self.public, self.tokens = {}, None, None, {}  # phones: address and name
        self.tried = 0  # when a test was sent last
        if settings.path:
            try:
                with settings.open() as db:
                    db.execute("CREATE TABLE IF NOT EXISTS phones (address TEXT PRIMARY KEY, name TEXT)")
                    if len(db.execute("PRAGMA table_info(phones)").fetchall()) < 2:  # made before they had names
                        db.execute("ALTER TABLE phones ADD COLUMN name TEXT")
                    self.phones = {address: name or "" for address, name in db.execute("SELECT address, name FROM phones ORDER BY rowid")}
            except sqlite3.Error:
                pass  # Settings has reported it

    def key(self):
        """The public half of this receiver's key, for the browser. Made the first time, and kept: with another one every phone would be lost."""
        if not self.public:
            pem = openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout").decode()
            if self.settings.path:
                with self.settings.open() as db:
                    db.execute("INSERT OR IGNORE INTO settings VALUES ('push_key', ?)", (pem,))
                    (pem,), = db.execute("SELECT value FROM settings WHERE name = 'push_key'")
            self.pem, self.public = pem, b64(openssl("ec", "-pubout", "-outform", "DER", data=pem.encode())[-65:])
        return self.public

    def known(self):
        """The devices, so that a page can find its own without anyone learning an address."""
        return [{"id": self.id(address), "name": name} for address, name in self.phones.items()]

    @staticmethod
    def id(address):
        return hashlib.sha256(address.encode()).hexdigest()[:16]

    def add(self, address, name=""):
        """A new device, or a name for one that is there already."""
        if not isinstance(address, str) or not allowed(address):
            raise ValueError("This browser's alerts don't work with GrooveSignal.")
        name = " ".join("".join(c if c.isprintable() else " " for c in name).split())[:60] if isinstance(name, str) else ""
        if address in self.phones and name in ("", self.phones[address]):
            return
        if address not in self.phones and len(self.phones) >= MOST:
            raise ValueError(f"{MOST} devices get alerts already.")
        if self.settings.path:
            with self.settings.open() as db:
                db.execute("INSERT INTO phones (address, name) VALUES (?, ?) ON CONFLICT (address) DO UPDATE SET name = excluded.name", (address, name))
        self.phones[address] = name

    def remove(self, address):
        if address in self.phones:
            if self.settings.path:
                with self.settings.open() as db:
                    db.execute("DELETE FROM phones WHERE address = ?", (address,))
            del self.phones[address]

    def token(self, service):
        """The signed word that this is the receiver the phone allowed; the same one for some hours, as Apple wants."""
        now, (token, until) = self.clock(), self.tokens.get(service, (None, 0))
        if now > until:
            self.key()
            words = ".".join(b64(json.dumps(part).encode()) for part in (
                {"typ": "JWT", "alg": "ES256"}, {"aud": service, "exp": int(now) + 12 * 3600, "sub": CONTACT}))
            token = f"{words}.{b64(sign(self.pem, words.encode()))}"
            self.tokens[service] = token, now + 6 * 3600
        return token

    def send(self, address, test=False):
        """One empty message. urllib's errors when it does not get out; HTTP 404 and 410 mean that the phone ended it."""
        self.tried = self.clock() if test else 0
        parts = urllib.parse.urlsplit(address)
        token = self.token(f"https://{parts.netloc}")
        request = urllib.request.Request(address, b"", {"User-Agent": AGENT, "TTL": str(KEEP), "Urgency": "high", "Topic": "record",
                                                        "Authorization": f"vapid t={token}, k={self.public}", "Content-Type": "application/octet-stream"})
        with self.urlopen(request, timeout=10):
            pass

    async def test(self, address):
        """Sends one now, to an address that may be brand-new."""
        for wait in (*WAITS, None):
            try:
                return await asyncio.to_thread(self.send, address, True)
            except urllib.error.HTTPError as error:
                if not gone(error) or wait is None:
                    raise
                await asyncio.sleep(wait)

    def about(self):
        """For sw.js: whether the message was only a test."""
        return self.clock() - self.tried < TRYING


def gone(error):
    return isinstance(error, urllib.error.HTTPError) and error.code in (404, 410)
