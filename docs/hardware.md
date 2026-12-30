# The microphone's hardware

The microphone is an M5Stack Atom VoiceS3R (C126-ECHO, sold as Atom EchoS3R before). It has an ESP32-S3 with PSRAM, 8 MB of flash and an ES8311 audio codec.

## Add a light that shows when it's listening

The firmware can't use the board's green light. Connect your own between GPIO 2 (the yellow wire of the expansion port) and ground:

- a 3.3 V indicator that lights when its input is high, or
- an LED with a 330 Ω resistor.

It works without changing the firmware. It's off when the microphone is muted, starting or not connected.

## Pins

| Function | GPIO |
|---|---|
| Top button | 41 |
| Light for "listening", if you add one | 2 |
| I²C SDA / SCL, codec at address 0x18 | 45 / 0 |
| I²S BCLK / word select / MCLK | 17 / 3 / 11 |
| I²S data from the microphone / to the speaker | 4 / 48 |
| Speaker amplifier | 18, kept low, so it's off |

## Sound

The firmware records 16 kHz mono through M5Unified. That leaves the codec's gain at 0 dB, which is low for a room, so the firmware sets it to +12 dB (register `0x14`, value `0x14`) each time the codec starts.

Measured on two record sides at normal volume:

| Gain | Music above the noise of the room | Peaks |
|---|---|---|
| 0 dB | about 15 dB | near -27 dBFS |
| +12 dB | about 23 dB | near -14 dBFS, nothing clipped |

The first second has a loud thump, which recognition skips.

## The original software

With its original software, the microphone shows up on a computer as a USB microphone named "usb uac". M5Stack has that software on its [board page](https://docs.m5stack.com/en/core/Atom_VoiceS3R), with the schematics. The pins above also come from the [M5Unified 0.3.1 driver](https://github.com/m5stack/M5Unified/blob/0.3.1/src/M5Unified.inl).
