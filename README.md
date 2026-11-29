<p align="center">
  <img src="docs/icon.png" width="96" alt="Mic Booster icon">
</p>

<h1 align="center">Mic Booster</h1>

<p align="center">
  Make your mic louder in Discord and every other app, without losing your SteelSeries Sonar tuning.<br>
  A small Windows tray app: one slider, live meters, and a limiter so it never distorts.
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-green">
</p>

<p align="center">
  <img src="docs/screenshot.png" width="380" alt="Mic Booster window: +12 dB boost, live level meters, device pickers">
</p>

---

## Why

Friends say they can't hear you, even with every slider at 100% and your volume at 200% on their side. A common cause is software processing between your mic and Discord: an EQ preset that cuts the voice frequencies, noise suppression, or several of these stacked. Windows and Sonar both stop at 100%, so there's nothing left to turn up.

Mic Booster adds the missing loudness **after** all of that, so your EQ and noise settings stay exactly as they are:

```mermaid
flowchart LR
    A["🎧 Headset mic"] --> B["SteelSeries Sonar<br/>(your EQ, ClearCast…)"]
    B --> C["<b>Mic Booster</b><br/>+dB gain → limiter"]
    C --> D["VB-Audio Virtual Cable<br/>CABLE Input → CABLE Output"]
    D --> E["Discord, games,<br/>OBS, any app"]
```

It isn't tied to one headset or to Sonar: you can pick any microphone as the input.

## Features

- **Boost slider** from 0 to +24 dB, with quick buttons (+6, +10, +14, +18). Changes are instant and click-free.
- **Peak limiter**: louder never means distorted. Loud bursts are held just under 0 dB.
- **Live meters** for the level coming in and the level going to your apps.
- **On/off switch**: pass your mic through unchanged without closing anything.
- **Tray icon**: closing the window keeps it running. Click the icon to open it again; right-click to turn the boost off or quit.
- **Start with Windows**: one checkbox. It starts hidden in the tray at every boot.
- **Recovers by itself**: waits for Sonar at boot, reconnects if a device disappears, and switches to VB-Cable as soon as it's installed.
- **Remembers your settings** and runs only one copy at a time.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer
- [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (free). Mic Booster sends your boosted voice into it, and apps use it as a microphone.
- Optional: [SteelSeries Sonar](https://steelseries.com/gg/sonar). Mic Booster boosts "SteelSeries Sonar - Microphone" by default; any other mic works too.

## Installation

1. **Get the code** (or download the ZIP from the green **Code** button):

   ```powershell
   git clone https://github.com/OZX-OG/mic-booster.git
   cd mic-booster
   ```

2. **Install the Python packages:**

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. **Install VB-Audio Virtual Cable:** download it from [vb-audio.com/Cable](https://vb-audio.com/Cable/), unzip it, right-click `VBCABLE_Setup_x64.exe` → **Run as administrator** → **Install Driver**. A restart is usually not needed.

4. **Start Mic Booster:** double-click `mic_booster.bat`.

## Setup in Discord and Windows

Mic Booster shows the mic to choose at the bottom of its window. With VB-Cable it's **CABLE Output**.

**Discord:** User Settings → Voice & Video → **Microphone** → `CABLE Output (VB-Audio Virtual Cable)`

**All other apps (Windows default mic):**

1. Press <kbd>Win</kbd> + <kbd>R</kbd>, type `mmsys.cpl`, press Enter.
2. **Recording** tab → right-click **CABLE Output** → **Set as Default Device**.
3. Right-click it again → **Set as Default Communication Device**.

> [!WARNING]
> Never set **CABLE Input** (in the **Playback** tab) as your default speaker. Your game and music would then go straight into your mic.

Ask a friend to put your volume back to 100% in Discord, then raise the boost until they hear you well. +6 dB doubles the signal level; +12 dB makes it four times higher.

## Using it

| You want to… | Do this |
|---|---|
| Open the window | Click the orange mic icon in the tray, or double-click `mic_booster.bat` |
| Make the mic louder or quieter | Move the **Boost** slider or click a preset |
| Hear yourself unboosted for a moment | Click **ON** to switch the boost off. The mic still works, just unboosted |
| Start it with Windows | Tick **Start with Windows** |
| Stop it completely | Right-click the tray icon → **Quit Mic Booster** |

**Reading the meters:** while you talk, **To Discord / apps** should be **green**. Grey or yellow means too quiet, so raise the boost. If **Limiter holding back … dB** shows a lot of the time, you're boosting more than needed; lower it a bit for the most natural sound.

### Command line

The audio engine also runs on its own, without the window:

```powershell
python mic_booster.py --gain 12          # boost by 12 dB until Ctrl+C
python mic_booster.py --list             # list audio devices
python mic_booster.py --in "Microphone (USB Audio)" --out "CABLE Input"
```

## Troubleshooting

<details>
<summary><b>The window says "NGENUITY adds a quiet background hiss"</b></summary>

<br>
<img src="docs/screenshot-no-vbcable.png" width="320" align="right" alt="Mic Booster without VB-Cable: warning about NGENUITY hiss">

VB-Cable isn't installed (or Windows doesn't see it yet), so Mic Booster uses HyperX NGENUITY's virtual mic instead. It works, but NGENUITY adds a constant hiss of about −35 dB. Install VB-Cable: Mic Booster switches to it on its own within a few seconds. Until then, Discord's **Noise Suppression** removes most of the hiss.
<br clear="right">
</details>

<details>
<summary><b>My friends still say I'm quiet</b></summary>

- Check that Discord's microphone is **CABLE Output**, not your headset or the Sonar mic. Those come *before* the booster.
- Raise the boost. Watch the **To Discord / apps** meter: green while you talk.
- In Discord, **Automatically Adjust Input Sensitivity** or a high sensitivity slider can cut quiet words; lower the slider.
- If your Sonar mic EQ cuts the 1–3 kHz range a lot, your voice sounds thin even when the level is high. Make those dips shallower.
</details>

<details>
<summary><b>My voice sounds distorted or "squashed"</b></summary>

The boost is higher than needed and the limiter is working all the time. Lower the slider until **Limiter idle** shows most of the time while you talk normally.
</details>

<details>
<summary><b>Friends can hear my game or music</b></summary>

**CABLE Input** became your default speaker; Windows sometimes does this right after installing VB-Cable. Open `mmsys.cpl` → **Playback** and set your real headset (or Sonar Gaming) as default again.
</details>

<details>
<summary><b>The status dot is red / it says "not found"</b></summary>

The input mic isn't available. If you use Sonar, make sure SteelSeries GG is running; Mic Booster keeps retrying every few seconds and connects as soon as the mic appears. Otherwise, pick another mic under **Boost this microphone**.
</details>

<details>
<summary><b>It doesn't start with Windows</b></summary>

Tick **Start with Windows** in the window. It creates `Mic Booster.vbs` in your Startup folder (`shell:startup`). Check that it isn't disabled in Task Manager → **Startup**. If Python was moved or reinstalled, untick and tick the box again so the shortcut points to the new Python.
</details>

<details>
<summary><b>Something else is wrong</b></summary>

Look for `data/mic_booster_error.log` next to the app. It's only created when something fails.
</details>

## How it works

- `mic_booster.py` opens two WASAPI streams with [sounddevice](https://python-sounddevice.readthedocs.io/): it reads your mic in 10 ms blocks, applies the gain, and writes the result into the virtual cable.
- **Limiter:** for each block it computes the gain that would keep the peak under the ceiling (−1 dBFS). If the block would clip, the gain drops immediately for that whole block (no overshoot). Afterwards it recovers smoothly over about 200 ms. Slider changes ramp over about 50 ms, so moving it doesn't click.
- A small buffer (at most about 80 ms) connects the two streams, and the oldest audio is dropped if the two devices' clocks drift apart, so latency stays low.
- `mic_booster_app.py` is the Tkinter window and the [pystray](https://github.com/moses-palmer/pystray) tray icon. A watchdog restarts the audio if a device disappears, and a named mutex keeps it to one copy. Launching it a second time just shows the running window.

## Project structure

```
mic_booster_app.py      window + tray app
mic_booster.py          audio engine (gain + limiter) and command-line booster
mic_booster.bat         opens the window, or shows it if it's already running
requirements.txt        Python packages
tests/                  unit tests
docs/                   README images
data/                   created at runtime (ignored by git)
  mic_booster.json        your settings
  mic_booster_error.log   only created if something goes wrong
```

## Running the tests

```powershell
python -m unittest discover -s tests -v
```

## Uninstall

1. Untick **Start with Windows**, then right-click the tray icon → **Quit Mic Booster**.
2. Delete the folder.
3. Optional: uninstall VB-Cable by running `VBCABLE_Setup_x64.exe` as administrator → **Remove Driver**.

## License

[MIT](LICENSE)

---

<sub>Not affiliated with HyperX, SteelSeries, VB-Audio or Discord. Product names belong to their owners.</sub>
