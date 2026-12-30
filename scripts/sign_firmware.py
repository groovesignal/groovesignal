"""Signs the microphone's firmware, so that a receiver can offer it as an update over Wi-Fi.

    python3 -m scripts.sign_firmware --new-key     once: makes the key, and asks for a password for it
    python3 -m scripts.sign_firmware [FILE]        signs what you built, or FILE

It writes firmware/release/signed.json, which goes into Git, and puts the firmware next to it, which does not. The key never
leaves this computer. Needs openssl. See "Releases" in docs/developing.md.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from . import firmware_files

ROOT = Path(__file__).resolve().parents[1]
KEY = Path.home() / ".config/groovesignal/firmware-key.pem"
ASK = KEY.with_name("password-command")  # if it is there: what prints the key's password, such as "pass show firmware-key"
PUBLIC = ROOT / "firmware/include/update_key.h"
RELEASE = ROOT / "firmware/release"
PARTS = ("bootloader.bin", "partitions.bin", "boot_app0.bin", "newlib.txt")  # what goes out with the firmware, in parts.sha256
LABEL = re.compile(rb"GrooveSignal firmware (\d{1,9}) for ([a-z0-9-]+)\0")


def openssl(*words, **more):
    """Its output, or a stop. It asks for the key's password itself, in the terminal."""
    done = subprocess.run(["openssl", *map(str, words)], stdout=subprocess.PIPE, **more)
    if done.returncode:
        raise SystemExit("openssl could not do that. Nothing was signed.")
    return done.stdout


def with_key(*words, **more):
    """openssl with the private key. A password manager may give the password: it goes straight to openssl, not through here."""
    if not ASK.exists():
        return openssl(*words, **more)
    ours, theirs = os.pipe()
    try:
        with subprocess.Popen(shlex.split(ASK.read_text()), stdout=theirs) as asking:
            os.close(theirs)
            if asking.wait():
                raise SystemExit(f"The command in {ASK} did not give the password. Nothing was signed.")
        return openssl(*words, "-passin", f"fd:{ours}", pass_fds=(ours,), **more)
    finally:
        os.close(ours)


def public_key(header):
    """The one the microphone has, or ""."""
    return "".join(re.findall(r'"([^"]*)"', header.split("GROOVE_UPDATE_KEY", 1)[1])).replace("\\n", "\n")


def new_key():
    if KEY.exists() and public_key(PUBLIC.read_text()):
        raise SystemExit(f"There is a key already: {KEY}. A microphone only takes updates with the key its firmware knows.")
    if KEY.exists():
        print(f"There is a key already: {KEY}. Only its public half is missing.")
    else:
        KEY.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        print("Choose a password for the key. You need it for every firmware you sign.")
        made = openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-aes256")
        KEY.touch(mode=0o600)
        KEY.write_bytes(made)
        print("The key is made. Type the same password once more, to write down its public half.")
    try:
        text = openssl("pkey", "-in", KEY, "-pubout").decode()
    except SystemExit:
        raise SystemExit("\nThat was not the key's password. The key is fine: run the same command again.") from None
    lines = " \\\n  ".join(f'"{line}\\n"' for line in text.splitlines())
    before = PUBLIC.read_text().split("#define GROOVE_UPDATE_KEY")[0]
    PUBLIC.write_text(f"{before}#define GROOVE_UPDATE_KEY \\\n  {lines}\n")
    print(f"\nThe key is in {KEY}. Keep a copy somewhere safe: without it, every microphone needs a cable for its next update.\n"
          f"Its public half is in {PUBLIC.relative_to(ROOT)} and goes into Git. Build the firmware again now.")


def signed_text(number, board, data):
    """As update::Offer::text() in firmware/lib/update/update.h."""
    return f"GrooveSignal firmware\n{board}\n{number}\n{len(data)}\n{hashlib.sha256(data).hexdigest()}".encode()


def fits(public, text, signature):
    """Is this the signature of that text?"""
    with tempfile.TemporaryDirectory() as folder:
        for name, content in (("public", public.encode()), ("signature", signature)):
            Path(folder, name).write_bytes(content)
        return not subprocess.run(["openssl", "dgst", "-sha256", "-verify", Path(folder, "public"), "-signature", Path(folder, "signature")],
                                  input=text, stdout=subprocess.DEVNULL).returncode


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sign(file):
    data = file.read_bytes()
    labels = set(LABEL.findall(data))
    if len(labels) != 1:
        raise SystemExit(f"{file} is not a GrooveSignal firmware.")
    number, board = labels.pop()
    number, board, public = int(number), board.decode(), public_key(PUBLIC.read_text())
    if not public or public.strip().encode() not in data:
        raise SystemExit("This firmware does not know your key, so no update could follow it. Run --new-key once, then build it again.")
    if file == firmware_files.FILES["firmware.bin"]:  # somebody else's Wi-Fi would go to every microphone
        firmware_files.check({}, file.with_suffix(".elf").read_bytes())
    before = json.loads((RELEASE / "signed.json").read_text()) if (RELEASE / "signed.json").exists() else {"number": 0}
    if number <= before["number"] and before.get("sha256") != hashlib.sha256(data).hexdigest():
        raise SystemExit(f"Firmware {before['number']} is signed already. Raise GROOVE_FIRMWARE in firmware/lib/update/update.h and build again.")
    text = signed_text(number, board, data)
    signature = with_key("dgst", "-sha256", "-sign", KEY, input=text)
    if not fits(public, text, signature):
        raise SystemExit("The signature does not fit the key in update_key.h. Nothing was signed.")
    RELEASE.mkdir(exist_ok=True)
    if all(file.with_name(name).exists() for name in PARTS):  # the file "setup" of the workflow
        (RELEASE / "parts.sha256").write_text("".join(f"{sha256(file.with_name(name))}  {name}\n" for name in PARTS))
    (RELEASE / "firmware.bin").write_bytes(data)
    (RELEASE / "signed.json").write_text(json.dumps(
        {"number": number, "board": board, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "signature": signature.hex()}, indent=1) + "\n")
    print(f"Signed firmware {number}. Commit firmware/release.")


def check(folder):
    """For the release: is this folder what was signed? Asked again in each job, as the one that built it also ran the build tools."""
    if not (public := public_key(PUBLIC.read_text())):
        print("There is no key, so this release has no updates over Wi-Fi.")
        return
    advice = ('If the firmware changed, raise GROOVE_FIRMWARE. Then sign the one from this workflow (the file "setup" on its page) and '
              "make the tag again. See docs/developing.md.")
    if not (RELEASE / "signed.json").exists():
        raise SystemExit(f"Nothing is signed yet. {advice}")
    signed = json.loads((RELEASE / "signed.json").read_text())
    right = {name: digest for digest, name in map(str.split, (RELEASE / "parts.sha256").read_text().splitlines())} | {"firmware.bin": signed["sha256"]}
    if wrong := [name for name in (*PARTS, "firmware.bin") if sha256(folder / name) != right.get(name)]:
        raise SystemExit(f"Not what was signed: {', '.join(wrong)}. {advice}")
    data = (folder / "firmware.bin").read_bytes()
    if signed["size"] != len(data) or not fits(public, signed_text(signed["number"], signed["board"], data), bytes.fromhex(signed["signature"])):
        raise SystemExit(f"The signature in signed.json is not right. {advice}")
    print(f"This is firmware {signed['number']}, as it was signed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", type=Path, default=firmware_files.FILES["firmware.bin"], metavar="FILE")
    parser.add_argument("--new-key", action="store_true", help="make the key")
    parser.add_argument("--check", type=Path, metavar="FOLDER", help="for the release workflow")
    options = parser.parse_args()
    if options.new_key:
        new_key()
    elif options.check:
        check(options.check)
    else:
        sign(options.file)


if __name__ == "__main__":
    main()
