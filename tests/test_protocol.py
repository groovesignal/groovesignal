"""The microphone's side of the protocol (firmware/lib/protocol, C++) against the receiver and scripts/send.py. Needs a C++
compiler, and numpy for the made-up music; without them these tests are skipped."""
import os
import random
import re
import struct
import subprocess
import tempfile
import unittest

from backend.protocol import ANSWER, CONTROL, LEVELS, LISTENING, MAX_FINGERPRINT, QUESTION, WELCOME, WINDOW_FRAMES, whole
from scripts.send import FRAME_BYTES, fingerprint, levels
from scripts.songrec.signature_format import DecodedMessage
from tests.test_fingerprint import COMPILER, HERE, RATE, music, np, pcm

FIRMWARE = os.path.join(HERE, "..", "firmware")


def peaks(made):
    return {(band, p.fft_pass_number, p.corrected_peak_frequency_bin // 4)
            for band, found in DecodedMessage.decode_from_binary(made).frequency_band_to_sound_peaks.items() for p in found}


class Firmware(unittest.TestCase):
    def test_both_sides_mean_the_same(self):
        with open(os.path.join(FIRMWARE, "lib/protocol/protocol.h")) as file:
            source = file.read()
        texts = dict(re.findall(r'char (\w+)\[\] = "(.*)\\n"', source))
        self.assertEqual([texts[name].encode() + b"\n" for name in ("listening", "welcome", "control")], [LISTENING, WELCOME, CONTROL])
        self.assertIn(f"maxFingerprint = {MAX_FINGERPRINT};", source)
        self.assertEqual(WINDOW_FRAMES, 300)

    def test_the_task_that_sends_never_touches_sound(self):
        with open(os.path.join(FIRMWARE, "src/main.cpp")) as file:
            source = file.read()
        sending = source[source.index("bool send("):source.index("const char* modeName")]
        self.assertNotRegex(sending, r"\bsamples\b|\bsounds\b|\bsoundsMemory\b|\bcapture\b|\bFrame\b")
        # Everything written to a connection: the pieces of send(), the opening lines and the mode.
        self.assertEqual(len(re.findall(r"\.(?:write|print|printf|println)\(", source.replace("Serial.", "Serial_"))),
                         len(re.findall(r"client\.write\(data, piece\)|client\.print\(protocol::listening\)|client\.print\(update::opening\)|"
                                        r"link\.print\(protocol::control\)|link\.printf\(\"state |levels\.write\(", source)))


@unittest.skipIf(np is None or COMPILER is None, "needs numpy and a C++ compiler")
class Microphone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = os.path.join(folder.name, "protocol")
        build = [COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", os.path.join(FIRMWARE, "lib/fingerprint"),
                 "-o", cls.program, os.path.join(HERE, "protocol_main.cpp")]
        # With checks of every memory access where the compiler has them.
        if subprocess.run(build + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], capture_output=True).returncode:
            subprocess.run(build, check=True)

    def run_it(self, sound, questions, *lost):
        """The levels of every frame, and the answers: bytes, or None where the microphone hangs up."""
        asked = b"".join(q if isinstance(q, bytes) else QUESTION.pack(*q) for q in questions)
        done = subprocess.run([self.program, *map(str, lost)], input=struct.pack("=I", len(sound) // 2) + sound + asked,
                              capture_output=True)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        size, frames = 1 + LEVELS.size, len(sound) // FRAME_BYTES
        out, heard, answers = done.stdout[size * frames:], [done.stdout[i * size:(i + 1) * size] for i in range(frames)], []
        while out:
            if out[:1] == b"X":
                answers.append(None)
                out = out[1:]
                continue
            self.assertEqual(out[:1], b"F")
            last, count, length = ANSWER.unpack_from(out, 1)
            self.assertLessEqual(length, MAX_FINGERPRINT)
            made, out = out[1 + ANSWER.size:][:length], out[1 + ANSWER.size + length:]
            self.assertTrue(not made or whole(made, count))
            answers.append(made)
        return heard, answers

    def test_same_levels_as_the_sender(self):
        edge = np.tile([-32768, 32767], 640 * 2).astype("<i2").tobytes()
        sound = pcm(music(4)) + pcm(music(2, 3, 200000)) + bytes(FRAME_BYTES * 2) + edge + b"\0\x80" * 640 + pcm(music(2, 2, 60, 5))
        sound = sound[:len(sound) // FRAME_BYTES * FRAME_BYTES]
        heard, _ = self.run_it(sound, [])
        for i, message in enumerate(heard):
            self.assertEqual(message, levels(i, sound[i * FRAME_BYTES:(i + 1) * FRAME_BYTES]), i)

    def test_same_peaks_as_a_fingerprint_of_the_clip(self):
        sound = pcm(music(20, 7))
        stretches = [(149, 125), (299, 300), (350, 300), (499, 300), (400, 125)]
        _, answers = self.run_it(sound, stretches)
        for (last, frames), made in zip(stretches, answers):
            clip = fingerprint(sound[(last + 1 - frames) * FRAME_BYTES:(last + 1) * FRAME_BYTES])
            # The clip alone begins in silence and ends before its last third of a second can be judged.
            inside = lambda made: {p for p in peaks(made) if 60 < p[1] < frames * 5 - 60}
            ours, theirs = inside(made), inside(clip)
            with self.subTest((last, frames)):
                self.assertTrue(whole(clip, frames))
                self.assertGreater(len(theirs), 100)
                self.assertGreater(len(ours & theirs), .97 * len(ours | theirs))

    def test_lost_sound_begins_anew(self):
        sound = pcm(music(10, 2))
        _, answers = self.run_it(sound, [(249, 149), (249, 150), (99, 50), (100, 1), (120, 21)], 100)
        self.assertEqual([bool(made) for made in answers], [True, False, False, False, False])
        _, (whole_again,) = self.run_it(sound[101 * FRAME_BYTES:], [(148, 149)])
        self.assertEqual(answers[0], whole_again)  # nothing from before is in it

    def test_forgets_what_is_long_ago(self):
        # The loudest thing for the memory: noise. It keeps 4,096 peaks, and says so when a stretch is older.
        sound = pcm(np.random.default_rng(1).normal(0, 8000, 90 * RATE))
        _, answers = self.run_it(sound, [(2249, 300), (2249, 125), (300, 300)])
        self.assertEqual([bool(made) for made in answers], [True, True, False])
        print(f"\n12 seconds of noise: {len(answers[0])} bytes")

    def test_hostile_questions(self):
        dice, sound = random.Random(1), pcm(music(14))
        none = [(350, 1), (2**32 - 1, 300), (2**32 - 1, 1), (10, 12), (349, 0), (349, 301), (349, 65535), (0, 2)]
        _, answers = self.run_it(sound, none + [(349, 300), (0, 1), (349, 1)])
        self.assertEqual(answers[:len(none)], [None] * len(none))
        self.assertTrue(all(answers[len(none):]))
        asked = [dice.randbytes(QUESTION.size) for _ in range(2000)]
        asked += [(dice.randrange(400), dice.randrange(400)) for _ in range(2000)]
        _, answers = self.run_it(sound, asked)
        self.assertEqual(len(answers), len(asked))


if __name__ == "__main__":
    unittest.main()
