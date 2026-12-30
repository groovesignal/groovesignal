"""When the microphone looks for a stronger access point (firmware/lib/roam), as docs/protocol.md says."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_fingerprint import COMPILER

ROOT = Path(__file__).resolve().parents[1]
STARTS = (1000, 1001, 2**32 - 20000, 2**32 - 20001)  # even, odd, and just before the clock starts over at 0
MINUTE = 60_000


@unittest.skipIf(COMPILER is None, "needs a C++ compiler")
class Roam(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = str(Path(folder.name) / "roam")
        subprocess.run([COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.program, str(ROOT / "tests/roam_main.cpp")], check=True)

    def looks(self, start, *times):
        """When it looked, and how often it asked for the signal. Each time is a signal in dBm and how long it stays."""
        said = subprocess.run([self.program], input=" ".join(map(str, (start, *sum(times, ())))) + "\n", capture_output=True, text=True, check=True).stdout
        *looked, asked = map(int, said.split())
        return looked, asked

    def test_only_after_30_seconds_and_every_5_minutes(self):
        for start in STARTS:
            for why, times, expected in (
                    ("a good signal", [(-66, 20 * MINUTE)], []),
                    ("weak for a moment", [(-67, 1), (-60, 1000), (-80, 29_000), (-60, 1000)] * 5, []),
                    ("weak for good", [(-60, 5000), (-67, 12 * MINUTE)], [35_000, 335_000, 635_000]),
                    ("better in between", [(-70, 20_000), (-60, 1000), (-70, 40_000)], [51_000]),
                    ("no Wi-Fi in between", [(-70, 20_000), (0, 1000), (-70, 40_000)], [51_000]),
                    ("weak again soon after a look", [(-70, 40_000), (-60, 1000), (-70, 6 * MINUTE)], [30_000, 330_000])):
                with self.subTest(why, start=start):
                    looked, _ = self.looks(start, *times)
                    self.assertEqual(len(looked), len(expected), looked)
                    for at, by in zip(looked, expected):
                        self.assertTrue(by <= at <= by + 300, (at, by))

    def test_asks_for_the_signal_ten_times_a_second(self):
        for start in STARTS:
            self.assertIn(self.looks(start, (-60, 10_000))[1], range(99, 102))
        main = (ROOT / "firmware/src/main.cpp").read_text().split("void roamIfWeak() {")[1].split("\n}\n")[0]
        self.assertLess(main.index("watch.due("), main.index("WiFi."))


if __name__ == "__main__":
    unittest.main()
