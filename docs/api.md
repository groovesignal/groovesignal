# API

Get what's playing from the receiver, for your own display or home automation. If you allow it, scripts can also mute the microphone and change albums.

## Your first request

1. In Settings, turn on **API** under Access and copy the key, which is shown only once.
2. Ask what's playing, with your receiver's address and your key:

   ```sh
   curl -H "Authorization: Bearer YOUR-KEY" http://192.168.1.20:8080/api/now
   ```

You get this and more:

```json
{
 "title": "Quarter Past",
 "artist": "The Example Trio",
 "album": "After Eleven",
 "cover": "https://coverartarchive.org/release-group/.../front-250",
 "state": "confirmed",
 "playing": true,
 "position": 22.0,
 "microphone": "unmuted"
}
```

The key can only read, unless you turn on **Allow changes with the key**. Don't build on addresses that start with `/page/`. They can change with any version.

## A display in a few lines

This prints each new song:

```python
import json, time, urllib.request

request = urllib.request.Request("http://192.168.1.20:8080/api/now", headers={"Authorization": "Bearer YOUR-KEY"})
last = None
while True:
    now = json.load(urllib.request.urlopen(request, timeout=10))
    song = (now["title"], now["artist"]) if now["playing"] else None
    if song != last:
        print(" - ".join(song) if song else "(nothing playing)", now.get("cover") or "")
        last = song
    time.sleep(5)
```

Or get every change live:

```sh
curl -N -H "Authorization: Bearer YOUR-KEY" http://192.168.1.20:8080/api/events
```

`cover` is the picture on the internet. `saved_cover` is the receiver's own copy, as a path to put after its address, such as `http://192.168.1.20:8080`. With someone's own picture as the cover, `cover` stays Shazam's. Loading it needs no key, unless every page asks for the password.

## Mute and unmute

This needs **Allow changes with the key**.

```sh
curl -X POST -H "Authorization: Bearer YOUR-KEY" http://192.168.1.20:8080/api/mute
```

`/api/unmute` works the same way. `409` with the error `hard_muted` means that someone held the microphone's top button for 2 seconds, and only that button can unmute it. `503` means the microphone isn't connected, and `504` that it didn't answer.

## Everything you can read

Times are UTC. `release_group` is an album's ID in MusicBrainz.

| Address | Gives |
|---|---|
| `/api/now` | [What's playing](#apinow) |
| `/api/events` | [Every change, live](#apievents) |
| `/api/history?limit=20` | Plays, newest first, 200 at most. `before=<id>` gives older ones. `removed` ones were taken off the Timeline |
| `/api/timeline` | The plays grouped [as on the Timeline](#apitimeline). `before=<next>` gives older ones |
| `/api/albums` | Your saved albums, with `songs`, what they're shown as (`disc`), your `copies`, when they `last` played and, for a record without picked copies, how many songs are on each of its `sides`. `songs` are the ones on the copy that played last; `songs_on` is its place in `copies`, counted from 0, once that's known. A record whose sides are known also has `on_sides`, how many of the songs are on each side, `others`, the album's songs that aren't on it, and `inferred`, true when the order of the songs is from another version. A title is `""` while nobody knows the song. `discogs` has the links to the records you picked there |
| `/api/status` | The microphone, recognition, history, version and memory |
| `/api/log?limit=100` | What the receiver did lately, oldest first, 500 at most. `since=<id>` gives only newer ones. After a restart, the IDs start again at 1 |

### /api/now

**Always there:**

| Field | What it is |
|---|---|
| `playing` | False 90 seconds after the last match, or when the microphone stops |
| `listening` | It's looking for a song |
| `stumped` | There's steady sound, but Shazam doesn't know it |
| `probably` | A guess at the next track while `stumped` or looking, or null |
| `unreachable` | The last lookup got no answer |
| `quiet` | It's suddenly far softer than the song, as when you lift the needle, or it's time to turn the record |
| `spinning` | How many minutes a record had been turning in its last groove when that was noticed, or null |
| `microphone` | `unmuted`, `muted`, `hard_muted`, `offline`, or null |
| `muted_after` | It muted itself after this many minutes without music |
| `seasonal`, `lockscreen`, `pages` | Only for the receiver's own pages |

**The song.** Missing until something has played since the receiver started, so check `playing` first.

| Field | What it is |
|---|---|
| `title`, `artist`, `album` | The song |
| `cover`, `saved_cover` | See above. The second is null without a copy |
| `year` | When the album first came out, for a saved one, or null |
| `release_group` | The album, once known. Until then `cover_group` is the one whose cover still shows |
| `state` | `candidate` after one answer from Shazam, `confirmed` when it's sure |
| `position`, `length` | Seconds into the song, while it plays, and the song's length, if known |
| `started`, `heard`, `heard_ago` | When it was first and last heard, and the seconds since |
| `music_since` | When this stretch of music began, breaks up to 10 minutes included |
| `track_id`, `isrc`, `artwork`, `offset` | From Shazam: its ID, the recording's code, its cover, and the position at the last match |

**The record, CD or tape.** Missing at first too. `place` and `flip` need the flip countdown.

- `disc`: what the page shows sliding out of the cover: `record`, `cd`, `stream`, `cassette`, `minidisc`, or null for the cover alone
- `place`: `side` (null for a CD), `track`, and `of` (the number of tracks)
- `flip`: `left`, the seconds until the side is over (below 0 when it is), `about`, only there (true) while that's a guess because the songs to come aren't known yet, its `length`, `last_song`, and what comes `then`:
  - `flip`: turn the record over
  - `change`: put on the next record
  - `last`: all sides are played
  - `side`: this is the last side, but you didn't start at the first
  - `end`: the album is over
- `copies`: if you own several, the album, the `list`, and which one is `playing`, counted from 0
- `album_position`, `album_length`: seconds, only for a cassette

### /api/events

[Server-Sent Events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events): `now` at once and after every change, with the fields of `/api/now` except `pages`, and the events of the log. `?level=1` adds the sound level every second. After 32 open connections, the next one gets `503`.

### /api/timeline

Each of the `items` has a `type`, `song` or `album`. An album has its `songs`, and while it plays, `ends` and `upcoming` (its next track). `discogs` is as in `/api/albums`. Each song's `how` says why it's there:

- `album`: it matched the album
- `own`: it belongs to the album, but showed another cover when it played
- `other`: a song in between that didn't match
- `unheard`: on the album, but not heard; it has no times. With `played`, there was time for it, so it probably played without being recognized

## Change albums and plays

All of these need **Allow changes with the key**, the `GET` ones too. IDs come from `/api/history` and `/api/timeline`. Send JSON, 1,024 bytes at most.

**Albums**

| Request | Does |
|---|---|
| `GET /api/albums/find?q=<text>` | Finds albums to save, by title, artist, barcode or link. `&wide=1` includes singles and bootlegs |
| `POST /api/albums/<release_group>` | Saves the album, with the cover it last showed. `{"cover": "<id>"}` changes the cover |
| `DELETE /api/albums/<release_group>` | Unsaves it. `POST` with `{"undo": true}` right after brings it back |
| `GET /api/albums/<release_group>/covers` | The covers to choose from |
| `POST /api/albums/<release_group>/picture` | Makes a picture of your own the cover of a saved album. The body is the JPEG itself, up to 2 MB |
| `POST /api/albums/<release_group>/disc` | `{"disc": "cd"}` sets what it's shown as. `{"disc": null}` forgets that, and your copies |
| `GET /api/albums/<release_group>/copies` | The copies of a saved album, which ones you `have`, which are `typed` (in no known edition), and what your plays say about yours (`detected`). While no vinyl edition is known and you haven't picked a copy, this asks MusicBrainz again. `learning` is true while the songs of the record you picked still have to be learned from playing it, `another` when the last listen says that yours is another version, `misfit` when the numbers someone entered don't fit where the record was turned, `halved` when they look like the songs of each record, not of each side |
| `POST /api/albums/<release_group>/copies` | `{"copies": [{"kind": "record", "sides": [3, 3, 3, 4]}]}` sets the ones you own, all of them each time. A record can have any sides, also ones no database has. For a CD or a `stream`, `sides` is `[]`. `{"playing": 1}` says which of them plays now, counted from 0. `{"changer": true, "copy": 0}` says that the first and last side of a copy share a record, as in sets for a record changer. Both count in the order of `copies` in `/api/albums` |

**Plays.** For several at once, put commas between the IDs.

| Request | Does |
|---|---|
| `DELETE /api/plays/<ids>` | Takes plays off the Timeline |
| `POST /api/plays/<ids>` | Puts them back |
| `GET /api/plays/<ids>/albums` | Albums these plays may be from, the best first. `?q=` searches instead, `?known=1` doesn't ask MusicBrainz, `?near=<ids>` tells which plays around them are on each album too. `?discogs=1` with `?q=` searches Discogs, and `?discogs=<release_group>` gives the songs of a record found there |
| `POST /api/plays/<ids>/album` | `{"release_group": "<id>"}` puts the plays on that album. Add `"all": true` for songs that aren't on its track list, and `"save": true` to save it. An album from Discogs is always saved. With `"all"`, `?near=<ids>` gives plays that are on the album already: they tell which track a song Shazam names wrong is. `{"release_group": null}` makes them single songs |

The last one answers with an `undo` key. Send `{"undo": "<key>"}` to the same address to take it back, until the receiver restarts.

## Errors

Errors come as `{"error": "..."}`:

- `401`: no key, a wrong one, or a change to albums or plays while **Allow changes with the key** is off
- `403`: the API is off
- `404`: not found, which is also the answer to `/api/mute` and `/api/unmute` while that switch is off
- `429`: five wrong keys while trying to change something; wait a minute
- `502`: for example, MusicBrainz didn't answer

## From a web page of your own

To let a page of your own read the API, put its address in `.env`:

```sh
GROOVESIGNAL_API_CORS=http://pi.local:3000
```

Put spaces between several, or use `*` for any. Such a page can only read.

## Settings in .env

The switches in Settings are also [in `.env`](server.md#all-settings). Two more things are only there:

- `GROOVESIGNAL_API=open`: reading needs no key, unless every page asks for the password. If you reach the receiver by a domain name, sign in to GrooveSignal under that name once first.
- `GROOVESIGNAL_API_CONTROL_TOKEN_FILE`: a file for a second key, made by the receiver, which may change things whenever the API is on.
