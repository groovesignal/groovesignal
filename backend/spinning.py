"""Says so when a record was left turning in its last groove: on the now-playing page, in the log, and on a phone through ntfy when
that is set up, or straight from the pages (push.py). runoff.py is what hears the groove."""
import asyncio
import json
import sqlite3
import time
import urllib.request

from . import AGENT, fetch
from .push import gone
from .runoff import AGAIN as BACK

FRESH = 150  # seconds after the groove was last heard that the record still counts as turning; a check comes every 30
REFUSED = 6  # so often in a row, 5 seconds apart: a new address is called gone at first too (push.WAITS)
AGAIN = 300  # seconds until the next try when the phone's message did not get out
TITLE, WORDS = "Your record is still spinning", "The music ended over {} minutes ago. Time to lift the needle."


def send(address, title, message, urlopen=urllib.request.urlopen):
    """One message to everyone who follows this ntfy topic. It never says what played: whoever knows the topic can read it."""
    server, _, topic = address.rpartition("/")
    body = json.dumps({"topic": topic, "title": title, "message": message, "priority": 4}).encode()
    request = urllib.request.Request(server + "/", body, {"User-Agent": AGENT, "Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        answer = json.loads(fetch.read(response, 100_000))
    if not isinstance(answer, dict) or answer.get("topic") != topic:
        raise ValueError("not ntfy")


class Spinning:
    def __init__(self, receiver, settings, report, clock=time.monotonic, send=send, push=None):
        self.receiver, self.settings, self.report, self.clock, self.send, self.push = receiver, settings, report, clock, send, push
        self.minutes = None  # after how many it said so, while the record turns
        self.told = set()  # the phones that know: their addresses
        self.groove = None  # when the one began that they know of
        self.not_before = 0
        self.refused = {}  # how often in a row a phone's address was called gone

    def turning(self):
        """Seconds the groove has been heard for, or None when it is not heard now."""
        groove = self.receiver.runoff
        if groove.since is None or self.receiver.active is None or self.clock() - groove.last > FRESH:
            return None
        return groove.last - groove.since

    def pending(self):
        """Whether it may still have to say so: the automatic mute waits for that, also while the groove is lost and may be heard again. Then only
        until the time is up: the needle may be up too, and the mute is there for that."""
        after = self.settings.get("spinning_after")
        if not after or self.minutes is not None or self.receiver.active is None:
            return False
        before = self.receiver.runoff.before
        return self.turning() is not None or bool(before) and before[0] != self.groove and self.clock() < min(before[1] + BACK, before[0] + after * 60 + FRESH)

    async def check(self):
        after, turning = self.settings.get("spinning_after"), self.turning()
        if not after or turning is None:
            if self.minutes is not None:
                self.minutes = None
                self.report(event="spinning", outcome="over")
            return
        if self.minutes is None:
            if turning < after * 60:
                return
            self.minutes = after
            if self.groove != self.receiver.runoff.since:  # else it was only lost for a while (runoff.AGAIN)
                self.groove, self.told, self.not_before = self.receiver.runoff.since, set(), 0
            self.report(event="spinning", outcome="alert", minutes=after)
        if self.clock() < self.not_before:
            return
        ntfy = self.settings.phone
        for address in [ntfy] * bool(ntfy) + (list(self.push.phones) if self.push else []):
            if address not in self.told:  # also one that is set up only now
                await self.tell(address, None if address == ntfy else self.push)

    async def tell(self, address, push):
        by = "web app" if push else "ntfy"
        try:
            await (asyncio.to_thread(push.send, address) if push else asyncio.to_thread(self.send, address, TITLE, WORDS.format(self.minutes)))
        except Exception as error:  # no connection, or something else answered; the address is a secret, so only the kind is told
            if push and gone(error):
                self.refused[address] = self.refused.get(address, 0) + 1
                if self.refused[address] >= REFUSED:
                    try:
                        push.remove(address)
                    except sqlite3.Error:  # a full disk, say
                        self.not_before = self.clock() + AGAIN
                        return
                    del self.refused[address]
                    self.report(event="phone", outcome="gone", provider=by)
                return
            self.not_before = self.clock() + AGAIN
            self.report(event="phone", outcome="error", provider=by, error=f"HTTP {error.code}" if hasattr(error, "code") else type(error).__name__)
        else:
            self.told.add(address)
            self.refused.pop(address, None)
            self.report(event="phone", outcome="sent", provider=by)

    async def run(self):
        while True:
            await asyncio.sleep(5)
            await self.check()
