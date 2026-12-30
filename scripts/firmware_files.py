"""Puts the firmware you built next to docs/setup/index.html, which installs it from the browser.

    pio run -d firmware
    python3 -m scripts.firmware_files 1.0.0

The release workflow runs this. It refuses a firmware with a Wi-Fi, a key or somebody's home folder in it. A build on your
own computer always has your home folder in it: --local allows that, to try it here. Never publish that one.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "firmware/.pio/build/voice_s3r"
PACKAGES = Path(os.environ.get("PLATFORMIO_CORE_DIR", Path.home() / ".platformio")) / "packages"
TARGET = ROOT / "docs/setup/firmware"
# The page knows where each of them goes (`places`).
FILES = {"bootloader.bin": BUILD / "bootloader.bin", "partitions.bin": BUILD / "partitions.bin",
         "boot_app0.bin": PACKAGES / "framework-arduinoespressif32/tools/partitions/boot_app0.bin", "firmware.bin": BUILD / "firmware.bin"}
NEWLIB = PACKAGES / "toolchain-xtensa-esp32s3/share/licenses/newlib/COPYING.NEWLIB"


def source(version, env):
    """Where the source of exactly this firmware is, for whoever gets only these files. The names are GitHub's."""
    if "GITHUB_SHA" not in env:
        return f"GrooveSignal {version} was built on somebody's own computer, not for passing on.\n"
    project = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}"
    return (f"The source code of the GrooveSignal firmware {version}, which is GPL-3.0:\n\n{project}/tree/{env['GITHUB_REF_NAME']}\n"
            f"{project}/tree/{env['GITHUB_SHA']}\n\nBoth are the same, as a page. To build it, see firmware/platformio.ini there.\n")


def compiled_values(elf):
    """The bytes of `compiled` in main.cpp: a name, a password, a receiver, a port and a key, as in usbsetup::Values."""
    (sections,), (size, count) = struct.unpack_from("<I", elf, 32), struct.unpack_from("<HH", elf, 46)
    table = [struct.unpack_from("<10I", elf, sections + i * size) for i in range(count)]  # name, type, flags, address, offset, size, link
    found = []
    for section in (each for each in table if each[1] == 2):  # symbols
        names = table[section[6]][4]
        for at in range(section[4], section[4] + section[5], 16):
            name, address, length, _, _, where = struct.unpack_from("<IIIBBH", elf, at)
            if elf[names + name:elf.index(b"\0", names + name)] == b"_ZN12_GLOBAL__N_1L8compiledE":
                start = table[where][4] + address - table[where][3]
                found.append(elf[start:start + length])
    if len(found) != 1 or len(found[0]) != 230:
        raise SystemExit("Cannot find the built-in values in firmware.elf. Did `compiled` in main.cpp or usbsetup::Values change?")
    return found[0]


def check(files, elf, local=False):
    values = compiled_values(elf)
    if any(values[:162] + values[164:]):  # all but the port
        raise SystemExit("This firmware has a Wi-Fi, a receiver or a key in it. Build it without firmware/include/local_config.h.")
    for name, data in files.items():
        homes = set(re.findall(rb"[/\\](?:Users|home)[/\\]([^/\\\0]+)", data)) - {b"runner"}  # GitHub's own
        if homes and not local:
            raise SystemExit(f"{name} has the home folder of whoever built it in it. Release it from the workflow, or see --local.")


def describe(folder, version):
    """What isn't built: the license, where the source is, and what the setup page has to know."""
    shutil.copyfile(ROOT / "LICENSE", folder / "GPL-3.0.txt")
    (folder / "source.txt").write_text(source(version, os.environ))
    manifest = {"version": version, "sha256": {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in FILES}}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version")
    parser.add_argument("--local", action="store_true", help="allow your home folder in it; not for publishing")
    parser.add_argument("--describe", type=Path, metavar="FOLDER", help="only write the texts for the files in this folder again")
    options = parser.parse_args()
    if options.describe:
        describe(options.describe, options.version)
        return
    files = {name: path.read_bytes() for name, path in FILES.items()}
    check(files, (BUILD / "firmware.elf").read_bytes(), options.local)
    shutil.rmtree(TARGET, ignore_errors=True)
    TARGET.mkdir()
    for name, data in files.items():
        (TARGET / name).write_bytes(data)
    shutil.copyfile(NEWLIB, TARGET / "newlib.txt")
    describe(TARGET, options.version)
    print(f"Version {options.version} is in {TARGET.relative_to(ROOT)}.")


if __name__ == "__main__":
    main()
