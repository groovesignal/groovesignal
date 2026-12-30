import sys
import unittest
from pathlib import Path

from backend import logfile
from backend.albums import MusicBrainz
from tests.test_albums import FakeMusicBrainz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import trace_log  # noqa: E402

SONGS = ("Christmasland", "I Love the Winter Weather / I've Got My Love to Keep Me Warm", "Snowfall")


def log(saw, songs=SONGS, with_songs=True):
    """What Download log writes for these songs, each heard twice."""
    lines = ["GrooveSignal log", "Settings", "  flip: yes", ""]
    for n, title in enumerate(songs):
        song = dict(track_id=str(n), title=title, artist="Tony Bennett", album='An "Album" = [x]', isrc="USSM16801013" if n == 0 else None)
        for second, event in enumerate((
                dict(event="recognition", outcome="candidate", offset=5.5, **song), dict(event="album", outcome="original album", title="x", release_group=saw),
                dict(event="display", outcome="cover", track_id=str(n), album="x", release_group=saw),
                dict(event="recognition", outcome="new", provider="songrec", offset=10.5, **song), dict(event="recognition", outcome="same", track_id=str(n), offset=40.5))):
            lines.append(f"2026-03-27 03:{n * 3:02}:{second * 5:02} {logfile.line(event, songs=with_songs)}")
    return "\n".join(lines) + "\n"


class Trace(unittest.TestCase):
    def report(self, text, played=None):
        return "\n".join(trace_log.trace(text, MusicBrainz("http://mirror.invalid/ws/2", interval=0, urlopen=FakeMusicBrainz()), played))

    def test_a_log_can_be_read_back(self):
        heard, seen = trace_log.songs(trace_log.events(log("eve")))
        self.assertEqual([(m.title, m.offset) for _, m in heard[:3]], [("Christmasland", 5.5), ("Christmasland", 10.5), ("Christmasland", 40.5)])
        self.assertEqual((len(heard), heard[0][1].album, heard[0][1].isrc), (9, 'An "Album" = [x]', "USSM16801013"))
        self.assertEqual(seen["0"], ("x", "eve", "original album"))

    def test_what_they_saw_and_what_shows_today(self):
        found = self.report(log("eve"))
        self.assertIn("They saw     Christmas Eve (2008): original album", found)
        self.assertIn("Today        Snowfall: The Tony Bennett Christmas Album (1968): ", found)
        self.assertNotIn("Verdict", found)
        self.assertIn("Today        the same", self.report(log("snow")))

    def test_the_verdict(self):
        self.assertIn("Verdict: right.", self.report(log("snow"), "snow"))
        self.assertIn("Verdict: fixed.", self.report(log("eve"), "snow"))
        self.assertIn("Verdict: musicbrainz.", self.report(log("snow"), "opera"))
        yes, other = ("a", "a", True), ("b", "b", True)
        for rows, expected in (([other, other], "few-songs"), ([other] * 3, "matching"), ([other, other, yes], "right"), ([yes, other, other], "matching"),
                               ([("b", "a", True)] * 3, "fixed"), ([("b", "b", False)] * 3, "musicbrainz")):
            self.assertEqual(trace_log.verdict("a", rows), expected, rows)

    def test_a_log_without_songs_says_so(self):
        for text in ("", "nonsense\n2026-03-27 03:00:00 recognition [new] title=\"cut o", log("snow", with_songs=False)):
            self.assertTrue(self.report(text).startswith("No songs in this log."))
