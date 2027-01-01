# GrooveSignal on a Windows PC

You can do this even if you've never typed a command.

**Have these ready:**

- The microphone, an M5Stack Atom VoiceS3R (C126-ECHO). [Where to buy it](https://groovesignal.app/#need)
- A USB-C cable that carries data. Many can only charge
- A USB charger
- The name and password of your home Wi-Fi. The microphone needs 2.4 GHz, which most home routers have. A guest network won't work
- Chrome or Edge, to set up the microphone
- A PC that's awake while you listen, with 8 GB of memory and Windows 11 (23H2 or newer) or Windows 10 (22H2)

## 1. Install Docker

GrooveSignal runs inside Docker, a program that's free for home use. If Docker asks you to sign in, you can skip that.

1. Docker needs WSL, a part of Windows that's often not there yet. Press Start, type `PowerShell`, right-click **Windows PowerShell** and choose **Run as administrator**. Press **Yes** when Windows asks, even if it asks twice.
2. Copy this line, paste it into that window, and press Enter. When it's done, restart your PC.

   ```sh
   wsl --install --no-distribution
   ```

3. Open [Docker's page for Windows](https://docs.docker.com/desktop/setup/install/windows-install/) and press **Docker Desktop for Windows - x86_64**. If your PC has an Arm chip, such as a Snapdragon, press the one with **Arm** instead.
4. Open the downloaded file and keep the choices it suggests. Restart if it asks.
5. Open **Docker Desktop** with its new icon on the desktop and press **Accept**.

   If Docker says that WSL is too old, run `wsl --update` in PowerShell and restart.

   If Docker says that virtualization is off or not supported, [turn it on](https://support.microsoft.com/en-us/windows/enable-virtualization-on-windows-c5578302-6e43-4b4b-a449-8ced115f58e1) and open Docker Desktop again.
6. In Docker, press the gear at the top. Under **General**, turn on **Start Docker Desktop when you sign in to your computer** and press **Apply**. GrooveSignal then comes back after a restart, a few minutes after you sign in to your PC.

   <img width="520" src="images/docker-start.webp" alt="Docker Desktop's settings, General: Start Docker Desktop when you sign in to your computer is on">

## 2. Let the microphone in

If Windows thinks you're on a public network, it blocks the microphone and your phone.

1. Open Windows **Settings**, then **Network & internet**.
2. Choose Ethernet or Wi-Fi, and then your network if you see it in a list.
3. Under **Network profile type**, choose **Private network**. On Windows 10, it's **Private** under **Network profile**.

   <img width="520" src="images/win-private.webp" alt="Windows Settings, Network and internet, with Private network chosen as the network profile type">

## 3. Start GrooveSignal

1. Press Start, type `PowerShell` and press Enter. A window opens where you can type commands.

   <img width="520" src="images/win-search.webp" alt="The Start menu with PowerShell typed in, and Windows PowerShell as the best match">

2. Copy this whole line, paste it into that window, and press Enter.

   ```sh
   docker run -d --name groovesignal --restart unless-stopped -p 8080:8080 -p 8765:8765 -v groovesignal-data:/data ghcr.io/groovesignal/groovesignal
   ```

   <img width="520" src="images/win-run.webp" alt="The PowerShell window after pasting the line. It ends with a long row of letters and numbers">

3. If Windows asks about the firewall, allow private networks.

The first time, it says `Unable to find image`. That's normal. Docker then downloads GrooveSignal, about 45 MB. When a long line of letters and numbers appears, GrooveSignal is running, and you can close the window.

| If it says | Do this |
|---|---|
| `not recognized` | Open Docker Desktop, then try in a new window |
| `failed to connect to the docker API` or `error during connect` | Open Docker Desktop, wait a minute, and paste the line again |
| `port is already allocated` or `address already in use`, with 8080 | Another program uses that port. Run `docker rm -f groovesignal`, then paste the line again with `8081:8080` instead of `8080:8080`. Use 8081 instead of 8080 below too |
| The same, with 8765 | Run `docker rm -f groovesignal`, then paste the line again with `8766:8765` instead of `8765:8765`. Type 8766 as the port in step 5 |
| `name "/groovesignal" is already in use` | GrooveSignal is already there. Run `docker start groovesignal` |
| Nothing, but your phone or TV shows another program | That program uses port 8080 too, and Windows doesn't always say so. Do the same as for `port is already allocated` |

## 4. Choose a password

1. Open `http://localhost:8080` in **Chrome or Edge**. This is the welcome page.
2. Choose a password you don't use anywhere else, at least 8 characters long, and press **Save**. You need it later to change settings and save albums.

   <img width="520" src="images/welcome-password.webp" alt="The welcome page with three steps. The first one is open: Choose a password, with a Save button">

Keep this page open for the next step. If you close it, it's at `http://localhost:8080/welcome`.

## 5. Set up the microphone

<img align="right" width="280" src="images/microphone-buttons.svg" alt="The microphone from above, with the USB-C socket toward you: the top button is the big one, and the side button is on the left">

The big **top button** turns listening on and off. You only need the small **side button** for this step.

1. Connect the microphone with the USB-C cable to your PC.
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

## 6. Play a song

1. Plug the microphone into the charger, near your speakers. The welcome page can take a few minutes to find it.
2. The microphone starts muted. Press the **top button** once, briefly. It has no light for this, but the welcome page then says **Listening**.
3. Play a song you know. It usually shows up within a minute.

   <img width="520" src="images/welcome-play.webp" alt="The welcome page at step 3, Play something: Listening. The first song usually takes less than a minute">

If something doesn't work, see [Problems](problems.md).

## 7. Open it on your TV, tablet or phone

The welcome page now shows the address for your other devices, such as `http://192.168.1.20:8080`.

- **On a phone or tablet,** open it in the browser and [add it to your Home Screen](phone.md).
- **On a TV, or a tablet next to your record player,** follow [these steps](using.md#on-a-tv-or-tablet). They also show how to keep the screen on.

[Using GrooveSignal](using.md) shows what else it can do.

## Good to know

- **GrooveSignal stops when your PC sleeps.** To keep it awake, open Windows Settings, then **System** and **Power**, and set sleep to **Never** while it's plugged in. On a laptop, keep the lid open too.
- **Give your PC a fixed address** in your router, if you can. Otherwise it may change one day, and your bookmarks stop working.
- **Don't open GrooveSignal to the internet** in your router. It's only made for your home network.
- **Updates, backups, a forgotten password:** see [Updates and backups](updates.md).
- **Optional:** [set up HTTPS](https.md), for phone alerts without an extra app.
