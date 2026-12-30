"""Mute or unmute the Atom through the receiver, report its mode, or set the password for the web pages.

Talks to the receiver's local control socket, which only the service user and
root can open. A hard mute set with the Atom's button cannot be lifted here.
"""
import argparse
import getpass
import json
import os
import socket
import sys

from .login import hashed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "mute", "unmute", "password"])
    parser.add_argument("--socket", default=os.getenv("GROOVESIGNAL_CONTROL_SOCKET", "/run/groovesignal/control.sock"))
    args = parser.parse_args()
    command = args.command
    if command == "password":
        # Hidden while typed, and hashed here: the receiver never sees the password itself.
        password = getpass.getpass("New password (at least 8 characters): ")
        if len(password) < 8:
            sys.exit("Too short; nothing changed.")
        if password != getpass.getpass("Again: "):
            sys.exit("They differ; nothing changed.")
        command = f"password {hashed(password)}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(10)
        sock.connect(args.socket)
        sock.sendall(f"{command}\n".encode())
        reply = sock.makefile("r", encoding="ascii").readline()
    print(reply.strip())
    answer = json.loads(reply)
    if answer.get("hint"):
        print(answer["hint"], file=sys.stderr)
    return 0 if answer.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
