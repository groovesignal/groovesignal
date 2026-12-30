"""Setting up: pairing (scripts/configure.py), compose.yaml, and the receiver with a wrong .env."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import configure

ROOT = Path(__file__).resolve().parents[1]
KEY = "ab" * 32


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.env, self.header = self.root / ".env", self.root / "firmware/include/local_config.h"
        self.header.parent.mkdir(parents=True)
        shutil.copy(ROOT / ".env.example", self.root)


class Configure(Folder):
    def run_it(self, *answers, password="wi-fi secret", usb=None, address=None, own="192.168.1.20"):
        out, umask = io.StringIO(), os.umask(0o022)
        try:
            with mock.patch.multiple(configure, root=self.root, env=self.env, header=self.header, own_address=lambda: own), \
                    mock.patch("builtins.input", side_effect=answers), contextlib.redirect_stdout(out), \
                    mock.patch("getpass.getpass", return_value=password) as asked:
                configure.main(usb, address)
        finally:
            os.umask(umask)
        self.passwords_asked = asked.call_count
        return out.getvalue()

    def values(self):
        return dict(line.split("=", 1) for line in self.env.read_text().splitlines() if line and line[0] != "#")

    def test_a_new_pair(self):
        said = self.run_it("Home")
        values, header = self.values(), self.header.read_text()
        self.assertEqual((values["GROOVESIGNAL_BIND"], values["GROOVESIGNAL_WEB"]), ("", "0.0.0.0:8080"))
        self.assertIn(f'#define GROOVE_PSK "{values["GROOVESIGNAL_PSK"]}"', header)
        self.assertIn('#define GROOVE_RECEIVER ""', header)
        self.assertIn("finds the receiver by itself", said)
        for secret in (values["GROOVESIGNAL_PSK"], "wi-fi secret"):
            self.assertNotIn(secret, said)
        self.assertEqual({path.stat().st_mode & 0o777 for path in (self.env, self.header)}, {0o600})

    def test_what_was_typed_into_the_copied_example_stays(self):
        text = (self.root / ".env.example").read_text().replace("PORT=8765", "PORT=9000")
        self.env.write_text(text + "GROOVESIGNAL_PASSWORD='correct horse'\nGROOVESIGNAL_MODE=songs\n")
        self.run_it("Home")
        values = self.values()
        self.assertEqual([values["GROOVESIGNAL_" + name] for name in ("PASSWORD", "MODE", "PORT")], ["'correct horse'", "songs", "9000"])
        self.assertIn("#define GROOVE_PORT 9000", self.header.read_text())
        self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)

    def test_an_address_for_a_microphone_on_another_network(self):
        for wrong, said in (("raspberrypi.local", "does not work here"), ("127.0.0.1", "cannot reach"), ("0.0.0.0", "cannot reach"),
                            ("192.168.1.300", "no address")):
            with self.assertRaisesRegex(SystemExit, said):
                self.run_it(address=wrong)
        self.assertFalse(self.env.exists())
        said = self.run_it("Home", address="192.168.1.20")
        self.assertIn('#define GROOVE_RECEIVER "192.168.1.20"', self.header.read_text())
        self.assertEqual(self.values()["GROOVESIGNAL_BIND"], "")  # the receiver still answers everywhere
        self.assertNotIn("by itself", said)

    def test_the_address_in_env_counts_when_there_is_one(self):
        self.env.write_text("GROOVESIGNAL_BIND='192.168.1.30'\nGROOVESIGNAL_WEB=0.0.0.0:8080\n")
        said = self.run_it("Home")
        self.assertIn('#define GROOVE_RECEIVER "192.168.1.30"', self.header.read_text())
        self.assertIn("open http://192.168.1.30:8080/watch", said)

    def test_where_the_pages_are(self):
        def end(web, own):
            for path in (self.env, self.header):
                path.unlink(missing_ok=True)
            self.env.write_text(f"GROOVESIGNAL_WEB={web}\n")
            return self.run_it("Home", own=own)
        said = end("0.0.0.0:8080", "192.168.1.20")
        self.assertIn("If the receiver runs on this computer, open http://192.168.1.20:8080/watch\nOtherwise run \"hostname -I\"", said)
        said = end("8082", None)
        self.assertIn("\nRun \"hostname -I\" on the receiver. Its first number is the address: http://<address>:8082/watch", said)
        self.assertNotIn("/watch", end("", "192.168.1.20"))

    def test_a_wifi_without_a_password(self):
        said = self.run_it("Cafe", password="")
        self.assertIn('#define GROOVE_WIFI_PASSWORD ""', self.header.read_text())
        self.assertIn("a few minutes", said)
        for good in ("", "8 letter", "p" * 63, "0F" * 32, "pässwö"):  # the last one has 8 bytes
            self.assertEqual(configure.wifi_password(good), good)
        for wrong in ("7 chars", "p" * 64, "p" * 65):
            with self.assertRaisesRegex(ValueError, "8 to 63"):
                configure.wifi_password(wrong)

    def test_a_pair_is_never_replaced(self):
        for path, text in ((self.env, f"GROOVESIGNAL_PSK={KEY}\n"), (self.header, "")):
            path.write_text(text)
            with self.assertRaisesRegex(SystemExit, "already paired"):
                self.run_it()
            self.assertEqual(path.read_text(), text)
            path.unlink()

    def test_stopped_halfway(self):
        with self.assertRaisesRegex(SystemExit, "Nothing was written"):
            self.run_it(KeyboardInterrupt)
        self.assertFalse(self.env.exists() or self.header.exists())


def compose(*args):
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, timeout=60,
                          env={k: v for k, v in os.environ.items() if not k.startswith("GROOVESIGNAL_")})


@unittest.skipIf(not shutil.which("docker") or compose("version").returncode, "needs docker compose; Docker itself need not run")
class Compose(Folder):
    """What compose.yaml makes of an .env."""
    def run_it(self, **values):
        shutil.copy(ROOT / "compose.yaml", self.root)
        values = {"BIND": "192.168.1.20", "PSK": KEY, "WEB": "0.0.0.0:8080"} | values
        self.env.write_text("".join(f"GROOVESIGNAL_{name}={value}\n" for name, value in values.items()))
        done = compose("--project-directory", str(self.root), "-f", str(self.root / "compose.yaml"), "config", "--format", "json")
        return json.loads(done.stdout)["services"]["groovesignal"] if done.returncode == 0 else done.stderr

    def ports(self, **values):
        return [f'{port.get("host_ip", "")}:{port.get("published", "")}:{port["target"]}' for port in self.run_it(**values)["ports"]]

    def test_the_ports(self):
        self.assertEqual(self.ports(), ["192.168.1.20:8765:8765", "0.0.0.0:8080:8080"])
        self.assertEqual(self.ports(PORT="9000", WEB="8082"), ["192.168.1.20:9000:8765", ":8082:8080"])
        self.assertEqual(self.ports(BIND=""), ["0.0.0.0:8765:8765", "0.0.0.0:8080:8080"])  # every address of the machine

    def test_the_receiver_knows_the_address_outside(self):
        self.assertEqual([self.run_it(BIND=bind)["environment"]["GROOVESIGNAL_HOST_BIND"] for bind in ("192.168.1.20", "")],
                         ["192.168.1.20", ""])

    def test_inside_the_container_the_addresses_are_fixed(self):
        inside = self.run_it(PORT="9000", WEB="127.0.0.1:8082", MODE="songs")["environment"]
        self.assertEqual([inside["GROOVESIGNAL_" + name] for name in ("BIND", "PORT", "WEB", "MODE", "PSK")],
                         ["0.0.0.0", "8765", "0.0.0.0:8080", "songs", KEY])

    def test_without_an_address_for_the_pages_there_are_none(self):
        service = self.run_it(WEB="")
        self.assertEqual((service["environment"]["GROOVESIGNAL_WEB"], service["ports"][1]["host_ip"]), ("", "127.0.0.1"))

    def test_wrong_values_stop_before_anything_starts(self):
        for name, value, expected in (("BIND", "raspberrypi.local", "raspberrypi.local"),
                                      ("PORT", "abc", "abc"), ("PORT", "70000", "70000"), ("WEB", "localhost", "localhost")):
            self.assertIn(expected, self.run_it(**{name: value}))

    def test_the_protections(self):
        service = self.run_it()
        self.assertEqual([service[name] for name in ("read_only", "init", "cap_drop", "security_opt", "restart")],
                         [True, True, ["ALL"], ["no-new-privileges"], "unless-stopped"])
        self.assertEqual({int(service[name]) for name in ("mem_limit", "memswap_limit")}, {256 << 20})
        self.assertIn(service["ulimits"]["core"], (0, {}, {"soft": 0, "hard": 0}))  # Compose leaves zeros out


class Start(unittest.TestCase):
    """The receiver itself, with a wrong value."""
    def run_it(self, **values):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GROOVESIGNAL_")}
        env |= {"GROOVESIGNAL_" + k: v for k, v in ({"PSK": KEY, "RECOGNITION": "OFF"} | values).items()}
        done = subprocess.run([sys.executable, "-m", "backend.receiver"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=20)
        self.assertNotIn("Traceback", done.stderr)
        self.assertNotEqual(done.returncode, 0)
        return done.stderr

    def test_one_sentence_names_the_variable(self):
        for name, value in (("PORT", "abc"), ("PORT", "0"), ("WEB", "localhost"), ("WEB", "0.0.0.0:"), ("PSK", ""), ("PSK", "xyz"),
                            ("BIND", "192.0.2.7"), ("MODE", "albums # mine")):
            self.assertIn("GROOVESIGNAL_" + name, self.run_it(**{name: value}), value)

    def test_a_port_in_use(self):
        with socket.create_server(("127.0.0.1", 0)) as taken:
            port = taken.getsockname()[1]
            self.assertIn(f"GROOVESIGNAL_PORT: another program on this machine already uses port {port}.", self.run_it(PORT=str(port)))


if __name__ == "__main__":
    unittest.main()
