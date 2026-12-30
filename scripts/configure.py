"""Pair a microphone with a receiver. Run it in a terminal. It writes .env, and the firmware's config to build with; with
--usb it sends the values to a microphone that has the ready-made firmware instead."""
import argparse
import contextlib
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import time

root = Path(__file__).resolve().parents[1]
env = root / ".env"
header = root / "firmware/include/local_config.h"


def receiver_address(text):
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        raise ValueError("That is no address such as 192.168.1.20. A name such as raspberrypi.local does not work here: the "
                         "microphone needs the numbers.") from None
    if address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast or address.is_reserved:
        raise ValueError(f"The microphone cannot reach {address}. Use the receiver's address on your home network, such as 192.168.1.20.")
    return str(address)


def own_address():
    """This computer's address on the home network, or None. Nothing is sent: it only asks which way it would go."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as way:
            way.connect(("192.0.2.1", 9))
            address = ipaddress.IPv4Address(way.getsockname()[0])
    except OSError:
        return None
    return str(address) if address.is_private and not address.is_loopback else None


def something(text):
    if not text:
        raise ValueError("This cannot be empty.")
    return text


def wifi_password(text):
    size = len(text.encode())
    if text and not 8 <= size <= 63 and not re.fullmatch("[0-9a-fA-F]{64}", text):
        raise ValueError("A Wi-Fi password has 8 to 63 characters.")
    return text


def ask(prompt, check, read=None):
    while True:
        try:
            return check((read or input)(prompt))
        except ValueError as error:
            print(error)


def fill(text, **values):
    """The .env text with these values; every other line stays as it is."""
    for name, value in values.items():
        text, found = re.subn(rf"(?m)^{name}=.*$", f"{name}={value}", text)
        if not found:
            text = f"{text.rstrip()}\n{name}={value}\n"
    return text


def find_microphone():
    from serial.tools import list_ports
    ports = [port.device for port in list_ports.comports() if port.vid == 0x303A]  # Espressif, who made the chip
    if len(ports) != 1:
        raise SystemExit(f"Found {len(ports) or 'no'} microphone{'s' if ports else ''} on USB. Connect one, with a cable that carries "
                         "data, or name its port: --usb /dev/ttyACM0 (COM3 on Windows).")
    return ports[0]


def tell(port, line, seconds, wanted=""):
    """What the microphone answers to a line (docs/protocol.md). Asks again until that begins with `wanted`."""
    import serial
    until, answer = time.monotonic() + seconds, "no answer"
    while time.monotonic() < until:
        try:
            with serial.Serial(port, 115200, timeout=2, write_timeout=2) as usb:
                usb.write(f"\n{line}\n".encode())
                patience = time.monotonic() + 3
                while time.monotonic() < patience:
                    got = usb.readline().decode(errors="replace").strip()
                    if got.startswith("setup "):
                        answer = got[6:]
                        if answer.startswith(wanted):
                            return answer
                        break
        except (serial.SerialException, OSError) as error:  # it is restarting, or another program has the port
            answer = str(error)
        time.sleep(.5)
    return answer


def send(port, ssid, password, address, number, key):
    known = tell(port, "setup?", 8)
    if not known.startswith(("none", "stored", "compiled")):  # the password only goes to a microphone that knows what to do
        raise SystemExit(f"The microphone on {port} does not answer ({known}). Does it have the GrooveSignal firmware, and is no other "
                         "program using the port? Then run this again.")
    answer = tell(port, f"setup {ssid.encode().hex()} {password.encode().hex()} {address} {number} {key}", 3)
    if answer != "ok":
        raise SystemExit(f"The microphone did not take it: {answer.removeprefix('error: ')}.")
    print("The microphone has the values and starts again. Waiting for the Wi-Fi...")
    if tell(port, "setup?", 30, "stored wifi=on").startswith("stored wifi=on"):
        print("It is on your Wi-Fi.")
    else:
        print("It is not on your Wi-Fi yet. If that stays so, check the name and the password, and run this again.")


def pages(text, address):
    """Where the web pages will be, for the end."""
    web = re.search(r"(?m)^GROOVESIGNAL_WEB=.*?(\d+)['\"]?[ \t]*$", text)
    if not web:
        return ""
    if address:
        return f"\n\nThen open http://{address}:{web[1]}/watch"
    own = own_address()
    here = f"If the receiver runs on this computer, open http://{own}:{web[1]}/watch\nOtherwise r" if own else "R"
    return f"\n\n{here}un \"hostname -I\" on the receiver. Its first number is the address: http://<address>:{web[1]}/watch"


def main(usb=None, address=None):
    """With `usb`, the port of the microphone, or "" to find it. With `address`, the microphone gets that one for the receiver
    and does not have to find it."""
    try:
        address = address and receiver_address(address)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    if usb is not None:
        try:
            import serial
        except ImportError:
            raise SystemExit("This needs pyserial. Run it with .venv/bin/python, or install pyserial there first. Or open "
                             "docs/setup/index.html in Chrome or Edge.") from None
        usb = usb or find_microphone()
    text = env.read_text() if env.exists() else (root / ".env.example").read_text()
    has = dict(re.findall(r"""(?m)^GROOVESIGNAL_(PSK|BIND)=[ \t]*['"]?([^\s'"]+)""", text))
    key = has.get("PSK")
    if usb is None and (header.exists() or key):
        raise SystemExit("This folder is already paired: .env has a key, or firmware/include/local_config.h exists. To give the "
                         "microphone another Wi-Fi, connect it over USB and run this with --usb. "
                         "To start over, move both files away and run this again; the microphone then needs the new key as well.")
    port = re.search(r"(?m)^GROOVESIGNAL_PORT=[ \t]*(\d+)", text)
    port = port[1] if port else "8765"
    if not address:
        with contextlib.suppress(ValueError):  # empty is the usual case: the microphone finds the receiver
            address = receiver_address(has.get("BIND", ""))
            print(f"The microphone gets the receiver's address from .env: {address}.")
    try:
        ssid = ask("Name of your 2.4 GHz Wi-Fi: ", lambda text: something(text.strip()))
        password = ask("Wi-Fi password (stays hidden, empty if there is none): ", wifi_password, getpass.getpass)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nStopped. Nothing was written.") from None
    new = not key
    key = key or secrets.token_hex(32)
    os.umask(0o077)
    if new:
        if env.exists():
            env.chmod(0o600)  # before the key is in it
        env.write_text(fill(text, GROOVESIGNAL_PORT=port, GROOVESIGNAL_PSK=key))
    if usb:
        send(usb, ssid, password, address or "", port, key)
        last = "Unplug the microphone and plug it in near your speakers."
    else:
        config = {"GROOVE_SSID": ssid, "GROOVE_WIFI_PASSWORD": password, "GROOVE_RECEIVER": address or "", "GROOVE_PSK": key}
        with header.open("x") as f:
            f.write(f"#pragma once\n#define GROOVE_PORT {port}\n")
            for name, value in config.items():
                f.write(f"#define {name} {json.dumps(value, ensure_ascii=False)}\n")
        last = 'Flash the microphone from this folder. docs/developing.md says how.'
    finds = "" if address else "\n   It finds the receiver by itself. That can take a few minutes. Both must be on the same network."
    begin = "Done. The microphone and the receiver now share a key.\n\nNext:" if new else "If the receiver isn't running yet:"
    print(f"""
{begin}
1. If the receiver is another computer, make a folder GrooveSignal there and copy two files into it:
     scp .env compose.yaml you@{address or "its-address"}:GrooveSignal/
   .env holds the key, so don't mail it or put it in a chat.
2. On the receiver, in that folder, run: sudo docker compose up -d --wait
3. {last}{finds}{pages(text, address)}""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pair a microphone with a receiver.")
    parser.add_argument("--usb", nargs="?", const="", metavar="PORT",
                        help="send the values over USB to a microphone with the ready-made firmware")
    parser.add_argument("--address", metavar="ADDRESS",
                        help="the receiver's address, only for a microphone on another network, such as one for IoT devices")
    given = parser.parse_args()
    main(given.usb, given.address)
