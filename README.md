# GrooveSignal

**Put on a record, and its cover shows up on your TV, tablet or phone, along with the song. GrooveSignal can also tell you when to flip it.**

**Website:** [groovesignal.app](https://groovesignal.app/)

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/page-watch.webp">
  <img src="docs/images/app.webp" alt="Five pictures of the app, one after another: the cover and the song on a TV, when to flip the record on a phone, a CD and a tape, the timeline of what you played, and your saved albums">
</picture>

A small microphone near your speakers listens to the music. Nothing gets plugged into your stereo, so it works with any turntable, and with CDs, streaming and music on TV too.

It's free, and you don't need an account. This is a beta, so expect a few rough edges.

## How it works

<picture>
  <source media="(max-width: 600px)" srcset="docs/images/flow-tall.svg">
  <img src="docs/images/flow.svg" alt="You play a record, the microphone hears it and sends a fingerprint to your computer, which finds the song. You see the cover on a TV, phone, tablet or Tuneshine">
</picture>

- **The microphone** turns the music into a fingerprint, a short code that's enough to recognize a song. The sound itself never leaves it.
- **The receiver** is a program on a computer in your home. It looks up the fingerprint with Shazam, finds the album in the music database MusicBrainz, and makes a web page with the cover.

You can open that page on anything at home that has a web browser. If you have a [Tuneshine](docs/using.md#tuneshine), a small LED display for album covers, it can show there too. [See the full picture](docs/privacy.md#what-leaves-my-home)

## What you need

![The four things you need: the microphone, a USB-C cable with a charger, a computer, and 2.4 GHz Wi-Fi](docs/images/need.svg)

- **The microphone:** an M5Stack Atom VoiceS3R, model C126-ECHO. It's around $35 [on Amazon](https://www.amazon.com/dp/B0GZDJVP9S), or around $15 plus shipping at [M5Stack's own store](https://shop.m5stack.com/products/atom-echos3r-smart-speaker-dev-kit). Some stores still call it the Atom EchoS3R. The older Atom Echo doesn't work.
- **A USB-C cable** that carries data, and a USB charger. Many cables can only charge.
- **A 64-bit computer.** One that's always on is best, such as a Raspberry Pi or a home server. A desktop Mac or PC works too, as long as it doesn't go to sleep. A laptop usually does when you close the lid.
- **Internet and 2.4 GHz Wi-Fi,** which most home routers have. The microphone can't use 5 GHz.
- **Chrome or Edge** on a computer, to set up the microphone.
- **A web browser on your TV,** if you want the cover there. Samsung, LG and Fire TV usually have one. On Google TV, use TV Bro, a free browser made for a TV remote. Roku and Apple TV don't have a good one, but a phone or tablet works too. [More about TVs](docs/using.md#on-a-tv-or-tablet)

**Before you buy:** GrooveSignal uses Shazam unofficially. If Shazam ever blocks it, GrooveSignal can't recognize songs until someone finds another way. [More about Shazam](docs/privacy.md#shazam)

## Set it up

Pick a computer to run the receiver:

**[Mac](docs/guide-mac.md)** · **[Windows PC](docs/guide-windows.md)** · **[Raspberry Pi](docs/guide-raspberry-pi.md)** · **[Synology NAS](docs/guide-synology.md)** · **[Unraid](docs/guide-unraid.md)** · **[Linux server](docs/guide-linux.md)**

If you're not sure which one, [Getting started](docs/getting-started.md) helps you choose.

### Quick start with Docker

This is the short version, if you already use Docker. On a Raspberry Pi or a server, put `sudo` in front.

1. Start the receiver:

   ```sh
   docker run -d --name groovesignal --restart unless-stopped -p 8080:8080 -p 8765:8765 -v groovesignal-data:/data ghcr.io/groovesignal/groovesignal
   ```

2. Open `http://localhost:8080` in Chrome or Edge. If the receiver is on another computer, use its address, such as `http://192.168.1.20:8080`.
3. Follow the welcome page. You choose a password, connect the microphone over USB, and give it your Wi-Fi and a key that the page shows.
4. Plug the microphone in near your speakers and press the button on top, because it starts muted. Play something you know. It usually shows up within a minute.

For ports, Docker Compose and every setting, see [Docker Compose and settings](docs/server.md). If something doesn't work, see [Problems](docs/problems.md).

## What it can do

![The timeline: albums with their covers and songs, newest first, and single songs in between](docs/images/page-timeline.webp)

- **[Timeline](docs/using.md#timeline)** shows the songs you played, grouped by album. The first few songs may show the wrong cover, because the same song is often on several albums. You can fix that there.
- **[Scrobbling](docs/using.md#listenbrainz-and-lastfm)** is optional. It sends the songs you play to ListenBrainz or Last.fm, even from vinyl.
- **[Saved albums](docs/using.md#save-an-album)** are recognized from the first song, and can [count down to the flip](docs/using.md#when-to-flip-it).
- **[Discogs](docs/using.md#discogs)** is optional. It finds your exact record, what's on each side, and albums that MusicBrainz doesn't have.
- **Your phone** can show the song on its [lock screen](docs/using.md#on-your-phones-lock-screen), and [alert you](docs/phone.md#alerts-when-a-record-is-left-spinning) when a record is left spinning.
- **[Backups](docs/updates.md#back-up-and-restore)** are one click in Settings. GrooveSignal also makes a copy every day and keeps the last 7.

Live recordings, classical, rare records and people talking over the music are harder to recognize. [What helps](docs/problems.md#when-it-works-less-well)

## Privacy

GrooveSignal doesn't record you. But if you talk near the microphone, a fingerprint of that can go to Shazam too. Press the button on top of the microphone to mute it. If you hold it for 2 seconds, only that button can unmute it.

Your history stays on your own computer. Anyone on your home network can see it unless you change that in Settings. Don't open GrooveSignal to the internet. [Privacy](docs/privacy.md) has the details.

## Guides

- [Getting started](docs/getting-started.md): which computer to choose
- [Using GrooveSignal](docs/using.md): the pages, your TV, albums and the flip countdown
- [On your phone or tablet](docs/phone.md): add it to an iPhone, iPad or Android phone
- [Problems](docs/problems.md): no page, no song, the wrong album, and how to ask for help
- [Updates and backups](docs/updates.md): also for a forgotten password, new Wi-Fi or another computer
- [Privacy](docs/privacy.md): what goes where, and who can see it
- [How it finds songs and albums](docs/matching.md)

Optional:

- [Set up HTTPS](docs/https.md): a secure address, for phone alerts without an extra app
- [Docker Compose and settings](docs/server.md): ports and every setting, for servers

For developers:

- [API](docs/api.md): build your own display
- [Developing](docs/developing.md): run it from source, build the firmware
- [Protocol](docs/protocol.md) and [hardware](docs/hardware.md): the microphone in detail

## Support GrooveSignal

If you enjoy GrooveSignal, you can support it here:

<a href="https://ko-fi.com/groovesignal"><img src="docs/images/kofi-button.png" alt="Ko-fi" width="132"></a> <a href="https://buymeacoffee.com/groovesignal"><img src="docs/images/buymeacoffee-button.png" alt="Buy Me a Coffee" width="216"></a>

## License and credits

GrooveSignal is free software under the [GPL-3.0](LICENSE). Copyright (C) 2026 the GrooveSignal authors.

The license covers the code, not the GrooveSignal name and logo. If you share a changed version, please give it its own name and logo.

Song recognition builds on [SongRec](https://github.com/marin-m/SongRec) by Marin Moulinier ([license](scripts/songrec/LICENSE)). Albums come from [MusicBrainz](https://musicbrainz.org) and covers from the [Cover Art Archive](https://coverartarchive.org).

This is a hobby project. It isn't made or approved by Shazam or any other company named here.
