"""Finding a Tuneshine (backend/nearby.py) and what the settings page gets to see of it. The devices are made up and on this
computer; no other address is ever asked."""
import asyncio
import contextlib
import json
import os
import struct
import tempfile
import time
import unittest
from unittest import mock

from backend import nearby
from backend.display import is_tuneshine
from tests import test_settings

TOKEN = "secret-token-123"
STATE = json.dumps({"hardwareId": "aa:bb", "name": "Living Room", "zone": TOKEN,
                    "remoteMetadata": {"imageUrl": f"https://pictures.invalid/a.webp?token={TOKEN}"}}).encode()


def reply(body, status="200 OK", *headers):
    lines = "".join(f"{line}\r\n" for line in (headers or (f"Content-Length: {len(body)}",)))
    return f"HTTP/1.1 {status}\r\n{lines}\r\n".encode() + body


class Devices(unittest.IsolatedAsyncioTestCase):
    """A made-up network: what is not in self.devices does not answer. A device is what it says, or a coroutine that gets the
    writer."""
    async def asyncSetUp(self):
        self.devices, self.asked, self.requests, self.open, self.most = {}, [], {}, 0, 0
        self.ports, self.real = {}, asyncio.open_connection
        patch = mock.patch.object(asyncio, "open_connection", self.connect)
        patch.start()
        self.addCleanup(patch.stop)

    async def connect(self, host, port, **more):
        if host == "127.0.0.1":  # a test's own request
            return await self.real(host, port, **more)
        self.asked.append((host, port))
        self.open += 1
        self.most = max(self.most, self.open)
        try:
            if host not in self.devices:
                await asyncio.sleep(self.empty)
                raise OSError("no such device")
            return await self.real("127.0.0.1", await self.listen(host), **more)
        finally:
            self.open -= 1
    empty = 0

    async def listen(self, host):
        async def serve(reader, writer):
            with contextlib.suppress(ConnectionError):
                self.requests[host] = await reader.readuntil(b"\r\n\r\n")
                says = self.devices[host]
                if isinstance(says, bytes):
                    writer.write(says)
                else:
                    await says(writer)
                await reader.read()  # until the other side hangs up: a small web server often leaves it open
            writer.close()
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        self.addCleanup(server.close)
        return server.sockets[0].getsockname()[1]


class Search(Devices):
    async def search(self, *addresses):
        return await nearby.search(list(addresses), is_tuneshine)

    def test_which_addresses(self):
        around = nearby.networks("192.168.1.20", "10.1.2.3")
        self.assertEqual((len(around), around[0], around[253], around[254], around[-1]),
                         (508, "192.168.1.1", "192.168.1.254", "10.1.2.1", "10.1.2.254"))
        self.assertEqual(len(nearby.networks("192.168.1.20", "192.168.1.77", "172.16.0.9", "192.168.1.1")), 508)
        self.assertEqual(len(nearby.networks("192.168.1.2", "192.168.2.2", "192.168.3.2", "192.168.4.2")), 762)
        for other in (None, "", "0.0.0.0", "127.0.0.1", "8.8.8.8", "169.254.1.1", "100.64.0.1", "172.32.0.1", "raspberrypi.local",
                      "192.168.1.20:8080", "::1", "fd00::1", "192.168.1.300"):
            self.assertEqual(nearby.networks(other), [], other)

    def test_the_gateway(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "route")
            self.assertIsNone(nearby.gateway(path))
            for text, expected in (("", None), ("Iface\tDestination\tGateway\tFlags\n", None), ("x\nrubbish\n", None),
                                   ("Iface\tDestination\tGateway\tFlags\neth0\t000012AC\t00000000\t0001\n"
                                    f"eth0\t00000000\t{struct.unpack('=I', bytes((172, 18, 0, 1)))[0]:08X}\t0003\n", "172.18.0.1")):
                with open(path, "w") as file:
                    file.write(text)
                self.assertEqual(nearby.gateway(path), expected)

    async def test_what_a_device_may_answer(self):
        chunks = b"10\r\n" + STATE[:16] + b"\r\n" + f"{len(STATE) - 16:x};x=y\r\n".encode() + STATE[16:] + b"\r\n0\r\n\r\n"

        async def then_hangs_up(writer):
            writer.write(b"HTTP/1.0 200 OK\r\n\r\n" + STATE)
            await writer.drain()
            writer.close()
        self.devices = {"192.168.1.5": reply(STATE), "192.168.1.6": reply(chunks, "200 OK", "Transfer-Encoding: Chunked"),
                        "192.168.1.7": then_hangs_up, "192.168.1.8": reply(b'{"localMetadata": null}')}
        found = await self.search("192.168.1.4", *self.devices)
        self.assertEqual(found, [{"address": f"http://192.168.1.{n}", "name": "Living Room" if n < 8 else ""} for n in (5, 6, 7, 8)])
        self.assertTrue(self.requests["192.168.1.5"].startswith(b"GET /state HTTP/1.1\r\nHost: 192.168.1.5\r\n"))
        self.assertEqual({port for _, port in self.asked}, {80})

    async def test_what_is_no_tuneshine(self):
        where = "192.168.1.99"
        self.devices[where] = reply(STATE)  # only reached by following the redirect
        others = [reply(b"<html>"), reply(b'{"name": "a printer"}'), reply(b'["hardwareId"]'), reply(b"[" * 60000), reply(b"\xff\xfe"), b"", b"SSH-2.0\r\n",
                  b"\r\n\r\n", reply(STATE, "302 Found", f"Location: http://{where}/state", f"Content-Length: {len(STATE)}"),
                  reply(STATE, "401 Unauthorized"), reply(STATE, "200 OK", "Content-Length: -1"), reply(STATE, "200 OK", "Content-Length: x"),
                  reply(b"zz\r\n", "200 OK", "Transfer-Encoding: chunked"), reply(b"-5\r\n", "200 OK", "Transfer-Encoding: chunked")]
        self.devices |= {f"192.168.1.{n}": says for n, says in enumerate(others, 1)}
        self.assertEqual(await self.search(*[f"192.168.1.{n}" for n in range(1, len(others) + 1)]), [])
        self.assertNotIn((where, 80), self.asked)

    async def test_a_huge_answer(self):
        sent = {}

        def endless(name, *start):
            async def talk(writer):
                writer.write(b"".join(start))
                sent[name] = 0
                while True:
                    writer.write(b"8000\r\n" * (name == "chunks") + b" " * 0x8000 + b"\r\n" * (name == "chunks"))
                    sent[name] += 0x8000
                    await writer.drain()
            return talk
        big = b'{"hardwareId": "' + b"x" * nearby.MOST + b'"}'
        head = b"HTTP/1.1 200 OK\r\n"
        self.devices = {"192.168.1.1": reply(big), "192.168.1.2": endless("body", head, b"\r\n"), "192.168.1.3": endless("head", head),
                        "192.168.1.4": endless("chunks", head, b"Transfer-Encoding: chunked\r\n\r\n")}
        started = time.monotonic()
        self.assertEqual(await self.search(*self.devices), [])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(set(sent), {"body", "head", "chunks"})
        self.assertLess(max(sent.values()), 20 << 20)  # the system's own buffers take some

    async def test_silent_and_slow_devices_get_their_second(self):
        async def silent(writer):
            pass

        async def slow(writer):
            for byte in reply(STATE):
                writer.write(bytes([byte]))
                await writer.drain()
                await asyncio.sleep(.1)
        self.devices = {"192.168.1.1": silent, "192.168.1.2": slow, "192.168.1.3": reply(STATE)}
        started = time.monotonic()
        with mock.patch.object(nearby, "EACH", .4), mock.patch.object(nearby, "AT_ONCE", 1):
            found = await self.search(*self.devices)
        self.assertEqual([each["address"] for each in found], ["http://192.168.1.3"])
        self.assertTrue(.8 <= time.monotonic() - started < 5)

    async def test_the_limits_of_a_search(self):
        self.empty = .02
        everything = nearby.networks("192.168.1.20")
        await self.search(*everything)
        self.assertEqual((sorted(self.asked), self.most), (sorted((each, 80) for each in everything), 16))
        self.empty, self.asked = 5, []
        self.devices = {"192.168.1.1": reply(STATE)}
        started = time.monotonic()
        with mock.patch.object(nearby, "WHOLE", .5):
            found = await self.search(*everything)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((len(found), len(self.asked), self.open), (1, 17, 0))  # what was found before stays

    def test_a_name_is_only_a_name(self):
        self.assertEqual(nearby.name({"name": "Zoë's Tuneshine (2)"}), "Zoë's Tuneshine (2)")
        for wrong in (None, 5, ["x"], "", "x" * 41, "https://pictures.invalid/a", f"a?token={TOKEN}", "a\nb", "a\n", "<b>x</b>", "a\0"):
            self.assertEqual(nearby.name({"name": wrong}), "", wrong)
        self.assertEqual(nearby.name({}), "")


class Page(Devices):
    PASSWORD, act, request, sign_in, start = (getattr(test_settings.Page, name) for name in ("PASSWORD", "act", "request", "sign_in", "start"))

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await test_settings.Page.asyncSetUp(self)

    async def find(self, **more):
        return await self.act("find-tuneshine", **more)

    async def test_who_may_ask(self):
        self.assertEqual((await self.find())[0], 401)
        await self.sign_in()
        for origin in ("http://evil.invalid", False):
            self.assertEqual((await self.find(origin=origin))[0], 403)
        self.assertEqual((await self.request("GET", "/page/settings/find-tuneshine"))[0], 405)
        self.assertEqual((await self.request("POST", "/api/settings/find-tuneshine", {}))[0], 403)  # not for other programs
        self.assertEqual(self.asked, [])

    async def test_found(self):
        await self.sign_in()
        self.devices["192.168.1.50"] = reply(STATE)
        status, answer = await self.find()
        self.assertEqual((status, answer), (200, {"found": [{"address": "http://192.168.1.50", "name": "Living Room"}]}))
        self.assertEqual({host.rpartition(".")[0] for host, _ in self.asked}, {"192.168.1"})  # the address the page was opened with
        self.assertEqual(self.settings.stored, {})  # the user saves it
        self.assertEqual(self.events[-1] | {"client": ""}, {"event": "api_command", "command": "settings find-tuneshine", "client": "", "ok": True})
        self.assertNotIn(TOKEN, json.dumps([answer, self.events, (await self.request("GET", "/page/settings"))[1]]))

    async def test_where_it_looks(self):
        await self.sign_in()

        async def looked(microphone=None, host="192.168.1.20:8080", **env):
            self.asked.clear()
            self.receiver.microphone_address, self.api.settings.rested = microphone, 0
            with mock.patch.dict(os.environ, env), mock.patch.object(nearby, "gateway", lambda: "172.18.0.1"):
                self.assertEqual(await self.find(host=host), (200, {"found": []}))
            return sorted({each.rpartition(".")[0] for each, _ in self.asked})
        self.assertEqual(await looked("192.168.2.9"), ["192.168.1", "192.168.2"])
        self.assertEqual(await looked("172.18.0.1"), ["192.168.1"])  # that is Docker
        self.assertEqual(await looked("192.168.1.9", GROOVESIGNAL_HOST_BIND="10.0.0.5", GROOVESIGNAL_BIND="0.0.0.0"), ["10.0.0", "192.168.1"])
        self.assertEqual(await looked("192.168.2.9", "music.home.example"), ["192.168.2"])
        self.assertEqual(await looked("8.8.8.8", "203.0.113.5:8080", GROOVESIGNAL_BIND="0.0.0.0"), [])

    async def test_one_at_a_time_and_not_again_and_again(self):
        await self.sign_in()
        self.empty = .05  # the search takes about a second
        first = asyncio.create_task(self.find())
        while not self.asked:
            await asyncio.sleep(.01)
        self.assertEqual((await self.find())[0], 429)
        self.assertEqual((await self.act("change", {"hold": 60}))[0], 200)  # the rest of the page goes on
        self.assertFalse(first.done())
        self.assertEqual((await first)[0], 200)
        self.assertEqual((await self.find())[0], 429)
        self.assertEqual(len(self.asked), 254)
        self.api.settings.rested -= 10
        self.assertEqual((await self.find())[0], 200)


if __name__ == "__main__":
    unittest.main()
