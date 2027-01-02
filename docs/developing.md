# Developing

| Folder | What's in it |
|---|---|
| `backend/` | The receiver and its web pages, in Python with only the standard library |
| `firmware/` | The microphone, in C++ with PlatformIO |
| `https/` | The add-on for HTTPS with DuckDNS |
| `deploy/` | A systemd service for a receiver without Docker |
| `scripts/` | Pairing, a stand-in for the microphone, signing, and album tests |
| `tests/` | The tests |
| `docs/` | These guides, the website and the setup page |

See also [the protocol](protocol.md) and [the rules for songs and albums](matching.md).

## Try the receiver without a microphone

You need Python 3.13 or newer, built with TLS-PSK. This prints nothing when it's fine:

```sh
python3 -c 'import ssl; assert ssl.HAS_PSK'
```

In the project folder, this starts a receiver and sends it 4 seconds of silence and 4 of a tone. Nothing goes to Shazam.

```sh
(
  export GROOVESIGNAL_PSK="$(openssl rand -hex 32)" GROOVESIGNAL_RECOGNITION=off
  python3 -m backend.receiver &
  sleep 3
  python3 -m scripts.send silence
  python3 -m scripts.send tone
  kill $!
)
```

The receiver should print `connected` and then `disconnected` with `"gaps": 0`, once for each of the two.

### Keep it running, with the pages

```sh
export GROOVESIGNAL_PSK="$(openssl rand -hex 32)" GROOVESIGNAL_WEB=127.0.0.1:8080 GROOVESIGNAL_API=open GROOVESIGNAL_RECOGNITION=off
python3 -m backend.receiver &
```

Open `http://127.0.0.1:8080/watch`, and use `scripts.send` in the same terminal. Nothing is stored, and `kill %1` stops the receiver. To watch the sound levels, leave this running in a second terminal. During the tone it shows a `level` every second with a `peak` of 8192:

```sh
curl -N 'http://127.0.0.1:8080/api/events?level=1'
```

To send real sound, pipe it in as 16 kHz mono, which needs numpy. A frame is 40 ms, so this sends 40 seconds:

```sh
ffmpeg -i song.wav -ar 16000 -ac 1 -f s16le pipe:1 | python3 -m scripts.send stdin --frames 1000
```

Without `GROOVESIGNAL_RECOGNITION=off`, the fingerprints go to Shazam and you see the song.

## Tests

```sh
python3 -m unittest discover -s tests
```

Without numpy a few are skipped. After a change to how albums are matched or grouped, also run:

```sh
python3 scripts/replay_albums.py
```

This plays the albums in `tests/replay_albums.json` in many ways, and fails when something got worse. The first time takes minutes.

- `--few` tests with the limits of the public MusicBrainz server, which most receivers use. Run it both ways.
- `--accept` keeps the new result as the one to compare with.
- `--add http://receiver:8080` adds albums your own receiver recognized. It needs the [API](api.md) key in `GROOVESIGNAL_API_KEY`.

`scripts/listen_albums.py` does the same with 1,000 random albums. That's hundreds of thousands of lookups the first time, so only use it with a MusicBrainz server of your own:

```sh
python3 scripts/listen_albums.py --musicbrainz http://mirror:5000/ws/2 --out new.json
```

## Why did it pick that album?

Someone's log file (Settings, **Download log**) is enough to find out. This plays their songs through today's code again:

```sh
python3 scripts/trace_log.py groovesignal-log.txt --album https://musicbrainz.org/release-group/...
```

For each song, it shows what Shazam said, the album they saw and why, the one that would show today, and which other albums have the song. `--album` is the one they really played. With it, the last line is a verdict:

| Verdict | Means |
|---|---|
| `right` | It showed their album, at least from some song on |
| `fixed` | They saw another album, and today it shows theirs |
| `musicbrainz` | MusicBrainz doesn't have most of the songs on that album |
| `few-songs` | Fewer than three songs of the album were heard |
| `matching` | It should have worked. This one is worth a look, and the album belongs in `tests/replay_albums.json` |

The log doesn't list which albums they had saved, only those that came up. `--saved` adds others.

## Run it from source, with a microphone

Docker is the supported way. Without it:

1. Run `python3 -m scripts.configure`, which makes the key and writes `.env`. Then [build and flash the firmware](#build-the-firmware).

2. Load the settings and start the receiver:

   ```sh
   mkdir -p -m 700 ~/.groovesignal
   set -a
   . ./.env
   GROOVESIGNAL_BIND=0.0.0.0                                  # or the microphone can't reach the receiver
   GROOVESIGNAL_HISTORY=~/.groovesignal/history.db            # or nothing you play or set is kept
   GROOVESIGNAL_CONTROL_SOCKET=~/.groovesignal/control.sock   # for the commands below
   set +a
   ulimit -c 0
   python3 -m backend.receiver
   ```

### Commands on the receiver

The receiver takes one command per connection on the Unix socket `GROOVESIGNAL_CONTROL_SOCKET` (mode 600). The client for it is `backend.control`:

```sh
python3 -m backend.control password --socket ~/.groovesignal/control.sock
```

| Command | What happens |
|---|---|
| `status`, `mute`, `unmute` | It answers with one line of JSON, such as `{"ok": true, "online": true, "mode": "unmuted"}` |
| `password` | It asks for a new password for the pages. The client sends only its hash, and the log gets only the word `password` |

Errors are `offline`, `hard_muted`, `timeout`, `bad request` and `unknown command`.

### As a service

Use [deploy/groovesignal.service](../deploy/groovesignal.service) for systemd. It runs `backend/` from `/opt/groovesignal` with `/usr/bin/python3.13`. Put the microphone's key and `GROOVESIGNAL_BIND=0.0.0.0` in `/etc/groovesignal/groovesignal.env` (owned by root, mode 600). Copy `backend/` to `/opt/groovesignal` and the service file to `/etc/systemd/system`. To update, copy both again. Either way, then run:

```sh
sudo systemctl daemon-reload
sudo systemctl enable groovesignal
sudo systemctl restart groovesignal
```

### Move to Docker later

On Linux, stop the old receiver and copy its `history.db` into the folder with `compose.yaml`. If a `history.db-wal` is still next to it, copy that too and name both in the `tar` command. Put the old `GROOVESIGNAL_PSK` in the new `.env`, or you have to set up the microphone again. Start GrooveSignal in Docker once, then run:

```sh
sudo docker compose stop
sudo docker run --rm -u 0 --volumes-from groovesignal --entrypoint sh ghcr.io/groovesignal/groovesignal -c "rm -f /data/history.db-wal /data/history.db-shm"
sudo tar -c --owner=65534 --group=65534 --mode=600 history.db | sudo docker cp - groovesignal:/data
sudo docker compose start
```

## Build the firmware

The [setup page](https://groovesignal.app/setup/) installs the finished firmware. To build it yourself:

```sh
python3 -m venv .venv   # 3.13 is what the releases use
.venv/bin/pip install platformio==6.1.18
.venv/bin/pio run -d firmware
```

There are two ways to give the microphone its Wi-Fi and its key:

- **Over USB, after flashing.** Use the setup page or `.venv/bin/python -m scripts.configure --usb`.
- **Built in.** Run `python3 -m scripts.configure` before you build. It asks for your Wi-Fi, makes the key, and writes `.env` and `firmware/include/local_config.h`. It refuses when `.env` already has a key or that header exists. The build then has your Wi-Fi password in it, so don't share it. **Remove my details** on the setup page doesn't take it out.

Values sent over USB win over built-in ones, and they stay when you flash again.

### Flash it

This replaces what's on the microphone.

1. Connect the microphone over USB.
2. Hold the side button until the green light comes on, and let go.
3. Run:

   ```sh
   .venv/bin/pio run -d firmware -t upload
   ```

**If it picks the wrong port,** name the right one:

```sh
.venv/bin/pio device list
.venv/bin/pio run -d firmware -t upload --upload-port /dev/cu.usbmodem101
```

To read the microphone's log:

```sh
.venv/bin/pio device monitor --port /dev/cu.usbmodem101 --baud 115200
```

Another serial program has to switch DTR and RTS on when it opens the port, or the microphone restarts.

**If the upload breaks off on macOS,** flash slower and without the helper program:

```sh
.venv/bin/python ~/.platformio/packages/tool-esptoolpy/esptool.py --chip esp32s3 -p /dev/cu.usbmodem101 --before default_reset --after hard_reset --no-stub write_flash -z 0xe000 ~/.platformio/packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin 0x10000 firmware/.pio/build/voice_s3r/firmware.bin
```

Keep the `0xe000 ... boot_app0.bin` part. Without it, a microphone that was updated over Wi-Fi may keep starting its old program.

**If the new firmware doesn't work,** hold the side button again and flash one that did.

### Check it on the device

1. Press the top button, because a new microphone starts muted. Settings should show the microphone as connected, with a level bar that follows the music. With the [API](api.md) on, `clipped` in `/api/status` should stay 0.
2. Mute during music, and unplug it while muted. It should come back muted.
3. Hold the top button for 2 seconds. Unmuting from the page should be refused, also after unplugging.
4. Restart the receiver, then turn the Wi-Fi off and on. The microphone should come back each time.

**Two rules for any change to the firmware:** every mute stops the microphone's codec, and nothing remote may lift the 2-second mute.

### Sign it for updates over Wi-Fi

The microphone only takes [an update over Wi-Fi](protocol.md#updates-over-wi-fi) that's signed with the key whose public half is in `firmware/include/update_key.h`. This signing key is not the microphone's key. For your own builds, make your own, once:

1. Run `python3 -m scripts.sign_firmware --new-key` and choose a password. The private half goes to `~/.config/groovesignal`, never into Git. Keep a copy somewhere safe.
2. Build the firmware and install it over USB.

For every later version:

1. Raise `GROOVE_FIRMWARE` in `firmware/lib/update/update.h`. If you have a `firmware/include/local_config.h`, move it away, because signing refuses a build with your Wi-Fi in it. Then build.
2. Run `python3 -m scripts.sign_firmware`.
3. [Build the receiver's image](#build-the-docker-image) from this folder. Settings then offers the update.

Signing asks for the password, or runs the command in `~/.config/groovesignal/password-command`, such as `pass show firmware-key`.

A microphone with a built-in Wi-Fi and key keeps them through an update, unless you gave the receiver a name instead of an address in `local_config.h`.

## Build the Docker image

In a checkout, Compose needs a `.env`, so copy `.env.example` to `.env` if you have none. `REVISION` is what Settings and `/api/status` show as the version.

```sh
sudo REVISION=$(git rev-parse --short HEAD) docker compose up -d --build --wait
```

The add-on for [HTTPS](https.md) is Traefik with the two files in `https/`:

```sh
sudo docker build -t groovesignal-https https
```

## Releases

While GrooveSignal is in beta:

- The last number goes up with every normal update, such as from 0.1.0 to 0.1.1.
- The second goes up at a milestone, or when people have to do something themselves after the update, such as from 0.1.4 to 0.2.0.
- 1.0.0 ends the beta.

The microphone's firmware has its own number, which goes up by one each time the firmware changes.

### Nightlies

New work goes to the branch `next`, and so do pull requests. `main` is the last release, plus corrections to the guides and the website.

Each push to `next` runs the tests, then publishes the images as `nightly-unchecked` and starts them. If all of that works, the tag `nightly` moves to them. Otherwise it stays where it was. A nightly has the microphone firmware that was signed last.

When a fix is in, say so in its issue, add the label `fixed in nightly` and link to [how to get it](updates.md#try-the-newest-changes). Close the issue with the release.

### Make a release

Merge `next` into `main`. Don't squash it, or the next merge brings up the same changes again.

A tag such as `v0.1.0` makes a release. First:

- Test [old and new versions together](protocol.md#old-and-new-versions), both ways.
- Look for changes in SongRec since the commit named in `scripts/songrec/__init__.py`: to [the fingerprint](https://github.com/marin-m/SongRec/commits/master/songrec-python/src/songrec/fingerprinting) and to [how it contacts Shazam](https://github.com/marin-m/SongRec/commits/master/songrec/src/core/fingerprinting/communication.rs). Ours are in `firmware/lib/fingerprint` and `backend/recognition.py`. Take over what matters, test it, and write down the new commit.

If the firmware changed since the last release, sign the workflow's build, not your own:

1. Raise `GROOVE_FIRMWARE` and push. The workflow builds the firmware.
2. On the page of the run for `next`, download the file `setup`, unpack it, and run `python3 -m scripts.sign_firmware <folder>/firmware.bin`.
3. Commit `firmware/release` and push it.

Then write the release notes, as a draft release on GitHub with the new tag. Say what changed, and if the firmware has a new number, add a section such as "Microphone, version 8". Settings links to the list of all releases, so someone who skipped a few can read those too. Without a draft, the notes are `.github/release-notes.md` and a list of changes.

Push to `main` and wait until its run is green and has no warning to sign the firmware. Make the tag last and push it. The workflow goes on only while everything works:

1. It runs the tests, builds the firmware again and stops if it isn't exactly the signed one.
2. It publishes the images under their version, then downloads and starts them.
3. It publishes the release on GitHub with the firmware.
4. It moves `latest` to the new version, first for the images and then on GitHub, where the app looks for updates. Then it makes the website.

If it stops before step 4, `latest` and the website are still the version before. If it stops in step 4, run it again at once: one image can already be the new version. If the cause was outside the code, choose **Re-run failed jobs** on the page of the run. Otherwise correct the code and make a new version.

For a trial, use a tag such as `v0.1.0-rc1`. It does everything but step 4.

To correct a page of the website without a release, push it to `main`, then open **Actions**, **Website** and press **Run workflow**.

Make a release now and then even if nothing changed. That's how the images get security fixes for Python, Debian and Traefik.

## Look at the website and the guides

```sh
python3 scripts/preview_website.py
```

Then open `http://localhost:8000`. Open pages follow your changes. Links to GitHub show the README and guides about as they look there. With `--phone`, other devices on your network can open it too.

## The log

The receiver prints a line of JSON for everything it does, except the sound levels. The main events:

| `event` | What it means |
|---|---|
| `recognition` | An answer from Shazam, with one of the outcomes below |
| `album` | The album it chose, with the `reason` ([what they mean](matching.md#how-it-picks-the-album)) |
| `display` | `cover`, `track` (same cover, new song), `no_cover`, `yielded` (another app has the Tuneshine), `released`, `error` |
| `gap` | A pause, after which it looks again |
| `mode` | Muted or unmuted |
| `connected`, `disconnected` | The microphone started or stopped listening. `control_connected` and `control_disconnected` are about its other connection |
| `api_command` | Someone changed something through the API, or tried to |
| `runoff` | An experiment: whether it hears a record still turning in its last groove |

| `recognition` outcome | Means |
|---|---|
| `candidate` | The first answer. With `early`, it isn't shown yet, because the song before should still be playing |
| `new` | A second answer agreed, so the song counts as played |
| `counted` | The song counts as played without a second answer |
| `same` | The song goes on |
| `dropped` | The first answer was a mistake |
| `no_match` | Shazam doesn't know it |
| `discarded` | Muted meanwhile |
| `error` | No answer from Shazam. `backoff` follows while it waits before it asks again |
| `quiet`, `busy`, `no_fingerprint` | Not looked up: too soft, still busy with the last one, or the microphone had no fingerprint |

The file people download in Settings only gets the fields listed in `backend/logfile.py`. Never add one that can hold an address, a name or a key.

## What's stored

- **`history.db`** has the plays, saved albums, settings, the microphone's key and the password's hash.
- **`cache.db`**, next to it, has covers and answers from MusicBrainz, up to the limit in Settings (5 GB at first). It keeps 500 MB of the disk free and drops the least recently used first, and anything unused for 13 months. You can delete it while the receiver is stopped.

## More settings

For tinkering, on top of [the usual ones](server.md#all-settings):

| Setting | What it does |
|---|---|
| `GROOVESIGNAL_RECOGNITION=off` | Nothing is sent to Shazam |
| `GROOVESIGNAL_MIN_RMS` | Sound softer than this is never looked up (60) |
| `GROOVESIGNAL_GAP_RMS` | Sound softer than this is a pause between songs (100) |
| `GROOVESIGNAL_PROBE_SECONDS` | Also looks up only the last few seconds of a new song and logs whether that agrees |
| `GROOVESIGNAL_MUSICBRAINZ_INTERVAL` | Seconds between requests to MusicBrainz (1 for the public server, 0 for your own) |
| `GROOVESIGNAL_MUSICBRAINZ_CONTACT` | An email address or website, sent to MusicBrainz with each request |
| `GROOVESIGNAL_API_CORS`, `GROOVESIGNAL_API_CONTROL_TOKEN_FILE` | See the [API](api.md#settings-in-env) |
