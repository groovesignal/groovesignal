# Updates and backups

Type these commands in Terminal on a Mac, or in PowerShell on Windows. On a Raspberry Pi or a server, put `sudo` in front of each `docker` command.

To update GrooveSignal on [Synology](guide-synology.md#good-to-know), [Unraid](guide-unraid.md#good-to-know) or with [Docker Compose](server.md#update), follow those steps instead of the ones here.

## Update

GrooveSignal and the microphone have separate updates. Update GrooveSignal first. After that, Settings tells you if there's one for the microphone too.

### GrooveSignal

When there's a new version, Settings says so at the top. The version you have is under **Status**.

Your songs, albums and settings stay. If you started GrooveSignal with another port, such as `8081:8080`, or with an `-e` setting, change the third line the same way. Run these one after the other, and stop if one fails:

```sh
docker pull ghcr.io/groovesignal/groovesignal
docker rm -f groovesignal
docker run -d --name groovesignal --restart unless-stopped -p 8080:8080 -p 8765:8765 -v groovesignal-data:/data ghcr.io/groovesignal/groovesignal
docker image prune -f --filter label=org.opencontainers.image.source=https://github.com/groovesignal/groovesignal
```

The last line deletes old versions of GrooveSignal. It doesn't touch your data or other apps.

### The microphone

Open **Settings** and look under **Microphone**. If it says **Microphone update available**, press **Update microphone** and leave it plugged in. The update takes around two minutes, and the microphone can't hear music in that time. If the new version doesn't work, the microphone goes back to the old one.

You can also update the microphone over USB. Open the [setup page](https://groovesignal.com/setup/) in Chrome or Edge and press Install. If the microphone isn't in the list, hold the side button until the green light comes on, and try again. It remembers your Wi-Fi, and stays muted if it was.

## Forgot the password?

This command sets a new one and signs out every device. You don't see what you type.

```sh
docker exec -it groovesignal python -m backend.control password
```

## New Wi-Fi, or a new address

**If the computer that runs GrooveSignal has a new address,** the microphone finds it again after around 5 minutes. You only have to change your bookmarks, and the address at DuckDNS if you [set up HTTPS](https.md). If the microphone is on [its own network](server.md#microphone-on-its-own-network), follow the steps below and type the new address there too.

**If your Wi-Fi name or password changed,** tell the microphone:

1. Unplug the microphone and wait a minute. The key you need only shows while it isn't connected.
2. Open your address with `/welcome` after it, such as `http://localhost:8080/welcome`. Sign in and copy the key.
3. Connect the microphone to a computer over USB and open the [setup page](https://groovesignal.com/setup/) in Chrome or Edge.
4. Skip Install. Fill in the new Wi-Fi and the key. If you use a port other than 8765, or the microphone needs the receiver's address, fill those in again too. Press **Send to the microphone**.

## Back up and restore

These commands save your songs, albums, settings and the microphone's key to `groovesignal-backup.db` in the current folder, usually your user folder:

```sh
docker stop groovesignal
docker cp groovesignal:/data/history.db groovesignal-backup.db
docker start groovesignal
```

On a Raspberry Pi or a server, also run `sudo chown $USER groovesignal-backup.db`. Otherwise you can't copy the file anywhere else.

Keep the copy private. It has the key, your history and any ListenBrainz and Last.fm logins.

To restore it, run these in the folder with the copy. **They replace what's there now.** Run them one at a time. If a line gives an error, fix that and run it again before you go on. Your copy stays as it is, so you can always start over.

```sh
docker stop groovesignal
docker cp groovesignal-backup.db groovesignal:/data/history.db
docker run --rm -u 0 --volumes-from groovesignal --entrypoint sh ghcr.io/groovesignal/groovesignal -c "rm -f /data/history.db-wal /data/history.db-shm; chown 65534:65534 /data/history.db"
docker start groovesignal
```

## Move to another computer

1. On the old computer, [back up](#back-up-and-restore) GrooveSignal, then run `docker stop groovesignal`. If it keeps running, the microphone stays with it.
2. On the new computer, follow [its guide](getting-started.md) until GrooveSignal runs, and stop before you choose a password. If you set a key or password of your own in `.env`, put the same lines in the new `.env` before you start it.
3. Copy `groovesignal-backup.db` to the new computer:
   - **To a Mac or PC:** put it in your user folder, for example with a USB stick. On a Mac, choose **Go**, then **Home** in the Finder. On Windows, it's the folder with your name in `C:\Users`.
   - **To a Raspberry Pi or a server:** on the old computer, go to the folder with the copy. Then run this with the new computer's user name and address: `scp groovesignal-backup.db you@192.168.1.20:`
   - **To Unraid:** [its guide](guide-unraid.md#good-to-know) says where to put it, and you can skip step 4.

4. On the new computer, type `cd ~` to go to your user folder and [restore](#back-up-and-restore) the copy. It has your password and the microphone's key in it.
5. Unplug the microphone and plug it back in. It finds the new computer after around 5 minutes. If it's on its own network, or the new computer uses another port for it, [set it up again](#new-wi-fi-or-a-new-address).

When everything works, change your bookmarks and [remove GrooveSignal](#remove-it) from the old computer. If you [set up HTTPS](https.md), start the add-on on the new computer, enter the new address at DuckDNS, and remove the old add-on.

## Go back to an older version

Settings shows the version you have under **Status**. To go back to 0.1.0, for example, follow [the update](#groovesignal), but add `:0.1.0` to the end of the first and the third line.

The microphone keeps its newer software. If it stops listening after this, go back to the newer version of GrooveSignal.

## Remove it

```sh
docker rm -f groovesignal
```

Your songs and albums stay in Docker, in case you come back. **To delete those too, for good:**

```sh
docker volume rm groovesignal-data
```
