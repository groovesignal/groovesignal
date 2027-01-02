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

You can also update the microphone over USB. Open the [setup page](https://groovesignal.app/setup/) in Chrome or Edge and press Install. If the microphone isn't in the list, hold the side button until the green light comes on, and try again. It remembers your Wi-Fi, and stays muted if it was.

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
3. Connect the microphone to a computer over USB and open the [setup page](https://groovesignal.app/setup/) in Chrome or Edge.
4. Skip Install. Fill in the new Wi-Fi and the key. If you use a port other than 8765, or the microphone needs the receiver's address, fill those in again too. Press **Send to the microphone**.

## Back up and restore

One file has everything you'd miss: your albums and their sides, your own pictures, your plays and settings, the microphone's key, and any ListenBrainz, Last.fm and Discogs logins. To save it, open Settings and press **Download** under **Backup**. Do it now and then, and whenever you've added a lot of albums. Keep the file private, and put a copy on another computer.

To restore it, press **Choose a file** in the same place. You'll see what's in the backup before anything changes. Then press **Restore**. GrooveSignal restarts. Your password and what you've set under **Access** stay as they are.

GrooveSignal also makes a copy every day and keeps the last 7. They're under **Copies on the receiver**, for when something was removed or changed by mistake. They're on the same disk, so they don't help if it breaks.

### With commands

You only need these if Settings doesn't open, or if your version doesn't have **Backup** there yet. They save a backup as `groovesignal-backup.db` in the current folder, usually your user folder:

```sh
docker stop groovesignal
docker cp groovesignal:/data/history.db groovesignal-backup.db
docker start groovesignal
```

On a Raspberry Pi or a server, also run `sudo chown $USER groovesignal-backup.db`. Otherwise you can't copy the file anywhere else.

Keep the copy private. It has the key, your history and any ListenBrainz, Last.fm and Discogs logins.

To restore a backup, name the file `groovesignal-backup.db` and run these in its folder. **They replace what's there now**, including the password. Run them one at a time. If a line gives an error, fix that and run it again before you go on. Your copy stays as it is, so you can always start over.

```sh
docker stop groovesignal
docker cp groovesignal-backup.db groovesignal:/data/history.db
docker run --rm -u 0 --volumes-from groovesignal --entrypoint sh ghcr.io/groovesignal/groovesignal -c "rm -f /data/history.db-wal /data/history.db-shm /data/history.db-journal /data/backups/waiting.db; chown 65534:65534 /data/history.db"
docker start groovesignal
```

If you never downloaded a backup, use a daily copy. Version 0.1.1 and later make them. This lists them:

```sh
docker run --rm --volumes-from groovesignal --entrypoint ls ghcr.io/groovesignal/groovesignal /data/backups
```

Pick the newest one that has only a date as its name. Put that date in this line, and then restore it as above:

```sh
docker cp groovesignal:/data/backups/2027-01-15.db groovesignal-backup.db
```

## Move to another computer

1. Open Settings and press **Download** under **Backup**. Then run `docker stop groovesignal` on the old computer. If it keeps running, the microphone stays with it.
2. On the new computer, follow [its guide](getting-started.md) until you've chosen a password, and leave out the microphone. If you set a key of your own in `.env`, put the same line in the new `.env` before you start GrooveSignal. Then choose the password with [this command](#forgot-the-password).
3. Open Settings at the new address, press **Choose a file** under **Backup** and pick your backup. If it says that the backup has another key for the microphone, that's the one your microphone uses. Then press **Restore**.
4. Unplug the microphone and plug it back in. It finds the new computer after around 5 minutes. If it's on its own network, or the new computer uses another port for it, [set it up again](#new-wi-fi-or-a-new-address).

When everything works, change your bookmarks and [remove GrooveSignal](#remove-it) from the old computer. If you [set up HTTPS](https.md), start the add-on on the new computer, enter the new address at DuckDNS, and remove the old add-on.

## Go back to an older version

Settings shows the version you have under **Status**. To go back to 0.1.0, for example, follow [the update](#groovesignal), but add `:0.1.0` to the end of the first and the third line.

The microphone keeps its newer software. If it stops listening after this, go back to the newer version of GrooveSignal.

## Try the newest changes

New features and fixes go into the nightly version first and come out in a release later. If you're waiting for one, you can switch today. Nightlies pass the automatic tests, but hardly anyone has used them yet, so something may not work.

First, [download a backup](#back-up-and-restore). You may need it to go back. Then:

- **Mac, Windows or Raspberry Pi:** follow [the update](#groovesignal), but add `:nightly` to the end of the first and the third line.
- **Docker Compose:** put `GROOVESIGNAL_VERSION=nightly` in `.env` and [update](server.md#update).
- **Synology:** add `:nightly` to the end of the `image:` line in the project's text, then [update](guide-synology.md#good-to-know).
- **Unraid:** edit the container, add `:nightly` to the end of **Repository** and press **Apply**.

Settings then shows a version such as `nightly-2027-02-14` under **Status**. It doesn't tell you when there's a newer nightly or a new release. To get a newer nightly, update the same way again.

**To go back to the releases,** leave out what you added and update again. If something doesn't work after that, restore your backup.

## Remove it

```sh
docker rm -f groovesignal
```

Your songs and albums stay in Docker, in case you come back. **To delete those too, for good:**

```sh
docker volume rm groovesignal-data
```
