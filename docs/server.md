# Docker Compose and settings

To install GrooveSignal on a server, follow the [Linux guide](guide-linux.md).

| What | Details |
|---|---|
| TCP port 8080 | The web pages and the API |
| TCP port 8765 | The microphone. The connection is encrypted with the microphone's key |
| Volume `/data` | Songs, albums, covers and settings |
| User | 65534, not root |
| Memory | 256 MB at most, with the project's Compose file |
| HTTPS | Optional, with the add-on or [your own reverse proxy](https.md#with-your-own-reverse-proxy) |
| Internet | Only outgoing. [What goes where](privacy.md#what-leaves-my-home) |

## Update

Run this in the folder with `compose.yaml`. Your songs, albums and settings stay.

```sh
sudo docker compose pull && sudo docker compose up -d --wait
```

Settings then tells you if there's [an update for the microphone](updates.md#the-microphone) too.

To delete old versions:

```sh
sudo docker image prune -f --filter label=org.opencontainers.image.source=https://github.com/groovesignal/groovesignal
```

To stay on one version, or go back to one, put `GROOVESIGNAL_VERSION=0.1.0` in `.env` and run the update command again. For the newest version, take the line out and run it once more.

If it says `unhealthy`, `sudo docker logs --tail 5 groovesignal` usually tells you why.

[Backups](updates.md#back-up-and-restore) and [a forgotten password](updates.md#forgot-the-password) work as on any computer, with `sudo` in front of each command. Keep a copy of `.env` too.

`docker compose down -v` deletes your songs, albums and settings. Without `-v`, they stay.

## Move to Docker Compose

If you started GrooveSignal with the `docker run` line from a guide, remove it first with `sudo docker rm -f groovesignal`, then follow the [Linux guide](guide-linux.md#2-start-groovesignal). Your data stays.

## Microphone on its own network

A microphone on a separate network, such as one for smart home devices, can't find the receiver on its own. Type the receiver's address on the setup page, and let the microphone reach it on TCP port 8765.

If a Tuneshine on that network loads its covers from the receiver, it needs TCP port 8080.

## All settings

Most settings are easier on the Settings page. With Compose, you can also put them in `.env`, one on each line, such as `GROOVESIGNAL_FLIP=on`. If a value has a `$`, a `#` or a space, put it in single quotes. Then run `sudo docker compose up -d --wait`. A restart isn't enough.

On a Synology, GrooveSignal doesn't read `.env`. Put settings in the project's text instead, right above the first `volumes:`, with the value in quotes:

```yaml
    environment:
      GROOVESIGNAL_FLIP: "on"
```

Then build and start the project again, as for [an update](guide-synology.md#good-to-know). On Unraid, add a Variable with the setting's name as the key.

### Only in .env

Except for the key, these only work with the project's own `compose.yaml`. Anywhere else, including a Synology, change a port with the first number of its pair, such as `8081:8080`. For a version, add it to the image's name, such as `ghcr.io/groovesignal/groovesignal:0.1.0`.

| Setting | What it is |
|---|---|
| `GROOVESIGNAL_WEB` | The address and port of the web pages. `0.0.0.0:8080` is port 8080 for your whole network. If you leave it out, there are no pages and no API |
| `GROOVESIGNAL_PORT` | The microphone's port, normally 8765. If you change it, set up the microphone again |
| `GROOVESIGNAL_BIND` | Normally left out. With one of the server's own addresses, the microphone's port only answers there. If that address changes, change it here too |
| `GROOVESIGNAL_PSK` | The microphone's key. Normally left out, and the receiver makes one. To use your own, enter 64 characters from 0-9 and a-f, such as from `openssl rand -hex 32`. The welcome page can't set the password then. Use [the command](updates.md#forgot-the-password) or `GROOVESIGNAL_PASSWORD` |
| `GROOVESIGNAL_VERSION` | The version to stay on, such as `0.1.0` |

### Also on the Settings page

A value in `.env` wins, and the page shows it as locked. Without Compose, add `-e NAME=value` right after `docker run`.

| On the page | In `.env` |
|---|---|
| Mute when the music stops | `GROOVESIGNAL_MUTE_AFTER`: minutes, 1 to 1440, or `off`. The page only offers 5 minutes to 1 hour |
| Record left spinning | `GROOVESIGNAL_SPINNING_AFTER`: minutes, 1 to 1440, or `off` |
| Record left spinning, send to ntfy | `GROOVESIGNAL_NTFY`: a topic, such as `https://ntfy.sh/my-topic` |
| Album covers: match whole albums, or show each song | `GROOVESIGNAL_MODE`: `albums` or `songs` |
| MusicBrainz: my own server | `GROOVESIGNAL_MUSICBRAINZ`: such as `http://192.168.1.30:5000/ws/2` |
| Keep every album open | `GROOVESIGNAL_OPEN_ALBUMS`: `on` or `off` |
| What I play | `GROOVESIGNAL_DISCS`: one or more of `record,cd,stream,cassette,minidisc` |
| I mostly play | `GROOVESIGNAL_DISC`: one of `record`, `cd`, `stream`, `cassette` or `minidisc` |
| Now playing page | `GROOVESIGNAL_WATCH`: `cover`, `album` (as on the timeline), `record`, `cd`, `stream`, `cassette` or `minidisc` |
| Flip countdown | `GROOVESIGNAL_FLIP`: `on` or `off` |
| Phone lock screen | `GROOVESIGNAL_LOCKSCREEN`: `on` or `off` |
| Seasonal effects: light snow from December 20 to January 1 | `GROOVESIGNAL_SEASONAL`: `on` or `off` |
| Snow all winter: until the end of February | `GROOVESIGNAL_WINTER`: `on` or `off` |
| Tuneshine | `GROOVESIGNAL_TUNESHINE`: its address, such as `http://192.168.1.50` |
| Load covers from this receiver | `GROOVESIGNAL_URL`: the receiver's own address, such as `http://192.168.1.20:8080` |
| After the music stops, keep the cover for | `GROOVESIGNAL_TUNESHINE_HOLD`: 30 to 3600 seconds |
| Stored covers, use up to | `GROOVESIGNAL_COVERS_LIMIT`: 100 to 100000, in MB |
| Web pages | `GROOVESIGNAL_PAGES`: `on` or `off` |
| Ask for the password on every page | `GROOVESIGNAL_ASK_PASSWORD`: `on` or `off` |
| API | `GROOVESIGNAL_API`: `off`, `on` or `open`. With `open`, reading needs no key, unless every page asks for the password |
| Key | `GROOVESIGNAL_API_KEY`: at least 16 characters |
| Allow changes with the key | `GROOVESIGNAL_API_CONTROL`: `on` or `off` |
| Password | `GROOVESIGNAL_PASSWORD`: at least 8 characters, stored here in plain text. If you take it out, set a new one right away. Until then, whoever opens the page first can choose it |

You can only connect ListenBrainz, Last.fm and Discogs on the page. Settings for experiments are in [Developing](developing.md#more-settings).

## Only a Tuneshine, no web pages

In `.env`, leave out `GROOVESIGNAL_WEB`, and set `GROOVESIGNAL_TUNESHINE` and a key of your own in `GROOVESIGNAL_PSK`. There's no welcome page then, so open the [setup page](https://groovesignal.app/setup/) yourself and enter the same key there.
