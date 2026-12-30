"""What the microphone and the receiver say to each other (docs/protocol.md). There is no message with sound in it: the microphone
sends how loud each frame of 40 ms was, and the fingerprint of a stretch when the receiver asks for it."""
import binascii
import os
import re
import ssl
import struct

SAMPLE_RATE = 16_000
SAMPLES = 640  # in a frame
FPS = SAMPLE_RATE // SAMPLES  # 25 frames a second
WINDOW_FRAMES = 12 * FPS  # the longest stretch to ask for
IDENTITY = "groovesignal-atom"
CIPHER = "PSK-AES128-GCM-SHA256"
# Each connection opens with one of these, with the version in it. Version 1 opened with a sequence number, 0, and then sound.
LISTENING = b"GRMIC2\n"
CONTROL = b"GRCTL1\n"
UPDATE = b"GRUPD1\n"
WELCOME = b"ok\n"  # the answer to LISTENING; before it the microphone does not listen
MODES = ("muted", "unmuted", "hard_muted")

# From the microphone: a letter, then
LEVELS = struct.Struct("!IIIHH")  # "L": frame, loudness and sharpness in parts of LEVEL_UNIT, peak, clipped samples
ANSWER = struct.Struct("!IHH")  # "F": the last frame and number of frames asked for, size of the fingerprint that follows (0: none)
# From the receiver:
QUESTION = struct.Struct("!IH")  # the fingerprint of the frames up to this one, and how many
LEVEL_UNIT = 65536
MAX_FINGERPRINT = 16384  # 12 seconds of music are 1 to 7 KB


def whole(fingerprint, frames):
    """Whether it is an undamaged fingerprint of so many frames. The peaks in it are for Shazam to read."""
    if len(fingerprint) < 56:
        return False
    magic, checksum, rest = struct.unpack_from("<III", fingerprint)
    length, = struct.unpack_from("<I", fingerprint, 40)
    return (magic == 0xCAFE2580 and checksum == binascii.crc32(fingerprint[8:]) and rest == len(fingerprint) - 48
            and length == frames * SAMPLES + SAMPLE_RATE * 24 // 100)


def tls_context(server, key):
    if len(key) != 32:
        raise ValueError("Use a 32-byte random key")
    mode = ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
    ctx = ssl.SSLContext(mode)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers(CIPHER)
    ctx.options |= ssl.OP_NO_TICKET
    if server:
        ctx.set_psk_server_callback(lambda identity: key if identity == IDENTITY else b"")
    else:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # PSK authenticates both peers
        ctx.set_psk_client_callback(lambda hint: (IDENTITY, key))
    return ctx


def configured_key(needed=True):
    """The key in the environment, or None without one."""
    key = os.getenv("GROOVESIGNAL_PSK", "").strip()
    if not key and not needed:
        return None
    if not re.fullmatch("[0-9a-fA-F]{64}", key):
        raise SystemExit("GROOVESIGNAL_PSK must be the key the microphone has: 64 characters, only 0-9 and a-f. "
                         "\"python3 -m scripts.configure\" makes it.")
    return bytes.fromhex(key)
