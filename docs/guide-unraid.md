# GrooveSignal on Unraid

GrooveSignal isn't in Community Applications, so you add it by hand.

> **Not tested on a real Unraid server yet.** Some steps, names or pictures may be a little different.

**Have these ready:**

- The microphone, an M5Stack Atom VoiceS3R (C126-ECHO). [Where to buy it](https://groovesignal.app/#need)
- A USB-C cable that carries data. Many can only charge
- A USB charger
- The name and password of your home Wi-Fi. The microphone needs 2.4 GHz, which most home routers have. A guest network won't work
- An Unraid server with Docker turned on. If there's no **Docker** tab, turn it on under **Settings**, then **Docker**
- A computer with Chrome or Edge, to set up the microphone

## 1. Add the container

1. Open the **Docker** tab and press **Add Container** at the bottom.
2. Turn on **Advanced View** at the top right.
3. Fill in:

   | Field | Value |
   |---|---|
   | Name | `groovesignal` |
   | Repository | `ghcr.io/groovesignal/groovesignal` |
   | Extra Parameters | `--user 99:100 --tmpfs /run/groovesignal:uid=99,gid=100,mode=0700` |
   | Network Type | Bridge |

   Don't leave out the extra parameters. Without them GrooveSignal can't write to its folder, and stops right away.

   <img width="520" src="images/unraid-form.webp" alt="Unraid's Add Container page with the name, repository, extra parameters and network type filled in, and the button to add a path or port marked">

## 2. Add two ports and a folder

1. Press **Add another Path, Port, Variable, Label or Device**, fill it in, and press **Add**. Do this three times:

   | Config Type | Name | In the container | On the server |
   |---|---|---|---|
   | Port | Web page | Container Port `8080` | Host Port `8080` |
   | Port | Microphone | Container Port `8765` | Host Port `8765` |
   | Path | Data | Container Path `/data` | Host Path `/mnt/user/appdata/groovesignal` |

   <img width="520" src="images/unraid-port.webp" alt="The window Add Configuration, with Port as the type, Web page as the name, and 8080 for both ports">

2. If another app already uses 8080 or 8765, change only the Host Port, such as to 8081 or 8766, and use that number below too.
3. Press **Apply**. It downloads about 45 MB. Then press **Done**.
4. On the **Docker** tab, turn on **Auto-Start** for GrooveSignal, so it comes back after a restart.

## 3. Choose a password

1. Open `http://192.168.1.20:8080` in **Chrome or Edge**. Use your server's own address, the one you open Unraid with. This is the welcome page.
2. Choose a password you don't use anywhere else, at least 8 characters long, and press **Save**. You need it later to change settings and save albums.

   <img width="520" src="images/welcome-password.webp" alt="The welcome page with three steps. The first one is open: Choose a password, with a Save button">

Keep this page open for the next step. To get back to it, add `/welcome` to the same address.

## 4. Set up the microphone

<img align="right" width="280" src="images/microphone-buttons.svg" alt="The microphone from above, with the USB-C socket toward you: the top button is the big one, and the side button is on the left">

The big **top button** turns listening on and off. You only need the small **side button** for this step.

1. Connect the microphone with the USB-C cable to the computer you're using now, not to the server. If a Mac asks whether to allow the accessory, allow it.
2. On the welcome page, press **Open the setup page**. It opens groovesignal.app in a new tab.

   <img width="520" src="images/welcome-microphone.webp" alt="The welcome page at step 2, Set up the microphone, with the button that opens the setup page, and the key with a Copy button">

3. Hold the **side button** until a green light comes on, then let go.
4. On the setup page, press the **Install** button. A list opens. Choose **USB JTAG/serial debug unit** (that's the microphone) and press **Connect**. If the list is empty, try another cable and hold the side button again.

   <img width="520" src="images/setup-install.webp" alt="The setup page, step 1: Install GrooveSignal on the microphone, with the Install button">

5. Wait until it says **Installed and checked**. If the page asks you to, press the side button once.
6. Type the name of your Wi-Fi, exactly as your phone shows it, and its password. If your router has separate names for 2.4 and 5 GHz, use the 2.4 GHz one. The receiver is the program you just started. Leave its address empty, and the port at 8765 unless you changed it.
7. Go back to the welcome page and press **Copy** next to the key. Paste it into **Key** on the setup page.
8. Press **Send to the microphone** and choose **USB JTAG/serial debug unit** again. When it says **Done**, you can unplug the microphone.

   <img width="520" src="images/setup-wifi.webp" alt="The setup page, step 2: Wi-Fi name, Wi-Fi password, the receiver's address, port and key, and the button Send to the microphone">

## 5. Play a song

1. Plug the microphone into the charger, near your speakers. The welcome page can take a few minutes to find it.
2. The microphone starts muted. Press the **top button** once, briefly. It has no light for this, but the welcome page then says **Listening**.
3. Play a song you know. It usually shows up within a minute.

   <img width="520" src="images/welcome-play.webp" alt="The welcome page at step 3, Play something: Listening. The first song usually takes less than a minute">

If something doesn't work, see [Problems](problems.md).

## 6. Open it on your TV, tablet or phone

The welcome page now shows the address for your other devices, such as `http://192.168.1.20:8080`.

- **On a phone or tablet,** open it in the browser and [add it to your Home Screen](phone.md).
- **On a TV, or a tablet next to your record player,** follow [these steps](using.md#on-a-tv-or-tablet). They also show how to keep the screen on.

[Using GrooveSignal](using.md) shows what else it can do.

## Good to know

- **Give the server a fixed address** in your router, if you can. Otherwise it may change one day, and your bookmarks stop working.
- **Don't open GrooveSignal to the internet** in your router. It's only made for your home network.
- **To update,** press **Check for Updates** on the Docker tab and apply the update. Your songs, albums and settings stay. After that, Settings tells you if there's [an update for the microphone](updates.md#the-microphone) too.
- **To back up,** open Settings in GrooveSignal and press **Download** under **Backup**. You [restore it](updates.md#back-up-and-restore) in the same place. Keep the file private, because it has the microphone's key and your history in it.
- **To restore when Settings doesn't open,** stop the container and open Unraid's terminal. Go to the folder with `cd /mnt/user/appdata/groovesignal` and look at the daily copies with `ls backups`. Pick the newest one that has only a date as its name. Then type these lines with that date, and start the container again. What was there stays in the folder `before`. If you do this again, use another name for that folder.

  ```sh
  mkdir before
  mv history.db* before
  rm -f backups/waiting.db
  cp backups/2027-01-15.db history.db
  chown 99:100 history.db
  ```

- **To move here from another computer,** [download a backup](updates.md#back-up-and-restore) there and stop GrooveSignal. Follow steps 1 to 3 of this guide, then restore the backup in Settings. Unplug the microphone and plug it back in, and it finds the server after around 5 minutes.
- **To remove it,** remove the container on the Docker tab. Your songs and albums stay in `appdata/groovesignal` until you delete that folder.
- **Forgot the password?** [This command](updates.md#forgot-the-password) works in Unraid's terminal. The other commands on that page don't fit Unraid.
- **Optional:** [set up HTTPS](https.md), for phone alerts without an extra app.
