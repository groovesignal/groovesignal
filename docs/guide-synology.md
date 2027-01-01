# GrooveSignal on a Synology NAS

You do all of this in the browser.

> **Not tested on a real Synology yet.** Some steps, names or pictures may be a little different.

**Have these ready:**

- The microphone, an M5Stack Atom VoiceS3R (C126-ECHO). [Where to buy it](https://groovesignal.app/#need)
- A USB-C cable that carries data. Many can only charge
- A USB charger
- The name and password of your home Wi-Fi. The microphone needs 2.4 GHz, which most home routers have. A guest network won't work
- A Synology with DSM 7.2 or newer that can run Container Manager
- A computer with Chrome or Edge, to set up the microphone

## 1. Install Container Manager

1. Open DSM in your browser and sign in as an administrator.
2. Open **Package Center**, search for **Container Manager** and install it. If it isn't there, your model can't run GrooveSignal.
3. Open **File Station**. In the shared folder `docker`, make a new folder called `groovesignal`.

## 2. Start GrooveSignal

1. Open **Container Manager**, choose **Project** and press **Create**.
2. For the project name, type `groovesignal`. For the path, choose the folder you just made.
3. For the source, choose **Create docker-compose.yml**. Some versions call it **Create compose.yml**. A text box appears. Paste this:

   ```yaml
   services:
     groovesignal:
       image: ghcr.io/groovesignal/groovesignal
       container_name: groovesignal
       pull_policy: always
       restart: unless-stopped
       ports:
         - 8080:8080
         - 8765:8765
       volumes:
         - data:/data
   volumes:
     data:
       name: groovesignal-data
   ```

   <img width="520" src="images/synology-project.webp" alt="Container Manager, Create project: the name, the path, the source Create docker-compose.yml, and the text pasted below">

4. Press **Next**. Leave the web portal off and press **Next** again.
5. Choose to start the project when the wizard is finished, and press **Done**. It downloads about 45 MB.

GrooveSignal is now running.

If it says that port 8080 or 8765 is in use, stop the project and open it. Under **YAML Configuration**, change `8080:8080` to `8081:8080`, or `8765:8765` to `8766:8765`. Then choose **Action**, **Build** and **Start**, and use the new number below too.

If you turned on Synology's firewall, allow TCP ports 8080 and 8765 from your home network.

## 3. Choose a password

1. Open `http://192.168.1.20:8080` in **Chrome or Edge**. Use your Synology's own address, the one you open DSM with. This is the welcome page.
2. Choose a password you don't use anywhere else, at least 8 characters long, and press **Save**. You need it later to change settings and save albums.

   <img width="520" src="images/welcome-password.webp" alt="The welcome page with three steps. The first one is open: Choose a password, with a Save button">

Keep this page open for the next step. To get back to it, add `/welcome` to the same address.

## 4. Set up the microphone

<img align="right" width="280" src="images/microphone-buttons.svg" alt="The microphone from above, with the USB-C socket toward you: the top button is the big one, and the side button is on the left">

The big **top button** turns listening on and off. You only need the small **side button** for this step.

1. Connect the microphone with the USB-C cable to the computer you're using now, not to the Synology. If a Mac asks whether to allow the accessory, allow it.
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

- **Give the Synology a fixed address** in your router, if you can. Otherwise it may change one day, and your bookmarks stop working.
- **Clean and Delete can erase your songs and albums.** Don't use them on this project in Container Manager, unless you want that.
- **Don't open GrooveSignal to the internet** in your router. It's only made for your home network.
- **To update,** select the project and choose **Action**, then **Stop**, **Build** and **Start**. Your songs, albums and settings stay. After that, Settings tells you if there's [an update for the microphone](updates.md#the-microphone) too.
- **Backups, a forgotten password:** see [Updates and backups](updates.md). To run the `docker` commands there, connect to the Synology over SSH and put `sudo` in front.
- **Optional:** [set up HTTPS](https.md), for phone alerts without an extra app.
