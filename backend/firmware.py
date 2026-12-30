"""The microphone's firmware that came with this receiver, and sending it when somebody presses Update (docs/protocol.md). The
microphone decides: it only takes a higher number with the right signature."""
import asyncio
import hashlib
import json
from pathlib import Path
import re
import struct
import time

from . import nearby

FOLDER = Path(__file__).resolve().parent.parent / "firmware/release"  # scripts/sign_firmware.py fills it
OFFER = struct.Struct("!II32sB72s")  # number, size, SHA-256, size of the signature, signature
PIECE = 4096
ASKED = 60  # seconds the microphone has to fetch it
RESTART = 180  # seconds away that still count as restarting
CONDITIONS = ("ready", "fixed", "installing", "trial", "returned", "failed", "refused")  # what the microphone says about updates


def there_is(folder, report):
    """(its number, what goes ahead of it, the file), or None without a whole one."""
    try:
        signed, path = json.loads((folder / "signed.json").read_text()), folder / "firmware.bin"
        with path.open("rb") as file:
            hashed = hashlib.file_digest(file, "sha256").digest()
        signature = bytes.fromhex(signed["signature"])
        if hashed.hex() != signed["sha256"] or path.stat().st_size != signed["size"]:
            raise ValueError("signed.json is for another firmware.bin")
        return signed["number"], OFFER.pack(signed["number"], signed["size"], hashed, len(signature), signature), path
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, struct.error) as error:
        report(event="firmware", outcome="error", error=str(error) or type(error).__name__)
        return None


class Firmware:
    def __init__(self, report, folder=FOLDER):
        self.report, self.offer = report, there_is(folder, report)
        self.number = self.condition = None  # the microphone's; None while it is older than updates over Wi-Fi
        self.until = 0  # when its time to fetch the update is over
        self.sent = None  # percent
        self.left = 0  # when it was last here
        self.addresses = [None, None]  # its own, and where it found the receiver; None before firmware 3

    def heard(self, words):
        """What a state line says after the mode."""
        number, condition = (int(words[0]), words[1]) if len(words) >= 2 else (None, None)
        if condition is not None and condition not in CONDITIONS:
            if not re.fullmatch("[a-z_]{1,16}", condition):
                raise ValueError("invalid control line")
            condition = "ready"  # a word of a later microphone
        if (number, condition) != (self.number, self.condition):
            self.report(event="firmware", outcome="microphone", number=number, condition=condition)
        if self.condition == "installing" and condition in ("failed", "refused"):  # this try, not the one before
            self.until = 0
        self.number, self.condition, self.left = number, condition, time.monotonic()
        self.addresses = [each if nearby.private(each) else None for each in (*words[2:4], None, None)[:2]]
        if condition != "installing":
            self.sent = None

    @property
    def newer(self):
        """The number of an update for this microphone, or None."""
        return self.offer[0] if self.offer and self.offer[0] > (self.number or 0) else None

    def view(self, online):
        """For the settings page; {} when there is nothing to tell."""
        condition = self.condition
        if not online:
            busy = condition in ("installing", "trial") and time.monotonic() - self.left < RESTART
            return {"update": self.newer, "update_state": "restarting"} if busy else {}
        if condition in ("installing", "trial"):
            return {"firmware": self.number, "update": self.newer, "update_state": condition, "update_sent": self.sent}
        if time.monotonic() < self.until:  # it was only just asked
            condition = "installing"
        return {"firmware": self.number, "update": self.newer, "update_state": condition or "fixed"}

    def ask(self, mode):
        """Why there can be no update now, or None; then the microphone may fetch it."""
        if not self.newer:
            return "The microphone already has the newest version."
        if self.condition in (None, "fixed"):
            return "This microphone can only be updated over USB."
        if mode == "hard_muted":
            return "Press the button on the microphone to unmute it first."
        if self.condition in ("installing", "trial") or time.monotonic() < self.until:
            return "The update is already on its way."
        self.until = time.monotonic() + ASKED
        return None

    async def send(self, reader, writer):
        """Over a connection of its own, so that muting works meanwhile."""
        asked, self.until = time.monotonic() < self.until, 0
        if not asked or not self.offer:
            return
        number, head, path = self.offer
        size, done, outcome = path.stat().st_size, 0, "error"
        self.sent = 0
        self.report(event="firmware", outcome="sending", number=number)
        try:
            writer.write(head)
            with path.open("rb") as file:
                while piece := file.read(PIECE):
                    writer.write(piece)
                    await asyncio.wait_for(writer.drain(), 30)
                    done += len(piece)
                    self.sent = done * 100 // size
            # It hangs up when it has everything, or as soon as it does not want it.
            await asyncio.wait_for(reader.read(1), 60)
            outcome = "sent"
        finally:
            self.report(event="firmware", outcome=outcome, number=number, percent=self.sent)
