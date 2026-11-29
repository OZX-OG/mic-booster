"""Mic Booster - window + tray app.

Makes your mic louder after SteelSeries Sonar (see mic_booster.py for the audio engine).

    python mic_booster_app.py          # open the window
    pythonw mic_booster_app.py --tray  # start hidden in the tray (used by "Start with Windows")

Closing the window hides it to the tray; quit from the tray icon menu.
Settings are saved in data/mic_booster.json.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import sys
import threading
import time
import traceback
import uuid
import tkinter as tk
from tkinter import ttk

import mic_booster as mb

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
SETTINGS_FILE = os.path.join(DATA_DIR, "mic_booster.json")
ERROR_LOG = os.path.join(DATA_DIR, "mic_booster_error.log")
APP_NAME = "Mic Booster"
MUTEX_NAME = "Local\\HyperXMicBooster.Instance"
SHOW_EVENT_NAME = "Local\\HyperXMicBooster.Show"

DEFAULTS = {"gain_db": 10.0, "enabled": True, "input": mb.DEFAULT_IN, "output": mb.AUTO}
GAIN_MIN, GAIN_MAX = 0.0, 24.0
PRESETS = (6, 10, 14, 18)

BG, PANEL, TEXT, MUTED = "#1b1e24", "#262a33", "#e8e8ea", "#9aa0ab"
ACCENT, GREEN, YELLOW, RED, GREY = "#e8912d", "#3fb950", "#d29922", "#f85149", "#4a505c"

kernel32 = ctypes.windll.kernel32


# ---------------------------------------------------------------- settings / autostart
def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    s["gain_db"] = min(GAIN_MAX, max(GAIN_MIN, float(s["gain_db"])))
    return s


def save_settings(s: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def startup_folder() -> str:
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 7, None, 0, buf)  # CSIDL_STARTUP
    return buf.value


def autostart_path() -> str:
    return os.path.join(startup_folder(), f"{APP_NAME}.vbs")


def autostart_enabled() -> bool:
    return os.path.exists(autostart_path())


def set_autostart(on: bool) -> None:
    path = autostart_path()
    if not on:
        if os.path.exists(path):
            os.remove(path)
        return
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    cmd = f'"{pythonw}" "{os.path.abspath(__file__)}" --tray'
    with open(path, "w", encoding="ascii") as f:
        f.write('CreateObject("WScript.Shell").Run "' + cmd.replace('"', '""') + '", 0, False\r\n')


def cable_present() -> bool:
    """Is a VB-Audio "CABLE Input" playback device active? (registry check; safe while streams run)"""
    import winreg
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base)
    except OSError:
        return False
    with root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                return False
            i += 1
            try:
                with winreg.OpenKey(root, sub) as dk:
                    if winreg.QueryValueEx(dk, "DeviceState")[0] != 1:
                        continue
                with winreg.OpenKey(root, sub + r"\Properties") as pk:
                    names = []
                    for prop in ("{a45c254e-df1c-4efd-8020-67d146a850e0},2", "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"):
                        try:
                            names.append(str(winreg.QueryValueEx(pk, prop)[0]))
                        except OSError:
                            pass
                if any(n.startswith("CABLE In") or n == "VB-Audio Virtual Cable" for n in names):
                    return True
            except OSError:
                continue


# ---------------------------------------------------------------- single instance
def claim_single_instance() -> bool:
    """True if we are the only instance. Otherwise asks the running one to show its window."""
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        ev = kernel32.OpenEventW(0x0002, False, SHOW_EVENT_NAME)  # EVENT_MODIFY_STATE
        if ev:
            kernel32.SetEvent(ev)
            kernel32.CloseHandle(ev)
        return False
    return True


# ---------------------------------------------------------------- tray icon
def make_icon_image(enabled: bool, size: int = 64):
    """Round orange badge with a white mic. Round (with transparent corners) so it doesn't merge
    with square tray icons next to it, e.g. the battery logger's."""
    from PIL import Image, ImageDraw
    s = 4  # draw 4x larger, then shrink: smooth edges
    img = Image.new("RGBA", (64 * s, 64 * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = lambda *xy: tuple(v * s for v in xy)
    d.ellipse(box(4, 4, 60, 60), fill=ACCENT if enabled else GREY)
    d.rounded_rectangle(box(25, 13, 39, 36), radius=7 * s, fill="white")         # mic capsule
    d.arc(box(18, 21, 46, 44), start=0, end=180, fill="white", width=4 * s)      # holder
    d.line(box(32, 44, 32, 50), fill="white", width=4 * s)                       # stem
    d.line(box(24, 51, 40, 51), fill="white", width=4 * s)                       # base
    return img.resize((size, size), Image.LANCZOS)


# Tray identity. Every Python tray app runs as pythonw.exe, and pystray 0.19 always registers
# icon id 0 (it sends the id as `hID`, a field NOTIFYICONDATAW doesn't have). Windows then
# treats all of them as ONE icon: moving one into the hidden (^) area moves the others too.
# A GUID gives this icon its own identity, so Windows remembers its place separately.
TRAY_ICON_ID = 0x4D42  # "MB"
TRAY_GUID = uuid.UUID("7c1e4a52-3d8f-4b6e-9a07-2f5d8c41b9e3")


def tray_icon_class(pystray):
    try:
        from pystray._util import win32
    except ImportError:
        return pystray.Icon
    NID = win32.NOTIFYICONDATAW

    def guid_struct():
        return NID.GUID.from_buffer_copy(TRAY_GUID.bytes_le)

    class Icon(pystray.Icon):
        _use_guid = True

        def _send(self, code, flags, use_guid, **kwargs):
            data = NID(cbSize=ctypes.sizeof(NID), hWnd=self._hwnd, uID=TRAY_ICON_ID,
                       uFlags=flags | (win32.NIF_GUID if use_guid else 0), **kwargs)
            if use_guid:
                data.guidItem = guid_struct()
            return win32.Shell_NotifyIcon(code, data)

        def _message(self, code, flags, **kwargs):
            if code == win32.NIM_ADD and self._use_guid:
                # an icon left behind by a crashed run keeps our GUID busy: remove it first
                stale = NID(cbSize=ctypes.sizeof(NID), uFlags=win32.NIF_GUID)
                stale.guidItem = guid_struct()
                win32.Shell_NotifyIcon(win32.NIM_DELETE, stale)
                if self._send(code, flags, True, **kwargs):
                    return
                # Windows ties a GUID to the program's path; if Python moved, it refuses it.
                # Fall back to a plain icon so the tray icon never goes missing.
                self._use_guid = False
            self._send(code, flags, self._use_guid, **kwargs)

    return Icon


class Tray:
    def __init__(self, events: queue.Queue, app: "App"):
        import pystray
        self.pystray, self.app = pystray, app
        post = lambda name: (lambda *_: events.put(name))
        menu = pystray.Menu(
            pystray.MenuItem(lambda _: app.tray_status(), None, enabled=False),
            pystray.MenuItem("Open Mic Booster", post("show"), default=True),
            pystray.MenuItem("Boost on", post("toggle"), checked=lambda _: app.settings["enabled"]),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Mic Booster", post("quit")),
        )
        self.icon = tray_icon_class(pystray)("mic_booster", make_icon_image(True), APP_NAME, menu)
        self.icon.run_detached()

    def update(self, enabled: bool, tooltip: str) -> None:
        try:
            self.icon.icon = make_icon_image(enabled)
            self.icon.title = tooltip[:120]
            self.icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- meter widget
class Meter(tk.Canvas):
    W, H = 330, 16

    def __init__(self, parent, good_from: float):
        super().__init__(parent, width=self.W, height=self.H, bg=GREY, highlightthickness=0, bd=0)
        self.good_from = good_from
        self.bar = self.create_rectangle(0, 0, 0, self.H, fill=GREEN, width=0)
        self.peak = self.create_line(0, 0, 0, self.H, fill="white", width=2)
        for mark in (-48, -36, -24, -12, -6):
            x = self.x(mark)
            self.create_line(x, self.H - 4, x, self.H, fill=BG)
        self.hold, self.shown = -90.0, -90.0

    def x(self, value_db: float) -> float:
        return (max(-60.0, min(0.0, value_db)) + 60.0) / 60.0 * self.W

    def set(self, value_db: float) -> None:
        self.shown = value_db if value_db > self.shown else self.shown - 1.5  # smooth fall
        self.hold = value_db if value_db > self.hold else self.hold - 0.4
        v = self.shown
        color = RED if v > -1.5 else GREEN if v > self.good_from else YELLOW if v > -40 else MUTED
        self.coords(self.bar, 0, 0, self.x(v), self.H)
        self.itemconfigure(self.bar, fill=color)
        px = self.x(self.hold)
        self.coords(self.peak, px, 0, px, self.H)


# ---------------------------------------------------------------- main window
class App:
    def __init__(self, start_hidden: bool):
        self.settings = load_settings()
        self.engine = mb.BoosterEngine(self.settings["gain_db"])
        self.engine.enabled = self.settings["enabled"]
        self.events: queue.Queue = queue.Queue()
        self.want_running = True
        self.retry_in = 0
        self.next_cable_try = 0.0
        self.status_text = "Starting..."
        self.status_color = YELLOW
        self.tray = None

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.report_callback_exception = self.on_tk_error
        try:
            from PIL import ImageTk
            self._icon_img = ImageTk.PhotoImage(make_icon_image(True))
            self.root.iconphoto(True, self._icon_img)
        except Exception:
            pass
        self.build_ui()

        try:
            self.tray = Tray(self.events, self)
        except Exception:
            self.tray = None  # no tray: closing the window quits
        self.root.protocol("WM_DELETE_WINDOW", self.hide if self.tray else self.quit)
        threading.Thread(target=self.wait_for_show_requests, daemon=True).start()

        if start_hidden and self.tray:
            self.root.withdraw()
        self.start_engine()
        self.root.after(50, self.tick_meter)
        self.root.after(1000, self.tick_watchdog)
        self.root.after(100, self.pump_events)

    # ---- UI -------------------------------------------------------------------
    def build_ui(self) -> None:
        r = self.root
        style = ttk.Style(r)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT,
                        arrowcolor=TEXT, bordercolor=GREY, lightcolor=PANEL, darkcolor=PANEL)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", TEXT)])
        r.option_add("*TCombobox*Listbox.background", PANEL)
        r.option_add("*TCombobox*Listbox.foreground", TEXT)
        r.option_add("*TCombobox*Listbox.selectBackground", ACCENT)

        lbl = lambda parent, text="", size=10, color=TEXT, bold=False, **kw: tk.Label(
            parent, text=text, bg=parent["bg"], fg=color,
            font=("Segoe UI", size, "bold" if bold else "normal"), **kw)

        outer = tk.Frame(r, bg=BG, padx=18, pady=14)
        outer.pack(fill="both")

        # header
        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x")
        lbl(head, APP_NAME, 15, bold=True).pack(side="left")
        self.status_lbl = lbl(head, "", 9, MUTED)
        self.status_lbl.pack(side="right")
        self.status_dot = tk.Canvas(head, width=10, height=10, bg=BG, highlightthickness=0)
        self.dot = self.status_dot.create_oval(1, 1, 9, 9, fill=YELLOW, width=0)
        self.status_dot.pack(side="right", padx=(0, 6))

        # boost card
        card = tk.Frame(outer, bg=PANEL, padx=14, pady=12)
        card.pack(fill="x", pady=(12, 8))
        top = tk.Frame(card, bg=PANEL)
        top.pack(fill="x")
        lbl(top, "BOOST", 9, MUTED, bold=True).pack(side="left")
        self.toggle_btn = tk.Button(top, command=self.toggle_enabled, relief="flat", bd=0, padx=12, pady=2,
                                    font=("Segoe UI", 9, "bold"), cursor="hand2")
        self.toggle_btn.pack(side="right")

        self.gain_lbl = lbl(card, "", 26, bold=True)
        self.gain_lbl.pack(anchor="w", pady=(4, 0))
        self.gain_sub = lbl(card, "", 9, MUTED)
        self.gain_sub.pack(anchor="w")

        self.gain_var = tk.DoubleVar(value=self.settings["gain_db"])
        self.scale = tk.Scale(card, from_=GAIN_MIN, to=GAIN_MAX, resolution=0.5, orient="horizontal",
                              variable=self.gain_var, command=self.on_gain, showvalue=False, length=330,
                              bg=PANEL, fg=TEXT, troughcolor=GREY, activebackground=ACCENT,
                              highlightthickness=0, bd=0, sliderlength=22, width=14)
        self.scale.pack(fill="x", pady=(8, 4))
        self.scale.bind("<ButtonRelease-1>", lambda e: self.persist())

        presets = tk.Frame(card, bg=PANEL)
        presets.pack(fill="x")
        for p in PRESETS:
            tk.Button(presets, text=f"+{p} dB", command=lambda p=p: self.set_gain(p), relief="flat", bd=0,
                      bg=GREY, fg=TEXT, activebackground=ACCENT, activeforeground="white",
                      font=("Segoe UI", 9), padx=10, pady=2, cursor="hand2").pack(side="left", padx=(0, 6))

        # meters
        mcard = tk.Frame(outer, bg=PANEL, padx=14, pady=10)
        mcard.pack(fill="x", pady=(0, 8))
        lbl(mcard, "LEVELS", 9, MUTED, bold=True).grid(row=0, column=0, columnspan=2, sticky="w")
        lbl(mcard, "From Sonar", 9, MUTED).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.in_val = lbl(mcard, "", 9, MUTED)
        self.in_val.grid(row=1, column=1, sticky="e", pady=(6, 0))
        self.in_meter = Meter(mcard, good_from=-30)
        self.in_meter.grid(row=2, column=0, columnspan=2, sticky="w")
        lbl(mcard, "To Discord / apps", 9, MUTED).grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.out_val = lbl(mcard, "", 9, MUTED)
        self.out_val.grid(row=3, column=1, sticky="e", pady=(8, 0))
        self.out_meter = Meter(mcard, good_from=-18)
        self.out_meter.grid(row=4, column=0, columnspan=2, sticky="w")
        self.limit_lbl = lbl(mcard, "", 9, MUTED)
        self.limit_lbl.grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        mcard.columnconfigure(1, weight=1)

        # devices
        dcard = tk.Frame(outer, bg=PANEL, padx=14, pady=10)
        dcard.pack(fill="x", pady=(0, 8))
        lbl(dcard, "DEVICES", 9, MUTED, bold=True).pack(anchor="w")
        lbl(dcard, "Boost this microphone", 9, MUTED).pack(anchor="w", pady=(6, 0))
        self.in_var = tk.StringVar(value=self.settings["input"])
        self.in_box = ttk.Combobox(dcard, textvariable=self.in_var, state="readonly", width=52)
        self.in_box.pack(fill="x")
        self.in_box.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        lbl(dcard, "Send it to (virtual cable)", 9, MUTED).pack(anchor="w", pady=(6, 0))
        self.out_var = tk.StringVar(value=self.settings["output"])
        self.out_box = ttk.Combobox(dcard, textvariable=self.out_var, state="readonly", width=52)
        self.out_box.pack(fill="x")
        self.out_box.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        self.out_box.bind("<Button-1>", lambda e: self.fill_device_lists())
        self.in_box.bind("<Button-1>", lambda e: self.fill_device_lists())
        self.apps_lbl = lbl(dcard, "", 10, ACCENT, bold=True, wraplength=330, justify="left")
        self.apps_lbl.pack(anchor="w", pady=(8, 0))
        self.warn_lbl = lbl(dcard, "", 9, YELLOW, wraplength=330, justify="left")
        self.warn_lbl.pack(anchor="w")

        # options
        ocard = tk.Frame(outer, bg=BG)
        ocard.pack(fill="x", pady=(2, 0))
        self.auto_var = tk.BooleanVar(value=autostart_enabled())
        tk.Checkbutton(ocard, text="Start with Windows (hidden in the tray)", variable=self.auto_var,
                       command=self.on_autostart, bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT, font=("Segoe UI", 9), bd=0, highlightthickness=0).pack(anchor="w")
        lbl(ocard, "Closing this window keeps the boost running in the tray icon.", 8, MUTED).pack(
            anchor="w", pady=(2, 0))

        self.fill_device_lists()
        self.refresh_gain_ui()

    def fill_device_lists(self) -> None:
        try:
            ins = [n for _, n in mb.wasapi_devices("input")]
            outs = [n for _, n in mb.wasapi_devices("output")]
        except Exception:
            ins, outs = [], []
        self.in_box["values"] = ins
        self.out_box["values"] = [mb.AUTO + " (VB-Cable if installed)"] + outs
        if self.out_var.get() == mb.AUTO:
            self.out_var.set(mb.AUTO + " (VB-Cable if installed)")
        cur_in = mb.find_device([self.settings["input"]], "input")
        if cur_in:
            self.in_var.set(cur_in[1])

    # ---- actions ---------------------------------------------------------------
    def on_gain(self, _value=None) -> None:
        self.settings["gain_db"] = float(self.gain_var.get())
        self.engine.set_gain(self.settings["gain_db"])
        self.refresh_gain_ui()

    def set_gain(self, value: float) -> None:
        self.gain_var.set(value)
        self.on_gain()
        self.persist()

    def toggle_enabled(self) -> None:
        self.settings["enabled"] = not self.settings["enabled"]
        self.engine.set_enabled(self.settings["enabled"])
        self.refresh_gain_ui()
        self.persist()

    def refresh_gain_ui(self) -> None:
        g, on = self.settings["gain_db"], self.settings["enabled"]
        self.gain_lbl.configure(text=f"+{g:.1f} dB" if on else "OFF", fg=TEXT if on else MUTED)
        pct = 10 ** (g / 20) * 100
        self.gain_sub.configure(text=f"{pct:.0f}% volume  (like setting you to {pct:.0f}% in Discord)" if on
                                else "Your mic passes through unchanged")
        self.toggle_btn.configure(text="ON" if on else "OFF", bg=ACCENT if on else GREY, fg="white",
                                  activebackground=ACCENT if on else GREY, activeforeground="white")
        if self.tray:
            self.tray.update(on, self.tray_status())

    def output_choice(self) -> str:
        v = self.out_var.get()
        return mb.AUTO if v.startswith(mb.AUTO) else v

    def on_device_change(self) -> None:
        self.settings["input"] = self.in_var.get()
        self.settings["output"] = self.output_choice()
        self.persist()
        self.start_engine(rescan=True)

    def on_autostart(self) -> None:
        try:
            set_autostart(self.auto_var.get())
        except OSError as e:
            self.auto_var.set(autostart_enabled())
            self.set_status(f"Couldn't change autostart: {e}", RED)

    def persist(self) -> None:
        try:
            save_settings(self.settings)
        except OSError:
            pass

    # ---- engine ----------------------------------------------------------------
    def start_engine(self, rescan: bool = False) -> None:
        ok = self.engine.start(self.settings["input"], self.settings["output"], rescan=rescan)
        if ok:
            self.set_status("Boosting" if self.settings["enabled"] else "Running (boost off)", GREEN)
            self.apps_lbl.configure(text=f'In Discord / apps choose microphone:  {mb.apps_mic_name(self.engine.output_name)}')
            self.warn_lbl.configure(text="NGENUITY adds a quiet background hiss. Install VB-Audio Virtual Cable "
                                         "(vb-audio.com/Cable) and Mic Booster switches to it automatically."
                                    if mb.is_hissy(self.engine.output_name) else "")
            self.retry_in = 0
        else:
            self.set_status(self.engine.error or "Not running", RED)
            self.retry_in = 3

    def set_status(self, text: str, color: str) -> None:
        self.status_text, self.status_color = text, color
        self.status_lbl.configure(text=text[:60])
        self.status_dot.itemconfigure(self.dot, fill=color)
        if self.tray:
            self.tray.update(self.settings["enabled"], self.tray_status())

    def tray_status(self) -> str:
        if not self.engine.running:
            return f"{APP_NAME}: {self.status_text}"
        if not self.settings["enabled"]:
            return f"{APP_NAME}: boost off"
        return f"{APP_NAME}: +{self.settings['gain_db']:.1f} dB"

    def tick_meter(self) -> None:
        if self.engine.running:
            i, o, gr = self.engine.read_meter()
            if self.root.state() != "withdrawn":
                self.in_meter.set(i)
                self.out_meter.set(o)
                self.in_val.configure(text=f"{i:5.1f} dB" if i > -90 else "silence")
                self.out_val.configure(text=f"{o:5.1f} dB" if o > -90 else "silence")
                self.limit_lbl.configure(text=f"Limiter holding back {-gr:.1f} dB (prevents distortion)"
                                         if gr < -0.5 else "Limiter idle")
        else:
            self.in_meter.set(-90)
            self.out_meter.set(-90)
        self.root.after(50, self.tick_meter)

    def tick_watchdog(self) -> None:
        if self.auto_var.get() != autostart_enabled():  # changed outside the app (e.g. Task Manager file removed)
            self.auto_var.set(autostart_enabled())
        if self.want_running:
            if not self.engine.running:
                if self.retry_in <= 0:
                    self.set_status("Reconnecting...", YELLOW)
                    self.start_engine(rescan=True)
                else:
                    self.retry_in -= 1
            elif (self.settings["output"] == mb.AUTO and mb.is_hissy(self.engine.output_name)
                  and time.monotonic() >= self.next_cable_try and cable_present()):
                self.next_cable_try = time.monotonic() + 30  # don't retry every second if it can't switch
                self.start_engine(rescan=True)  # VB-Cable just appeared: switch to it
                self.fill_device_lists()
        self.root.after(1000, self.tick_watchdog)

    # ---- window / tray ------------------------------------------------------------
    def wait_for_show_requests(self) -> None:
        ev = kernel32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
        while ev:
            if kernel32.WaitForSingleObject(ev, 0xFFFFFFFF) == 0:
                self.events.put("show")

    def pump_events(self) -> None:
        try:
            while True:
                ev = self.events.get_nowait()
                if ev == "show":
                    self.show()
                elif ev == "toggle":
                    self.toggle_enabled()
                elif ev == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        self.root.after(100, self.pump_events)

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide(self) -> None:
        self.persist()
        self.root.withdraw()

    def quit(self) -> None:
        self.want_running = False
        self.persist()
        self.engine.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def on_tk_error(self, exc, val, tb) -> None:
        log_error("".join(traceback.format_exception(exc, val, tb)))

    def run(self) -> None:
        self.root.mainloop()


def log_error(text: str) -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def main() -> int:
    if not claim_single_instance():
        return 0  # already running: it was asked to show its window
    try:
        App(start_hidden="--tray" in sys.argv).run()
    except Exception:
        log_error(traceback.format_exc())
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
