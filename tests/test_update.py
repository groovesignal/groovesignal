"""Updates for the microphone over Wi-Fi: its own part (firmware/lib/update, C++), the receiver's (backend/firmware.py) and
scripts/sign_firmware.py. The first needs a C++ compiler and the last openssl; without them those tests are skipped."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from backend import firmware, protocol
from scripts import sign_firmware
from tests import test_settings
from tests.test_fingerprint import COMPILER
from tests.test_stream import Link

ROOT = Path(__file__).resolve().parents[1]
NUMBER = int(re.search(r"#define GROOVE_FIRMWARE (\d+)", (ROOT / "firmware/lib/update/update.h").read_text())[1])
IMAGE = bytes(range(256)) * 40 + b"end"  # three pieces, the last one short


def release(folder, number=NUMBER + 1, image=IMAGE, signature=b"signature"):
    """What scripts/sign_firmware.py leaves."""
    (folder / "firmware.bin").write_bytes(image)
    (folder / "signed.json").write_text(json.dumps({"number": number, "size": len(image), "signature": signature.hex(),
                                                    "sha256": hashlib.sha256(image).hexdigest()}))


@unittest.skipIf(COMPILER is None, "needs a C++ compiler")
class Microphone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program, cls.slot = os.path.join(folder.name, "update"), Path(folder.name, "slot")
        build = [COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.program, str(ROOT / "tests/update_main.cpp")]
        if subprocess.run(build + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], capture_output=True).returncode:
            subprocess.run(build, check=True)

    def install(self, number=NUMBER + 1, image=IMAGE, size=None, signature=b"right", hashed=None, room=1 << 20, cut=None, failing=-1, claimed=None):
        self.slot.unlink(missing_ok=True)
        sums = [0] * 32
        for at, byte in enumerate(image):
            sums[at % 32] = (sums[at % 32] * 31 + byte) % 256
        head = firmware.OFFER.pack(number, len(image) if size is None else size, hashed or bytes(sums), claimed or len(signature), signature)
        done = subprocess.run([self.program, str(room), "right", self.slot, str(failing)], input=(head + image)[:cut], capture_output=True, timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        result, happened, text = done.stdout.decode().split("\n", 2)
        return result, happened.strip(), text

    def test_a_right_one(self):
        for size in (1, 4095, 4096, 4097, len(IMAGE)):
            with self.subTest(size):
                result, happened, text = self.install(image=IMAGE[:size])
                self.assertEqual((result, happened), (f"whole {NUMBER + 1}", "begin finish"))
                self.assertEqual(self.slot.read_bytes(), IMAGE[:size])

    def test_both_sides_mean_the_same_text(self):
        """Python signs what the microphone checks. The hash in it is the one that was sent."""
        text = self.install(number=4_000_000_000)[2].rstrip("\n")
        ours = sign_firmware.signed_text(4_000_000_000, "atom-voices3r", IMAGE).decode()
        self.assertEqual(text.rpartition("\n")[0], ours.rpartition("\n")[0])
        self.assertEqual(len(text), len(ours))

    def test_nothing_is_written_before_the_signature_is_right(self):
        for name, more in {"signature": dict(signature=b"wrong"), "none": dict(signature=b""), "too long": dict(claimed=255), "same": dict(number=NUMBER),
                           "older": dict(number=0), "empty": dict(image=b""), "too big": dict(room=len(IMAGE) - 1),
                           "huge": dict(size=0xFFFFFFFF)}.items():
            with self.subTest(name):
                self.assertEqual(self.install(**more)[:2], ("refused 0", ""))
                self.assertFalse(self.slot.exists())

    def test_damaged_on_the_way(self):
        head = firmware.OFFER.size
        self.assertEqual(self.install(cut=0)[:2], ("broken 0", ""))
        self.assertEqual(self.install(cut=head - 1)[:2], ("broken 0", ""))
        for cut in (head, head + 5000, head + len(IMAGE) - 1):
            self.assertEqual(self.install(cut=cut)[:2], ("broken 0", "begin drop"))
        self.assertEqual(self.install(failing=1)[:2], ("broken 0", "begin drop"))  # the flash
        self.assertEqual(self.install(hashed=b"x" * 32)[:2], ("broken 0", "begin finish"))


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.events = Path(folder.name), []

    def load(self):
        return firmware.Firmware(lambda **event: self.events.append(event), self.folder)

    def test_without_one(self):
        self.assertIsNone(self.load().offer)
        (self.folder / "signed.json").write_text("{}")  # a checkout: the signature is in Git and the firmware is not
        self.assertIsNone(self.load().offer)
        self.assertEqual(self.events, [])

    def test_a_damaged_one(self):
        release(self.folder)
        self.assertEqual(self.load().offer[0], NUMBER + 1)
        good = json.loads((self.folder / "signed.json").read_text())
        for wrong in ({"size": 5}, {"sha256": "00"}, {"signature": "zz"}, {"signature": None}, {"number": "x"}, {"number": -1}):
            (self.folder / "signed.json").write_text(json.dumps(good | wrong))
            self.assertIsNone(self.load().offer, wrong)
        (self.folder / "signed.json").write_text("[")
        self.assertIsNone(self.load().offer)
        self.assertEqual({e["outcome"] for e in self.events}, {"error"})
        self.assertEqual(len(self.events), 7)


class Sending(Link):
    """Over the real connections, with a pretend microphone."""

    async def asyncSetUp(self):
        self.links = []
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        release(Path(folder.name))
        self.receiver.firmware = self.firmware = firmware.Firmware(self.receiver.firmware.report, Path(folder.name))

    async def asyncTearDown(self):
        for writer in self.links:  # or the server waits for them
            writer.transport.abort()
        await super().asyncTearDown()

    async def control(self, state):
        reader, writer = await self.connect(self.key)
        self.links.append(writer)
        writer.write(f"GRCTL1\nstate {state}\n".encode())
        answer = await asyncio.wait_for(reader.readline(), 2)
        return reader, writer, answer

    async def say(self, link, state):
        link[1].write(f"state {state}\n".encode())
        self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"ok\n")

    async def fetch(self):
        reader, writer = await self.connect(self.key)
        writer.write(b"GRUPD1\n")
        try:
            head = await asyncio.wait_for(reader.readexactly(firmware.OFFER.size), 2)
            image = await asyncio.wait_for(reader.readexactly(len(IMAGE)), 2)
            return head, image
        except (asyncio.IncompleteReadError, ConnectionError):
            return None
        finally:
            writer.close()

    async def test_an_update(self):
        link = await self.control(f"unmuted {NUMBER} ready")
        self.assertEqual(self.firmware.view(True), {"firmware": NUMBER, "update": NUMBER + 1, "update_state": "ready"})
        self.assertIsNone(await self.receiver.update_microphone())
        self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"update\n")
        self.assertEqual(self.firmware.view(True)["update_state"], "installing")  # already
        self.assertIn("on its way", await self.receiver.update_microphone())
        await self.say(link, f"unmuted {NUMBER} installing")
        head, image = await self.fetch()
        self.assertEqual(firmware.OFFER.unpack(head), (NUMBER + 1, len(IMAGE), hashlib.sha256(IMAGE).digest(), 9, b"signature".ljust(72, b"\0")))
        self.assertEqual(image, IMAGE)
        self.assertIsNone(await self.fetch())  # once
        link[1].close()
        while self.receiver.control:
            await asyncio.sleep(.01)
        self.assertEqual(self.firmware.view(False)["update_state"], "restarting")
        link = await self.control(f"unmuted {NUMBER + 1} trial")
        self.assertEqual(self.firmware.view(True)["update_state"], "trial")
        await self.say(link, f"unmuted {NUMBER + 1} ready")
        self.assertEqual(self.firmware.view(True), {"firmware": NUMBER + 1, "update": None, "update_state": "ready"})
        self.assertIn("newest", await self.receiver.update_microphone())

    async def test_only_when_asked(self):
        self.assertIn("not connected", await self.receiver.update_microphone())
        self.assertIsNone(await self.fetch())
        link = await self.control(f"hard_muted {NUMBER} ready")
        self.assertIn("button", await self.receiver.update_microphone())  # nothing remote gets past a hard mute
        self.assertIsNone(await self.fetch())
        await self.say(link, f"muted {NUMBER} fixed")
        self.assertIn("USB", await self.receiver.update_microphone())
        await self.say(link, f"muted {NUMBER} trial")
        self.assertIn("on its way", await self.receiver.update_microphone())
        await self.say(link, f"muted {NUMBER} returned")
        self.assertIsNone(await self.receiver.update_microphone())
        with mock.patch.object(firmware, "ASKED", 0):  # a while later
            self.firmware.until = 0
            self.assertIsNone(await self.receiver.update_microphone())
            self.assertIsNone(await self.fetch())

    async def test_one_that_fails_before_it_is_sent(self):
        link = await self.control(f"unmuted {NUMBER} ready")
        for word in ("failed", "refused"):
            self.assertIsNone(await self.receiver.update_microphone())
            self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"update\n")
            await self.say(link, f"unmuted {NUMBER} installing")
            await self.say(link, f"unmuted {NUMBER} {word}")
            self.assertEqual(self.firmware.view(True)["update_state"], word)
        self.assertIsNone(await self.receiver.update_microphone())  # another try
        self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"update\n")
        await self.say(link, f"unmuted {NUMBER} refused")  # still about the last one: it says so every 15 seconds
        self.assertEqual(self.firmware.view(True)["update_state"], "installing")
        self.assertIsNotNone(await self.fetch())

    async def test_one_that_could_not_be_asked_for(self):
        await self.control(f"unmuted {NUMBER} ready")
        with mock.patch.object(self.receiver.control, "drain", side_effect=ConnectionResetError):
            self.assertIn("Try again", await self.receiver.update_microphone())
        self.assertIsNone(await self.receiver.update_microphone())

    async def test_firmware_from_before(self):
        link = await self.control("unmuted")
        self.assertEqual((link[2], self.receiver.mode), (b"ok\n", "unmuted"))
        self.assertEqual(self.firmware.view(True), {"firmware": None, "update": NUMBER + 1, "update_state": "fixed"})
        self.assertIn("USB", await self.receiver.update_microphone())

    async def test_a_later_microphone_can_be_muted(self):
        """After going back to an older receiver: the microphone keeps its firmware, which may say more than this one knows."""
        link = await self.control("unmuted 99 charging 80 percent")
        self.assertEqual((link[2], self.receiver.mode), (b"ok\n", "unmuted"))
        self.assertEqual(self.firmware.view(True), {"firmware": 99, "update": None, "update_state": "ready"})
        link[1].write(b"battery 80\n")
        self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"ok\n")
        muting = asyncio.create_task(self.receiver.command("mute"))
        self.assertEqual(await asyncio.wait_for(link[0].readline(), 2), b"mute\n")
        await self.say(link, "muted 99 charging")
        self.assertTrue((await muting)["ok"])

    def test_what_older_versions_rely_on(self):
        """Never change these: a microphone or receiver that is out there knows no others. See "Old and new versions"."""
        self.assertEqual((protocol.CONTROL, protocol.UPDATE, firmware.OFFER.format, firmware.OFFER.size), (b"GRCTL1\n", b"GRUPD1\n", "!II32sB72s", 113))
        self.assertEqual(sign_firmware.signed_text(7, "atom-voices3r", b"abc").decode(),
                         f"GrooveSignal firmware\natom-voices3r\n7\n3\n{hashlib.sha256(b'abc').hexdigest()}")

    async def test_it_tells_the_addresses(self):
        """Docker hides both: every connection seems to come from its own gateway."""
        link = await self.control(f"unmuted {NUMBER} ready 192.168.1.30 192.168.1.20")
        self.assertEqual((self.receiver.microphone_address, self.receiver.own_address), ("192.168.1.30", "192.168.1.20"))
        await self.say(link, f"muted {NUMBER} ready 8.8.8.8 <b>")  # not of a home
        self.assertEqual((self.receiver.microphone_address, self.receiver.own_address), ("127.0.0.1", None))
        await self.say(link, f"muted {NUMBER} ready")  # firmware 2
        self.assertEqual((self.receiver.microphone_address, self.receiver.own_address), ("127.0.0.1", None))

    async def test_nonsense_ends_the_link(self):
        for state in ("unmuted x ready", "unmuted 5 <b>", "loud 5 ready", ""):
            with self.subTest(state):
                self.assertEqual((await self.control(state))[2], b"")

    async def test_the_microphone_hangs_up(self):
        await self.control(f"muted {NUMBER} ready")
        self.assertIsNone(await self.receiver.update_microphone())
        reader, writer = await self.connect(self.key)
        writer.write(b"GRUPD1\n")
        await asyncio.wait_for(reader.readexactly(200), 2)
        writer.transport.abort()
        while self.firmware.until or not any(e.get("outcome") in ("sent", "error") for e in self.events):
            await asyncio.sleep(.01)
        self.assertIsNone(await self.receiver.update_microphone())  # another try


class Page(unittest.IsolatedAsyncioTestCase):
    PASSWORD, act, request, sign_in, start, asyncSetUp = (
        getattr(test_settings.Page, name) for name in ("PASSWORD", "act", "request", "sign_in", "start", "asyncSetUp"))

    async def test_the_button(self):
        asked = []

        async def update_microphone():
            asked.append(1)
            return None if len(asked) == 1 else "The update is already on its way."
        self.api.receiver.update_microphone = update_microphone
        self.assertEqual((await self.act("update-microphone"))[0], 401)
        await self.sign_in()
        for origin in ("http://evil.invalid", False):
            self.assertEqual((await self.act("update-microphone", origin=origin))[0], 403)
        self.assertEqual((await self.request("GET", "/page/settings/update-microphone"))[0], 405)
        self.assertEqual((await self.request("POST", "/api/settings/update-microphone", {}))[0], 403)  # not for other programs
        self.assertEqual(asked, [])
        self.assertEqual((await self.act("update-microphone"))[0], 200)
        self.assertEqual(await self.act("update-microphone"), (409, {"error": "The update is already on its way."}))


@unittest.skipIf(shutil.which("openssl") is None, "needs openssl")
class Signing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.key, self.header, self.file = self.folder / "key.pem", self.folder / "update_key.h", self.folder / "firmware.bin"
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", self.key], check=True, capture_output=True)
        self.public = subprocess.run(["openssl", "pkey", "-in", self.key, "-pubout"], check=True, capture_output=True).stdout
        self.header.write_text("#define GROOVE_UPDATE_KEY \\\n" + " \\\n".join(f'  "{line}\\n"' for line in self.public.decode().splitlines()) + "\n")
        for name, value in dict(KEY=self.key, ASK=self.folder / "password-command", PUBLIC=self.header, RELEASE=self.folder / "release").items():
            patch = mock.patch.object(sign_firmware, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch("builtins.print")
        patch.start()
        self.addCleanup(patch.stop)

    def built(self, number, more=b"", board=b"atom-voices3r"):
        self.file.write_bytes(b"\xe9code\0GrooveSignal firmware %d for %s\0" % (number, board) + self.public + b"\0" + more)
        return self.file

    def test_a_password_manager_gives_the_password(self):
        locked = self.folder / "locked.pem"
        subprocess.run(["openssl", "pkey", "-in", self.key, "-aes256", "-passout", "pass:it's a $test", "-out", locked], check=True, capture_output=True)
        (self.folder / "a word").write_text("it's a $test\n")
        with mock.patch.object(sign_firmware, "KEY", locked):
            sign_firmware.ASK.write_text(f"cat '{self.folder}/a word'\n")
            sign_firmware.sign(self.built(2))
            self.assertEqual(firmware.there_is(self.folder / "release", self.fail)[0], 2)
            sign_firmware.ASK.write_text("false")  # the fingerprint was not given
            with self.assertRaisesRegex(SystemExit, "did not give the password"):
                sign_firmware.sign(self.built(3))
        self.assertEqual(firmware.there_is(self.folder / "release", self.fail)[0], 2)

    def test_signing(self):
        sign_firmware.sign(self.built(2))
        offer = firmware.there_is(self.folder / "release", self.fail)
        self.assertEqual(offer[0], 2)
        _, size, hashed, length, signature = firmware.OFFER.unpack(offer[1])
        self.assertEqual((size, hashed), (self.file.stat().st_size, hashlib.sha256(self.file.read_bytes()).digest()))
        (self.folder / "public").write_bytes(self.public)
        (self.folder / "signature").write_bytes(signature[:length])
        for text, right in ((sign_firmware.signed_text(2, "atom-voices3r", self.file.read_bytes()), True),
                            (sign_firmware.signed_text(3, "atom-voices3r", self.file.read_bytes()), False)):
            done = subprocess.run(["openssl", "dgst", "-sha256", "-verify", self.folder / "public", "-signature", self.folder / "signature"],
                                  input=text, capture_output=True)
            self.assertEqual(done.returncode == 0, right)
        sign_firmware.sign(self.file)  # the same one again
        sign_firmware.sign(self.built(3))

    def test_what_it_does_not_sign(self):
        sign_firmware.sign(self.built(2))
        for file, reason in ((lambda: self.built(2, b"changed"), "Raise GROOVE_FIRMWARE"), (lambda: self.built(1), "Raise GROOVE_FIRMWARE")):
            with self.assertRaisesRegex(SystemExit, reason):
                sign_firmware.sign(file())
        self.file.write_bytes(b"something else")
        with self.assertRaisesRegex(SystemExit, "not a GrooveSignal firmware"):
            sign_firmware.sign(self.file)
        built, self.public = self.public, b"another key"
        with self.assertRaisesRegex(SystemExit, "does not know your key"):
            sign_firmware.sign(self.built(3))

    def test_the_release_check(self):
        def refused(reason):
            with self.assertRaisesRegex(SystemExit, reason):
                sign_firmware.check(self.folder)
        self.built(2)
        for name in sign_firmware.PARTS:
            (self.folder / name).write_text(name)
        refused("Nothing is signed yet")
        sign_firmware.sign(self.file)
        sign_firmware.check(self.folder)
        for name in (*sign_firmware.PARTS, "firmware.bin"):
            before = (self.folder / name).read_bytes()
            (self.folder / name).write_bytes(before + b"changed")
            refused(f"Not what was signed: {name}")
            (self.folder / name).write_bytes(before)
        note = self.folder / "release/signed.json"
        before = note.read_text()
        note.write_text(before.replace('"number": 2', '"number": 3'))
        refused("signature in signed.json is not right")
        note.write_text(before)
        sign_firmware.check(self.folder)
        self.header.write_text('#define GROOVE_UPDATE_KEY ""\n')
        (self.folder / "firmware.bin").write_text("anything")
        sign_firmware.check(self.folder)

    def test_a_second_key(self):
        with self.assertRaisesRegex(SystemExit, "a key already"):
            sign_firmware.new_key()

    def test_a_key_without_its_public_half(self):
        """After a wrong password at the last question, the same command goes on with the key that is there."""
        key, header = self.key.read_bytes(), self.header.read_text()
        self.header.write_text('#define GROOVE_UPDATE_KEY ""\n')
        with mock.patch.object(sign_firmware, "ROOT", self.folder):
            with mock.patch.object(sign_firmware, "openssl", side_effect=SystemExit), self.assertRaisesRegex(SystemExit, "The key is fine"):
                sign_firmware.new_key()
            self.assertEqual(sign_firmware.public_key(self.header.read_text()), "")
            sign_firmware.new_key()
        self.assertEqual(self.key.read_bytes(), key)
        self.assertEqual(sign_firmware.public_key(self.header.read_text()), sign_firmware.public_key(header))


class Source(unittest.TestCase):
    def test_the_labels_agree(self):
        """The board is in the signed text, and the core must not call a new version good by itself."""
        header, main = (ROOT / "firmware/lib/update/update.h").read_text(), (ROOT / "firmware/src/main.cpp").read_text()
        self.assertIn('board[] = "atom-voices3r"', header)
        self.assertIn(' for atom-voices3r"', header)
        self.assertIn('extern "C" bool verifyRollbackLater() { return true; }', main)
        self.assertEqual(main.count("esp_ota_mark_app_valid_cancel_rollback"), 1)


if __name__ == "__main__":
    unittest.main()
