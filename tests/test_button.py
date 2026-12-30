"""The microphone's button (firmware/lib/button). A mute must never turn into listening, also when a restart falls into the press."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPILER = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
MUTED, UNMUTED, HARD = 0, 1, 2


@unittest.skipIf(COMPILER is None, "needs a C++ compiler")
class Button(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = str(Path(folder.name) / "button")
        subprocess.run([COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.program, str(ROOT / "tests/button_main.cpp")], check=True)

    def after(self, *cases):
        text = "".join(f"{mode} {steps}\n" for mode, steps in cases)
        return [int(line) for line in subprocess.run([self.program], input=text, capture_output=True, text=True, check=True).stdout.split()]

    def test_every_press(self):
        for mode, steps, then, why in (
                (UNMUTED, "uuuud", MUTED, "mutes at once"), (UNMUTED, "uuuuddu", MUTED, "and letting go changes nothing"),
                (MUTED, "uuuud", MUTED, "nothing before the end"), (MUTED, "uuuuddu", UNMUTED, "a short press unmutes"), (HARD, "uuuuddu", UNMUTED, "also a hard mute"),
                (UNMUTED, "uuuuddHddu", HARD, "holding on"), (MUTED, "uuuuddHddu", HARD, "from muted"), (HARD, "uuuuddHddu", HARD, "from hard muted"),
                (UNMUTED, "uuuudduuddu", UNMUTED, "twice")):
            with self.subTest(why):
                self.assertEqual(self.after((mode, steps)), [then])

    def test_a_press_from_before_the_start_never_unmutes(self):
        for mode, steps, then, why in (
                (HARD, "ddddu", HARD, "plugged in with a finger on the button"), (MUTED, "ddu", MUTED, "the same while muted"), (HARD, "mddddu", HARD, "noticed at the second look"), (HARD, "m.ddddu", HARD, "which came late"),
                (UNMUTED, "ddu", MUTED, "and while listening"), (UNMUTED, "uuuud!ddu", MUTED, "a restart during the press"),
                (UNMUTED, "uuuuddHd!ddu", HARD, "after it became a hard mute"), (UNMUTED, "uuuud!ddHdu", HARD, "a long hold goes on"),
                (HARD, "ddduuddu", UNMUTED, "the next press counts again")):
            with self.subTest(why):
                self.assertEqual(self.after((mode, steps)), [then])

    def test_a_hold_that_ends_too_soon_never_unmutes(self):
        for mode, steps, then, why in (
                (MUTED, "uuuud......du", MUTED, "over 1 s"), (HARD, "uuuud......du", HARD, "over 1 s, from a hard mute"), (HARD, "uuuud............u", HARD, "just under 2 s"),
                (MUTED, "uuuud..............u", HARD, "over 2 s, but loop() was busy and nobody said so"), (UNMUTED, "uuuud..............u", HARD, "the same while listening"),
                (UNMUTED, "u" * 60, UNMUTED, "no press"), (MUTED, "uuuuddu", UNMUTED, "a short press still does")):
            with self.subTest(why):
                self.assertEqual(self.after((mode, steps)), [then])

    def test_an_unmute_from_the_receiver_waits_for_the_button(self):
        for mode, steps, then, why in (
                (UNMUTED, "uuuudR", MUTED, "just pressed"), (UNMUTED, "uuuud.......R", MUTED, "over 1 s, still holding"),
                (UNMUTED, "uuuud.......RHu", HARD, "and it becomes a hard mute"), (MUTED, "uuuud.......R", MUTED, "a hold that began muted"),
                (UNMUTED, "uuuuduur", MUTED, "let go, but within a second"), (UNMUTED, "uuuudu.......r", UNMUTED, "a second later"),
                (HARD, "uuuur", HARD, "never lifts a hard mute"), (MUTED, "uuuur", UNMUTED, "nobody at the button")):
            with self.subTest(why):
                self.assertEqual(self.after((mode, steps)), [then])

    def test_the_firmware_restarts_in_one_place(self):
        """restart() looks at the button once more. The other two are the end of a trial, where there is no time for it."""
        main = (ROOT / "firmware/src/main.cpp").read_text()
        self.assertEqual(main.count("ESP.restart()"), 2)
        self.assertEqual(main.count("esp_restart()"), 2)
        self.assertEqual(main.count("setMode(modeUnmuted"), 1)
        self.assertEqual(main.count("press.refuses(millis(), M5.BtnA.isPressed())"), 1)


if __name__ == "__main__":
    unittest.main()
