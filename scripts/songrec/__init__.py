"""SongRec's Shazam-compatible fingerprinting, vendored for GrooveSignal's sender (scripts/send.py) and tests.
The microphone has its own version (firmware/lib/fingerprint); the receiver makes no fingerprints.

algorithm.py and signature_format.py come from SongRec (https://github.com/marin-m/SongRec),
songrec-python/src/songrec/fingerprinting at commit 6480175, by Marin Moulinier,
licensed GPL-3.0-or-later (see LICENSE). GrooveSignal changed one line: algorithm.py imports
signature_format relatively. Both modules work on in-memory samples and buffers only.
"""
