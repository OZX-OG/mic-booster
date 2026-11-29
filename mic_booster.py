"""Mic Booster engine + command line - makes your mic louder *after* SteelSeries Sonar.

Signal chain:
    HyperX mic -> Sonar (your EQ tuning) -> Mic Booster (gain + limiter) -> virtual cable -> Discord / apps

It reads "SteelSeries Sonar - Microphone", multiplies the level by the boost (dB) and runs it
through a peak limiter so the result never goes above the ceiling (no distortion / clipping),
then plays it into a virtual audio cable. Apps use the cable's *output* side as microphone.

Recommended cable: VB-Audio Virtual Cable (free, https://vb-audio.com/Cable/).
    Booster plays into "CABLE Input"  ->  apps use "CABLE Output" as microphone.
Fallback (no install needed, but adds background hiss): "NGENUITY - Microphone Mix" -> "NGENUITY - Microphone".

The window app is mic_booster_app.py. This file also works on its own:
    python mic_booster.py                 # +10 dB, auto-detect devices
    python mic_booster.py --gain 14       # louder
    python mic_booster.py --list          # show device names
"""
from __future__ import annotations

import argparse
import collections
import sys
import threading
import time

import numpy as np
import sounddevice as sd

DEFAULT_IN = "SteelSeries Sonar - Microphone"
# Windows sometimes names VB-Cable's playback side "Speakers (VB-Audio Virtual Cable)" until it settles
CABLE_OUTS = ("CABLE Input", "Speakers (VB-Audio Virtual Cable)", "VB-Audio Virtual Cable")
FALLBACK_OUTS = ("NGENUITY - Microphone Mix",)
AUTO = "Auto"
BLOCK = 480  # 10 ms at 48 kHz
MAX_QUEUE_BLOCKS = 8  # ~80 ms; older audio is dropped if the two device clocks drift


def db(x: float) -> float:
    return 20.0 * np.log10(max(float(x), 1e-7))


def refresh_devices() -> None:
    """Make PortAudio re-scan devices (needed to see devices added after start). Only call while stopped."""
    try:
        sd._terminate()
        sd._initialize()
    except Exception:
        pass


def wasapi_devices(kind: str) -> list[tuple[int, str]]:
    """(index, name) of WASAPI devices that can do `kind` ('input' or 'output')."""
    apis = sd.query_hostapis()
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    return [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if apis[d["hostapi"]]["name"] == "Windows WASAPI" and d[key] > 0
    ]


def find_device(names, kind: str) -> tuple[int, str] | None:
    devices = wasapi_devices(kind)
    for want in names:
        for idx, name in devices:
            if want and want.lower() in name.lower():
                return idx, name
    return None


def resolve_output(choice: str) -> tuple[int, str] | None:
    if choice and choice != AUTO:
        return find_device([choice], "output")
    return find_device(CABLE_OUTS, "output") or find_device(FALLBACK_OUTS, "output")


def apps_mic_name(output_name: str) -> str:
    """The microphone apps should pick, for a given booster output device."""
    if "VB-Audio Virtual Cable" in output_name or output_name.startswith("CABLE In"):
        return "CABLE Output"
    return output_name.split(" (")[0].replace("Microphone Mix", "Microphone")


def is_hissy(output_name: str) -> bool:
    return "NGENUITY" in output_name


class Limiter:
    """Gain stage + block-based peak limiter (instant attack, smooth release, smoothed gain changes)."""

    def __init__(self, samplerate: int, gain_db: float, ceiling_db: float = -1.0, release_ms: float = 200.0):
        self.target_gain = 10 ** (gain_db / 20)
        self.gain = self.target_gain
        self.ceiling = 10 ** (ceiling_db / 20)
        self.release_coef = np.exp(-1.0 / (samplerate * release_ms / 1000.0))
        self.g = 1.0  # limiter gain (<= 1)
        self.total = self.gain  # gain applied at the end of the previous block

    def set_gain_db(self, gain_db: float) -> None:
        self.target_gain = 10 ** (gain_db / 20)

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        # move the user gain towards its target over ~50 ms so slider moves don't click
        self.gain += (self.target_gain - self.gain) * min(1.0, n / 2400)
        peak = float(np.abs(block).max()) * self.gain if block.size else 0.0
        target = min(1.0, self.ceiling / peak) if peak > 0 else 1.0
        if target < self.g:
            self.g = target  # attack: this whole block is reduced, so it can't clip
            new_total = self.gain * self.g
            ramp = np.full(n, new_total, dtype=np.float32)
        else:
            rel = self.release_coef ** n
            self.g = self.g * rel + target * (1.0 - rel)
            new_total = self.gain * self.g
            ramp = np.linspace(self.total, new_total, n, dtype=np.float32)
        self.total = new_total
        y = block * ramp[:, None]
        return np.clip(y, -self.ceiling, self.ceiling).astype(np.float32)


class BoosterEngine:
    """Runs the input -> limiter -> output audio path on PortAudio threads."""

    def __init__(self, gain_db: float = 10.0, ceiling_db: float = -1.0):
        self.gain_db = gain_db
        self.ceiling_db = ceiling_db
        self.enabled = True
        self.input_name = ""
        self.output_name = ""
        self.error = ""
        self.limiter: Limiter | None = None
        self._streams: list = []
        self._buf: collections.deque = collections.deque()
        self._lock = threading.Lock()
        self._failed = threading.Event()
        self._meter = {"in": 0.0, "out": 0.0, "gr": 1.0}

    # ---- control -------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._streams) and not self._failed.is_set() and all(s.active for s in self._streams)

    def set_gain(self, gain_db: float) -> None:
        self.gain_db = gain_db
        if self.limiter:
            self.limiter.set_gain_db(gain_db if self.enabled else 0.0)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.set_gain(self.gain_db)

    def start(self, input_choice: str = DEFAULT_IN, output_choice: str = AUTO, rescan: bool = False) -> bool:
        self.stop()
        if rescan:
            refresh_devices()
        self.error = ""
        inp = find_device([input_choice or DEFAULT_IN], "input")
        out = resolve_output(output_choice)
        if not inp:
            self.error = f'Microphone "{input_choice}" not found (is SteelSeries GG running?)'
            return False
        if not out:
            self.error = "No virtual cable found - install VB-Audio Virtual Cable"
            return False
        in_info, out_info = sd.query_devices(inp[0]), sd.query_devices(out[0])
        sr = int(in_info["default_samplerate"])
        in_ch = min(2, in_info["max_input_channels"])
        out_ch = min(2, out_info["max_output_channels"])
        try:
            extra = sd.WasapiSettings(auto_convert=True)
        except TypeError:
            extra = None

        self.limiter = Limiter(sr, self.gain_db if self.enabled else 0.0, self.ceiling_db)
        self._buf.clear()
        self._failed.clear()

        def on_input(indata, frames, t, status):
            try:
                y = self.limiter.process(indata.astype(np.float32))
                if y.shape[1] != out_ch:
                    y = np.repeat(y.mean(axis=1, keepdims=True), out_ch, axis=1)
                m = self._meter
                m["in"] = max(m["in"], float(np.abs(indata).max()))
                m["out"] = max(m["out"], float(np.abs(y).max()))
                m["gr"] = min(m["gr"], self.limiter.g)
                with self._lock:
                    self._buf.append(y)
                    while len(self._buf) > MAX_QUEUE_BLOCKS:
                        self._buf.popleft()
            except Exception:
                self._failed.set()
                raise

        def on_output(outdata, frames, t, status):
            filled = 0
            with self._lock:
                while filled < frames and self._buf:
                    chunk = self._buf[0]
                    take = min(frames - filled, len(chunk))
                    outdata[filled:filled + take] = chunk[:take]
                    if take < len(chunk):
                        self._buf[0] = chunk[take:]
                    else:
                        self._buf.popleft()
                    filled += take
            if filled < frames:
                outdata[filled:] = 0

        def on_finished():
            if self._streams:
                self._failed.set()  # device vanished / stream died while we expected it to run

        try:
            sin = sd.InputStream(device=inp[0], channels=in_ch, samplerate=sr, blocksize=BLOCK, dtype="float32",
                                 callback=on_input, finished_callback=on_finished, extra_settings=extra)
            sout = sd.OutputStream(device=out[0], channels=out_ch, samplerate=sr, blocksize=BLOCK, dtype="float32",
                                   callback=on_output, finished_callback=on_finished, extra_settings=extra)
            self._streams = [sin, sout]
            sout.start()
            sin.start()
        except Exception as e:
            self.error = f"Couldn't open audio devices: {e}"
            self.stop()
            return False
        self.input_name, self.output_name = inp[1], out[1]
        return True

    def stop(self) -> None:
        streams, self._streams = self._streams, []
        for s in streams:
            try:
                s.abort()
                s.close()
            except Exception:
                pass

    def read_meter(self) -> tuple[float, float, float]:
        """Peak in, peak out (dBFS) and limiter reduction (dB) since the last call."""
        m = self._meter
        vals = (db(m["in"]), db(m["out"]), db(m["gr"]))
        m.update({"in": 0.0, "out": 0.0, "gr": 1.0})
        return vals


def main() -> int:
    ap = argparse.ArgumentParser(description="Boost your mic after SteelSeries Sonar.")
    ap.add_argument("--gain", type=float, default=10.0, help="boost in dB (default 10; 6 = 2x, 12 = 4x)")
    ap.add_argument("--ceiling", type=float, default=-1.0, help="max output level in dBFS (default -1)")
    ap.add_argument("--in", dest="inp", default=DEFAULT_IN, help=f'input device name (default "{DEFAULT_IN}")')
    ap.add_argument("--out", default=AUTO, help='output device name (default: "CABLE Input" if installed)')
    ap.add_argument("--list", action="store_true", help="list WASAPI devices and exit")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run until Ctrl+C)")
    args = ap.parse_args()

    if args.list:
        print("INPUT devices:")
        for i, n in wasapi_devices("input"):
            print(f"  [{i}] {n}")
        print("OUTPUT devices:")
        for i, n in wasapi_devices("output"):
            print(f"  [{i}] {n}")
        return 0

    engine = BoosterEngine(args.gain, args.ceiling)
    if not engine.start(args.inp, args.out):
        print(engine.error)
        return 1
    if is_hissy(engine.output_name):
        print("NOTE: NGENUITY's virtual mic adds a constant background hiss (about -35 dB).")
        print("      Install VB-Audio Virtual Cable for a clean signal.\n")
    print(f"Mic Booster  +{args.gain:.1f} dB, limiter ceiling {args.ceiling:.1f} dBFS")
    print(f"  from: {engine.input_name}")
    print(f"  to:   {engine.output_name}")
    print(f'  -> In Discord/apps choose microphone: "{apps_mic_name(engine.output_name)}"')
    print("Ctrl+C to stop.\n")

    start = time.time()
    try:
        while not args.seconds or time.time() - start < args.seconds:
            time.sleep(0.25)
            if not engine.running:
                print("\nAudio device lost - reconnecting...")
                time.sleep(2)
                engine.start(args.inp, args.out, rescan=True)
                continue
            i, o, gr = engine.read_meter()
            bar = "#" * int(max(0, (o + 60) / 60 * 30))
            sys.stdout.write(f"\r  in {i:6.1f} dB   out {o:6.1f} dB  {bar:<30}  limiter {gr:5.1f} dB ")
            sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    engine.stop()
    print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
