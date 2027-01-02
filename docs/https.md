# Set up HTTPS

This gives GrooveSignal a secure address that starts with `https://`. You choose the name, so it looks like `https://your-choice.duckdns.org`. It's free and takes around 15 minutes.

Finish the [normal setup](getting-started.md) first. You only need HTTPS for these:

- Alerts on your phone when a record is left spinning, without an extra app
- GrooveSignal full screen on an Android phone, without the browser bar
- An encrypted connection, so nobody on your home network can read your password as you sign in

Nothing else changes, and the old address keeps working.

[DuckDNS](https://www.duckdns.org) gives you a free name for the computer that runs GrooveSignal. On that computer, you also run the HTTPS add-on, a small program that gets the certificate and renews it. The address only works at home, and you don't open anything on your router.

If you already run a reverse proxy, you don't need the add-on. Go to [With your own reverse proxy](#with-your-own-reverse-proxy).

**Have these ready:**

- GrooveSignal running, with its password chosen
- The home address of the computer that runs it, such as `192.168.1.20`. It's in the address you open on your phone, between `http://` and `:8080`
- That address fixed in your router, if you can. If it changes, you have to change it at DuckDNS too

If GrooveSignal isn't on port 8080, or the add-on should run on another computer, first read [what's different then](#if-groovesignal-uses-another-port-or-computer).

## 1. Get a free name

1. Open [duckdns.org](https://www.duckdns.org) and sign in with one of the accounts it offers.
2. Under **domains**, type a name you like and press **add domain**. If someone else already has it, try another. Leave your real name out of it, because names with a certificate are in a public list.

   In this guide, `your-choice` stands for the name you chose.
3. DuckDNS fills in your internet address under **current ip**. Replace it with the home address of the computer that runs GrooveSignal, such as `192.168.1.20`, and press **update ip**.
4. Leave the page open. You need the **token** at the top in the next step. Treat it like a password.

   <img width="520" src="images/https-duckdns.webp" alt="DuckDNS: the token at the top, and the name your-choice with 192.168.1.20 as its current ip">

## 2. Start the add-on

Do this on the computer that runs GrooveSignal. The steps are different on [Synology](#on-a-synology) and [Unraid](#on-unraid).

### On a Mac, Windows PC, Raspberry Pi or Linux server

1. Open Notepad, or TextEdit on a Mac. In TextEdit, first choose **Format**, then **Make Plain Text**. Paste this line, and replace `your-choice` with the name you chose and `your-token` with your token:

   ```sh
   docker run -d --name groovesignal-https --restart unless-stopped -p 443:8443 -v groovesignal-https:/data --add-host host.docker.internal:host-gateway -e DUCKDNS_NAME=your-choice -e DUCKDNS_TOKEN=your-token ghcr.io/groovesignal/groovesignal-https
   ```

2. Open Terminal, or PowerShell on Windows. If GrooveSignal runs on a Raspberry Pi or a server, connect to that first, and put `sudo` in front of every `docker` command on this page.
3. Copy the finished line, paste it into that window and press Return.

   <img width="520" src="images/https-run.webp" alt="The terminal: the command with the name and the token filled in, and the long line of letters and numbers that means it started">

When a long line of letters and numbers appears, the add-on is running. It also comes back after a restart. Skip to [step 3](#3-open-the-new-address).

| If it says | Do this |
|---|---|
| `port is already allocated` or `address already in use` | Another program uses 443. Run `docker rm -f groovesignal-https`, then the line again with `8443:8443` instead of `443:8443`. Your address then ends in `:8443` |
| `is already in use by container` | Run `docker rm -f groovesignal-https`, then the line again |

### On a Synology

Synology uses port 443 itself, so the add-on gets 8443.

1. In **File Station**, make a folder called `groovesignal-https` in the shared folder `docker`.
2. In **Container Manager**, make a project as you did for GrooveSignal. Call it `groovesignal-https`, choose the new folder, and paste this. Replace `your-choice` and `your-token` with your own:

   ```yaml
   services:
     https:
       image: ghcr.io/groovesignal/groovesignal-https
       container_name: groovesignal-https
       pull_policy: always
       restart: unless-stopped
       ports:
         - 8443:8443
       extra_hosts:
         - host.docker.internal:host-gateway
       environment:
         DUCKDNS_NAME: your-choice
         DUCKDNS_TOKEN: your-token
       volumes:
         - data:/data
   volumes:
     data:
       name: groovesignal-https
   ```

3. Start the project. If you turned on Synology's firewall, allow TCP port 8443 from your home network.

Skip to [step 3](#3-open-the-new-address).

### On Unraid

Unraid can use port 443 itself, so the add-on gets 8443.

1. Open the **Docker** tab, press **Add Container**, turn on **Advanced View**, and fill in:

   | Field | Value |
   |---|---|
   | Name | `groovesignal-https` |
   | Repository | `ghcr.io/groovesignal/groovesignal-https` |
   | Extra Parameters | `--add-host host.docker.internal:host-gateway -v groovesignal-https:/data` |
   | Network Type | Bridge |

2. Press **Add another Path, Port, Variable, Label or Device** three times:

   | Config Type | Name | Fill in |
   |---|---|---|
   | Port | HTTPS | Container Port `8443`, Host Port `8443` |
   | Variable | Name | Key `DUCKDNS_NAME`, Value: the name you chose |
   | Variable | Token | Key `DUCKDNS_TOKEN`, Value: your token |

3. Press **Apply**. On the **Docker** tab, turn on **Auto-Start** for it.

## 3. Open the new address

1. Wait two minutes while it gets the certificate.
2. Open `https://your-choice.duckdns.org`, with the name you chose. If you used port 8443, it's `https://your-choice.duckdns.org:8443`.
3. Sign in with GrooveSignal's password. A new address asks for it until someone has signed in once. After that, it works like the old one.

Now you can set up your phone:

- [Get GrooveSignal as an app](phone.md). If it's already on your Home Screen, remove it there and add it again from the new address.
- [Get alerts when a record is left spinning](phone.md#alerts-when-a-record-is-left-spinning)

## If GrooveSignal uses another port or computer

The add-on looks for GrooveSignal on the same computer, at port 8080. If it's somewhere else, set `RECEIVER`:

- **Another port, such as 8081:** `RECEIVER=http://host.docker.internal:8081`
- **Another computer:** `RECEIVER=http://192.168.1.20:8080`, with the address of the computer that runs GrooveSignal. At DuckDNS, enter the address of the computer that runs the add-on. The connection between the two isn't encrypted, so your password isn't either.

In the line from step 2, add it with `-e` in front, right before `ghcr.io`. On a Synology, add it under `environment` as `RECEIVER: http://…`. On Unraid, add a Variable with the key `RECEIVER`.

## If it doesn't work

The address only works on your home network. Check that your phone is on the same Wi-Fi as GrooveSignal, not on mobile data.

| What you see | What to do |
|---|---|
| The page or server can't be found | Your router may block names that lead to an address at home. Look in its settings for **DNS rebind protection** and add `your-choice.duckdns.org` as an exception. If it has no such setting, change the DNS on your phone. On an iPhone, set it to `1.1.1.1` in the Wi-Fi settings. On Android, search the settings for **Private DNS** and enter `one.one.one.one` |
| It takes forever, then gives up | Check that DuckDNS has the right home address. If the computer has a firewall, allow TCP port 443, or 8443 if you used that |
| A warning about the certificate | Wait two minutes and try again. If it's still there, look at the log, below |
| `Bad Gateway` or `Gateway Timeout` | The add-on can't reach GrooveSignal. Check that GrooveSignal runs, and that the add-on has [the right address and port](#if-groovesignal-uses-another-port-or-computer). If a server has a firewall, also allow TCP port 8080, or the one you use, from `172.16.0.0/12`, which is Docker's own network |
| `404 page not found` | The name in the address isn't the one you gave the add-on |

This shows the log. On a Synology or Unraid, open the log of `groovesignal-https` in Container Manager or on the Docker tab instead.

```sh
docker logs --tail 5 groovesignal-https
```

`(KO)` in the log means that DuckDNS didn't accept the name or the token. Remove the add-on and start it again with the right ones.

## Update or remove it

On a Mac, Windows PC, Raspberry Pi or Linux server, these two commands get the new version and remove the old one. Then run the line from step 2 again:

```sh
docker pull ghcr.io/groovesignal/groovesignal-https
docker rm -f groovesignal-https
```

To remove the add-on for good, run only the second command. On a Synology or Unraid, update or remove it where you started it: in Container Manager, or on the Docker tab.

Once the add-on is gone, you can also delete the name at DuckDNS. GrooveSignal keeps working at its old address.

## With your own reverse proxy

Point it at GrooveSignal's normal address, such as `http://192.168.1.20:8080`. If that's another computer, the connection between the two isn't encrypted. The proxy has to do four things, and Caddy and Traefik do them without extra settings. In nginx, you have to turn them on:

- Pass on the requested name and port in `Host` or `X-Forwarded-Host` (in nginx, that's `$http_host`)
- Send `X-Forwarded-Proto: https`, so the sign-in is only sent over HTTPS
- Pass on answers right away (`proxy_buffering off`), so the pages stay up to date
- Let large files through (`client_max_body_size 0`), so you can restore a backup

Traefik ends an upload after a minute. If restoring a large backup fails there, open GrooveSignal at its normal address and try again.

To get a certificate without opening anything to the internet, use a DNS challenge. Traefik has it built in, and [Caddy](https://caddyserver.com) needs the plugin for your DNS provider. In Caddy, it then looks like this, with your own name, provider, token and address:

```
music.example.com {
    tls {
        dns your-provider your-token
    }
    reverse_proxy 192.168.1.20:8080
}
```

The first time you open the new name, sign in with GrooveSignal's password. After that, it works like the old address.
