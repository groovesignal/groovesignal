# Problems

## The page doesn't open

**On the computer that runs GrooveSignal:**

1. On a Mac or PC, open Docker Desktop, wait until it's running, and load the page again.
2. Check the address. It's `http://localhost:8080`, not `https`. If you used another port when you started GrooveSignal, put that number there.
3. If it still doesn't open, [look at the log](#nothing-here-helps).

**On your phone, TV or another computer:**

1. Use the address from your guide or the welcome page, such as `http://192.168.1.20:8080`. `localhost` only works on the computer that runs GrooveSignal.
2. Wake up that computer. GrooveSignal stops when it sleeps.
3. Check that your phone is on your home Wi-Fi, not on mobile data or a guest network.
4. If it worked before, the computer's address may have changed. Look it up in your router, and give the computer a fixed address there if you can.
5. On Windows, set your home network to [Private](guide-windows.md#2-let-the-microphone-in). On a server, allow port 8080 through the firewall. If you changed the port, use yours.
6. If you see another program at that address, it uses the same port. Start GrooveSignal with another one, as in the table in [your guide](getting-started.md).

**On an Android phone,** Chrome may also need [permission to reach your home network](phone.md#android-the-page-doesnt-open).

## The setup page can't find the microphone

1. Use Chrome or Edge on a computer. A phone can't do this.
2. Try another USB-C cable. Many can only charge.
3. Hold the **side button** until the green light comes on, and let go. Press Install again and choose **USB JTAG/serial debug unit**.
4. Close other programs that use the USB port.
5. On Linux, if the setup page says it can't connect, run `sudo usermod -aG dialout $USER`, then log out and in. On Arch, the group is `uucp`.

## The page opens, but there's no song

Open your address with `/settings` after it, such as `http://192.168.1.20:8080/settings`, and sign in. Under **Microphone**, it says one of these:

### Not connected

If you have a new router or changed your Wi-Fi password, give the microphone [the new one](updates.md#new-wi-fi-or-a-new-address). Otherwise:

1. Check that the microphone has power.
2. Unplug it, plug it back in and wait a few minutes.
3. Connect it to a computer, open the [setup page](https://groovesignal.app/setup/) and press **Check the microphone**.
   - **If it's not on the Wi-Fi,** [enter the name, password and key again](updates.md#new-wi-fi-or-a-new-address). It has to be your 2.4 GHz Wi-Fi.
   - **If it's on the Wi-Fi,** the key may be wrong. Copy it from the welcome page (your address with `/welcome` after it) and enter everything again. If you made your own key, it's in `.env`.
4. If the microphone is on a separate network, it needs [the receiver's address](server.md#microphone-on-its-own-network).
5. On Windows, set your home network to [Private](guide-windows.md#2-let-the-microphone-in). On a server, allow port 8765 through the firewall. If you changed the port, use yours.

### Muted

Press the top button on the microphone once. If it says "Muted on the microphone", only that button works.

### Listening

1. Play a well-known song and wait a minute.
2. Put the microphone closer to a speaker.
3. Check that the computer that runs GrooveSignal has internet.

| Too far out | Front row |
| --- | --- |
| ![A party with the microphone on a table by the guests, far away from the speakers](images/too-far-out.webp) | ![The same party, with the microphone next to the record player, between the speakers](images/front-row.webp) |
| From across the room, it mostly hears the party. | Near the speakers, it hears the music. |
| ![The Now playing page: Listening… Shazam's stumped so far](images/too-far-out-screen.webp) | ![The Now playing page with the cover of After Eleven and the song Coat Check](images/front-row-screen.webp) |

## The TV goes to sleep

1. Use the address with `/watch?awake` at the end, such as `http://192.168.1.20:8080/watch?awake`.
2. In TV Bro, open the settings, choose **Appearance** and turn on **Keep screen on**.
3. On other TVs, look for a sleep timer or screen saver in the TV's own settings.

If the screen is black with a small record drifting across it, that's GrooveSignal after 10 minutes without music. Play something or press a button.

## The wrong album shows

1. Give it three or four songs. The first cover is often a guess. [Here's why](matching.md).
2. If it's still wrong, press ⋯ on the album in Timeline and choose [Wrong album?](using.md#when-the-album-is-wrong)
3. Save the album, so it's right next time.

If only the picture is wrong, press ⋯ on the album and choose **Change cover**.

If the flip countdown is wrong, choose [the copy you have](using.md#when-to-flip-it) or [type in its sides](using.md#type-in-the-sides-yourself).

## When it works less well

- **People talking over the music** make it harder to recognize. Put the microphone right in front of a speaker.
- **Soft openings, live recordings, classical and rare records** may show up late, as another version, or not at all.
- **After 10 minutes or more of talk or TV without music,** the first song may take half a minute longer.
- **When Shazam or MusicBrainz is busy,** songs and covers show up later.

## The microphone's update didn't work

The microphone still runs its old version. If Settings says that it refused the update, [update GrooveSignal](updates.md#groovesignal) first. Otherwise:

1. Move it to where the Wi-Fi is good.
2. Open Settings, start the microphone's update again, and leave the microphone plugged in.
3. If that fails too, [install it over USB](updates.md#the-microphone). That works even when the microphone doesn't start anymore.

## I forgot my password

You can [set a new one](updates.md#forgot-the-password). Your songs and albums stay.

## Nothing here helps

**If Settings opens,** look under **Troubleshooting**. It shows what happened lately. **Download log** saves it as a file, without passwords, keys, Wi-Fi details or addresses.

**If no page opens,** paste this in Terminal or PowerShell. On a Raspberry Pi or a server, connect to it first and put `sudo` in front.

```sh
docker logs --tail 20 groovesignal
```

If something is wrong, it's usually in the last lines. "No such container" means that GrooveSignal isn't there. Start it again with the line from [your guide](getting-started.md). Your songs and settings are still there, unless you deleted them.

## Ask for help, report a bug or share an idea

You can do that on GitHub with a free account.

**If you can't get it working,** [ask in Discussions](https://github.com/groovesignal/groovesignal/discussions/new?category=q-a). Anyone can answer there. For Docker itself, [Docker's forum](https://forums.docker.com) is the better place.

**For everything else,** [there are three forms](https://github.com/groovesignal/groovesignal/issues/new/choose):

- **The wrong album shows:** when it's still wrong after four songs. It needs the album's MusicBrainz link and your log file.
- **It runs, but something is wrong:** for a bug.
- **I have an idea:** for something GrooveSignal can't do yet.

If something is wrong, these help the most:

- **The log file.** Download it soon after the problem and before you restart GrooveSignal, because the log starts over then.
- **A picture or a short video** of what you see.

What you post there is public, so cover your Wi-Fi password and the microphone's key in pictures. The welcome page can show the key. If you copy lines from `docker logs`, take out any song or address you don't want to share.
