"""Setup over USB: the microphone's side (firmware/lib/usbsetup, C++), scripts/configure.py --usb and docs/setup/index.html.
No test opens a real port. Needs a C++ compiler, and node for the page; without them those tests are skipped."""
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from scripts import configure
from tests import test_setup
from tests.test_fingerprint import COMPILER

ROOT = Path(__file__).resolve().parents[1]
KEY, PASSWORD = "ab" * 32, "wi-fi secret"
MUTED, UNMUTED, HARD_MUTED = 0, 1, 2
HARD = [("Home", PASSWORD), ("a b  c", ' "quoted" \\ \'x\' '), ("Café ☕ 家", "pässwörd ☕"), ("n" * 32, "p" * 63), ("=%s\\n;", "%n%s%s%s"),
        ("open", ""), ("hex", "0F" * 32)]


def line(name="Home", password=PASSWORD, receiver="192.168.1.20", port=8765, key=KEY):
    return f"setup {name.encode().hex()} {password.encode().hex()} {receiver} {port} {key}"


@unittest.skipIf(COMPILER is None, "needs a C++ compiler")
class Microphone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder, cls.program = Path(folder.name), os.path.join(folder.name, "usbsetup")
        build = [COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.program, str(ROOT / "tests/usbsetup_main.cpp")]
        if subprocess.run(build + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], capture_output=True).returncode:
            subprocess.run(build, check=True)

    def setUp(self):
        self.file = self.folder / "storage"
        self.file.write_text("")

    def say(self, *lines, mode=MUTED, compiled=False, full=False, keep=False):
        """What it answers, without the empty lines."""
        sent = b"".join(each if isinstance(each, bytes) else each.encode() + b"\n" for each in lines)
        done = subprocess.run([self.program, str(mode), self.file, compiled if isinstance(compiled, str) else "compiled" if compiled else "none", *["full"] * full,
                               *["keep"] * keep],
                              input=sent, capture_output=True)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        said = done.stdout.decode()
        for secret in (KEY, PASSWORD, PASSWORD.encode().hex(), "built-in secret", "cdcd"):
            self.assertNotIn(secret, said)
        return [each for each in said.split("\n") if each]

    def stored(self):
        return dict(each.split("=", 1) for each in self.file.read_text().splitlines())

    def used(self):
        return Path(f"{self.file}.used").read_text().splitlines()

    def test_a_new_one(self):
        self.assertEqual(self.say("setup?"), ["setup none"])
        self.assertEqual(self.say("", line(), "setup?"),
                         ["setup ok", "RESTART", "setup stored wifi=on receiver=192.168.1.20 port=8765 name=Home"])
        self.assertEqual(self.say("setup?"), ["setup stored wifi=on receiver=192.168.1.20 port=8765 name=Home"])
        self.assertEqual(self.used(), ["Home", PASSWORD, "192.168.1.20", "8765", KEY])

    def test_compiled_values_before_an_update(self):
        """The firmware that comes over Wi-Fi has none, so they are stored first."""
        self.assertEqual(self.say(compiled="address", keep=True), ["KEPT"])
        self.assertEqual(self.stored(), {"setup": line('Built "in"', "built-in secret", "192.168.1.9", 9000, "cd" * 32).removeprefix("setup ")})
        self.assertEqual(self.say("setup?"), ['setup stored wifi=on receiver=192.168.1.9 port=9000 name=Built "in"'])
        self.assertEqual(self.say(line(), keep=True, compiled="address")[-1], "KEPT")  # stored ones stay
        self.assertEqual(self.stored(), {"setup": line().removeprefix("setup ")})
        self.file.write_text("")
        self.assertEqual(self.say(compiled=True, keep=True), ["NOT KEPT"])  # it cannot store a name for the receiver
        self.assertEqual(self.stored(), {})

    def test_any_name_and_password(self):
        for name, password in HARD:
            with self.subTest(name):
                self.assertEqual(self.say(line(name, password) + "\r"), ["setup ok", "RESTART"])
                self.assertEqual(self.used()[:2], [name, password])

    def test_without_an_address_it_looks_for_the_receiver(self):
        state = "setup stored wifi=on receiver=automatic port=8765 name=Home"
        for password in (PASSWORD, ""):
            self.assertEqual(self.say(line(password=password, receiver=""), "setup?"), ["setup ok", "RESTART", state])
            self.assertEqual(self.used(), ["Home", password, "", "8765", KEY])

    def test_a_new_set_up_forgets_where_the_receiver_was_found(self):
        self.file.write_text("mode=2\nfound=2130706433\n")
        self.say(line(port=0), mode=HARD_MUTED)
        self.assertIn("found", self.stored())  # a wrong one changes nothing
        self.say(line(receiver=""), mode=HARD_MUTED)
        self.assertEqual(set(self.stored()), {"mode", "setup"})

    def test_a_wrong_value_is_named_and_nothing_changes(self):
        self.say(line("Before"))
        before = self.stored()
        for word, wrong in (("name", {"name": ""}), ("name", {"name": "n" * 33}), ("name", {"name": "a\nb"}), ("name", {"name": "a\0b"}),
                            ("password", {"password": "short"}), ("password", {"password": "p" * 64}), ("password", {"password": "0" * 65}),
                            ("address", {"receiver": "raspberrypi.local"}), ("address", {"receiver": "192.168.1.300"}),
                            ("address", {"receiver": "192.168.1.020"}), ("address", {"receiver": "192.168.1.20x"}),
                            ("address", {"receiver": "127.0.0.1"}), ("address", {"receiver": "0.0.0.0"}),
                            ("address", {"receiver": "-1.2.3.4"}), ("address", {"receiver": "1" * 70}),
                            ("port", {"port": 0}), ("port", {"port": 65536}), ("port", {"port": "+80"}), ("port", {"port": "9" * 6}),
                            ("port", {"port": ""}), ("key", {"key": KEY[1:]}), ("key", {"key": KEY + "a"}), ("key", {"key": "g" + KEY[1:]})):
            with self.subTest(wrong):
                (said,) = self.say(line(**wrong))
                self.assertRegex(said, f"^setup error: the .*{word}")
                self.assertEqual(self.stored(), before)

    def test_half_and_broken_lines(self):
        whole = line()
        said = self.say(*(whole[:end] for end in range(1, len(whole))))
        self.assertEqual((len(said), {each[:13] for each in said}), (len(whole) - 1, {"setup error: "}))
        self.assertEqual(self.say(whole.encode()), [])  # it waits for the end of the line
        for broken in (whole + " ", whole + " x", " " + whole, whole.replace(" ", "  ", 1), "setup", "setup ", "help", "unmute", "mode=1",
                       "x" * 5000, whole + "0" * 5000, line("n" * 32, "0" * 64, "192.168.100.200", 65535) + "a"):
            (said,) = self.say(broken)
            self.assertTrue(said.startswith("setup error: "), said)
        self.assertEqual(self.stored(), {})
        self.assertEqual(self.say("x" * 5000, whole)[1:], ["setup ok", "RESTART"])

    def test_noise(self):
        dice, whole = random.Random(1), line().encode()
        noise = [dice.randbytes(dice.randrange(400)) + b"\n" for _ in range(500)]
        for _ in range(1500):
            damaged = bytearray(whole)
            for _ in range(dice.randrange(1, 4)):
                damaged[dice.randrange(6)] = dice.choice(b" 0\0\xff")
            if damaged != whole:
                noise.append(bytes(damaged) + b"\n")
        self.say(*noise)
        self.assertEqual(self.stored(), {})

    def test_the_mute_mode_stays(self):
        for mode in (MUTED, UNMUTED, HARD_MUTED):
            self.file.write_text(f"mode={mode}\n")
            self.assertEqual(self.say(line(), "setup mode 1", "unmute", mode=mode)[:2], ["setup ok", "RESTART"])
            self.assertEqual((self.stored()["mode"], set(self.stored())), (str(mode), {"mode", "setup"}))

    def test_a_mute_that_was_not_saved_is_not_lost_in_a_restart(self):
        self.file.write_text(f"mode={UNMUTED}\n")
        self.assertEqual(self.say(line(), mode=HARD_MUTED), ["setup error: the microphone could not store it"])
        self.assertEqual(self.stored(), {"mode": str(UNMUTED)})

    def test_no_room_to_store(self):
        self.assertEqual(self.say(line(), "setup?", full=True), ["setup error: the microphone could not store it", "setup none"])

    def test_compiled_values(self):
        said = 'setup compiled wifi=on receiver=receiver.home.example port=9000 name=Built "in"'
        self.assertEqual(self.say("setup?", compiled=True), [said])
        self.assertEqual(self.used(), ['Built "in"', "built-in secret", "receiver.home.example", "9000", "cd" * 32])
        self.file.write_text("setup=damaged\n")
        self.assertEqual(self.say("setup?", compiled=True), [said])
        self.assertIn("setup stored wifi=on receiver=192.168.1.20 port=8765 name=Home", self.say(line(), "setup?", compiled=True))

    @unittest.skipIf(shutil.which("node") is None, "needs node")
    def test_the_page_sends_the_same_line(self):
        page = (ROOT / "docs/setup/index.html").read_text()
        function = page[page.index("function setupLine"):page.index("function say")]
        done = subprocess.run(["node", "-e", f"{function} console.log(JSON.stringify({json.dumps(HARD)}.map(each => "
                               f"setupLine(...each, ' 192.168.1.20 ', '8765', 'GROOVESIGNAL_PSK={KEY} '))))"], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(done.stdout), [line(*each) for each in HARD])


class Source(unittest.TestCase):
    def test_the_firmware_never_prints_a_secret(self):
        source = (ROOT / "firmware/src/main.cpp").read_text()
        for each in re.findall(r"Serial\.\w+\(.*?\);", source, re.S):
            self.assertNotRegex(each, r"password|\bkey\b|GROOVE_|\bvalues\b")
        self.assertEqual(source.count('settings.putUChar("mode"'), 1)
        self.assertNotIn("putUChar", (ROOT / "firmware/lib/usbsetup/usbsetup.h").read_text())

    def test_the_page_uses_only_the_files_next_to_it(self):
        page = (ROOT / "docs/setup/index.html").read_text()
        self.assertIn("content=\"default-src 'none'; script-src 'self' 'unsafe-inline'; connect-src 'self'; style-src", page)
        for one in ('<link rel="canonical" href="https://groovesignal.app/setup/">', '<a id="problems" href="https://groovesignal.app/problems.html#',
                    "Use https://groovesignal.app/setup/."):  # its own address, a link and a sentence
            self.assertEqual(page.count(one), 1)
            page = page.replace(one, "")
        self.assertNotRegex(page, r"https?://|src=|localStorage")
        self.assertEqual(re.findall(r"""(?:href=|fetch\(|import\()["`]([^"`]+)""", page),
                         ["firmware/GPL-3.0.txt", "firmware/source.txt", "THIRD-PARTY.txt", "firmware/${name}", "./esptool.js"])


class Fake:
    """A microphone on USB, as pyserial shows it."""
    def __init__(self, answers):
        self.answers, self.sent, self.waiting = answers, [], []

    def __call__(self, port, *args, **kwargs):
        self.port = port
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.waiting = []

    def write(self, data):
        said = data.decode().strip()
        self.sent.append(said)
        answer = self.answers[said.split()[0]]
        answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        self.waiting = [b"status mode=muted\r\n", b"\n", answer.encode() + b"\n"]

    def readline(self):
        return self.waiting.pop(0) if self.waiting else b""


class Configure(test_setup.Folder):
    def run_it(self, *typed, port="/dev/made-up", ports=(), address=None, **answers):
        self.fake = Fake({"setup?": answers.get("state", ["setup none", "setup stored wifi=off", "setup stored wifi=on receiver=x"]),
                          "setup": answers.get("setup", ["setup ok"])})
        clock = iter(range(10**6))
        found = types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device=name, vid=vid) for name, vid in ports])
        modules = {"serial": types.SimpleNamespace(Serial=self.fake, SerialException=OSError),
                   "serial.tools": types.SimpleNamespace(list_ports=found), "serial.tools.list_ports": found}
        with mock.patch.dict(sys.modules, modules), mock.patch.object(configure, "time", types.SimpleNamespace(
                monotonic=lambda: next(clock) / 4, sleep=lambda _: None)):
            return test_setup.Configure.run_it(self, *typed, usb=port, address=address)

    values = test_setup.Configure.values

    def test_a_new_pair(self):
        said = self.run_it("Home")
        key = self.values()["GROOVESIGNAL_PSK"]
        self.assertEqual(self.fake.sent, ["setup?", line(receiver="", key=key), "setup?", "setup?"])
        self.assertIn("It is on your Wi-Fi.", said)
        self.assertNotIn(key, said)
        self.assertNotIn("wi-fi secret", said)
        self.assertFalse(self.header.exists())  # so nothing secret is built in later

    def test_an_address_from_the_command_line(self):
        self.run_it("Home", address="192.168.1.20")
        self.assertIn(line(key=self.values()["GROOVESIGNAL_PSK"]), self.fake.sent)

    def test_an_existing_pair_keeps_its_key_and_address(self):
        text = f"GROOVESIGNAL_BIND=192.168.1.30\nGROOVESIGNAL_PORT=9000\nGROOVESIGNAL_PSK={KEY}\n"
        self.env.write_text(text)
        self.header.write_text("")
        self.run_it("New Wi-Fi")
        self.assertIn(line("New Wi-Fi", "wi-fi secret", "192.168.1.30", 9000), self.fake.sent)
        self.assertEqual((self.env.read_text(), self.header.read_text()), (text, ""))

    def test_the_password_only_goes_to_a_microphone_that_answers(self):
        for state in ("hello", OSError("busy")):
            with self.assertRaisesRegex(SystemExit, "does not answer"):
                self.run_it("Home", state=[state])
            self.assertEqual(set(self.fake.sent), {"setup?"})
            self.env.unlink()

    def test_refused(self):
        with self.assertRaisesRegex(SystemExit, "did not take it: the key must"):
            self.run_it("Home", setup=["setup error: the key must have 64 characters"])

    def test_the_next_steps_also_come_after_a_failed_first_try(self):
        first = self.run_it("Home")
        self.assertIn("now share a key", first)
        self.env.unlink()
        with self.assertRaisesRegex(SystemExit, "did not take it"):
            self.run_it("Home", setup=["setup error: the microphone could not store it"])
        key, said = self.values()["GROOVESIGNAL_PSK"], self.run_it("Home")
        self.assertEqual(self.values()["GROOVESIGNAL_PSK"], key)
        self.assertIn("If the receiver isn't running yet:", said)
        self.assertNotIn(key, said)
        self.assertEqual(said[said.index("\n1. "):], first[first.index("\n1. "):])

    def test_not_on_the_wifi(self):
        self.assertIn("not on your Wi-Fi yet", self.run_it("Home", state=["setup stored wifi=off name=wifi=on"]))

    def test_the_port(self):
        self.run_it("Home", port="", ports=[("/dev/other", 0x1234), ("/dev/atom", 0x303A)])
        self.assertEqual(self.fake.port, "/dev/atom")
        self.env.unlink()
        for ports, said in (((), "no microphone "), ((("/dev/a", 0x303A), ("/dev/b", 0x303A)), "2 microphones")):
            with self.assertRaisesRegex(SystemExit, said):
                self.run_it(port="", ports=ports)
            self.assertFalse(self.env.exists())

    def test_without_pyserial(self):
        with mock.patch.dict(sys.modules, {"serial": None}), self.assertRaisesRegex(SystemExit, "needs pyserial"):
            configure.main("")


if __name__ == "__main__":
    unittest.main()
