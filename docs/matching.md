# How it finds songs and albums

## From a song to the right album

Shazam can name a song, but not the record you put on. The same song can be on the original album and ten best-of collections. So GrooveSignal looks at which songs play one after another.

Say you put on *After Eleven* by the Ray Colden Quartet, a band we made up:

1. **"Last Set" plays.** It's on two albums: *After Eleven* and the older *Quarter Past*. One song can't tell them apart, so the older one shows. That's the wrong cover.
2. **"Coat Check" plays.** Only *After Eleven* has these two in a row. Now the right cover shows, and it stays.
3. **You press Save album.** Next time, *After Eleven* shows from the first song.

**How many songs it takes depends on how many albums have the same songs in the same order:**

- **Only yours has them:** two songs are often enough. The first cover may already be right.
- **Others have them too:** it can take three or four, until a song comes that sets yours apart.
- **Best-of and Christmas collections** share the most songs, so they can take even longer. Now and then it doesn't find the album at all.

MusicBrainz, a free music encyclopedia, says which songs are on each album.

## What you can do

- If it's wrong at first, give it three or four songs.
- If it's still wrong, sign in, open Timeline, press ⋯ on the album and choose [Wrong album?](using.md#when-the-album-is-wrong) If its songs aren't together yet, press ⋯ at the top and choose **Group songs**.
- To get it right from the first song, save the album. If it's by many artists, it takes two songs in a row.
- If only the picture is wrong, open Timeline, press ⋯ on the album and choose **Change cover**.
- If you mostly play playlists, choose **Show each song** under Album covers in Settings. [What changes then](using.md#covers-without-albums)

Playlists, deluxe editions, classical music and records with many artists are the hardest. If an album isn't in MusicBrainz, its songs show other albums they're on, or Shazam's cover. [Discogs](using.md#discogs) may have it, or you can [add it to MusicBrainz](https://musicbrainz.org/doc/How_to_Add_a_Release).

## The rules

### How it picks the album

GrooveSignal usually picks the first match below. When the album changes, **Live log** in Settings shows the reason, `like this`.

| When | What shows |
|---|---|
| The song opens an album you saved, or follows the song before it there | That album `saved album` |
| One album has the song before and this one, in order | That album `album order` |
| The song is on the album that's showing | That album stays `on the album showing` |
| The song is on an album you saved | That album `saved album` |
| Shazam names an older album, and only a later edition of it has the song | That album `shazam's album` |
| Only collections have the recording that's playing, but Shazam names an original album with the song | That album `shazam's album` |
| No original album has the song, and at most three others do | The earliest `only album` |
| After a break, the song opens a best-of | The best-of `first track`, unless the original album opens with it too or Shazam names the original |
| None of that fits | The artist's earliest album with the song `original album` |
| MusicBrainz doesn't know the song or can't decide | Shazam's album and cover |

- **In order** means at most two tracks in between. **In a row** means none.
- **A break** means that more than 35 seconds pass between the last time a song is heard and the start of the next one. A playing song is only checked every 30 seconds, so a shorter pause can count too.
- **If a saved album has the song too,** another album needs three songs in order to take over.
- **If several albums have both songs,** the one that's showing stays if it has the last three in order. If not, an album with both songs in a row comes first, then the one that's showing, then the original album. After that, a longer run of songs or a place near the album's start can decide.
- **Albums by many artists** need three songs in a row, or four in order. Two are enough if you saved the album, or if hardly any other album has the songs.
- **If another album fits the last songs better,** it can switch. The Timeline then moves the earlier songs too, but not the ones you placed yourself.

### What keeps an album showing

- One wrong answer doesn't end it. The next song goes back to it.
- After three songs in order, you can skip around on it, as long as there's no break.
- If you stop halfway, it picks up where you left off, up to 12 hours later, when the next song is at most three tracks from there.
- A saved album holds on tighter. After three songs in order, or if you saved it while it played, its cover shows for every song that's on it. After a break, the first song of another saved album can take over. When the album ends, another saved album can take over, sometimes on the second song.
- If you have two albums with the same songs, save both. Otherwise the saved one shows for both.
- With **Flip countdown** on, the last song of a side can stay as **Paused** while you turn the record, for 5 minutes at most. The album has to be saved, and GrooveSignal has to know its sides.

### The cover

- A new song waits up to 12 seconds for its album's cover. After that, Shazam's cover shows and stays until the song is over.
- If the last song was by the same artist, its cover stays up while the new one waits. Only then can the cover change by itself during a song.
- A saved album shows the cover you saved. For other albums, Shazam's picture is used if it names the same album. If not, the cover comes from the Cover Art Archive, or from Shazam if there's none.
- A new album can take a minute when MusicBrainz is busy. Next time it's quicker.

### When Shazam doesn't know a song

Now playing can show the album's next song as **Best guess**. It needs all of this:

- At least two songs of the album were recognized, and the last one played until near its end.
- That song should have ended at least 20 seconds ago, Shazam has no answer, and music is still playing.
- The album has 30 songs at most, and MusicBrainz has the length of each.

It only guesses one song ahead. The guess goes away when Shazam knows a song again, or about a minute after the guessed song should be over.

A guess isn't added to your plays. If a later song on the album is recognized, the Timeline lists the ones in between. It says **not recognized** if the time between fits their lengths, and **not heard** if it doesn't.

### When a song goes on the Timeline

- The first answer shows the song and its cover. A second one, about 5 seconds later, puts it on the Timeline.
- If the song before should still be playing and the answer is by another artist, the cover waits for the second answer too.
- If no second answer comes, a song by the same artist still goes on the Timeline after 30 seconds, or when another song comes.
- If Shazam hears that the song before is still playing, the new answer is dropped.
- If you start a song again, it counts again. Moving the needle back a bit doesn't.

### How often it asks Shazam

| When | How often |
|---|---|
| Music starts, or goes on after a pause | After about 5 seconds |
| A song plays | Every 30 seconds, and once more right after it should end |
| Shazam doesn't know the song | Every 5 seconds at first, once a minute after about 2 minutes. A pause makes it try sooner |
| Shazam can't be reached | After 30 seconds, then less often, down to every 2 minutes |

It uses up to 12 seconds of sound and never sends silence.
