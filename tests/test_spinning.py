import asyncio
import io
import json
import types
import unittest

from backend import settings, spinning
from backend.hub import Hub


class Left(unittest.TestCase):
    def setUp(self):
        self.t, self.after, self.phone, self.events, self.sent, self.fails = 0, 10, "https://ntfy.sh/a-topic", [], [], 0
        self.groove = types.SimpleNamespace(since=None, last=None, before=None)
        self.receiver = types.SimpleNamespace(runoff=self.groove, active=object())
        self.spinning = spinning.Spinning(self.receiver, self, lambda **e: self.events.append(e), clock=lambda: self.t, send=self.send)

    def get(self, name):  # the settings
        return {"spinning_after": self.after}[name]

    def send(self, address, title, message):
        if self.fails:
            self.fails -= 1
            raise OSError("no way to https://ntfy.sh/a-topic")
        self.sent.append((address, title, message))

    def turn(self, start, end):
        """The groove is heard from the one minute to the other."""
        self.groove.since = start * 60
        for t in range(int(start * 60), int(end * 60) + 1, 30):
            self.t = self.groove.last = t
            asyncio.run(self.spinning.check())

    def said(self):
        return [(e["event"], e["outcome"]) for e in self.events]

    def test_once_after_the_time(self):
        self.turn(1, 10.5)
        self.assertEqual((self.events, self.sent, self.spinning.minutes, self.spinning.pending()), ([], [], None, True))
        self.turn(1, 40)
        self.assertEqual(self.said(), [("spinning", "alert"), ("phone", "sent")])
        self.assertEqual((len(self.sent), self.spinning.minutes, self.spinning.pending()), (1, 10, False))
        self.assertIn("over 10 minutes ago", self.sent[0][2])

    def test_it_ends_with_the_groove_and_comes_again_with_the_next(self):
        self.turn(0, 11)
        self.groove.since = None
        asyncio.run(self.spinning.check())
        self.assertEqual((self.said()[-1], self.spinning.minutes), (("spinning", "over"), None))
        self.turn(60, 71)
        self.assertEqual(len(self.sent), 2)

    def test_a_groove_that_was_lost_is_told_once(self):
        self.turn(0, 11)
        since, self.groove.since = self.groove.since, None
        asyncio.run(self.spinning.check())
        self.groove.since = since  # heard again, no music between (runoff.AGAIN)
        self.t = self.groove.last = 15 * 60
        asyncio.run(self.spinning.check())
        self.assertEqual((len(self.sent), self.spinning.minutes), (1, 10))
        self.assertEqual(self.said(), [("spinning", "alert"), ("phone", "sent"), ("spinning", "over"), ("spinning", "alert")])

    def test_a_groove_heard_again_is_told_at_once(self):
        self.turn(0, 2)
        since, self.groove.since = self.groove.since, None
        asyncio.run(self.spinning.check())
        self.assertEqual(self.sent, [])
        self.groove.since = since
        self.t = self.groove.last = 15 * 60
        asyncio.run(self.spinning.check())
        self.assertEqual(len(self.sent), 1)

    def test_the_mute_waits_while_the_groove_is_lost(self):
        self.turn(0, 2)
        self.groove.before, self.groove.since = (0, 120), None
        for after, minute, waits in ((10, 3, True), (10, 12, True), (10, 13, False), (30, 21, True), (30, 23, False)):  # by then the needle is up
            self.after, self.t = after, minute * 60
            self.assertEqual(self.spinning.pending(), waits)
        self.after = 10
        self.t, self.receiver.active = 180, None
        self.assertFalse(self.spinning.pending())
        self.receiver.active, self.spinning.groove = object(), 0  # a phone knows already
        self.assertFalse(self.spinning.pending())

    def test_time_without_the_microphone_does_not_count(self):
        self.turn(0, 5)
        self.t = 20 * 60  # muted or unplugged since: the groove says nothing any more, and never that it is over
        asyncio.run(self.spinning.check())
        self.assertEqual((self.events, self.spinning.pending()), ([], False))
        self.turn(0, 11)
        self.receiver.active = None
        asyncio.run(self.spinning.check())
        self.assertIsNone(self.spinning.minutes)

    def test_off_and_without_a_phone(self):
        self.after = 0
        self.turn(0, 30)
        self.assertEqual((self.events, self.spinning.pending()), ([], False))
        self.after, self.phone = 5, ""
        self.turn(0, 30)
        self.assertEqual((self.said(), self.sent), ([("spinning", "alert")], []))

    def test_a_message_that_did_not_get_out_is_tried_again(self):
        self.fails = 2
        self.turn(0, 19)
        self.assertEqual(self.said(), [("spinning", "alert"), ("phone", "error"), ("phone", "error")])
        self.turn(0, 21)
        self.assertEqual(self.said()[-1], ("phone", "sent"))
        self.assertNotIn("a-topic", str(self.events))


class Message(unittest.TestCase):
    def answer(self, reply):
        def urlopen(request, timeout):
            self.request = request
            return io.BytesIO(json.dumps(reply).encode())
        return urlopen

    def test_what_goes_out(self):
        spinning.send("https://ntfy.sh/a-topic", "T", "M", self.answer({"id": "x", "topic": "a-topic"}))
        self.assertEqual((self.request.full_url, self.request.get_method()), ("https://ntfy.sh/", "POST"))
        self.assertEqual(json.loads(self.request.data), {"topic": "a-topic", "title": "T", "message": "M", "priority": 4})

    def test_something_else_answered(self):
        with self.assertRaises(ValueError):
            spinning.send("http://192.0.2.1/a-topic", "T", "M", self.answer({"ok": True}))

    def test_the_topic(self):
        parse = settings.FIELDS["phone"][2]
        for text, found in {"": "", " a-topic ": "https://ntfy.sh/a-topic", "ntfy.sh/a_topic": "https://ntfy.sh/a_topic", "https://ntfy.sh/a/": "https://ntfy.sh/a",
                            "http://192.0.2.1:81/x": "http://192.0.2.1:81/x"}.items():
            self.assertEqual(parse(text), found)
        for text in ("https://ntfy.sh", "https://ntfy.sh/a/b", "a topic", "ntfy.sh/ä", "https://ntfy.sh/" + "a" * 65, "file:///a", "https://me:pw@ntfy.sh/a"):
            with self.subTest(text), self.assertRaises(ValueError):
                parse(text)


class Page(unittest.TestCase):
    def test_the_now_playing_page_is_told_unless_music_plays(self):
        t = [1000.0]
        hub = Hub(clock=lambda: t[0])
        hub.spinning = lambda: 10
        self.assertEqual(hub.snapshot()["spinning"], 10)
        self.assertIsNone(hub.snapshot(streaming=False)["spinning"])
        hub.record(dict(event="recognition", outcome="new", track_id="1", title="A", artist="B", album="C", isrc=None, offset=3))
        self.assertIsNone(hub.snapshot()["spinning"])
        t[0] += 700
        self.assertEqual(hub.snapshot()["spinning"], 10)
