"""Mutes the microphone after a while without music, when that is turned on in the settings. It is the ordinary mute: the pages, the
API or the microphone's button lift it, and a hard mute is never touched. Told of every event, like the API's hub."""
import asyncio
import time

HEARD = ("candidate", "new", "same")  # answers that name a song
AWAY = 60  # seconds without the microphone after which it starts anew, as when it was unplugged


class Quiet:
    def __init__(self, receiver, settings, report, clock=time.monotonic, wall=time.time):
        self.receiver, self.settings, self.report, self.clock, self.wall = receiver, settings, report, clock, wall
        self.minutes = settings.get("mute_after")
        self.since = clock()  # the last song, or since when there could have been one
        self.mode = self.gone = None  # the last mode the microphone told, and when it left
        self.muted_at = self.muted_after = None  # the time, and after how many minutes when it was done here
        self.muting = False
        self.wait = lambda: False  # a record turns in its last groove, and nobody was told yet (spinning.Spinning)

    def record(self, fields):
        kind = fields.get("event")
        if kind == "recognition" and fields.get("outcome") in HEARD:
            self.since = self.clock()
        elif kind == "control_disconnected":
            self.gone = self.clock()
        elif kind == "mode":
            before, self.mode = self.mode, fields.get("mode")
            if self.mode == "unmuted":
                if before != "unmuted" or self.gone is not None and self.clock() - self.gone > AWAY:
                    self.since = self.clock()
                self.muted_at = self.muted_after = None
            elif self.mode != before:
                self.muted_at = self.wall() if before else None  # muted already when the receiver started
                self.muted_after = self.minutes if self.muting else None

    def left(self):
        """Seconds until it mutes, or None when it will not."""
        minutes = self.settings.get("mute_after")
        if minutes != self.minutes:
            self.minutes, self.since = minutes, self.clock()
        if not minutes or self.receiver.mode != "unmuted":
            return None
        return max(0, round(self.since + minutes * 60 - self.clock()))

    async def check(self):
        """Mute when it is time. Returns the seconds to wait before the next look."""
        if self.left() != 0 or self.wait():
            return 5
        self.muting = True
        try:
            done = (await self.receiver.command("mute"))["ok"]
        finally:
            self.muting = False
        if not done:
            return 30
        self.report(event="quiet_mute", minutes=self.minutes)
        return 5

    async def run(self):
        while True:
            await asyncio.sleep(await self.check())
