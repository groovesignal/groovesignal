# GrooveSignal on a Raspberry Pi

You start with an empty memory card. The Pi can stay on all the time and doesn't need a screen or keyboard.

**Have these ready:**

- The microphone, an M5Stack Atom VoiceS3R (C126-ECHO). [Where to buy it](https://groovesignal.app/#need)
- A USB-C cable that carries data. Many can only charge
- A USB charger
- The name and password of your home Wi-Fi. The microphone needs 2.4 GHz, which most home routers have. A guest network won't work
- A Raspberry Pi 3, 4, 5 or Zero 2 W with its power supply. Older ones don't work
- A memory card (microSD), 16 GB or more. Everything on it gets erased
- A card reader, if your computer has no slot for the card
- A Mac or PC with Chrome or Edge, to prepare the card and set up the microphone

## 1. Prepare the memory card

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on your computer, put the memory card in, and open it.
2. Under **Device**, choose your Raspberry Pi.
3. Under **OS**, choose **Raspberry Pi OS (other)**, then **Raspberry Pi OS Lite (64-bit)**. It has to be 64-bit.

   <img width="520" src="images/pi-system.webp" alt="Raspberry Pi Imager at the step OS, with Raspberry Pi OS Lite, 64-bit, marked">

4. Under **Storage**, choose the memory card. Check that it's the right one.
5. Under **Customisation**, fill in the pages one by one:
   - **Hostname:** `groovesignal`
   - **Localisation:** where you live
   - **User:** a name and a password. You need both in step 2
   - **Wi-Fi:** your Wi-Fi name and password. Not needed with a network cable
   - **Remote access:** turn on **Enable SSH** and choose **Use password authentication**

   <img width="520" src="images/pi-remote.webp" alt="Raspberry Pi Imager at the step Customisation, Remote access: Enable SSH is on, with password authentication">

6. Press **Write**, then **I understand, erase and write**. It takes a few minutes.
7. Put the card in the Raspberry Pi and plug it in. The first start takes a few minutes too.

## 2. Connect to the Raspberry Pi

1. On a Mac, press Command and the space bar, type `Terminal` and press Return. On Windows, press Start, type `PowerShell` and press Enter.
2. Type this, with the user name you chose instead of `you`:

   ```sh
   ssh you@groovesignal.local
   ```

3. Type `yes` when it asks whether to continue, then your password. You don't see what you type.

   <img width="520" src="images/pi-ssh.webp" alt="A window with the ssh command, the question answered with yes, and the Raspberry Pi's own line at the end">

If it can't find the Pi, wait a few minutes and try again. You can also look up its address in your router and use that instead of `groovesignal.local`.

Everything you type in this window now runs on the Raspberry Pi.

## 3. Install Docker

GrooveSignal runs inside Docker, a free program. These two lines are [Docker's own quick way](https://docs.docker.com/engine/install/debian/#install-using-the-convenience-script) to install it. Run them one after the other. The second one asks for your password again and takes a few minutes.

```sh
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
```

## 4. Start GrooveSignal

Copy this whole line, paste it into the same window, and press Return.

```sh
sudo docker run -d --name groovesignal --restart unless-stopped -p 8080:8080 -p 8765:8765 -v groovesignal-data:/data ghcr.io/groovesignal/groovesignal
```

The first time, it says `Unable to find image`. That's normal. Docker then downloads GrooveSignal, about 45 MB. When a long line of letters and numbers appears, GrooveSignal is running. It also comes back when the Pi restarts.

| If it says | Do this |
|---|---|
| `port is already allocated` or `address already in use`, with 8080 | Another program uses that port. Run `sudo docker rm -f groovesignal`, then paste the line again with `8081:8080` instead of `8080:8080`. Use 8081 instead of 8080 below too |
| The same, with 8765 | Run `sudo docker rm -f groovesignal`, then paste the line again with `8766:8765` instead of `8765:8765`. Type 8766 as the port in step 6 |
| `name "/groovesignal" is already in use` | GrooveSignal is already there. Run `sudo docker start groovesignal` |

Now get the Pi's address. If you see more than one, it's usually the first, such as `192.168.1.20`:

```sh
hostname -I
```

<img width="520" src="images/pi-run.webp" alt="The window after pasting the line, and the Raspberry Pi's address, 192.168.1.20, marked">

## 5. Choose a password

1. On your Mac or PC, open `http://192.168.1.20:8080` in **Chrome or Edge**, with your Pi's own address. This is the welcome page.
2. Choose a password you don't use anywhere else, at least 8 characters long, and press **Save**. You need it later to change settings and save albums.

   <img width="520" src="images/welcome-password.webp" alt="The welcome page with three steps. The first one is open: Choose a password, with a Save button">

Keep this page open for the next step. To get back to it, add `/welcome` to the same address.

## 6. Set up the microphone

<img align="right" width="280" src="images/microphone-buttons.svg" alt="The microphone from above, with the USB-C socket toward you: the top button is the big one, and the side button is on the left">

The big **top button** turns listening on and off. You only need the small **side button** for this step.

1. Connect the microphone with the USB-C cable to your Mac or PC, not to the Raspberry Pi. If a Mac asks whether to allow the accessory, allow it.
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

## 7. Play a song

1. Plug the microphone into the charger, near your speakers. The welcome page can take a few minutes to find it.
2. The microphone starts muted. Press the **top button** once, briefly. It has no light for this, but the welcome page then says **Listening**.
3. Play a song you know. It usually shows up within a minute.

   <img width="520" src="images/welcome-play.webp" alt="The welcome page at step 3, Play something: Listening. The first song usually takes less than a minute">

If something doesn't work, see [Problems](problems.md).

## 8. Open it on your TV, tablet or phone

The welcome page now shows the address for your other devices, such as `http://192.168.1.20:8080`.

- **On a phone or tablet,** open it in the browser and [add it to your Home Screen](phone.md).
- **On a TV, or a tablet next to your record player,** follow [these steps](using.md#on-a-tv-or-tablet). They also show how to keep the screen on.

[Using GrooveSignal](using.md) shows what else it can do.

## Good to know

- **Give the Raspberry Pi a fixed address** in your router, if you can. Otherwise it may change one day, and your bookmarks stop working.
- **Don't open GrooveSignal to the internet** in your router. It's only made for your home network.
- **Updates, backups, a forgotten password:** see [Updates and backups](updates.md). Connect to the Pi as in step 2, and put `sudo` in front of the `docker` commands there.
- **Optional:** [set up HTTPS](https.md), for phone alerts without an extra app.
