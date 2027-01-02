# Privacy

## Can anyone hear my room?

GrooveSignal doesn't record you or let anyone listen in. The sound never leaves the microphone. It turns the sound into a fingerprint, a short list of the strongest tones. That's enough to recognize a song, but it's not a recording. The microphone sends your computer the fingerprint and how loud the room is, which shows when the music stops. Neither the microphone nor the computer keeps any sound.

If you talk near the microphone, a fingerprint of that can go to Shazam too. If you don't want that, mute the microphone.

[Can I trust the microphone?](#can-i-trust-the-microphone)

## How do I know it's muted?

The microphone has no light that shows it, but Now playing says **Microphone muted**.

To be sure without a screen, hold the top button for 2 seconds. That always mutes it, and it stays muted through a power outage. Only the same button can unmute it. A short press switches between on and muted.

## What leaves my home?

<picture>
  <source media="(max-width: 600px)" srcset="images/full-picture-tall.svg">
  <img src="images/full-picture.svg" alt="At home, you play a record. The microphone sends a fingerprint to the receiver, on a computer that stays on, which sends the cover to a TV, a phone, tablet or computer, and a Tuneshine. On the internet, Shazam gets the fingerprint and names the song, MusicBrainz gets the song and artist and finds the album, and Cover Art Archive sends the cover. ListenBrainz and Last.fm are optional and get the songs you played">
</picture>

That's what happens while music plays. Here are the details:

| Who | Gets |
|---|---|
| Shazam | Fingerprints with their time and length, random IDs, and a made-up location, time zone and phone model |
| MusicBrainz, to find the album | Song and album titles, artists and recording codes |
| Cover Art Archive, Apple and others that host covers | A request for the picture, sometimes from your browser or Tuneshine |
| GitHub, when you open Settings | Your browser asks for the newest version. GitHub also sees the address you open GrooveSignal at |

These get something only if you turn them on:

| Who | Gets |
|---|---|
| ListenBrainz and Last.fm | The songs you play |
| Discogs | What you search for there, which of its records you pick, play or look at, and the names of saved albums whose sides MusicBrainz doesn't know |
| The maker of your browser, for alerts | That there is an alert. The message is empty |
| ntfy, for alerts | That a record is still spinning, not what you played |
| DuckDNS and Let's Encrypt, for HTTPS | The name you chose. DuckDNS also gets your computer's address on your home network, such as `192.168.1.20` |

As with any website, they also see your home's internet address. Nothing goes to the people who make GrooveSignal.

When you set up the microphone, your Wi-Fi password goes to it over the USB cable, not to us.

## Can I trust the microphone?

Setting it up replaces the maker's software with ours, and [anyone can read our code](https://github.com/groovesignal/groovesignal/tree/main/firmware). The microphone looks for the receiver, the program on your computer, and only talks to it, not to the internet.

We can't check everything. The microphone is made by M5Stack, and its chip by Espressif, which owns most of M5Stack. Both are in China. The Wi-Fi part of our software comes ready-made from Espressif, and that code isn't public. We looked at four other small Wi-Fi microphones, and they all use the same chip, so they're in the same boat.

We found no reports of this microphone or its chip spying on anyone.

If you want to be extra careful:

- **Block its internet access** in your router, but let it reach your computer. The microphone doesn't need the internet, and even its updates come from the receiver.
- **Unplug it** when you don't use it. Muting is done by our software. Unplugged, it can't hear anything.

## Who can see my history?

It's on your own computer, not in the cloud. Normally, everyone on your home network can see what's playing and what you've played. Only someone with the password can change anything, or see the log and how loud the room is.

To hide it, open Settings and look under **Access**:

- **Ask for the password on every page** hides everything from people who don't have it. A Tuneshine then gets its covers from the internet.
- Turn off **Web pages** to hide every page except Settings, which always asks for the password.

The **[API](api.md)**, for other programs, is off until you turn it on there. Other programs then need its key to read what you've played, the log and how loud the room is, unless you [open it to everyone](server.md#also-on-the-settings-page) in `.env`. They can only change things if you allow that too.

If you give GrooveSignal a domain name, such as with [HTTPS](https.md), it asks for the password there until someone has signed in once. After that, that name works like the normal address.

Don't open GrooveSignal's ports to the internet. To see it from outside, use a VPN to your home.

## What's saved, and how do I delete it?

The receiver, the program on your computer, keeps the songs you played and when, your albums, covers (including your own pictures) and settings, and the microphone's key. If you use them, it also keeps your ListenBrainz, Last.fm and Discogs logins, and the names and addresses of the phones that get alerts. It never keeps sound or fingerprints. Docker keeps a log of songs, and of devices that changed something, until the next update.

- **One song or album:** removing it from the Timeline only hides it. It stays in the file on your computer.
- **Daily copies:** GrooveSignal keeps the last 7 daily copies of that file. If you restore a backup, it also keeps what was there before, for 30 days. What you delete or disconnect stays in those copies until they're gone.
- **Everything:** [remove GrooveSignal and its data](updates.md#remove-it), or follow the steps for [Unraid](guide-unraid.md#good-to-know). ListenBrainz and Last.fm keep what they already have.

The log you can download in Settings goes nowhere unless you share it. It has no passwords, keys, Wi-Fi details or addresses, and you can leave out the songs.

## The password

Choose it on the welcome page as soon as GrooveSignal runs. Until you do, anyone on your network could choose it. If you forget it, you can [set a new one](updates.md#forgot-the-password).

You stay signed in for 90 days. If you lose a phone or computer that was signed in, press **Sign out other devices** in Settings. The receiver stores only a scrambled form of the password. If you put it in `.env` instead, it's there in plain text.

## Your Wi-Fi password

The microphone stores your Wi-Fi password. Nobody can read it over the network, but someone who has the microphone could, with a computer and a USB cable.

- **Before you sell it or give it away,** connect it to a computer and open the [setup page](https://groovesignal.app/setup/). Hold the side button until the green light comes on, then press **Remove my details**, at the bottom. Your songs and albums stay on the receiver.
- **If it's lost or stolen,** change your Wi-Fi password.
- **If your router has a separate network for smart home devices,** you can put the microphone on that. It has to be able to [reach the receiver](server.md#microphone-on-its-own-network).

## Shazam

GrooveSignal uses Shazam unofficially. Apple, which owns Shazam, offers it for apps on phones and Apple devices, but not for a program like this. So GrooveSignal contacts Shazam the way the Shazam app on a phone does. We learned how from [SongRec](https://github.com/marin-m/SongRec), a free program by Marin Moulinier that has worked this way since 2020.

- Apple hasn't agreed to this. Shazam's terms say to use only Apple's own software.
- You don't need an account. If Shazam ever blocks GrooveSignal, it can't recognize songs until someone finds another way. Your history and albums stay.

## HTTPS

GrooveSignal's address normally starts with `http://`, which means the connection isn't encrypted. Someone on your home network who knows how could read your password as you sign in, so choose one you don't use anywhere else. If you'd rather encrypt the connection, you can [set up HTTPS](https.md).
