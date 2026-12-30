import asyncio
import json
import math
import os
import random
import sqlite3
import ssl
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from backend.protocol import ANSWER, LEVEL_UNIT, LEVELS, LISTENING, MAX_FINGERPRINT, QUESTION, WINDOW_FRAMES, tls_context, whole
from backend import receiver as receiver_module
from backend.api import Api, Hub
from backend.receiver import PAD_FRAMES, Receiver, Window, run_servers
from backend.runoff import RunOff
from scripts.send import FRAME_BYTES, Microphone, levels
from scripts.songrec.signature_format import DecodedMessage

SILENCE = bytes(FRAME_BYTES)


def fingerprint(frames):
    """A whole one without a single peak."""
    made = DecodedMessage()
    made.sample_rate_hz, made.number_samples, made.frequency_band_to_sound_peaks = 16000, frames * 640, {}
    return made.encode_to_binary()


def answer(last, frames, made):
    return b"F" + ANSWER.pack(last, frames, len(made)) + made


class Samples(unittest.TestCase):
    def test_bounded_window_and_gap(self):
        w = Window()
        for seq in range(WINDOW_FRAMES + 2):
            w.append(seq, 5.0)
        self.assertEqual(len(w.frames), WINDOW_FRAMES)
        w.append(w.expected + 3, 5.0)
        self.assertEqual((len(w.frames), w.gaps), (WINDOW_FRAMES, 3))  # a short loss is padded, not emptied
        with self.assertRaises(ValueError):
            w.append(0, 5.0)

    def test_short_dropouts_become_silence_long_ones_empty_the_window(self):
        w = Window()
        loud = 16.0
        seq = 0
        # Seen live: about 5-20 frames lost a second on a poor link. The window must still fill.
        for _ in range(60):
            for _ in range(15):
                w.append(seq, loud)
                seq += 1
            seq += 10
        self.assertEqual(len(w.frames), WINDOW_FRAMES)
        self.assertEqual(w.gaps, 590)
        frames = list(w.frames)
        self.assertEqual(frames[-25:-15], [0.0] * 10)  # silence where frames were lost
        self.assertEqual(frames[-15:], [loud] * 15)
        w.append(seq + PAD_FRAMES + 1, loud)  # over a second lost: start again
        self.assertEqual(len(w.frames), 1)

    def test_the_senders_levels(self):
        def of(*samples):
            message = levels(7, struct.pack(f"<{len(samples)}h", *samples))
            sequence, loudness, sharpness, peak, clipped = LEVELS.unpack(message[1:])
            self.assertEqual((message[:1], sequence), (b"L", 7))
            return round(loudness / LEVEL_UNIT, 2), round(sharpness / LEVEL_UNIT, 2), peak, clipped
        self.assertEqual(of(0, 0, 0), (0, 0, 0, 0))
        self.assertEqual(of(-32768, 32767), (32767.5, 65535, 32768, 2))
        self.assertEqual(of(0, 90, 180, 90), (110.23, 90, 180, 0))  # rumble
        self.assertEqual(of(90, -90, 90, -90), (90, 180, 90, 0))  # hiss

    def test_a_whole_fingerprint(self):
        made = fingerprint(125)
        self.assertTrue(whole(made, 125))
        self.assertFalse(whole(made, 126))
        for damaged in (b"", made[:-1], made + b"\0", b"\0" + made[1:], made[:60] + b"\1" + made[61:], made[:55]):
            self.assertFalse(whole(damaged, 125) and damaged != made)


class Sender(unittest.TestCase):
    def test_answers_only_what_it_remembers(self):
        microphone = Microphone()
        with patch("scripts.send.fingerprint", lambda pcm: pcm[::FRAME_BYTES]):
            for i in range(400):
                microphone.hear(bytes([i % 256]) * FRAME_BYTES)
            ask = lambda last, frames: microphone.answer(QUESTION.pack(last, frames))()[1 + ANSWER.size:]
            self.assertEqual(ask(399, 3), bytes([141, 142, 143]))
            self.assertEqual(ask(380, 300), bytes(i % 256 for i in range(81, 381)))
            self.assertEqual(ask(340, 300), b"")  # forgotten
            for last, frames in ((400, 1), (399, 0), (399, 301), (3, 5)):
                with self.assertRaises(ValueError):
                    ask(last, frames)


class Link(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.key = os.urandom(32)
        self.receiver = Receiver()
        self.events = []
        self.patch = patch("backend.receiver.report", side_effect=lambda **e: self.events.append(e))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        await self.listen(0)

    async def listen(self, port):
        self.server = await asyncio.start_server(self.receiver.accept, "127.0.0.1", port,
                                                 ssl=tls_context(True, self.key))
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def connect(self, key):
        return await asyncio.open_connection("127.0.0.1", self.port, ssl=tls_context(False, key))

    async def listening(self):
        reader, writer = await self.connect(self.key)
        writer.write(LISTENING)
        self.assertEqual(await asyncio.wait_for(reader.readline(), 2), b"ok\n")
        return reader, writer

    async def until(self, true):
        for _ in range(500):
            if true():
                return
            await asyncio.sleep(.01)
        self.fail("it did not happen")

    async def run_session(self):
        _, writer = await self.listening()
        writer.write(levels(0, SILENCE))
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        for _ in range(100):
            if self.receiver.active is None and self.events:
                break
            await asyncio.sleep(.01)
        self.assertEqual(self.events[-1]["buffered"], 0)
        self.assertEqual(self.events[-1]["frames_expected"], 1)


class Stream(Link):
    async def test_a_run_off_groove_is_written_to_the_log(self):
        reader, writer = await self.listening()
        for i in range(100 * 25):  # soft, and a little louder once a turn
            level = 58 if i % 45 < 4 else 44
            writer.write(levels(i, struct.pack("<2h", level, -level) * (FRAME_BYTES // 4)))
        await writer.drain()
        for _ in range(500):
            if any(e["event"] == "runoff" for e in self.events):
                break
            await asyncio.sleep(.01)
        writer.close()
        self.assertEqual([(e["outcome"], e["speed"]) for e in self.events if e["event"] == "runoff"], [("heard", "33")])

    async def test_a_groove_sounds_the_same_as_it_did_from_sound(self):
        def loudness(numbers):
            return math.sqrt(math.sumprod(numbers, numbers) / len(numbers))

        for turn, lossy in ((1.79, False), (1.79, True), (4 / 3, False), (4 / 3, True)):
            dice, frames = random.Random(5), []
            for i in range(200 * 25):
                heard = [int(dice.gauss(0, 44)) for _ in range(FRAME_BYTES // 2)]
                if i / 25 % turn < .04:  # a soft tick
                    for at in range(100, 160):
                        heard[at] += (-1) ** at * 90
                frames.append(heard)
            lost = {i for i in range(len(frames)) if lossy and (i % 97 < 3 or 500 <= i < 540 or 3000 <= i < 3020)}
            direct, self.receiver.runoff = [], RunOff(lambda **e: self.events.append(e))
            old = RunOff(lambda **e: direct.append(e))  # as the receiver worked it out when it still got the sound
            self.events.clear()
            first = min(set(range(len(frames))) - lost)
            packets = []  # made before connecting: this takes seconds, and the receiver hangs up when nothing comes
            for i, heard in enumerate(frames):
                if i not in lost:
                    old.frame(i - first, loudness(heard), loudness([b - a for a, b in zip(heard, heard[1:])]))
                    packets.append(levels(i - first, struct.pack(f"<{len(heard)}h", *heard)))
            _, writer = await self.listening()
            writer.write(b"".join(packets))
            await writer.drain()
            writer.close()
            await self.until(lambda: any(e["event"] == "disconnected" for e in self.events))
            found = [e for e in self.events if e["event"] == "runoff"]
            with self.subTest(turn=turn, lossy=lossy):
                self.assertEqual(found, direct)
                self.assertEqual([(e["outcome"], e["speed"]) for e in found], [("heard", "33" if turn == 1.79 else "45")])
                gaps = next(e["gaps"] for e in self.events if e["event"] == "disconnected")
                self.assertEqual(gaps, len([i for i in lost if i > first]))

    async def refused(self, opening, sent=b""):
        reader, writer = await self.connect(self.key)
        writer.write(opening + sent)
        got = b""
        try:
            got = await asyncio.wait_for(reader.read(), 3)
        except ConnectionError:
            pass
        writer.close()
        return got

    async def test_another_version_is_refused_and_said_once(self):
        _, writer = await self.listening()
        writer.write(levels(0, SILENCE))
        await self.until(lambda: len(self.events) == 2)
        for opening in (struct.pack("!I", 0) + SILENCE * 20, b"GRMIC3\n", b"GRCTL2\n", os.urandom(20000)):
            self.assertEqual(await self.refused(opening), b"")
        self.assertEqual([e["event"] for e in self.events], ["connected", "level", "refused"])
        self.assertIsNotNone(self.receiver.active)  # the good one goes on
        writer.write(levels(1, SILENCE))
        await writer.drain()
        writer.close()
        await self.until(lambda: self.events[-1].get("frames_expected") == 2)

    async def test_bad_messages_end_the_connection(self):
        good = levels(0, SILENCE)
        for bad, error in ((b"P" + SILENCE, "unknown message"), (struct.pack("!I", 0) + SILENCE, "unknown message"),
                           (good + good, "stale frame"), (b"F" + ANSWER.pack(0, 1, 65535), "fingerprint too long"),
                           (answer(0, 1, b"x" * 100), "damaged fingerprint"),
                           (answer(0, 2, fingerprint(1)), "damaged fingerprint")):
            self.events.clear()
            _, writer = await self.listening()
            writer.write(bad)
            await self.until(lambda: self.events and self.events[-1]["event"] == "disconnected")
            self.assertEqual(self.events[-1]["error"], error)
            self.assertIsNone(self.receiver.active)
            writer.close()

    async def test_garbage_never_hurts(self):
        dice = random.Random(3)
        for _ in range(60):
            _, writer = await self.listening()
            for i in range(dice.randrange(5)):
                writer.write(levels(i, SILENCE))
            writer.write(dice.choice((b"L", b"F", b"")) + dice.randbytes(dice.randrange(1, 400)))
            writer.close()
        await self.until(lambda: self.receiver.active is None)
        await self.run_session()

    async def test_huge_numbers_cost_nothing(self):
        _, writer = await self.listening()
        writer.write(b"".join(b"L" + LEVELS.pack(n, 2**32 - 1, 2**32 - 1, 65535, 65535) for n in (0, 2**31, 2**32 - 1)))
        writer.close()
        await self.until(lambda: self.events[-1]["event"] == "disconnected")
        self.assertEqual((self.events[-1]["frames_expected"], self.events[-1]["gaps"]), (2**32, 2**32 - 3))

    async def ask(self, reader, writer, last, frames):
        """Asks as recognition does; returns the pending answer once the microphone has the question."""
        pending = asyncio.create_task(self.questions[-1].ask(last, frames))
        self.assertEqual(QUESTION.unpack(await asyncio.wait_for(reader.readexactly(QUESTION.size), 2)), (last, frames))
        return pending

    async def test_questions(self):
        self.questions = []
        real = receiver_module.Questions
        with patch.object(receiver_module, "Questions", lambda writer: self.questions.append(real(writer)) or self.questions[-1]), \
                patch.object(receiver_module, "ANSWER_WAIT", .3):
            reader, writer = await self.listening()
            pending = await self.ask(reader, writer, 200, 125)
            writer.write(levels(0, SILENCE) + answer(200, 124, fingerprint(124)) + answer(200, 125, fingerprint(125)))
            self.assertEqual(await pending, fingerprint(125))  # and not the one nobody asked for
            pending = await self.ask(reader, writer, 300, 125)
            writer.write(answer(300, 125, b""))
            self.assertIsNone(await pending)  # it has none
            pending = await self.ask(reader, writer, 400, 125)
            self.assertIsNone(await pending)  # no answer
            writer.write(answer(400, 125, fingerprint(125)) + levels(1, SILENCE))  # too late
            pending = await self.ask(reader, writer, 500, 125)
            with patch.object(receiver_module, "ANSWER_WAIT", 30):
                other = await self.listening()  # a new connection takes over, as after a mute
                writer.close()
                self.assertIsNone(await asyncio.wait_for(pending, 2))
            self.assertIsNone(await self.questions[0].ask(1, 1))  # at once, on a closed connection
            other[1].close()

    async def test_reconnect_after_restart(self):
        await self.run_session()
        self.server.close()
        await self.server.wait_closed()
        await self.listen(self.port)
        await self.run_session()
        self.assertEqual([e["seq"] for e in self.events if e["event"] == "level"], [0, 0])

    async def test_wrong_key(self):
        # asyncio reports a rejected server-side handshake through its debug handler.
        self.loop = asyncio.get_running_loop()
        self.loop.set_debug(False)
        with self.assertRaises((ssl.SSLError, ConnectionError)):
            await self.connect(os.urandom(32))
        self.assertFalse(self.events)


class Control(Link):
    """The Atom's outbound control link and the local mute/unmute commands."""

    async def atom(self, mode):
        reader, writer = await self.connect(self.key)
        writer.write(f"GRCTL1\nstate {mode}\n".encode())
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.readline(), 2), b"ok\n")
        self.links.append(writer)
        return reader, writer

    async def asyncSetUp(self):
        self.links = []
        await super().asyncSetUp()

    async def asyncTearDown(self):
        # The server waits for open connections to close, so end the fake Atom links first.
        for writer in self.links:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, ssl.SSLError):
                pass
        await super().asyncTearDown()

    async def answer(self, reader, writer, expected, mode):
        self.assertEqual(await asyncio.wait_for(reader.readline(), 2), expected)
        writer.write(f"state {mode}\n".encode())
        await writer.drain()

    async def test_remote_unmute_and_mute(self):
        reader, writer = await self.atom("muted")
        self.assertEqual(await self.receiver.command("status"), dict(ok=True, online=True, mode="muted"))
        pending = asyncio.create_task(self.receiver.command("unmute"))
        await self.answer(reader, writer, b"unmute\n", "unmuted")
        self.assertEqual(await pending, dict(ok=True, online=True, mode="unmuted"))
        pending = asyncio.create_task(self.receiver.command("mute"))
        await self.answer(reader, writer, b"ok\n", "unmuted")  # acknowledgement of the previous state line
        await self.answer(reader, writer, b"mute\n", "muted")
        self.assertEqual(await pending, dict(ok=True, online=True, mode="muted"))

    async def test_hard_mute_refuses_unmute(self):
        reader, writer = await self.atom("hard_muted")
        pending = asyncio.create_task(self.receiver.command("unmute"))
        await self.answer(reader, writer, b"unmute\n", "hard_muted")
        reply = await pending
        self.assertIn("button", reply.pop("hint"))
        self.assertEqual(reply, dict(ok=False, error="hard_muted", online=True, mode="hard_muted"))

    async def test_heartbeat_is_not_an_answer(self):
        self.receiver.command_timeout = 0.3
        reader, writer = await self.atom("muted")
        pending = asyncio.create_task(self.receiver.command("unmute"))
        await self.answer(reader, writer, b"unmute\n", "muted")  # a periodic report racing the command
        self.assertEqual((await pending)["error"], "timeout")
        with self.assertRaises((ConnectionError, asyncio.IncompleteReadError)):  # so it can't unmute later, when somebody muted again
            while True:
                await asyncio.wait_for(reader.readexactly(1), 3)

    async def overlapping(self):
        """An unmute, and a mute before the microphone answered it."""
        reader, writer = await self.atom("muted")
        unmute = asyncio.create_task(self.receiver.command("unmute"))
        self.assertEqual(await asyncio.wait_for(reader.readline(), 2), b"unmute\n")
        mute = asyncio.create_task(self.receiver.command("mute"))
        self.assertEqual(await asyncio.wait_for(reader.readline(), 2), b"mute\n")  # sent at once
        self.assertFalse(mute.done())  # it is muted, but not for long
        return reader, writer, unmute, mute

    async def test_a_mute_right_after_an_unmute(self):
        reader, writer, unmute, mute = await self.overlapping()
        writer.write(b"state unmuted\n")
        self.assertTrue((await unmute)["ok"])
        self.assertFalse(mute.done())
        writer.write(b"state muted\n")
        self.assertEqual(await mute, dict(ok=True, online=True, mode="muted"))
        self.assertTrue((await asyncio.wait_for(self.receiver.command("mute"), 1))["ok"])  # nothing is open any more

    async def test_a_mute_right_after_an_unmute_when_the_link_ends(self):
        reader, writer, unmute, mute = await self.overlapping()
        writer.write(b"state unmuted\n")
        writer.close()
        self.assertEqual((await mute)["error"], "offline")

    async def test_a_mute_right_after_an_unmute_without_an_answer(self):
        await self.atom("muted")
        self.receiver.command_timeout = .05
        self.assertEqual((await self.receiver.command("unmute"))["error"], "timeout")  # and it ends the link
        self.assertEqual((await self.receiver.command("mute"))["error"], "offline")

    async def test_a_mute_while_muted(self):
        await self.atom("muted")
        self.assertTrue((await asyncio.wait_for(self.receiver.command("mute"), 1))["ok"])

    async def test_a_late_mute_is_still_a_mute(self):
        self.receiver.command_timeout = 0.3
        reader, writer = await self.atom("muted")
        self.receiver.mode = "unmuted"
        self.assertEqual((await self.receiver.command("mute"))["error"], "timeout")
        self.assertIsNotNone(self.receiver.control)

    async def test_offline(self):
        self.assertEqual(await self.receiver.command("unmute"), dict(ok=False, error="offline", online=False, mode=None))
        self.assertEqual(await self.receiver.command("status"), dict(ok=True, online=False, mode=None))
        self.assertEqual((await self.receiver.command("rm -rf"))["error"], "unknown command")

    async def test_listening_does_not_replace_control(self):
        await self.atom("unmuted")
        await self.run_session()
        self.assertIsNotNone(self.receiver.control)
        self.assertEqual(self.receiver.mode, "unmuted")

    async def test_local_socket(self):
        reader, writer = await self.atom("muted")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "control.sock")
            local = await asyncio.start_unix_server(self.receiver.local, path)
            async with local:
                client_reader, client_writer = await asyncio.open_unix_connection(path)
                client_writer.write(b"unmute\n")
                await client_writer.drain()
                await self.answer(reader, writer, b"unmute\n", "unmuted")
                reply = json.loads(await asyncio.wait_for(client_reader.readline(), 2))
                client_writer.close()
        self.assertEqual(reply, dict(ok=True, online=True, mode="unmuted"))
        self.assertIn(dict(event="command", command="unmute", ok=True, error=None, mode="unmuted"), self.events)

    async def test_a_password_that_cannot_be_stored(self):
        self.receiver.login = SimpleNamespace(store=Mock(side_effect=sqlite3.OperationalError("disk is full")))
        reader, writer = asyncio.StreamReader(), Mock(drain=AsyncMock())
        reader.feed_data(b"password pbkdf2:1:2:3\n")
        await self.receiver.local(reader, writer)
        self.assertEqual(json.loads(writer.write.call_args.args[0]), {"ok": False, "error": "could not store it"})


class Stopping(unittest.IsolatedAsyncioTestCase):
    async def test_an_open_page_or_the_microphone_does_not_hold_up_a_stop(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "GROOVESIGNAL_PSK": "00" * 32, "GROOVESIGNAL_BIND": "127.0.0.1",
                "GROOVESIGNAL_CONTROL_SOCKET": os.path.join(folder, "s")}):
            receiver = Receiver()
            web = Api(Hub(), receiver, lambda **fields: None)
            ports = []
            real = asyncio.start_server

            async def start(*args, **options):
                server = await real(*args, **options)
                ports.append(server.sockets[0].getsockname()[1])
                return server
            with patch("asyncio.start_server", start), patch("backend.receiver.report"):
                running = asyncio.create_task(run_servers(receiver, 0, bytes(32), (web, "127.0.0.1", 0)))
                while len(ports) < 2:
                    await asyncio.sleep(0.01)
                reader, writer = await asyncio.open_connection("127.0.0.1", ports[1])
                writer.write(b"GET /api/events HTTP/1.1\r\nHost: x\r\n\r\n")
                await reader.readuntil(b"event: now")
                key = tls_context(False, bytes(32))
                _, sound = await asyncio.open_connection("127.0.0.1", ports[0], ssl=key, server_hostname="")
                sound.write(LISTENING + levels(0, SILENCE))
                answers, control = await asyncio.open_connection("127.0.0.1", ports[0], ssl=key, server_hostname="")
                control.write(b"GRCTL1\nstate unmuted\n")
                self.assertEqual(await asyncio.wait_for(answers.readline(), 2), b"ok\n")
                self.assertIsNotNone(receiver.active)
                running.cancel()
                done, _ = await asyncio.wait([running], timeout=3)
                for w in (writer, sound, control):
                    w.close()
                self.assertTrue(done, "still waiting for the page or the microphone")
