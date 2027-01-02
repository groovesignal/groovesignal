"""Installing the firmware from docs/setup/index.html, and the files for it (scripts/firmware_files.py).
The page and esptool.js run as they are in a hidden Chrome, on a made-up microphone: a chip that is in this file, down to its
flash. Without Chrome those tests are skipped. They use the real firmware if it was built, and otherwise files of its size.
No test opens a real port."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import random
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
import zlib

from scripts import firmware_files
from tests.test_usbsetup import KEY, line

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/setup"
CHROME = next(filter(None, map(shutil.which, ("google-chrome", "chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))), None)
SECTOR = 0x1000
KEPT = range(0x9000, 0xe000)  # nvs: the setup and the mute
WROTE = {"bootloader.bin": (0x0, 0x4000), "partitions.bin": (0x8000, 0x9000), "boot_app0.bin": (0xe000, 0x10000)}


def built():
    try:
        return {name: path.read_bytes() for name, path in firmware_files.FILES.items()}
    except FileNotFoundError:
        dice = random.Random(1)
        return {name: dice.randbytes(size // 2) + bytes(size // 2) for name, size in
                (("bootloader.bin", 15104), ("partitions.bin", 3072), ("boot_app0.bin", 8192), ("firmware.bin", 1152784))}


class Chip:
    """An ESP32-S3 on USB as esptool.js sees it: its loader (ROM), then the helper it is given (stub), and a flash that must be
    erased before it can be written. Erasing goes by esp-flasher-stub 1.5.0: from the sector a file begins in to the end of
    the one it ends in. Running the firmware, it answers the lines of docs/protocol.md."""
    def __init__(self, **odd):
        self.odd = {"chip": 9, "secure": False, "deaf": False, "damage": None, "stuck": False, "lost": None, "state": "none", **odd}
        self.flash = bytearray(b"\x5a" * 0x800000)  # something was on it
        self.before = bytes(self.flash)
        self.erased, self.commands, self.lines = set(), [], []
        self.running, self.stub, self.download = "app", False, False
        self.signals = {"dataTerminalReady": False, "requestToSend": False}
        self.input = b""

    def signal(self, change):
        reset = self.signals["requestToSend"]
        self.signals.update(change)
        if self.signals["dataTerminalReady"] and not reset:
            self.download = True
        if reset and not self.signals["requestToSend"]:
            self.running = "nothing" if self.odd["deaf"] or self.odd["stuck"] and not self.download else "loader" if self.download else "app"
            self.stub = self.download = False
            self.input = b""

    def write(self, data):
        self.input += data
        out = b""
        if self.running == "app":
            *whole, self.input = self.input.split(b"\n")
            for each in filter(None, (one.decode(errors="replace").strip() for one in whole)):
                self.lines.append(each)
                if each == "setup?":
                    out += f"setup {self.odd['state']}\n".encode()
                elif each.startswith("setup "):
                    self.odd["state"] = "stored wifi=on receiver=192.168.1.20 port=8765 name=Home"
                    out += b"setup ok\n"
        elif self.running == "loader":
            while self.input.count(b"\xc0") >= 2:
                packet, self.input = self.input.split(b"\xc0", 2)[1:]
                if packet:
                    out += self.command(packet.replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb"))
        return out

    @staticmethod
    def packet(data):
        return b"\xc0" + data.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"

    def command(self, packet):
        _, op, size, checksum = struct.unpack_from("<BBHI", packet)
        data, value, answer, after = packet[8:], 0 if self.stub else 1, b"", b""
        assert len(data) == size
        self.commands.append(op)
        if self.odd["lost"] == op and self.stub:
            self.running = "nothing"
            return b""
        numbers = struct.unpack_from(f"<{min(len(data) // 4, 5)}I", data)
        if op == 0x08:  # hello, answered eight times
            return 8 * self.packet(struct.pack("<BBHI", 1, op, 2, value) + bytes(2))
        if op == 0x14:
            answer = struct.pack("<IB7sII", 4 if self.odd["secure"] else 0, 0, bytes(7), self.odd["chip"], 0)
        elif op == 0x0a:
            value = 0
        elif op == 0x06:
            self.stub, after = True, self.packet(b"OHAI")
        elif op == 0x10:
            assert self.stub, "the chip's own loader erases in steps of 16 KB"
            self.size, _, _, self.at = numbers[:4]
            self.stream = b""
        elif op == 0x11:
            assert numbers[0] == len(data) - 16
            assert self.checksum(data[16:]) == checksum
            self.stream += data[16:]
        elif op == 0x12:
            self.store(self.at, zlib.decompress(self.stream), self.size)
        elif op == 0x13:
            answer = hashlib.md5(self.flash[numbers[0]:numbers[0] + numbers[1]]).digest()
        elif op not in (0x05, 0x07, 0x09, 0x0d):
            raise AssertionError(f"command {op:#x}")
        return self.packet(struct.pack("<BBHI", 1, op, len(answer) + 2, value) + answer + bytes(2)) + after

    @staticmethod
    def checksum(data):
        out = 0xef
        for each in data:
            out ^= each
        return out

    def store(self, at, data, size):
        assert len(data) == size
        sectors = range(at // SECTOR, -(-(at + size) // SECTOR))
        self.erased.update(sectors)
        self.flash[sectors.start * SECTOR:sectors.stop * SECTOR] = b"\xff" * len(sectors) * SECTOR
        self.flash[at:at + size] = data
        if self.odd["damage"] == at:
            self.flash[at + 5] ^= 1


# Stands in for navigator.serial: hands everything to the chip above, and presses the buttons of the page.
SHIM = """
const post = (path, body) => fetch(path, { method: "POST", body }).then(answer => answer.arrayBuffer());
class Port {
  getInfo() { return { usbVendorId: 0x303a, usbProductId: 0x1001 }; }
  async open() {
    if (this.readable) throw new DOMException("already open", "InvalidStateError");
    if (window.busy) throw new DOMException("Failed to open serial port.", "NetworkError");
    this.readable = new ReadableStream({ start: control => { this.control = control; } });
    this.writable = new WritableStream({ write: async data => {
      const answer = new Uint8Array(await post("/usb", data));
      if (answer.length) try { this.control.enqueue(answer); } catch { /* closed */ }
    } });
  }
  async close() {
    if (this.readable.locked || this.writable.locked) throw new TypeError("locked");
    this.readable = this.writable = null;
  }
  async setSignals(signals) { await post("/signals", JSON.stringify(signals)); }
}
const port = new Port();
Object.defineProperty(navigator, "serial", { value: { requestPort: async () => port, getPorts: async () => window.second ? [port, new Port()] : [port] } });
const text = id => document.getElementById(id).textContent;
const until = async test => { while (!test()) await new Promise(done => setTimeout(done, 20)); };
const ready = () => until(() => text("install") != "Install" || text("installed"));
const press = button => new Promise(done => {  // until it can be pressed again
  new MutationObserver(() => button.disabled || done()).observe(button, { attributeFilter: ["disabled"] });
  button.click();
});
const pressForget = async (sure = true) => { window.confirm = () => sure; await press(document.getElementById("forget")); };
const pressInstall = async () => { await ready(); await press(document.getElementById("install")); };
addEventListener("load", async () => {
  try { await steps(); } catch (error) { await post("/failed", String(error)); }
  await post("/done", JSON.stringify({ installed: text("installed"), said: text("said"), forgotten: text("forgotten"), notForgotten: document.getElementById("forgotten").classList.contains("bad"), button: text("install"),
    shown: !document.getElementById("installer").hidden, bad: document.getElementById("installed").classList.contains("bad"),
    loaded: performance.getEntriesByType("resource").map(each => each.name) }));
});
"""
FILL = f"""
  const values = {{ name: "Home", password: "wi-fi secret", receiver: "192.168.1.20", key: "{KEY}" }};
  for (const [id, value] of Object.entries(values)) document.getElementById(id).value = value;
  await press(document.querySelector("form .go"));
"""


@unittest.skipIf(CHROME is None, "needs Chrome")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = built()

    def open(self, chip, steps="await pressInstall();", files=None, manifest=True):
        """What the page shows after these steps."""
        files = self.files if files is None else files
        sums = {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}
        served = {"/" + each: (PAGE / each).read_bytes() for each in ("index.html", "esptool.js")}
        served["/index.html"] = served["/index.html"].replace(b"<script>", b'<script src="shim.js"></script><script>', 1)
        served["/shim.js"] = f"{SHIM} async function steps() {{ {steps} }}".encode()
        served |= {f"/firmware/{name}": data for name, data in files.items()}
        if manifest:
            served["/firmware/manifest.json"] = json.dumps({"version": "1.2.3", "sha256": sums}).encode()
        done, failed = queue.Queue(), []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def answer(self, data, code=200):
                kind = {"html": "text/html", "js": "text/javascript"}.get(self.path.rpartition(".")[2], "application/octet-stream")
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                data = served.get(self.path)
                self.answer(data or b"", 200 if data else 404)

            def do_POST(self):
                data, answer = self.rfile.read(int(self.headers["Content-Length"])), b""
                try:
                    if self.path == "/usb":
                        answer = chip.write(data)
                    elif self.path == "/signals":
                        chip.signal(json.loads(data))
                    elif self.path == "/failed":
                        failed.append(data.decode())
                except Exception as error:
                    failed.append(repr(error))
                self.answer(answer)
                if self.path == "/done":
                    done.put(json.loads(data))

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            address = f"http://127.0.0.1:{server.server_port}"
            browser = subprocess.Popen([CHROME, "--headless", f"--user-data-dir={profile}", "--no-first-run", "--disable-gpu",
                                        "--disable-background-networking", "--disable-component-update", "--disable-sync",
                                        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", f"{address}/index.html"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                shown = done.get(timeout=60)
            finally:
                browser.terminate()
                browser.wait()
                server.shutdown()
        self.assertEqual(failed, [])
        self.assertTrue(all(each.startswith(address) for each in shown["loaded"]), shown["loaded"])
        return shown

    def assert_kept(self, chip):
        self.assertEqual(chip.flash[KEPT.start:KEPT.stop], chip.before[KEPT.start:KEPT.stop])
        self.assertFalse({each * SECTOR for each in chip.erased} & set(KEPT))

    def test_a_new_microphone(self):
        chip = Chip()
        shown = self.open(chip, "await pressInstall(); " + FILL)
        self.assertEqual(shown["button"], "Install version 1.2.3")
        self.assertEqual(shown["installed"], "Installed and checked. Now do step 2.")
        self.assertIn("Done. The microphone is on your Wi-Fi.", shown["said"])
        self.assertIn(line(), chip.lines)
        wrote = {**WROTE, "firmware.bin": (0x10000, 0x10000 + -(-len(self.files["firmware.bin"]) // SECTOR) * SECTOR)}
        for name, (start, _) in wrote.items():
            self.assertEqual(chip.flash[start:start + len(self.files[name])], self.files[name])
        # Exactly these sectors and nothing else, so what the microphone keeps from 0x9000 to 0xdfff is as it was.
        self.assertEqual(chip.erased, {each for start, end in wrote.values() for each in range(start // SECTOR, end // SECTOR)})
        for start, end in zip([end for _, end in wrote.values()], [start for start, _ in list(wrote.values())[1:]] + [len(chip.flash)]):
            self.assertEqual(chip.flash[start:end], chip.before[start:end])
        self.assert_kept(chip)
        self.assertNotIn(0xd0, chip.commands)  # erase everything

    def test_an_update(self):
        chip = Chip(state="stored wifi=off receiver=192.168.1.20 port=8765 name=Home")
        self.assertIn("It's still set up, so you're done.", self.open(chip)["installed"])
        self.assert_kept(chip)

    def test_a_microphone_that_does_not_start_by_itself(self):
        self.assertIn("Now press the button on its side once.", self.open(Chip(stuck=True))["installed"])

    def test_what_can_go_wrong(self):
        for chip, said in ((Chip(deaf=True), "The microphone isn't ready. Hold the button on its side"),
                           (Chip(chip=5), "This isn't the right microphone. Nothing was changed."),
                           (Chip(secure=True), "This isn't the right microphone. Nothing was changed.")):
            with self.subTest(chip.odd):
                shown = self.open(chip)
                self.assertTrue(shown["installed"].startswith(said) and shown["bad"], shown)
                self.assertEqual(chip.flash, chip.before)
        for chip, said in ((Chip(damage=0x8000), "The firmware got damaged on the way, so"),
                           (Chip(damage=0x10000), "The firmware got damaged on the way, so"),
                           (Chip(lost=0x12), "The installation stopped halfway, so")):
            with self.subTest(chip.odd):
                shown = self.open(chip)
                self.assertTrue(shown["installed"].startswith(said) and shown["bad"], shown)
                self.assert_kept(chip)

    def test_remove_my_details(self):
        chip = Chip()
        shown = self.open(chip, "await pressForget();", files={}, manifest=False)  # also where there is nothing to install
        self.assertEqual((shown["forgotten"], shown["notForgotten"]), ("Done. Your details are gone from the microphone.", False))
        for start, end in ((0x9000, 0xe000), (0x7f0000, 0x800000)):
            self.assertEqual(chip.flash[start:end], b"\xff" * (end - start))
        for start, end in ((0, 0x9000), (0xe000, 0x7f0000)):  # GrooveSignal stays on it
            self.assertEqual(chip.flash[start:end], chip.before[start:end])
        chip = Chip()
        self.assertEqual(self.open(chip, "await pressForget(false);")["forgotten"], "Nothing was removed.")
        self.assertEqual((chip.commands, chip.flash), ([], chip.before))

    def test_details_that_stay_are_never_called_gone(self):
        for chip, said in ((Chip(deaf=True), "The microphone isn't ready. Hold the button on its side"), (Chip(chip=5), "This isn't the right microphone. Nothing was changed."),
                           (Chip(damage=0x9000), "Your details may still be on it. Hold the button on its side"), (Chip(damage=0x7f0000), "Your details may still be on it."),
                           (Chip(lost=0x12), "Your details may still be on it.")):
            with self.subTest(chip.odd):
                shown = self.open(chip, "await pressForget();")
                self.assertTrue(shown["forgotten"].startswith(said) and shown["notForgotten"], shown)

    def test_a_busy_port(self):
        said = "Can't connect to the microphone. Close other tabs and programs that use it, and try again."
        for system, more in (("Macintosh", ""), ("X11; Linux x86_64", " On Linux, you may need permission for USB first. See Problems.")):
            agent = f"Object.defineProperty(navigator, 'userAgent', {{ value: '{system}' }}); window.busy = true;"
            self.assertEqual(self.open(Chip(), agent + "await pressInstall();")["installed"], said + more)
            self.assertEqual(self.open(Chip(), agent + "await ready(); await press(document.getElementById('check'));")["said"], said + more)

    def test_files_that_do_not_belong_to_the_version(self):
        for files in ({**self.files, "firmware.bin": self.files["firmware.bin"][:-1]}, {**self.files, "partitions.bin": bytes(8192)},
                      {name: data for name, data in self.files.items() if name != "boot_app0.bin"}):
            chip = Chip()
            self.assertIn("The firmware didn't load. Nothing was installed.", self.open(chip, files=files)["installed"])
            self.assertEqual((chip.commands, chip.flash), ([], chip.before))

    def test_without_firmware(self):
        chip = Chip()
        shown = self.open(chip, "await ready();" + FILL, files={}, manifest=False)
        self.assertFalse(shown["shown"])
        self.assertIn("There's nothing to install here. Reload the page", shown["installed"])
        self.assertIn("Done.", shown["said"])

    def test_two_microphones(self):
        """The answer could come from the other one, so the page doesn't say that it worked."""
        shown = self.open(Chip(), "await ready(); window.second = true;" + FILL)
        self.assertIn("can't tell if it worked", shown["said"])
        self.assertNotIn("Done", shown["said"])

    def test_nothing_is_written_while_two_are_connected(self):
        for press, said in (("pressInstall", "installed"), ("pressForget", "forgotten")):
            chip = Chip()
            shown = self.open(chip, f"await ready(); window.second = true; await {press}();")
            self.assertIn("More than one microphone or board is connected. Nothing was changed.", shown[said])
            self.assertEqual((chip.commands, chip.flash), ([], chip.before))

    def test_the_password_stays_away_from_another_device(self):
        chip = Chip(state="done in 3 ms")
        shown = self.open(chip, "await ready();" + FILL)
        self.assertIn("doesn't answer", shown["said"])
        self.assertEqual(set(chip.lines), {"setup?"})

    def test_look_at_the_password(self):
        shown = self.open(Chip(), """await ready(); const kinds = [], see = document.getElementById("see");
          for (let i = 0; i < 2; i++) { see.click(); kinds.push(document.getElementById("password").type, see.textContent); }
          document.getElementById("said").textContent = kinds.join(" ");""")
        self.assertEqual(shown["said"], "text Hide password Show")

    def test_opened_as_a_file(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            page = subprocess.run([CHROME, "--headless", f"--user-data-dir={profile}", "--no-first-run", "--disable-gpu", "--disable-sync",
                                   "--disable-background-networking", "--disable-component-update", "--host-resolver-rules=MAP * ~NOTFOUND",
                                   "--virtual-time-budget=3000", "--dump-dom", (PAGE / "index.html").as_uri()],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
        self.assertIn('<div id="installer" hidden="">', page)
        self.assertRegex(page, r'id="installed"[^>]*>There\'s nothing to install here')
        self.assertRegex(page, r'<button class="go">Send')  # and not greyed out


class Files(unittest.TestCase):
    def test_every_file_stays_in_its_room(self):
        """The page, the partition table and the sizes agree, also when a file's last sector is erased whole."""
        page = (PAGE / "index.html").read_text()
        places = {name: (int(start, 16), int(end, 16)) for name, start, end in re.findall(r'"(\w+\.bin)": \[(\w+), (\w+)\]', page)}
        files = built()
        self.assertEqual(set(places), set(files))
        for name, (start, end) in places.items():
            self.assertEqual((start % SECTOR, end % SECTOR), (0, 0))
            self.assertLessEqual(start + len(files[name]), end)
            self.assertFalse(set(range(start, end)) & set(KEPT))
        self.assertIn("eraseAll: false, compress: true", page)

    @unittest.skipUnless(firmware_files.FILES["partitions.bin"].exists(), "needs the firmware, built")
    def test_the_microphone_keeps_its_things_where_we_think(self):
        table = firmware_files.FILES["partitions.bin"].read_bytes()
        entries = {name.rstrip(b"\0").decode(): (start, start + size) for magic, _, start, size, name in
                   (struct.unpack_from("<HHII16s", table, at) for at in range(0, len(table), 32)) if magic == 0x50aa}
        self.assertEqual([entries[each] for each in ("nvs", "otadata", "app0", "coredump")],
                         [(0x9000, 0xe000), (0xe000, 0x10000), (0x10000, 0x340000), (0x7f0000, 0x800000)])

    @unittest.skipUnless((firmware_files.BUILD / "firmware.elf").exists(), "needs the firmware, built")
    def test_the_built_in_values_are_found(self):
        self.assertEqual(firmware_files.compiled_values((firmware_files.BUILD / "firmware.elf").read_bytes())[162:164], struct.pack("<H", 8765))

    @staticmethod
    def elf(values, name=b"_ZN12_GLOBAL__N_1L8compiledE"):
        """The least that has a symbol: names, one symbol, and what it stands for."""
        names, symbol = b"\0" + name + b"\0", struct.pack("<IIIBBH", 1, 0x3c000010, len(values), 1, 0, 3)
        sections = [(0, 1, 0, 0, 52, len(names)), (0, 2, 0, 0, 52 + len(names), 16, 0), (0, 3, 0, 0, 0, 0), (0, 1, 0, 0x3c000010, 68 + len(names), len(values))]
        head = bytearray(52)
        struct.pack_into("<I", head, 32, 68 + len(names) + len(values))
        struct.pack_into("<HH", head, 46, 40, len(sections))
        return bytes(head) + names + symbol + values + b"".join(struct.pack("<10I", *each, *[0] * (10 - len(each))) for each in sections)

    def test_the_source_of_exactly_this_version_is_named(self):
        said = firmware_files.source("1.2.3", {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "somebody/GrooveSignal",
                                               "GITHUB_REF_NAME": "v1.2.3", "GITHUB_SHA": "abc123"})
        for each in ("https://github.com/somebody/GrooveSignal/tree/v1.2.3\n", "https://github.com/somebody/GrooveSignal/tree/abc123\n", "GPL-3.0"):
            self.assertIn(each, said)
        self.assertIn("not for passing on", firmware_files.source("1.2.3", {}))

    def test_nobodys_values_or_folders_get_out(self):
        blank = bytes(162) + struct.pack("<H", 8765) + bytes(66)
        clean = {"firmware.bin": b"\0/home/runner/.platformio/x.c\0/builds/abc/idf\0"}
        firmware_files.check(clean, self.elf(blank))
        for at in (0, 33, 98, 164, 229):
            with self.assertRaisesRegex(SystemExit, "has a Wi-Fi, a receiver or a key in it"):
                firmware_files.check(clean, self.elf(blank[:at] + b"x" + blank[at + 1:]), local=True)
        for elf in (self.elf(blank, b"another"), self.elf(blank + b"\0")):
            with self.assertRaisesRegex(SystemExit, "Cannot find the built-in values"):
                firmware_files.check(clean, elf)
        for path in (b"/Users/somebody/x.c", b"/home/somebody/x.c", b"C:\\Users\\somebody\\x.c"):
            with self.assertRaisesRegex(SystemExit, "firmware.bin has the home folder"):
                firmware_files.check({"firmware.bin": path}, self.elf(blank))
            firmware_files.check({"firmware.bin": path}, self.elf(blank), local=True)


if __name__ == "__main__":
    unittest.main()
