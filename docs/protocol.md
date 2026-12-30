# The link between the microphone and the receiver

This is for changing the firmware or the receiver, or building another microphone. For what's playing, use the [API](api.md).

**Room sound never leaves the microphone.** It sends how loud each moment was, and a fingerprint when asked. There's no message for sound.

The code is in `backend/protocol.py` and `firmware/lib/protocol/protocol.h`.

## Try it

`scripts.send` stands in for the microphone. Start a [receiver from source](developing.md#keep-it-running-with-the-pages) as shown there, and in the same terminal:

```sh
python3 -m scripts.send tone
```

It sends 4 seconds of a 1 kHz tone as 100 frames. The receiver prints `connected` and `disconnected`, and `/api/events?level=1` shows a `level` every second with a `peak` of 8192. One of the messages, in hex:

```
4c  00000019  16a09593  08d28509   2000  0000
L   frame 25  loudness  sharpness  peak  clipped samples
```

The loudness divided by 65536 is the `rms` of that `level`: `0x16a09593` is 5792.6.

## Connections

The microphone opens every connection, all to one port on the receiver (8765). The first line says what it's for:

| First line | Connection | Open |
|---|---|---|
| `GRMIC2` | [Listening](#listening): loudness and fingerprints | While unmuted |
| `GRCTL1` | [Control](#control): the mute mode and commands | Always |
| `GRUPD1` | [Update](#updates-over-wi-fi): new firmware | During an update |

All use TLS 1.2 with PSK-AES128-GCM-SHA256, the identity `groovesignal-atom` and the microphone's key, 256 random bits that the receiver has too. Numbers in binary messages are unsigned and big-endian. Text lines end in a newline.

A new connection replaces the old one of the same kind.

## Listening

The microphone sends `GRMIC2`, and turns its codec on only after the receiver answers `ok`. Then these go back and forth:

| From | Message | Bytes |
|---|---|---|
| microphone | `L`, frame number (4), loudness (4), sharpness (4), peak (2), clipped samples (2) | 17 |
| receiver | question: last frame (4), number of frames (2) | 6 |
| microphone | `F`, last frame (4), number of frames (2), size (2), then the fingerprint | 9 and the size |

### Levels

There's one `L` for every frame of 40 ms (640 samples at 16 kHz), also in silence. Frame numbers start at 0 on each connection.

- **Loudness** is the RMS of the samples.
- **Sharpness** is the RMS of the steps between neighboring samples. The receiver uses it to hear a record turning in its last groove.
- **Peak** is the loudest sample.

Loudness and sharpness are multiplied by 65536.

The receiver keeps the loudness of the last 12 seconds, to know which stretch is worth a fingerprint. A frame number that goes backwards ends the connection, and skipped ones are reported as `gaps`. Up to 25 missing frames (1 second) count as silence, and after a longer loss the receiver starts its 12 seconds over.

### Fingerprints

The microphone makes SongRec's fingerprint of everything it hears. It doesn't keep the sound, only the tones that stand out (when, which tone, how loud). It remembers 4,096 of them, which is half a minute or more of music.

- The receiver chooses the moment and the length: 1 to 300 frames (12 seconds) that were sent on this connection. A question about anything else ends the connection.
- It asks one question at a time and waits 10 seconds for the answer.
- Size 0 means that the microphone no longer remembers all of that stretch.
- A fingerprint has at most 16,384 bytes. The receiver checks its checksum, size and length.

The receiver asks at most every 5 seconds, or every 30 while a known song plays, plus once when that should end. It drops the fingerprint after the lookup. A mute or a disconnect stops the lookup, or discards its answer.

Shazam gets the fingerprint, its length, timestamps, a random location, a fixed time zone and phone model, and random IDs that are new each time the receiver starts.

### When something goes wrong

- Anything malformed, or 2 seconds without a message, ends the connection. The receiver then empties its window.
- The microphone holds back up to a second of levels when the Wi-Fi stalls.
- Without Wi-Fi it closes its connections, stops listening and tries again every 20 seconds. After 10 minutes it restarts, in the mute mode it was in.
- With several access points, the microphone joins the strongest one. After 30 seconds at -67 dBm or weaker it looks for a better one, at most every 5 minutes, and moves if that one is at least 8 dB stronger.

## Muting

The microphone stores its mode after every change, and goes back to it after a restart or a power outage.

| Mode | Listens | Who can unmute it |
|---|---|---|
| `unmuted` | yes | |
| `muted` | no | The top button or the receiver |
| `hard_muted` | no | Only the top button |

- Pressing the top button mutes at once, and holding it for 2 seconds makes that `hard_muted`. A press of under 1 second while muted unmutes when you let go.
- While someone holds the top button, and for a second after they mute it, the microphone refuses an unmute from the receiver.
- Every mute stops the codec, ends the listening connection, and wipes the waiting sound and all remembered tones.

## Control

The microphone sends this line when it connects, after every change or answered command, and every 15 seconds:

```
state <mode> <firmware number> <update state> <its address> <the receiver's address>
```

The receiver answers each one with `ok`, and may send `mute`, `unmute` or `update`. The microphone answers a command with a new `state` line, which still says `hard_muted` when it refuses to unmute.

Either side hangs up after 40 seconds without a line, and the microphone connects again.

Docker hides both addresses from the receiver, so the microphone sends them. The receiver ignores any that aren't private.

To mute or unmute from a terminal on the receiver's computer, see [Commands on the receiver](developing.md#commands-on-the-receiver).

## Finding the receiver

Without the receiver's address in its setup, the microphone looks for it on its own network.

- **When:** as soon as it's on the Wi-Fi. With an address, only after 5 minutes without an answer. Then again after 5, 15 and every 60 minutes, and it keeps trying the addresses it knows in between. Unplugging it starts this over.
- **How:** it tries every address of its subnet, or the 256 around its own if the subnet is larger, two at a time and 400 ms each. That usually takes a minute at most. If something accepts the connection, the microphone tries a TLS handshake, which only works with its key and never sends it.
- **Then:** the connection becomes the control connection. After the first `ok`, the microphone stores the address. It keeps the one from the setup as well, and tries the one that worked last first.

This also works while muted, but not across networks. A microphone on another network needs the receiver's address in its setup. With an address outside its own subnet, it never searches.

## Setup over USB

The [setup page](https://groovesignal.com/setup/) and `scripts.configure --usb` send one line over the USB serial port, at 115200 baud:

```
setup <Wi-Fi name in hex> <Wi-Fi password in hex> <address> <port> <key>
```

For the Wi-Fi `Home` with the password `password`:

```
setup 486f6d65 70617373776f7264 192.168.1.20 8765 0123...
```

| Part | What it can be |
|---|---|
| Name | 1 to 32 UTF-8 bytes, as hex, without control characters |
| Password | 8 to 63 bytes, or a WPA key of 64 hex digits, as hex. Empty for an open Wi-Fi |
| Address | An IPv4 address, or empty to let the microphone find the receiver |
| Port | 1 to 65535 |
| Key | The microphone's key, 64 hex digits |

One space goes between the parts, so an empty part leaves two spaces in a row.

The microphone answers `setup ok`, stores everything and restarts in the same mute mode. If someone is holding the top button, it waits until they let go. If something is wrong, it answers `setup error: ` with the reason, and nothing has changed.

`setup?` asks how it's set up. The answer never has the password or the key in it:

| Answer | Means |
|---|---|
| `setup none` | Not set up yet |
| `setup stored wifi=on receiver=192.168.1.20 port=8765 name=Home` | Set up, and on the Wi-Fi |

It says `compiled` instead of `stored` for built-in values, `receiver=automatic` without an address, and `wifi=off` when not connected.

The microphone also prints its log on this port, so skip the lines that don't start with `setup`. Send an empty line first, in case half a line is still waiting.

## Updates over Wi-Fi

The receiver has the microphone's firmware and its signature. When someone presses Update:

1. The receiver sends `update` on the control connection.
2. The microphone closes the listening connection, which stops its codec, and opens one with `GRUPD1`.
3. The receiver sends 113 bytes, and then the firmware:

   | Part | Bytes |
   |---|---|
   | Firmware number | 4 |
   | Size | 4 |
   | SHA-256 | 32 |
   | Size of the signature | 1 |
   | Signature, filled up with zeros | 72 |

4. The microphone hangs up without writing anything unless the number is higher than its own, the size fits and the signature is right.
5. It writes the firmware into the program slot that isn't running, checks its SHA-256 and starts it.

The signature is ECDSA P-256 with SHA-256, in DER. It's for five lines of text without a newline at the end: `GrooveSignal firmware`, the board `atom-voices3r`, the number, the size, and the SHA-256 in hex. The public key is built into the firmware.

New firmware is on trial at first. It only stays once it has run for a minute, has the control connection, and has heard something other than silence (not needed while muted). If it restarts before that, or hasn't managed it after 5 minutes, the microphone goes back to the old version. The bootloader and the partition table are never touched, so installing over USB always works.

Muting works throughout. While `hard_muted`, the microphone takes no update, and holding the top button during one ends it.

The update state in the `state` line is one word:

| Word | Means |
|---|---|
| `ready` | It can take an update |
| `fixed` | It has no public key built in, so only over USB |
| `installing` | It's fetching one |
| `trial` | The new firmware is on trial |
| `returned` | The last one didn't pass its trial |
| `failed` | The download was incomplete, or couldn't be stored |
| `refused` | The receiver had nothing this microphone may take |

## Old and new versions

The receiver and the firmware can have different versions, so these rules hold from the first release on:

- **Never change** the control connection, the update state in its `state` line, `GRUPD1`, the 113 bytes, the signed text, the signing key or the partition table. You may only add to them. Then muting and updating work between any two versions.
- Both sides skip words on the control connection that they don't know. Before the receiver sends a new word that matters, it checks the firmware number.
- New firmware can come after any older one, so it has to read what every older one stored.
- When the listening connection changes, it gets a new number (`GRMIC3`), and a new receiver still takes the one before.

If the listening versions don't match, muting and updating still work:

- **Firmware too old or too new:** the receiver hangs up, and logs `refused` with which side to update, at most once in 10 minutes.
- **A receiver that doesn't know `GRMIC2` yet:** it never says `ok`. The microphone doesn't listen, and tries again after 5 seconds.

Before a release, try the new receiver with the last released firmware, and the new firmware with the last released receiver.
