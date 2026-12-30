# Getting started

The microphone listens near your speakers. The receiver, a free program on a computer in your home, finds the song and shows it on a web page. You open that page on your TV, tablet or phone.

## The normal setup

Choose the computer that will run the receiver. Each guide starts with a list of what you need.

| Guide | Good to know |
|---|---|
| [Mac](guide-mac.md) | The easiest start. GrooveSignal stops when the Mac sleeps |
| [Windows PC](guide-windows.md) | The easiest start. GrooveSignal stops when the PC sleeps |
| [Raspberry Pi](guide-raspberry-pi.md) | Small and quiet, and can stay on all the time |
| [Synology NAS](guide-synology.md) | Always on, and set up in the browser |
| [Unraid](guide-unraid.md) | Always on, and set up in the browser |
| [Linux server](guide-linux.md) | Always on, with Docker Compose |

**A computer that's always on is best.** A desktop Mac or PC works too, as long as it doesn't go to sleep. A laptop usually does when you close the lid. It's still fine for trying GrooveSignal out.

If you're not sure, start with the desktop Mac or PC you already have. You can [move to another computer](updates.md#move-to-another-computer) later and take your songs and albums with you.

For any other system that runs Docker, follow the [Linux guide](guide-linux.md). If you can only paste a Compose file into a web page, as on many NAS systems, use the one in the [Synology guide](guide-synology.md#2-start-groovesignal). Ports and every setting are in [Docker Compose and settings](server.md).

## Optional: HTTPS

With [HTTPS](https.md), your phone can alert you without an extra app, and Android can show GrooveSignal full screen. It's a little more advanced, and you can add it at any time.
