# LAN Video Sender: hardware, wiring and TODO

The feature itself is described in [the product README](../README.md#lan-video-sender-hdmi-capture).

## Hardware

Waveshare HDMI to CSI Adapter (Toshiba TC358743), input up to 1080p30, on a Raspberry Pi 4B.
Source for the wiring and Waveshare's setup notes (read 2026-12-27):
<https://www.waveshare.com/wiki/HDMI_to_CSI_Adapter>. HDCP-protected sources are not supported.

## Video: ribbon cable

- Use the Pi's **CAMERA** connector (between the HDMI ports and the audio jack). The
  identical-looking **DISPLAY** connector does not work.
- At the Pi, the metal contacts face the HDMI ports.
- At the board end the wiki doesn't say. With the cable flipped the wrong way there, our
  board's light stayed off.
- Power the Pi off before moving the cable.

## Audio: I2S wires (not connected or tested yet)

The ribbon carries no sound. Four wires go from pads on the board to the Pi's GPIO header:

| Board pad | Pi signal | Pi physical pin |
|---|---|---|
| WFS | GPIO19 | 35 |
| SCK | GPIO18 | 12 |
| SD | GPIO20 | 38 |
| GND | ground | any ground, e.g. 39 |

- Waveshare says to make and solder this cable yourself. If the board has bare pads, solder
  header pins to it before using jumper wires.
- Power the Pi off while connecting.
- A fan on `gpio-fan,gpiopin=14` (pin 8) does not clash with these pins.

## Boot config

In `config.txt`, in this order:

```
dtoverlay=tc358743
dtoverlay=tc358743-audio
```

New images get them from `SLIDE_ANNOUNCER_BOOT_CONFIG_EXTRA`; devices at 0.5.0_0.5.0 from the
`hotfixes/0.5.0_0.5.1` hotfix. Waveshare also adds `cma=96M` to `cmdline.txt`; our Pi 4
already reserves 512 MB, so we don't.

To try the wiring before installing anything (lasts until reboot):

```bash
sudo dtoverlay tc358743        # skip if already loaded
sudo dtoverlay tc358743-audio
arecord -l                     # note the tc358743 card number
arecord -D hw:N -d 10 -f cd /tmp/test.wav   # N = that card number
```

## TODO

Testing:

- [ ] Install the 0.5.0_0.5.1 hotfix, reboot, and check the sender finds the board by itself
- [ ] Send to a real Slide Announcer receiver over SRT (port 7002) and RIST (port 5000)
- [ ] Unplug and replug HDMI at each end, and put the source to sleep; check status and recovery
- [ ] Change the source resolution while streaming
- [ ] Leave a stream running for a few hours; check CPU temperature, stalls and delay drift
- [ ] Check the update hold in the two send modes (only wait-for-viewer was tried)
- [ ] Look over the Spanish wording on the settings page

Audio:

- [ ] Get jumper wires (and header pins if the board needs them) and wire it as above
- [ ] Record with `arecord` to confirm the wiring, and check it is the source's sound
- [ ] Add audio capture and encoding to `backend/video_sender.py`, with a sensible result when
      there is no wiring
- [ ] Check picture and sound stay in sync

Release:

- [ ] Ship the sender as an app update
- [ ] Decide which devices get the hotfix (only those with the board need it)

Known limit: with the cable out, the board has still reported it as connected, so "no picture"
covers both a missing cable and a source that is off.
