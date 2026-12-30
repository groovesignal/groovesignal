"""Alerts straight from the pages (backend/push.py). Nothing goes out."""
import asyncio
import base64
import io
import json
import shutil
import sqlite3
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from backend import push, settings, spinning
from backend.push import Push

PHONE = "https://web.push.apple.com/QAbc-1"
OTHER = "https://fcm.googleapis.com/fcm/send/x:y"


def bare(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Addresses(unittest.TestCase):
    def test_only_the_browser_makers_services(self):
        for address in (PHONE, OTHER, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://wns2-by3p.notify.windows.com/w/?token=x"):
            self.assertTrue(push.allowed(address), address)
        for address in ("http://web.push.apple.com/x", "https://192.168.1.1/x", "https://web.push.apple.com.example.com/x", "https://example.com/?push.apple.com",
                        "https://notpush.apple.com/x", "https://me@web.push.apple.com/x", "https://web.push.apple.com:8080/x", "https://web.push.apple.com/a b",
                        "https://web.push.apple.com/\r\nX: y", "https://web.push.apple.com/" + "x" * 1000, "https://storage.googleapis.com/x", "https://[", ""):
            self.assertFalse(push.allowed(address), address)

    def test_there_is_a_limit(self):
        phones = Push(types.SimpleNamespace(path=None))
        for i in range(push.MOST):
            phones.add(PHONE + str(i))
        phones.add(PHONE + "0")  # it is there already
        for wrong in (PHONE + "x", None, 5, "https://example.com/x"):
            with self.assertRaises(ValueError):
                phones.add(wrong)


@unittest.skipIf(shutil.which("openssl") is None, "needs openssl")
class Sending(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.t, self.requests, self.fails = Path(folder.name) / "history.db", 1000, [], []
        self.phones = self.again()

    def again(self):
        return Push(settings.Settings(self.path), self.urlopen, lambda: self.t)

    def urlopen(self, request, timeout):
        self.requests.append(request)
        if self.fails:
            raise urllib.error.HTTPError(request.full_url, self.fails.pop(), "no", {}, None)
        return io.BytesIO()

    def test_an_empty_message_that_says_who_sends_it(self):
        self.phones.send(PHONE)
        request, = self.requests
        self.assertEqual((request.full_url, request.get_method(), request.data), (PHONE, "POST", b""))
        kind, token, key = request.get_header("Authorization").replace(",", "").split()
        head, claims, signature = token[2:].split(".")
        self.assertEqual((kind, key[2:], json.loads(bare(head))["alg"]), ("vapid", self.phones.key(), "ES256"))
        claims = json.loads(bare(claims))
        self.assertEqual((claims["aud"], claims["exp"]), ("https://web.push.apple.com", 1000 + 12 * 3600))
        self.assertTrue(claims["sub"].startswith("https://"))
        self.assertEqual((len(bare(signature)), len(bare(key[2:])), bare(key[2:])[0]), (64, 65, 4))
        self.assertGreater(int(request.get_header("Ttl")), 0)

    def test_the_signature_fits_the_key(self):
        for i in range(20):  # openssl's numbers are sometimes shorter than 32 bytes
            data = b"%d" % i
            self.phones.key()
            r, s = (int.from_bytes(part) for part in (lambda b: (b[:32], b[32:]))(push.sign(self.phones.pem, data)))
            number = lambda n: (lambda b: b"\x02" + bytes([len(b)]) + b)(n.to_bytes(n.bit_length() // 8 + 1))
            der = number(r) + number(s)
            with tempfile.TemporaryDirectory() as folder:
                key, signature = Path(folder, "key"), Path(folder, "signature")
                key.write_bytes(push.openssl("ec", "-pubout", data=self.phones.pem.encode()))
                signature.write_bytes(b"\x30" + bytes([len(der)]) + der)
                self.assertIn(b"OK", push.openssl("dgst", "-sha256", "-verify", str(key), "-signature", str(signature), data=data))

    def test_the_token_is_used_for_some_hours(self):
        def token():
            self.phones.send(PHONE)
            return self.requests[-1].get_header("Authorization")
        first = token()
        self.t += 5 * 3600
        self.assertEqual(token(), first)
        self.t += 2 * 3600
        self.assertNotEqual(token(), first)

    def test_a_new_address_that_does_not_work_at_once(self):
        with mock.patch.object(push, "WAITS", (0, 0, 0)):
            self.fails = [410, 410]
            asyncio.run(self.phones.test(PHONE))
            self.assertEqual((len(self.requests), self.phones.about()), (3, True))
            for fails, tries in (([410] * 9, 4), ([403], 1)):
                self.requests.clear()
                self.fails = fails
                with self.assertRaises(urllib.error.HTTPError):
                    asyncio.run(self.phones.test(PHONE))
                self.assertEqual(len(self.requests), tries)

    def test_a_restart_keeps_the_key_and_the_phones(self):
        key = self.phones.key()
        self.phones.add(PHONE)
        self.phones.add(PHONE, " Pixel\n 8")
        self.phones.add(PHONE)  # keeps its name
        self.phones.add(OTHER, "x" * 99)
        self.assertEqual(len(self.phones.phones[OTHER]), 60)
        self.phones.remove(OTHER)
        again = self.again()
        self.assertEqual((again.key(), again.phones, again.known()), (key, {PHONE: "Pixel 8"}, [{"id": Push.id(PHONE), "name": "Pixel 8"}]))

    def test_a_phone_that_could_not_be_removed_is_still_there(self):
        self.phones.add(PHONE)
        with mock.patch.object(self.phones.settings, "open", side_effect=sqlite3.OperationalError("database is locked")), self.assertRaises(sqlite3.Error):
            self.phones.remove(PHONE)
        self.assertEqual(list(self.phones.phones), [PHONE])
        self.phones.remove(PHONE)
        self.assertEqual((self.phones.phones, self.again().phones), ({}, {}))

    def test_phones_from_before_they_had_names(self):
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE phones")
            db.execute("CREATE TABLE phones (address TEXT PRIMARY KEY)")
            db.execute("INSERT INTO phones VALUES (?)", (PHONE,))
        db.close()
        self.assertEqual(self.again().phones, {PHONE: ""})
        self.again().add(PHONE, "Pixel")
        self.assertEqual(self.again().phones, {PHONE: "Pixel"})

    def test_a_full_disk_does_not_end_the_watch(self):
        self.phones.add(PHONE)
        receiver = types.SimpleNamespace(runoff=types.SimpleNamespace(since=0, last=700), active=object())
        left = spinning.Spinning(receiver, types.SimpleNamespace(get=lambda name: 10, phone=""), lambda **e: None, lambda: 700, None, self.phones)
        self.fails = [410] * spinning.REFUSED
        with mock.patch.object(self.phones, "remove", side_effect=sqlite3.OperationalError("full")) as remove:
            for _ in range(spinning.REFUSED + 3):
                asyncio.run(left.check())
        remove.assert_called_once()  # and not again every few seconds

    def test_a_record_left_spinning(self):
        self.phones.add(PHONE)
        self.phones.add(OTHER)
        events, told = [], []
        receiver = types.SimpleNamespace(runoff=types.SimpleNamespace(since=0, last=700), active=object())
        chosen = types.SimpleNamespace(get=lambda name: 10, phone="https://ntfy.sh/a-topic")
        left = spinning.Spinning(receiver, chosen, lambda **e: events.append((e["event"], e["outcome"], e.get("provider"))), lambda: 700,
                                 lambda *message: told.append(message[0]), self.phones)
        self.fails = [410] * spinning.REFUSED  # the first was turned off on the phone itself
        with mock.patch.object(self.phones, "phones", {PHONE: ""}):
            for _ in range(spinning.REFUSED - 1):
                asyncio.run(left.check())
            self.assertEqual(list(self.phones.phones), [PHONE])  # a new address is called gone for some seconds too
        self.requests.clear()
        for _ in range(3):
            asyncio.run(left.check())
        self.assertEqual(events, [("spinning", "alert", None), ("phone", "sent", "ntfy"), ("phone", "gone", "web app"), ("phone", "sent", "web app")])
        self.assertEqual((told, list(self.phones.phones), [r.full_url for r in self.requests]), ([chosen.phone], [OTHER], [PHONE, OTHER]))
        self.phones.add(PHONE)  # one that is set up while it still turns
        asyncio.run(left.check())
        self.assertEqual(self.requests[-1].full_url, PHONE)


if __name__ == "__main__":
    unittest.main()
