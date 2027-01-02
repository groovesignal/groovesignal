# Using GrooveSignal

Open the address that the welcome page showed at the end, such as `http://192.168.1.20:8080`. GrooveSignal has four pages, with an icon at the top for each. On Now playing, tap the screen or move the mouse to see them:

- **Now playing** shows the cover, large.
- **Timeline** shows everything you played.
- **Albums** has the ones you saved.
- **Settings** is where you turn things on and off. It appears once you're signed in.

Everyone on your home network can look. To change something, press ⋯ at the top of Timeline or Albums and sign in with your password.

## On a TV or tablet

Your TV needs a web browser:

| Your TV | Its browser |
|---|---|
| Google TV or Android TV | Search for [TV Bro](https://play.google.com/store/apps/details?id=com.phlox.tvwebbrowser) in the TV's app store and install it. It's free and made for a TV remote |
| Samsung | Usually already there, called **Internet** |
| LG | Usually already there, called **Web Browser** |
| Amazon Fire TV | Look for **Internet** or **Silk** among the apps. If it isn't there, search the app store for Amazon Silk |
| Roku | Skip the browsers in its app store. The ones we tried were no good, and most only wanted us to install another app and share a phone's screen. Do the same as for Apple TV |
| Apple TV | It doesn't have one. Use a phone or tablet, or plug in a small Google TV box or stick and use TV Bro on that |

1. Connect the TV to your home network, if it isn't yet.
2. **Only in TV Bro:** open its settings, choose **Appearance** and turn on **Keep screen on**. Without it, the TV can go to sleep while music plays.
3. In the browser, open your address with `/watch?awake` after it, such as `http://192.168.1.20:8080/watch?awake`. This opens Now playing and keeps the screen on while music plays.
4. Bookmark it. In TV Bro, you can also make it the home page: in the settings, choose **Search and home page**, then **Home page** and **Custom**.

On a tablet, open the same address in its browser.

After 10 minutes without music, the page turns black, with a small record drifting across it. It comes back when you play something or press a button. If you'd rather have 30 minutes, end the address with `/watch?awake=30`.

We've only tried this on a TV with TV Bro. If another TV goes to sleep while music plays, see [Problems](problems.md#the-tv-goes-to-sleep).

On a computer, double-click for full screen.

If you'd like to see a record slide out of the cover, choose **Cover and disc** in Settings, under Now playing page.

## As an app on your phone

[On your phone or tablet](phone.md) shows how, step by step, for iPhone, iPad and Android. You don't need HTTPS for it.

### On your phone's lock screen

Open the app while music plays, then lock the phone. The lock screen shows the song and cover as long as the app stays open. If it doesn't, tap the page once and try again. In a browser, this only works on Now playing.

If you're signed in, the pause button on the lock screen **mutes the microphone**, and pressing it again unmutes it. If you muted it [by holding its button](#muting), only that button can unmute it.

To stay on the lock screen, the page plays silence, which can stop other music on the phone. You can turn this off for every phone in Settings, under **Phone lock screen**.

## Timeline

![The timeline: albums with their covers and songs, and single songs in between](images/page-timeline.webp)

Timeline groups songs by album. Gray songs are ones that you skipped or that weren't recognized. To see what the other marks mean, press ⋯ at the top and choose **What the marks mean**. **Best guess** on Now playing means that Shazam didn't know the song, so it shows [the next one on the album](matching.md#when-shazam-doesnt-know-a-song).

- **To remove a single song,** press × next to it. You have 10 seconds to undo it. Removed songs no longer show, but [stay in the file on your computer](privacy.md#whats-saved-and-how-do-i-delete-it).
- **To change an album,** press ⋯ on it. You can change its cover, show it as a record, CD or stream, unsave it, or remove it from the timeline. For tapes or MiniDiscs, first turn them on in Settings, under **What I play**. Removing it only removes this one listen. If you saved the album, it's still in Albums.

Take a break and finish the album within 12 hours, and it's still one listen. Start it over, and it's a new one.

## When the album is wrong

The same song is often on several albums, so the first few songs may show the wrong cover. [Here's why](matching.md). If it stays wrong, tell GrooveSignal which album it is:

1. On Timeline, press ⋯ on the album and choose **Wrong album?**
2. Pick the right one. You can also search, or paste a link from musicbrainz.org, the music database that the albums come from. If you've connected [Discogs](#discogs), type the album's name or the number on its sleeve and press **Search Discogs**.
3. Leave **Save this album too** checked, so it's right next time.
4. Press **Use this album**.

If an album isn't in MusicBrainz, look on [Discogs](#discogs) or [add it to MusicBrainz](https://musicbrainz.org/doc/How_to_Add_a_Release).

If a song ended up next to its album, drag it onto the album. On a phone, drag it by the six dots. GrooveSignal usually remembers it for next time. If the songs of one album ended up apart, press ⋯ at the top, choose **Group songs**, check them and press **Find album**. If songs were grouped that don't belong together, press ⋯ on the album and choose **Split into single songs**.

## Save an album

Press **Save album** on Timeline, and next time you play it, GrooveSignal knows it from the first song. It needs a few songs if the album is by many artists, or if that song is on two of your saved albums. To add an album you haven't played yet, press **Add album** on Albums and type its name or barcode.

Now playing also shows the year a saved album first came out, even if yours is a reissue.

![The albums page: saved albums with their covers](images/page-albums.webp)

## When to flip it

For a saved album, Now playing can show the side and track and count down to the flip. It can also tell you to put on the next record of a set, or that a CD is over. Turn on **Flip countdown** in Settings.

GrooveSignal notices the pause when you flip the record, and learns where each side ends. One flip is often enough for a countdown that says **about**. Being sure can take a few listens. Until there is a countdown, the timeline says **Learning the sides**. Press it if you'd rather type them in.

A record and a stream sound the same to it, and some albums come in versions with different sides. If the countdown is wrong, press the cover on Albums. Under **Your copy**, press **Change** and choose:

- **Stream**, if you stream it and there's nothing to flip.
- Your edition from the list, if the flip comes at the wrong moment.
- **Edit** next to your record (or **Enter its sides**), if your edition isn't listed. [Here's how to type them](#type-in-the-sides-yourself). You can type any version, even one that isn't in any database: GrooveSignal learns its songs as you play it. The first time you play it, the countdown says **about** until the last song of each side.
- **Find it on Discogs**, if you want the songs and the countdown right away. For that, [connect Discogs](#discogs) first. It's free.

Once the sides are known, **Songs** lists them by side. Songs that are only on other versions are at the end, under **Not on this record**. Songs it still has to learn say **not heard yet**. If the page says **Song order from another version**, the order may differ on yours.

Some old sets were made for a record changer, with sides A and D on one record and B and C on the other. Check the box **Sides A and D are on the same record** under **Your copy**, and Now playing says when to change the record and when to flip it. If your copy says **Best guess**, press **Change** and pick your record first.

If you own the album more than once, or also stream it, press **Add another copy**. GrooveSignal usually knows which one is playing after the first side. Until then, you can choose it on Now playing.

### Discogs

MusicBrainz doesn't have every record. [Discogs](https://www.discogs.com) has many more, and knows what's on each side. To connect it with a free account:

1. Sign in to Discogs, open its [developer settings](https://www.discogs.com/settings/developers) and press **Generate new token**.
2. In GrooveSignal, open Settings, paste the token under **Discogs** and press **Connect**.

Discogs' [API terms](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use) apply to your token.

Once it's connected:

- **If an album is missing,** press **Add album** on Albums and search for it. If MusicBrainz doesn't have it, GrooveSignal searches Discogs. You can also press **Search Discogs** yourself.
- **If the wrong album shows on Timeline,** press ⋯, then **Wrong album?**, type the name and press **Search Discogs**.
- **If you've saved it but the sides are wrong,** press the cover on Albums, then **Change** under **Your copy**, and **Find it on Discogs**.

Pick the record with the number on your sleeve, such as `VE-2-2511`. You can search by the album's name, that number or the barcode. GrooveSignal saves the album and knows it next time you play it.

If MusicBrainz doesn't say what's on each side of a record you've saved, GrooveSignal looks on Discogs by itself. If there are versions with different sides, the countdown says **about** until you've flipped yours.

When you play or look at an album from Discogs, GrooveSignal checks Discogs for changes. If the site is down, you keep what you have.

An album from Discogs gets its cover from MusicBrainz, if the album is there too. If not, it shows one of our own sleeves until you play it, and then the cover from Shazam. You can also [use your own picture](#use-your-own-picture).

This application uses Discogs’ API but is not affiliated with, sponsored or endorsed by Discogs. ‘Discogs’ is a trademark of Zink Media, LLC.

### Use your own picture

No cover, or the wrong one? On Albums, press the cover, then **Change cover** and **Use your own picture**. On a phone, you can take a photo of the sleeve. Keep the sleeve in the middle, as the picture is cut to a square.

It shows on every page. A Tuneshine shows it too, if **Load covers from this receiver** is on in Settings. The picture stays on your receiver.

### Type in the sides yourself

1. On Albums, press the cover. Under **Your copy**, press **Change**, then **Edit** next to your record or **Enter its sides**.
2. Type how many songs are on each side, with a + between them. For three songs on sides A, B and C and five on side D, type `3+3+3+5`.
3. Press **Use**.

Count the songs on the record's label or sleeve. Track lists in online shops sometimes count a heading, such as "Bonus Songs", as a song. A medley that's listed as one track counts as one.

Start with side A. If the album has more than one record, include the sides of all of them.

## A record left spinning

When the music is over but the record still turns, Now playing tells you after 10 minutes. You can change the time in Settings.

This only works if the microphone can hear the run-out groove, the soft click or crackle at the end of a side. It may miss it in a loud room, far from the speakers, or with a very quiet record.

Your phone can alert you too. [Here's how to turn it on](phone.md#alerts-when-a-record-is-left-spinning), with or without HTTPS. The alerts never say what you played.

## Muting

Press the top button on the microphone to mute it, and again to unmute. When you're signed in, Now playing, Timeline and Settings have a Mute button too.

**Hold the top button for 2 seconds**, and only that button can unmute the microphone. It stays muted even after a power outage.

To have it mute when you're done, turn on **Mute when the music stops** in Settings. You choose how long it waits after the last song, from 5 minutes to 1 hour. It stays muted until you unmute it.

## Extras

### Tuneshine

A [Tuneshine](https://www.tuneshine.rocks) is a small LED display for album covers. GrooveSignal can send it the cover of whatever you're playing.

1. In Settings, turn on **Tuneshine**.
2. Press **Find**. If it isn't found, type its address yourself.
3. Press **Test**. You should see a picture on the Tuneshine, unless another app is using it.
4. Press **Save**.

The cover stays for 90 seconds after the music stops. You can change that in Settings.

### ListenBrainz and Last.fm

Both keep a history of what you listen to. GrooveSignal can send them the songs you play, which is called scrobbling. It's optional, and off until you connect one of them in Settings.

- **ListenBrainz** is free, and everyone can see your profile. Paste the user token from your [ListenBrainz settings](https://listenbrainz.org/settings/) and press **Connect**.
- **Last.fm** needs your own API key. If you don't have one, you can [create one](https://www.last.fm/api/account/create) with Last.fm Pro. Enter the key and the shared secret and press **Connect**. Allow access on Last.fm, which shows the name you gave your API key. Then press **Finish**.

A song counts once you've heard half of it, or 4 minutes of a long one. It's sent around 10 minutes after it ends. Until then, you can still remove a wrong one. Songs from the TV are sent too.

### Covers without albums

If you don't care about albums, choose **Show each song** in Settings, under Album covers. Every song then gets the cover that Shazam has for it. There are no albums on the timeline, nothing to save and no flip countdown.
