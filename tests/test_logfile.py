import unittest

from backend import logfile
from backend.settings import FIELDS

SECRETS = {
    "an address": "192.168.1.20", "one with a port": "http://192.168.1.30:5000/ws/2", "mail": "someone@example.com", "a key": "ab" * 32,
    "a token": "Zk3_" * 10, "IPv6": "fe80::1c2:3ff:fe04:506", "hardware": "02:00:5e:10:00:01", "a computer": "annas-mac.local", "a folder": "/Users/anna/Music",
    "a proxy": "https://music.anna.duckdns.org/watch", "a router": "tuneshine.fritz.box", "a network": "nas.tail1234.ts.net", "Windows": r"C:\Users\Anna\music"}


class Words(unittest.TestCase):
    def test_private_things_in_an_error_go(self):
        for what, secret in SECRETS.items():
            with self.subTest(what):
                found = logfile.line({"event": "display", "outcome": "error", "time": "2026-03-27T03:05:01Z", "error": f"URLError: could not reach {secret}, gave up"})
                self.assertNotIn(secret, found)
                self.assertIn("gave up", found)
                self.assertIn("[private]", found)

    def test_what_helps_stays(self):
        event = {"event": "album", "outcome": "album order", "time": "2026-03-27T03:05:01Z", "title": "Pet Sounds", "artist": "The Beach Boys",
                 "release_group": "fdd96703-7b21-365e-bdea-38029fbeb84e", "art": "shazam"}
        self.assertEqual(logfile.line(event), 'album [album order] title="Pet Sounds" artist="The Beach Boys" '
                         'release_group="fdd96703-7b21-365e-bdea-38029fbeb84e" art="shazam"')
        self.assertEqual(logfile.line(event, songs=False), 'album [album order] art="shazam"')
        for title in ("12:51", "Mr. Blue Sky", "1999", "Here, There and Everywhere", "Home", "4:33", "The 59th Street Bridge Song (Feelin' Groovy)"):
            self.assertEqual(logfile.clean(title), title)

    def test_a_field_nobody_listed_stays_out(self):
        event = {"event": "api_command", "time": "2026-03-27T03:05:01Z", "command": "login", "ok": True, "client": "phone", "host": "x", "path": "y", "new_thing": "z"}
        self.assertEqual(logfile.line(event), 'api_command command="login" ok=true')

    def test_the_last_events_in_words(self):
        at = lambda n, **e: dict(e, time=f"2026-03-27T03:05:{n:02}Z")
        events = [at(1, event="control_connected"), at(2, event="mode", mode="unmuted"), at(3, event="recognition", outcome="new", title="Here Today", artist="The Beach Boys"),
                  at(4, event="recognition", outcome="no_match"), at(5, event="recognition", outcome="error"), at(6, event="gap"), at(7, event="recognition", outcome="error"),
                  at(8, event="firmware", outcome="microphone", number=2, condition="ready"), at(9, event="firmware", outcome="microphone", number=2, condition="returned")]
        self.assertEqual([(e["text"], e["times"]) for e in logfile.recent(events)], [
            ("The microphone went back to its old version", 1), ("Shazam didn't answer", 2), ("Heard \u201cHere Today\u201d by The Beach Boys", 1),
            ("Microphone on", 1), ("Microphone connected", 1)])
        songs = [e for n in range(3) for e in (at(n, event="album", outcome="album order", title="Pet Sounds"), at(n, event="recognition", outcome="new", title=str(n), artist="A"))]
        self.assertEqual([e["text"][:15] for e in logfile.recent(songs)], ["Heard “2” by A", "Heard “1” by A", "Heard “0” by A", "Found the album"])
        self.assertEqual(len(logfile.recent([at(n, event="recognition", outcome="new", title=str(n), artist="A") for n in range(40)])), logfile.SHOWN)

    def test_the_last_groove(self):
        said = [logfile.words({"event": "runoff", "outcome": o}) for o in ("heard", "over", "not_heard")]
        self.assertEqual(said, ["The record is still turning in its last groove", "The record stopped turning in its last groove", None])

    def test_no_setting_with_an_address_is_shown(self):
        self.assertFalse({"musicbrainz", "mirror", "tuneshine", "url"} & set(logfile.SETTINGS))
        self.assertLessEqual(set(logfile.SETTINGS), set(FIELDS))
