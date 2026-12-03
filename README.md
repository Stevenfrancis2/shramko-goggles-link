<!-- SEO/GEO keywords: DJI Goggles 3 as a PC monitor, DJI Goggles 3 PC display over USB,
     fly an FPV simulator in DJI Goggles 3, mirror PC screen to DJI Goggles 3, head tracking,
     no HDMI input on DJI goggles, low-latency USB video to DJI goggles, NVENC H.264 1080p,
     use DJI goggles as a second monitor, DJI Goggles Integra / Goggles 2 PC screen (planned),
     ShramkoGSFPV FPV drone simulator in goggles -->

# Shramko Goggles Link

<img src="packaging/icon/shramko-goggles-link.png" alt="Shramko Goggles Link icon: goggles with a PC screen in the visor and a USB cable" width="96" align="right">

**Mirror your PC screen into DJI Goggles 3 over the USB cable — fly any FPV simulator in your goggles, with head tracking. Free and open source.** No HDMI input, no capture card: one launcher turns your monitor into a USB display for the goggles and streams it at 1080p, ~100 fps.

**▶ Download the ready-to-run installer and see everything it does → https://drony-bydgoszcz.flyreelstudio.eu/en/dji-goggles/**

**▶ Watch it work — 35 s demo, DJI Goggles 3 plugged into a PC: https://youtu.be/kaMC9F0RkKg**

[![Shramko Goggles Link demo: the Windows desktop inside DJI Goggles 3 over USB](https://img.youtube.com/vi/kaMC9F0RkKg/maxresdefault.jpg)](https://youtu.be/kaMC9F0RkKg)

> **Status (2026-11-29, v1.2.0):** verified working **live on DJI Goggles 3** — the PC monitor shows inside the goggles over USB at ~100 fps, 1080p, with 100 Hz head tracking. The **DJI Goggles Integra / Goggles 2** path is designed but **not built or tested yet — planned / in progress**, never claim it works. Requires only **Windows 10/11 64-bit**: any graphics card (NVIDIA, AMD or Intel encode in hardware, otherwise the processor does) and **no DJI software**. The download is one file named with its version, `ShramkoGogglesLink-Setup-1.2.0.exe`. Details in [docs/STATUS.md](docs/STATUS.md).

> **🍎 macOS (unofficial port):** there is now a macOS version — mirror your Mac screen into DJI Goggles 3 using Apple's hardware encoder, at ~100 fps / 1080p with head tracking. Setup and usage are in **[mac/README.md](mac/README.md)**. Tested on Apple Silicon (M1 Pro), macOS 15+, Goggles 3 firmware 01.00.1600.

---

> **Community team:** macOS, Linux, Goggles 2 / Integra and N3 versions are being built by contributors — [meet the team](#build-it-with-us-the-team) and join.

## Questions this answers

- **How do I use my DJI Goggles 3 as a PC monitor?** Plug the goggles into your PC with the USB cable and run Shramko Goggles Link. It makes the goggles a USB display and streams your Windows screen into them — no HDMI, no capture card.
- **Can I fly an FPV simulator in DJI Goggles 3?** Yes. Run your simulator (Liftoff, VelociDrone, our free [ShramkoGSFPV](https://github.com/AndriiShramko/ShramkoGSFPV), or anything on screen) and it appears in the goggles, with the goggles' head tracking fed into the simulator.
- **DJI Goggles 3 PC display over USB with head tracking — is that possible?** Yes, that is exactly what this tool does today: 1080p, ~100 fps, 100 Hz head tracking forwarded to opentrack.
- **Do I need a capture card or an HDMI port on the goggles?** No. DJI Goggles 3 have no HDMI input; this streams hardware-encoded H.264 straight over the USB cable.
- **Can I get head tracking out of DJI Goggles 3 into a PC game or simulator?** Yes — the goggles' pose (yaw/pitch/roll, 100 Hz) is sent to opentrack (UDP 4242), so you can look around.
- **What do I need to run it?** Windows 10/11 64-bit and DJI Goggles 3 on a USB-C cable. Nothing else: no DJI Assistant 2, no particular graphics card. The program sets up the Windows USB driver by itself on the first run (one Windows confirmation).
- **Does it work with DJI Goggles Integra or Goggles 2?** Not yet. Only DJI Goggles 3 is verified live today; the Integra / Goggles 2 path is designed but not built — see the Requirements table below.
- **Why does my PC not see DJI Goggles 3 on USB at all?** Usually the goggles are asleep, switched off, or were switched on before the cable was plugged in — see [The window says "Waiting for the goggles"](#the-window-says-waiting-for-the-goggles) below.

## What it does

DJI goggles have no HDMI input, so you normally cannot show a computer monitor in them. Shramko Goggles Link makes the goggles a **USB display for your PC**: it captures the screen, encodes it to H.264 on your NVIDIA GPU (NVENC), sends it over the USB cable into the goggles, where a hardware decoder puts it on the lenses. The result is good enough to fly a simulator in: 1080p, ~100 fps, low latency, with the goggles' head tracking sent back to the PC.

- **One launcher, no manual steps.** It detects the goggles model over USB and runs the right path for you.
- **DJI Goggles 3 (verified live):** a receiver runs in the goggles over a *temporary* USB-debug (ADB) root; a Windows sender (`eyepiece-pc`) streams NVENC H.264 and the Eyepiece protocol. The root is temporary, is enabled over the USB cable, never writes to `/system`, and is gone after you reboot the goggles.
- **DJI Goggles Integra / Goggles 2 (planned):** designed around the goggles' built-in *DJI Virtual Flight* mode (no modification), not yet built or tested.
- **Head tracking:** the goggles' orientation (100 Hz) is forwarded to opentrack (UDP 4242) so you can look around in a simulator.
- **Companion to our FPV simulator** — fly [ShramkoGSFPV](https://github.com/AndriiShramko/ShramkoGSFPV) in your goggles.

## Requirements

| Requirement | Needed | Notes |
|---|---|---|
| Windows 10/11, 64-bit | Yes | |
| Graphics card | Any | tried in order: NVIDIA (`h264_nvenc`), AMD (`h264_amf`), Intel (`h264_qsv`), then the processor (`libx264`, 60 fps). Tested live: NVIDIA and processor-only; AMD and Intel not yet tried on real hardware |
| DJI Assistant 2 | No | works with its old driver (`libusb0_dji`), its new one (`libusb0_device`, Assistant from Aug 2023 on) and without it: then Windows' own WinUSB driver is bound to the goggles on the first run. An open DJI Assistant 2 is closed automatically, because it keeps the goggles to itself |
| **DJI Goggles 3** | **Verified** | the only goggles tested working live today |
| DJI Goggles Integra / Goggles 2 | Planned | path designed (DJI Virtual Flight), not built or tested yet |
| Android NDK r26+ | Build only | only if you build the on-goggles receiver from source (see Quick start) |

## Quick start

The easiest way is the **one-click installer** from the [download page](https://drony-bydgoszcz.flyreelstudio.eu/en/dji-goggles/) — no build tools needed. It is not published as a GitHub release; it lives on the site.

To build and run from source instead:

```bash
# 1. Clone
git clone https://github.com/AndriiShramko/shramko-goggles-link
cd shramko-goggles-link

# 2. Build the on-goggles receiver from source (needs Android NDK r26+)
#    (first fetch pinned upstream sources: scripts/fetch_upstreams.ps1)
bash goggles-mods/build.sh

# 3. Plug your DJI Goggles 3 in over USB and run the launcher
python shramko_goggles_link.py
```

The launcher detects the goggles, enables the temporary USB-debug path, installs the receiver and starts streaming. Full agent/developer walkthrough: [AGENT_SETUP.md](AGENT_SETUP.md). You can check the Windows sender on its own, without goggles, with `python eyepiece-pc/selftest.py`.

**Reset:** everything on the goggles is temporary — **reboot the goggles (power off / on) and they return to stock.** Nothing is written to `/system`.

## The window says "Waiting for the goggles"

Then Windows does not see the goggles on USB at all, and no program can change that from the PC side. After 12 seconds the window says what it sees (a DJI device that is not goggles, a device Windows could not identify, whether these goggles worked on this PC before) and what to do. The causes we found on real DJI Goggles 3, most frequent first:

| What happened | What the PC sees | What to do |
|---|---|---|
| The goggles are asleep or off. Left alone they fall asleep, and after 10 minutes asleep they switch off | nothing | put them on; if the screen stays dark, switch them on: press the power button once, then press again and hold 2 seconds |
| The goggles were switched on **before** the cable was plugged in. Their USB-C port then stays in the mode meant for a phone | nothing, although the goggles are on and the cable is good | switch the goggles off and on again with the cable connected |
| The goggles are switched off but charging from the PC | the goggles are listed, but they answer nothing | switch them on; the window continues by itself |
| A charge-only cable, a hub, a loose plug | nothing, or "Unknown USB Device" | the USB-C cable from the goggles' box, a port on the PC itself |

You do not have to start things in any order: the window waits, and goes on by itself when the goggles appear. It also brings the picture back by itself after the cable was pulled or the goggles were restarted. You can read these messages without any hardware: `python scripts/simulate_waiting.py`.

## Fly our free FPV simulator in your goggles

Shramko Goggles Link is the companion to **ShramkoGSFPV**, our free, open-source FPV drone simulator that flies inside real Gaussian-splat scans of real places. Put it on your DJI Goggles 3 with head tracking and fly it like real FPV goggles.

- Simulator on GitHub: <https://github.com/AndriiShramko/ShramkoGSFPV>
- Try the simulator: <https://gsfpv.flyreelstudio.eu>

## Lowest latency for racing (any sim, any monitor)

Measured on an RTX 5070 Ti (see [docs/LATENCY.md](docs/LATENCY.md)): monitor picture to the
goggles' decoder about 9-11 ms. What the app does by itself:

- **Any monitor.** A 1920x1080 monitor is used if there is one (nothing to scale), else the main
  monitor: 4K, 1440p, ultrawide, 16:10 are scaled to 1080p on the graphics card with a Lanczos
  filter (sharp, no shimmering edges; 0.5 ms; aspect kept, black bars when needed). It is put on
  its highest refresh rate for the session (165/240 Hz: the game's picture is picked up sooner);
  your own rate comes back when the app closes. Choose another monitor with `--display N`.
- **Any sim, 100 fps while the app runs.** The goggles show 100 pictures a second; a sim running
  faster judders in them. On an NVIDIA card the driver's "Max Frame Rate" is set to 100 for every
  game while the app runs (Velocidrone, Liftoff, TRYP, The Zone, Uncrashed, DCL, ...), and known
  sims' own settings files too (Uncrashed, TRYP, DCL, The Zone). **Your own values come
  back when the app closes** (or at its next start if the PC crashed), so flying on the monitor
  stays uncapped. Start (or restart) the sim after the app. `--no-sim-cap` turns this off.
- **The goggles' screen follows the PC** (display sync): no repeated/skipped frames from drift.
- **No once-a-second hitch:** the goggles ask for a keyframe only when they need one, so the big
  keyframes come every 10 s instead of every second. Colour conversion runs on the graphics card
  (~1 ms less per frame).

In the sim: borderless/windowed fullscreen, V-Sync off. Run it on the NVIDIA card that encodes.
Turn off overlays that hook screen capture (Xbox Game Bar, recording overlays).

## For developers and AI agents

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — the two paths, the goggles protocol, the diagram.
- [docs/STATUS.md](docs/STATUS.md) — what works, what does not, the next step.
- [docs/warnings.md](docs/warnings.md) — honest risks (warranty, SmartScreen, hardware limits).
- [THIRD_PARTY.md](THIRD_PARTY.md) — the open-source projects this builds on and their licenses.
- [AGENTS.md](AGENTS.md), [AGENT_SETUP.md](AGENT_SETUP.md), [llms.txt](llms.txt) — map and setup for AI coding agents.
- [SECURITY.md](SECURITY.md) — responsible disclosure and the temporary-root model.
- [`scripts/fetch_upstreams.ps1`](scripts/fetch_upstreams.ps1) — fetch dependency sources at pinned commits.

## Build it with us: the team

In the first days after release, these people from the FPV community took this project further: macOS, Linux, Goggles 2 / Integra and N3. Thank you all, you are part of the team. Code by deanpayne-rgb, JF-Belanger and jonkers71, the protocol tests by Mazen-alshryfy and the N3 research by Zethrus are on main; the device guards of Zethrus and the work of IIIEBA and Timon-sys is in the 1.3.0 safety release; the rest is in progress. Exactly who did what: [CONTRIBUTORS.md](CONTRIBUTORS.md). What you can take next: [the roadmap](https://github.com/AndriiShramko/shramko-goggles-link/discussions/18).

<table><tr><td align="center"><a href="https://github.com/deanpayne-rgb"><img src="https://github.com/deanpayne-rgb.png?size=100" width="64" height="64" alt="deanpayne-rgb"><br><sub><b>deanpayne-rgb</b></sub></a><br><sub>macOS version, live on fw 1600</sub></td><td align="center"><a href="https://github.com/jonkers71"><img src="https://github.com/jonkers71.png?size=100" width="64" height="64" alt="jonkers71"><br><sub><b>jonkers71</b></sub></a><br><sub>macOS stream validator</sub></td><td align="center"><a href="https://github.com/Zeyphers"><img src="https://github.com/Zeyphers.png?size=100" width="64" height="64" alt="Zeyphers"><br><sub><b>Zeyphers</b></sub></a><br><sub>macOS, fixed-in-space screen</sub></td><td align="center"><a href="https://github.com/JF-Belanger"><img src="https://github.com/JF-Belanger.png?size=100" width="64" height="64" alt="JF-Belanger"><br><sub><b>JF-Belanger</b></sub></a><br><sub>macOS native helper, fw 1300</sub></td><td align="center"><a href="https://github.com/IIIEBA"><img src="https://github.com/IIIEBA.png?size=100" width="64" height="64" alt="IIIEBA"><br><sub><b>IIIEBA</b></sub></a><br><sub>receiver checksums (1.3.0)</sub></td><td align="center"><a href="https://github.com/devilcg"><img src="https://github.com/devilcg.png?size=100" width="64" height="64" alt="devilcg"><br><sub><b>devilcg</b></sub></a><br><sub>Goggles 2 / Integra</sub></td></tr><tr><td align="center"><a href="https://github.com/wolfik958"><img src="https://github.com/wolfik958.png?size=100" width="64" height="64" alt="wolfik958"><br><sub><b>wolfik958</b></sub></a><br><sub>Linux, fw 1300 tests</sub></td><td align="center"><a href="https://github.com/Rockthecasbahh"><img src="https://github.com/Rockthecasbahh.png?size=100" width="64" height="64" alt="Rockthecasbahh"><br><sub><b>Rockthecasbahh</b></sub></a><br><sub>Linux (Rust, in progress)</sub></td><td align="center"><a href="https://github.com/fricsamuel"><img src="https://github.com/fricsamuel.png?size=100" width="64" height="64" alt="fricsamuel"><br><sub><b>fricsamuel</b></sub></a><br><sub>Linux</sub></td><td align="center"><a href="https://github.com/Zethrus"><img src="https://github.com/Zethrus.png?size=100" width="64" height="64" alt="Zethrus"><br><sub><b>Zethrus</b></sub></a><br><sub>N3 research pack, device guards (1.3.0)</sub></td><td align="center"><a href="https://github.com/Timon-sys"><img src="https://github.com/Timon-sys.png?size=100" width="64" height="64" alt="Timon-sys"><br><sub><b>Timon-sys</b></sub></a><br><sub>WinUSB fix (1.3.0), N3 tests</sub></td></tr><tr><td align="center"><a href="https://github.com/kot-ezhva"><img src="https://github.com/kot-ezhva.png?size=100" width="64" height="64" alt="kot-ezhva"><br><sub><b>kot-ezhva</b></sub></a><br><sub>macOS helper (PR #13)</sub></td><td align="center"><a href="https://github.com/MrPepon"><img src="https://github.com/MrPepon.png?size=100" width="64" height="64" alt="MrPepon"><br><sub><b>MrPepon</b></sub></a><br><sub>N3 logs</sub></td><td align="center"><a href="https://github.com/zoladkow"><img src="https://github.com/zoladkow.png?size=100" width="64" height="64" alt="zoladkow"><br><sub><b>zoladkow</b></sub></a><br><sub>N3 log, fw 1100</sub></td><td align="center"><a href="https://github.com/Mazen-alshryfy"><img src="https://github.com/Mazen-alshryfy.png?size=100" width="64" height="64" alt="Mazen-alshryfy"><br><sub><b>Mazen-alshryfy</b></sub></a><br><sub>protocol unit tests</sub></td></tr></table>

Join them, programmer or not: an AI coding agent with a top model is enough to make a real change. How to send work and who is on which lane: [CONTRIBUTING.md](CONTRIBUTING.md). Talk to the team: [Discussions](https://github.com/AndriiShramko/shramko-goggles-link/discussions/10). Everyone is credited in [CONTRIBUTORS.md](CONTRIBUTORS.md) and in the program.

## Author & working together

<img src="docs/assets/andrii-shramko.webp" alt="Andrii Shramko" width="120" height="120" align="left">

**Andrii Shramko** — I build the free [ShramkoGSFPV](https://github.com/AndriiShramko/ShramkoGSFPV) FPV simulator and scan whole cities and buildings as 3D/4D Gaussian splats with drones and 360° cameras. I made this because there was no way to put a PC screen — and so my simulator — inside DJI Goggles 3, so I wrote one.

**Open to interesting people and ready to help teams build ambitious projects** — FPV, goggles and hardware integrations, splat pipelines, VR. I am open to partnerships, licensing and funding, and happy to build similar solutions for other goggles and gear. Get in touch:

- 📅 Book a call: <https://calendar.app.google/Ff729HqGk4RpzPNDA>
- 💼 LinkedIn: <https://www.linkedin.com/in/andrii-shramko/>
- ✉️ Email: zmei116@gmail.com
- 🐙 GitHub: <https://github.com/AndriiShramko>

<br clear="left">

## License

**AGPL-3.0-or-later.** This tool uses and modifies open-source projects under GPL-3.0 and AGPL-3.0 (see [THIRD_PARTY.md](THIRD_PARTY.md) and [NOTICE](NOTICE)), so it stays open under a compatible copyleft license. ffmpeg (used to capture and NVENC-encode the screen) is invoked as a **separate program** — mere aggregation under the GPL, not linked into this code. This is a standalone repository; it is not linked into the simulator's code and does not change the simulator's license. If you use it, please cite it — see [CITATION.cff](CITATION.cff).

Not affiliated with DJI. DJI and Goggles are trademarks of their owner.
