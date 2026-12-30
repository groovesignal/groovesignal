"""The microphone's fingerprint (firmware/lib/fingerprint, C++) against SongRec's (Python, as scripts/send.py makes it).
Needs numpy and a C++ compiler; without them these tests are skipped. All sounds are made up here."""
import os
import shutil
import subprocess
import tempfile
import unittest

try:
    import numpy as np
except ImportError:
    np = None

from scripts.send import fingerprint
from scripts.songrec.signature_format import DecodedMessage, FrequencyPeak

HERE = os.path.dirname(os.path.abspath(__file__))
COMPILER = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
RATE = 16000


def music(seconds, seed=1, level=8000, room=30):
    """Fading chords with overtones, a beat and some noise."""
    dice = np.random.default_rng(seed)
    time = np.arange(int(seconds * RATE)) / RATE
    sound = np.zeros(len(time))
    for start in np.arange(0, seconds, 0.3):
        since = time[time >= start] - start
        for tone in 110 * 2 ** (dice.integers(0, 48, 3) / 12):
            for overtone in range(1, 6):
                sound[-len(since):] += (np.sin(2 * np.pi * tone * overtone * since + overtone)
                                        * np.exp(-since * 3) / overtone ** 1.3)
        sound[-len(since):] += dice.normal(0, 1, len(since)) * np.exp(-since * 40)
    return sound * level / np.abs(sound).max() + dice.normal(0, room, len(time))


def pcm(sound):
    return np.clip(sound, -32768, 32767).astype("<i2").tobytes()


@unittest.skipIf(np is None or COMPILER is None, "needs numpy and a C++ compiler")
class MicrophoneFingerprint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = os.path.join(folder.name, "fingerprint")
        # Without merged multiply-adds, which round differently from Python.
        subprocess.run([COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-ffp-contract=off",
                        "-o", cls.program, os.path.join(HERE, "fingerprint_main.cpp")], check=True)

    def microphone(self, data, *how):
        return subprocess.run([self.program, *map(str, how)], input=data, capture_output=True).stdout

    def test_same_bytes_as_songrec(self):
        noise = np.random.default_rng(2).normal(0, 3000, 2 * RATE)
        gap = music(7)
        gap[int(0.6 * RATE):6 * RATE] = 0  # longer than 255 spectra: the number is written in full
        sounds = dict(music=music(4), quiet=music(3, 2, 200, 5), clipped=music(3, 3, 200000), noise=noise, gap=gap,
                      silence=noise * 0, short=music(3)[:46 * 128 - 1], odd=music(3)[:20001])
        for name, sound in sounds.items():
            with self.subTest(name):
                data = pcm(sound)
                self.assertEqual(self.microphone(data, "double"), fingerprint(data))

    def test_same_decisions_on_the_same_spectra(self):
        # A click in digital silence has the same power in every bin, so rounding alone decides. With numpy's
        # spectra the rounding is the same too.
        sound = np.zeros(3 * RATE)
        sound[3000] = 30000
        window = np.hanning(2050)[1:-1]
        padded = np.concatenate([np.zeros(2048 - 128), sound])
        bins = np.fft.rfft(np.stack([padded[at:at + 2048] * window for at in range(0, len(sound), 128)]))[:, 22:715]
        spectra = np.maximum((bins.real ** 2 + bins.imag ** 2) / (1 << 17), 1e-10)
        self.assertEqual(self.microphone(spectra.tobytes(), "spectra"), fingerprint(pcm(sound)))

    def test_any_stretch(self):
        data = pcm(music(4))
        whole = DecodedMessage.decode_from_binary(self.microphone(data, "double"))
        for first, count in ((0, 100), (77, 300), (200, 300), (499, 1)):
            part = DecodedMessage()
            part.sample_rate_hz, part.number_samples = RATE, count * 128
            part.frequency_band_to_sound_peaks = {band: kept for band, peaks in sorted(
                whole.frequency_band_to_sound_peaks.items()) if (kept := [
                    FrequencyPeak(p.fft_pass_number - first, p.peak_magnitude, p.corrected_peak_frequency_bin, RATE)
                    for p in peaks if first <= p.fft_pass_number < first + count])}
            with self.subTest((first, count)):
                self.assertEqual(self.microphone(data, "double", first, count), part.encode_to_binary())
        for first, count in ((0, 0), (0, 501), (501, 1), (500, 1), (4294967295, 2)):
            with self.subTest((first, count)):
                self.assertEqual(self.microphone(data, "double", first, count), b"")

    def test_single_precision_finds_the_same_peaks(self):
        def peaks(signature):
            return {(band, p.fft_pass_number, p.peak_magnitude // 4, p.corrected_peak_frequency_bin // 4)
                    for band, found in DecodedMessage.decode_from_binary(signature).frequency_band_to_sound_peaks.items()
                    for p in found}
        data = pcm(music(6, 4))
        ours, theirs = peaks(self.microphone(data, "float")), peaks(fingerprint(data))
        self.assertGreater(len(theirs), 200)
        self.assertGreater(len(ours & theirs), 0.98 * len(theirs))


if __name__ == "__main__":
    unittest.main()
