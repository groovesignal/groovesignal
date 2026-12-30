"""How the microphone finds the receiver (firmware/lib/finder, C++). Needs a C++ compiler; without one it is skipped. Only this
computer is asked."""
import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

from tests.test_fingerprint import COMPILER

ROOT = Path(__file__).resolve().parents[1]
number = lambda address: int(ipaddress.IPv4Address(address))


@unittest.skipIf(COMPILER is None, "needs a C++ compiler")
class Finder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = os.path.join(folder.name, "finder")
        build = [COMPILER, "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", cls.program, str(ROOT / "tests/finder_main.cpp")]
        if subprocess.run(build + ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], capture_output=True).returncode:
            subprocess.run(build, check=True)

    def run_it(self, *words):
        done = subprocess.run([self.program, *map(str, words)], capture_output=True, text=True, timeout=20)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return [tuple(map(int, line.split())) for line in done.stdout.splitlines()]

    def addresses(self, own, mask):
        return [str(ipaddress.IPv4Address(each)) for (each,) in self.run_it("addresses", number(own), number(mask))]

    def test_the_addresses_of_its_own_subnet(self):
        for own, mask, first, last, many in (("192.168.1.20", "255.255.255.0", "192.168.1.1", "192.168.1.254", 253),
                                             ("192.168.1.1", "255.255.255.0", "192.168.1.2", "192.168.1.254", 253),
                                             ("192.168.1.254", "255.255.255.0", "192.168.1.1", "192.168.1.253", 253),
                                             ("192.168.1.140", "255.255.255.128", "192.168.1.129", "192.168.1.254", 125),
                                             ("10.0.0.5", "255.255.255.252", "10.0.0.6", "10.0.0.6", 1),
                                             # Only the /24 around it of a larger one.
                                             ("172.16.7.9", "255.255.0.0", "172.16.7.1", "172.16.7.254", 253),
                                             ("10.1.2.3", "0.0.0.0", "10.1.2.1", "10.1.2.254", 253)):
            with self.subTest(own=own, mask=mask):
                found = self.addresses(own, mask)
                self.assertEqual((found[0], found[-1], len(found), len(set(found))), (first, last, many, many))
                self.assertNotIn(own, found)
        for own, mask in (("10.0.0.5", "255.255.255.255"), ("10.0.0.5", "255.255.255.254"), ("255.255.255.255", "255.255.255.255")):
            self.assertEqual(self.addresses(own, mask), [])

    def test_no_search_for_an_address_on_another_network(self):
        for given, looks in (("", 1), ("192.168.1.99", 1), ("192.168.2.20", 0), ("10.0.0.1", 0), ("music.example.com", 0)):
            with self.subTest(given=given):
                self.assertEqual(self.run_it("here", given, number("192.168.1.20"), number("255.255.255.0")), [(looks,)])

    def test_who_accepts(self):
        here = number("127.0.0.1")
        with socket.create_server(("127.0.0.1", 0)) as listening, socket.socket() as closed:
            port = listening.getsockname()[1]
            first, second, took = self.run_it("knock", port, here, 0)[0]
            self.assertEqual((first, second), (here, 0))
            first, second, _ = self.run_it("knock", port, number("127.0.0.2"), here)[0]  # nobody at the first: no answer or a refusal
            self.assertEqual((first, second), (0, here))
            self.assertLess(took, 350)
            closed.bind(("127.0.0.1", 0))
            first, second, took = self.run_it("knock", closed.getsockname()[1], here, number("127.0.0.2"))[0]
            self.assertEqual((first, second), (0, 0))
            self.assertLess(took, 2000)
            listening.settimeout(5)
            for _ in range(2):
                link, _ = listening.accept()
                with link:
                    link.settimeout(5)
                    self.assertEqual(link.recv(100), b"")  # nothing was sent

    def test_when_it_looks(self):
        minutes = range(200)
        self.assertEqual(self.run_it("when", 0, *minutes), [(0, 5), (5, 15), (20, 60), (80, 60), (140, 60)])
        self.assertEqual(self.run_it("when", 1, *minutes), [(5, 5), (10, 15), (25, 60), (85, 60), (145, 60)])

    def test_the_receiver_answers_in_between(self):
        self.assertEqual(self.run_it("when", 1, 0, 4, "4r", 5, 9, 10, "11r", 12, 16, 17), [(10, 5), (17, 5)])

    def test_time_without_wifi_does_not_count(self):
        self.assertEqual(self.run_it("when", 1, 0, 4, "5o", "30o", 31, 35, 36), [(36, 5)])
        # Nor does a poor Wi-Fi make it look again and again.
        self.assertEqual(self.run_it("when", 0, 0, "1o", 2, "3o", 4, 5, "6o", 7, 19, 20), [(0, 5), (5, 15), (20, 60)])

    def test_only_a_new_address_is_written(self):
        self.assertEqual(self.run_it("found", 0, 0, 7, 7, 8, 7), [(0, 0), (7, 1), (7, 1), (8, 2), (7, 3)])
        self.assertEqual(self.run_it("found", 7, 7), [(7, 0)])


if __name__ == "__main__":
    unittest.main()
