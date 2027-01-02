# GrooveSignal on a Linux server

This guide is for a home server, a mini PC or a virtual machine. You need to know how to open a terminal on it. The drawings are simplified, so your screen can look a little different.

**Have these ready:**

- The microphone, an M5Stack Atom VoiceS3R (C126-ECHO). [Where to buy it](https://groovesignal.app/#need)
- A USB-C cable that carries data. Many can only charge
- A USB charger
- The name and password of your home Wi-Fi. The microphone needs 2.4 GHz, which most home routers have. A guest network won't work
- A 64-bit Linux computer that stays on, with an Intel, AMD or ARM processor. On Proxmox, a small Debian virtual machine is fine
- A computer with Chrome or Edge, to set up the microphone

## 1. Install Docker

If you already have Docker with Compose, skip to step 2.

These two lines are [Docker's own quick way](https://docs.docker.com/engine/install/debian/#install-using-the-convenience-script) to install it on Debian, Ubuntu, Fedora and others:

```sh
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
```

If you'd rather add Docker's package source yourself, follow [Docker's page for your system](https://docs.docker.com/engine/install/).

## 2. Start GrooveSignal

1. Make a folder and get the Compose file:

   ```sh
   mkdir -p ~/groovesignal && cd ~/groovesignal
   curl -fsSLO https://raw.githubusercontent.com/groovesignal/groovesignal/main/compose.yaml
   grep -qsE "^ *(export +)?GROOVESIGNAL_WEB *=" .env || printf "\nGROOVESIGNAL_WEB=0.0.0.0:8080\n" >> .env
   ```

2. Start it:

   ```sh
   sudo docker compose up -d --wait
   ```

   When it says `Healthy`, GrooveSignal is running. It also comes back when the server restarts.

3. Get the server's address. If you see more than one, it's usually the first, such as `192.168.1.20`:

   ```sh
   hostname -I
   ```

   <img width="520" src="images/linux-run.webp" alt="The terminal after starting: the container is Healthy, and the server's address, 192.168.1.20, is marked">

| If it says | Do this |
|---|---|
| `port is already allocated` or `address already in use`, with 8080 | Another program uses that port. Write another number in `.env`, such as `GROOVESIGNAL_WEB=0.0.0.0:8081`, and start it again. Use 8081 instead of 8080 below too |
| The same, with 8765 | Add the line `GROOVESIGNAL_PORT=8766` to `.env` and start it again. Use 8766 instead of 8765 below too |
| `unhealthy` | Run `sudo docker logs --tail 5 groovesignal`. It usually says why |

If the server has a firewall, allow TCP ports 8080 and 8765 from your home network.

## 3. Choose a password

1. On the computer you're using now, open `http://192.168.1.20:8080` in **Chrome or Edge**, with your server's own address. This is the welcome page.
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
- **Updates and every setting for `.env`:** see [Docker Compose and settings](server.md).
- **Backups, a forgotten password:** see [Updates and backups](updates.md). Put `sudo` in front of the `docker` commands there.
- **Optional:** [set up HTTPS](https.md), for phone alerts without an extra app.
