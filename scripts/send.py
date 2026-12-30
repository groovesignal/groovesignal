"""Stands in for the microphone: listens to generated sound, or to PCM from stdin, and tells the receiver what the microphone
would tell it. The sound stays in this program. numpy is needed for fingerprints only."""
import argparse
import math
import select
import socket
import struct
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

from backend.protocol import (ANSWER, FPS, LEVEL_UNIT, LEVELS, LISTENING, QUESTION, SAMPLE_RATE, SAMPLES, WELCOME, WINDOW_FRAMES,
                              configured_key, tls_context)

FRAME_BYTES = 2 * SAMPLES


def samples(pcm):
    return struct.unpack(f"<{len(pcm) // 2}h", pcm)


def levels(sequence, pcm):
    """The message about one frame. Sharpness is the loudness of only the high sounds: what is left when each sample is taken
    from the next, which rumble hardly survives."""
    heard = samples(pcm)
    steps = [b - a for a, b in pairwise(heard)]
    loudness, sharpness = (round(math.sqrt(math.sumprod(n, n) / len(n)) * LEVEL_UNIT) for n in (heard, steps))
    return b"L" + LEVELS.pack(sequence, loudness, sharpness, max(map(abs, heard)), heard.count(-32768) + heard.count(32767))


def fingerprint(pcm):
    """The Shazam-compatible fingerprint, as SongRec makes it."""
    from .songrec.algorithm import SignatureGenerator  # needs numpy
    heard = samples(pcm)
    generator = SignatureGenerator()
    generator.MAX_TIME_SECONDS = len(heard) / SAMPLE_RATE + 1
    generator.MAX_PEAKS = sys.maxsize
    generator.feed_input(list(heard))
    return generator.get_next_signature().encode_to_binary()


class Microphone:
    """What the real one remembers and answers. It remembers peaks, this one the sound of the last 14 seconds."""

    def __init__(self):
        self.heard = deque(maxlen=WINDOW_FRAMES + 2 * FPS)
        self.count = 0

    def hear(self, pcm):
        self.heard.append(pcm)
        self.count += 1
        return levels(self.count - 1, pcm)

    def answer(self, question):
        """A function that makes the answer, as that can take seconds."""
        last, frames = QUESTION.unpack(question)
        if not (last < self.count and 0 < frames <= min(WINDOW_FRAMES, last + 1)):
            raise ValueError("question about something never heard")
        end = len(self.heard) - (self.count - 1 - last)
        clip = b"".join(list(self.heard)[end - frames:end]) if end >= frames else b""

        def make():
            try:
                made = fingerprint(clip) if clip else b""
            except ImportError:
                print("No fingerprint: numpy is not installed", file=sys.stderr)
                made = b""
            return b"F" + ANSWER.pack(last, frames, len(made)) + made
        return make


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["tone", "silence", "stdin"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--frames", type=int, default=100)
    args = parser.parse_args()
    tone = struct.pack(f"<{SAMPLES}h", *(round(8192 * math.sin(2 * math.pi * 1000 * i / SAMPLE_RATE))
                                          for i in range(SAMPLES)))
    microphone, answers, question = Microphone(), deque(), b""
    with socket.create_connection((args.host, args.port), timeout=3) as tcp, ThreadPoolExecutor(1) as worker:
        with tls_context(False, configured_key()).wrap_socket(tcp) as sock:
            sock.sendall(LISTENING)
            welcome = b""
            while len(welcome) < len(WELCOME) and (more := sock.recv(len(WELCOME) - len(welcome))):
                welcome += more
            if welcome != WELCOME:
                raise SystemExit("The receiver has another version.")
            begun = time.monotonic()
            while microphone.count < args.frames:
                if args.mode == "stdin":
                    pcm = sys.stdin.buffer.read(FRAME_BYTES)
                    if len(pcm) < FRAME_BYTES:
                        break
                else:
                    pcm = tone if args.mode == "tone" else bytes(FRAME_BYTES)
                sock.sendall(microphone.hear(pcm))
                if sock.pending() or select.select([sock], [], [], 0)[0]:
                    more = sock.recv(QUESTION.size - len(question))
                    if not more:
                        raise SystemExit("The receiver hung up.")
                    question += more
                    if len(question) == QUESTION.size:
                        answers.append(worker.submit(microphone.answer(question)))
                        question = b""
                if answers and answers[0].done():
                    sock.sendall(answers.popleft().result())
                time.sleep(max(0, begun + microphone.count / FPS - time.monotonic()))


if __name__ == "__main__":
    main()
