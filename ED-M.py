"""
ED-M  -  Elemental Dungeons Macro

Run from source:  pip install customtkinter pillow "pynput>=1.8.0"  then  python ED-M.py
Build an .exe:    double-click build.bat
Profiles are saved per user in %APPDATA%/ED-M/profiles.json
"""

import atexit
import ctypes
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import TclError

try:
    import customtkinter as ctk
    from pynput import keyboard, mouse
    from PIL import Image, ImageDraw, ImageFont
except ImportError as _err:  # readable message instead of a console that vanishes
    import tkinter as _tk
    from tkinter import messagebox as _mb
    _root = _tk.Tk()
    _root.withdraw()
    if getattr(sys, "frozen", False):
        _msg = f"{_err}\n\nThis build is missing a bundled component. Please download the latest release again."
    else:
        _msg = (f"{_err}\n\nInstall the requirements, then start ED-M again:\n\n"
                'pip install customtkinter pillow "pynput>=1.8.0"')
    _mb.showerror("ED-M - missing package", _msg)
    sys.exit(1)

# ───────────────────────────── paths & defaults ─────────────────────────────


def resource_path(name):
    """Find a bundled file (works from source and inside the packaged .exe)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(base, name)
    return path if os.path.exists(path) else None


ICON_PATH = resource_path("icon.ico")


def data_dir():
    """Per-user folder for saved profiles (%APPDATA%\\ED-M on Windows)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "ED-M")


DATA_PATH = os.path.join(data_dir(), "profiles.json")

ABILITY_DELAY = 25  # ms between key presses

# (setting name, button label). "M1" is the left mouse button, everything else is that key.
ELEMENT_ABILITIES = [
    ("UseElementAbility1", "M1"), ("UseElementAbility2", "F"), ("UseElementAbility3", "R"),
    ("UseElementAbility4", "C"), ("UseElementAbility5", "V"), ("UseElementAbility6", "G"),
    ("UseElementAbility7", "Z"), ("UseElementAbility8", "K"), ("UseElementAbility9", "H"),
]
SWORD_ABILITIES = [
    ("UseSwordM1", "M1"), ("UseSwordFAbility", "F"), ("UseSwordRAbility", "R"),
    ("UseSwordCAbility", "C"), ("UseSwordVAbility", "V"), ("UseSwordGAbility", "G"),
    ("UseSwordZAbility", "Z"), ("UseSwordKAbility", "K"), ("UseSwordHAbility", "H"),
]

# Default profile
ELEMENT_ON = {"F", "C", "V", "G"}
SWORD_ON = {"M1", "F", "R", "C", "V"}
DEFAULTS = {
    "SwordDuration": 11000,   # slot 1 time
    "ElementDuration": 200,   # slot 2 time
    "SwordClickDelay": 25,
    "ElementClickDelay": 250,
}
for _key, _label in ELEMENT_ABILITIES:
    DEFAULTS[_key] = _label in ELEMENT_ON
for _key, _label in SWORD_ABILITIES:
    DEFAULTS[_key] = _label in SWORD_ON

# Safer minimums to reduce FPS impact
MINIMUMS = {
    "SwordDuration": 50,
    "ElementDuration": 50,
    "SwordClickDelay": 15,
    "ElementClickDelay": 15,
}

# ───────────────────────────────── palette ──────────────────────────────────

BG = "#0a0f1c"
CARD = "#121a2f"
FIELD = "#0b1222"
DIVIDER = "#2a3862"
CHIP_OFF = "#1b2644"
HOVER = "#27355a"
TEXT = "#f1f5ff"
LABEL = "#b9c6e4"
MUTED = "#6c7ca3"
OFF_TEXT = "#7f8fb6"
ACCENT = "#4c9aff"
ACCENT_HI = "#7dbaff"
ON_ACCENT = "#04122e"
GOOD_BG = "#10301f"
GOOD = "#5fd39a"
DANGER_BG = "#2b1519"
DANGER_HOVER = "#3b1b21"
DANGER_TEXT = "#ff7b72"

# ───────────────────────────── settings storage ─────────────────────────────


class Store:
    """Profiles live in the user's app-data folder as one small JSON file."""

    def __init__(self, path):
        self.path = path
        self.data = {"LastProfile": "Default", "ActivationKey": "F1", "profiles": {}}
        self._load()
        if not self.data["profiles"]:
            self.data["profiles"]["Default"] = dict(DEFAULTS)
        self._save()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict) or not isinstance(raw.get("profiles"), dict):
                raise ValueError("bad layout")
            self.data.update(raw)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            try:  # keep the unreadable file around instead of overwriting it
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def general(self, key, default=""):
        return self.data.get(key, default)

    def set_general(self, key, value):
        self.data[key] = value
        self._save()

    def profiles(self):
        return list(self.data["profiles"])

    def has_profile(self, name):
        return name in self.data["profiles"]

    def read_profile(self, name):
        out = dict(DEFAULTS)
        saved = self.data["profiles"].get(name, {})
        for key, default in DEFAULTS.items():
            if key not in saved:
                continue
            try:
                out[key] = bool(saved[key]) if isinstance(default, bool) else int(saved[key])
            except (TypeError, ValueError):
                pass
        return out

    def write_profile(self, name, settings):
        self.data["profiles"][name] = {k: settings[k] for k in DEFAULTS}
        self._save()

    def delete_profile(self, name):
        self.data["profiles"].pop(name, None)
        self._save()


def valid_profile_name(name):
    return 0 < len(name) <= 32


# ───────────────────────────────── key names ────────────────────────────────

SPECIAL_KEYS = {
    "space": "Space", "tab": "Tab", "enter": "Enter", "esc": "Escape", "backspace": "Backspace",
    "shift": "Shift", "shift_l": "Shift", "shift_r": "Shift",
    "ctrl": "Ctrl", "ctrl_l": "Ctrl", "ctrl_r": "Ctrl",
    "alt": "Alt", "alt_l": "Alt", "alt_r": "Alt", "alt_gr": "Alt",
    "caps_lock": "CapsLock", "insert": "Insert", "delete": "Delete",
    "home": "Home", "end": "End", "page_up": "PgUp", "page_down": "PgDn",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
}
MOUSE_NAMES = {
    "left": "LButton", "right": "RButton", "middle": "MButton",
    "x1": "XButton1", "x2": "XButton2",
}


def key_name(key):
    """pynput key -> name ('f', 'F1', 'Space', ...)."""
    if isinstance(key, keyboard.KeyCode):
        if key.char and key.char.isprintable():
            return key.char.lower()
        return f"vk{key.vk}" if key.vk else None
    name = getattr(key, "name", None)
    if not name:
        return None
    if name in SPECIAL_KEYS:
        return SPECIAL_KEYS[name]
    if re.fullmatch(r"f\d{1,2}", name):
        return name.upper()
    return name


def mouse_name(button):
    return MOUSE_NAMES.get(button.name, button.name)


# ─────────────────────────────── macro engine ───────────────────────────────


class MacroEngine:
    """Runs the element (slot 2) → sword (slot 1) cycle on a background thread."""

    def __init__(self, on_finish):
        self.kb = keyboard.Controller()
        self.ms = mouse.Controller()
        self.settings = dict(DEFAULTS)
        self.on_finish = on_finish
        self._stop = threading.Event()
        self._stop.set()

    @property
    def running(self):
        return not self._stop.is_set()

    def start(self):
        if self.running:
            return
        stop = threading.Event()
        self._stop = stop
        threading.Thread(target=self._run, args=(stop,), daemon=True).start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def _wait(stop, ms):
        """Interruptible sleep. Returns False if the macro was stopped."""
        return not stop.wait(ms / 1000.0)

    def _tap(self, key):
        self.kb.press(key)
        self.kb.release(key)

    def _click(self):
        self.ms.click(mouse.Button.left)

    def _run(self, stop):
        try:
            while not stop.is_set():
                s = self.settings  # snapshot for this cycle
                if not self._phase(stop, s, "2", "ElementDuration", ELEMENT_ABILITIES,
                                   "UseElementAbility1", "ElementClickDelay"):
                    break
                if not self._phase(stop, s, "1", "SwordDuration", SWORD_ABILITIES,
                                   "UseSwordM1", "SwordClickDelay"):
                    break
                if not self._wait(stop, 30):  # cooldown between full cycles
                    break
        finally:
            try:
                self.ms.release(mouse.Button.left)
            except Exception:
                pass
            stop.set()
            self.on_finish()

    def _phase(self, stop, s, slot_key, duration_key, abilities, click_flag, delay_key):
        """Select a slot, then spam its enabled keys. M1 is clicked at most once per click delay."""
        self._tap(slot_key)
        if not self._wait(stop, 20):
            return False

        end = time.perf_counter() + s[duration_key] / 1000.0
        click_on = s[click_flag]
        click_gap = s[delay_key] / 1000.0
        click_pause = min(ABILITY_DELAY, s[delay_key])
        keys = [label.lower() for flag, label in abilities if label != "M1" and s[flag]]
        last_click = float("-inf")

        def click_if_due():
            nonlocal last_click
            now = time.perf_counter()
            if click_on and now - last_click >= click_gap:
                last_click = now
                self._click()
                return self._wait(stop, click_pause)
            return True

        while time.perf_counter() < end and not stop.is_set():
            if not click_if_due():
                return False
            for key in keys:
                self._tap(key)
                if not self._wait(stop, ABILITY_DELAY):
                    return False
                if not click_if_due():
                    return False
            if not self._wait(stop, 1):  # tiny yield so the game can breathe
                return False
        return not stop.is_set()


# ───────────────────────────── global input watcher ─────────────────────────


class InputWatcher:
    """Listens for the activation key (keyboard or mouse) and supports key capture."""

    def __init__(self, events):
        self.events = events
        self.hotkey = "F1"
        self.capture = None  # queue.Queue while capturing a new key
        self._down = set()
        self._kl = keyboard.Listener(on_press=self._kp, on_release=self._kr)
        self._ml = mouse.Listener(on_click=self._mc)

    def start(self):
        self._kl.start()
        self._ml.start()

    def _press(self, name):
        if name in self._down:  # ignore auto-repeat
            return
        self._down.add(name)
        if self.capture is not None:
            self.capture.put(name)
        elif name.lower() == self.hotkey.lower():
            self.events.put("toggle")

    def _kp(self, key, injected=False):
        if injected:  # ignore the macro's own synthetic input
            return
        name = key_name(key)
        if name:
            self._press(name)

    def _kr(self, key, injected=False):
        if injected:
            return
        name = key_name(key)
        if name:
            self._down.discard(name)

    def _mc(self, x, y, button, pressed, injected=False):
        if injected:
            return
        name = mouse_name(button)
        if pressed:
            self._press(name)
        else:
            self._down.discard(name)


# ─────────────────────────── window styling & branding ──────────────────────


def _colorref(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def style_window(win):
    """Our icon in the title bar / taskbar, and a title bar that matches the app (Windows 11)."""
    def apply():
        try:
            if sys.platform != "win32":
                return
            if ICON_PATH:
                win.iconbitmap(ICON_PATH)
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            for attr, color in ((35, BG), (36, TEXT), (34, BG)):  # caption, caption text, border
                value = ctypes.c_int(_colorref(color))
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    apply()
    win.after(300, apply)  # CTk sets its own icon shortly after start-up; set ours again after it


def _font(size, bold=True):
    names = ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else (
        "segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def make_brand_images():
    """(wordmark, subtitle) as (PIL image, logical size) or None if anything fails."""
    S = 3  # draw at 3x, then let CTkImage scale down for crisp edges
    try:
        # gradient wordmark
        f = _font(40 * S)
        l, t, r, b = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), "ED-M", font=f)
        w, h = r - l, b - t
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).text((-l, -t), "ED-M", font=f, fill=255)
        grad = Image.new("RGBA", (w, h))
        gd = ImageDraw.Draw(grad)
        top, bot = _hex_rgb("#e6f1ff"), _hex_rgb(ACCENT)
        for y in range(h):
            k = y / max(h - 1, 1)
            gd.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * k) for i in range(3)) + (255,))
        grad.putalpha(mask)
        wordmark = (grad, (w / S, h / S))

        # tracked subtitle
        sf = _font(11 * S)
        text, track = "ELEMENTAL DUNGEONS MACRO", 2 * S
        widths = [sf.getlength(c) for c in text]
        total = int(sum(widths) + track * (len(text) - 1)) + 2
        sb = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), "EDM", font=sf)
        sub = Image.new("RGBA", (total, sb[3] + 2), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sub)
        x = 0
        for c, wc in zip(text, widths):
            sd.text((x, 0), c, font=sf, fill=_hex_rgb(MUTED) + (255,))
            x += wc + track
        subtitle = (sub, (sub.width / S, sub.height / S))

        return wordmark, subtitle
    except Exception:
        return None


# ───────────────────────────────── widgets ──────────────────────────────────


class Chip(ctk.CTkButton):
    """Toggle button used for ability on/off."""

    def __init__(self, master, text):
        self._chip_on = True
        super().__init__(
            master, text=text, width=40, height=38, corner_radius=10,
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            border_width=0, command=self._toggle,
        )
        self._paint()

    def _toggle(self):
        self.put(not self._chip_on)

    def value(self):
        return self._chip_on

    def put(self, v):
        self._chip_on = bool(v)
        self._paint()

    def _paint(self):
        if self._chip_on:
            self.configure(fg_color=ACCENT, hover_color=ACCENT_HI, text_color=ON_ACCENT)
        else:
            self.configure(fg_color=CHIP_OFF, hover_color=HOVER, text_color=OFF_TEXT)


class NumberField(ctk.CTkFrame):
    """Label on the left, numeric entry + unit on the right."""

    def __init__(self, master, label, unit="ms", entry_width=92):
        super().__init__(master, fg_color="transparent")
        self.columnconfigure(0, weight=1)
        ctk.CTkLabel(self, text=label, text_color=LABEL, anchor="w",
                     font=ctk.CTkFont(family="Segoe UI", size=13)).grid(row=0, column=0, sticky="w")
        self.var = ctk.StringVar()
        ctk.CTkEntry(
            self, width=entry_width, height=34, textvariable=self.var, justify="center",
            fg_color=FIELD, border_width=0, text_color=ACCENT_HI, corner_radius=8,
            font=ctk.CTkFont(family="Consolas", size=14, weight="bold"),
            validate="key", validatecommand=(self.register(lambda p: p == "" or p.isdigit()), "%P"),
        ).grid(row=0, column=1, padx=(10, 0))
        ctk.CTkLabel(self, text=unit, text_color=MUTED, width=24,
                     font=ctk.CTkFont(family="Segoe UI", size=12)).grid(row=0, column=2, padx=(6, 0))

    def value(self):
        try:
            return int(self.var.get())
        except ValueError:
            return 0

    def put(self, v):
        self.var.set(str(v))


def _center_over(win, master):
    win.update_idletasks()
    x = master.winfo_x() + (master.winfo_width() - win.winfo_reqwidth()) // 2
    y = master.winfo_y() + (master.winfo_height() - win.winfo_reqheight()) // 2
    win.geometry(f"+{max(x, 0)}+{max(y, 0)}")


class Prompt(ctk.CTkToplevel):
    """Small themed modal: message, optional text entry, OK / Cancel."""

    def __init__(self, master, title, message, ask=False, ok="OK", cancel="Cancel", danger=False):
        super().__init__(master, fg_color=BG)
        self.result = None
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self.attributes("-topmost", True)

        ctk.CTkLabel(self, text=message, text_color=TEXT, wraplength=300, justify="left",
                     font=ctk.CTkFont(family="Segoe UI", size=14)).pack(padx=22, pady=(20, 10), anchor="w")
        self.entry = None
        if ask:
            self.entry = ctk.CTkEntry(self, width=300, height=36, fg_color=CARD, border_width=0,
                                      text_color=TEXT, corner_radius=8)
            self.entry.pack(padx=22, pady=(0, 4))
            self.entry.bind("<Return>", lambda e: self._ok())

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=22, pady=(12, 18))
        if cancel:
            ctk.CTkButton(row, text=cancel, width=92, height=34, fg_color=CHIP_OFF, hover_color=HOVER,
                          text_color=TEXT, command=self._cancel).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            row, text=ok, width=92, height=34,
            fg_color=DANGER_BG if danger else ACCENT,
            hover_color=DANGER_HOVER if danger else ACCENT_HI,
            text_color=DANGER_TEXT if danger else ON_ACCENT,
            command=self._ok,
        ).pack(side="right")

        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        _center_over(self, master)
        style_window(self)
        self.after(120, self._focus)

    def _focus(self):
        try:
            self.grab_set()
            (self.entry or self).focus_force()
        except TclError:
            pass

    def _ok(self):
        self.result = self.entry.get().strip() if self.entry else True
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()

    @classmethod
    def run(cls, master, *args, **kwargs):
        dlg = cls(master, *args, **kwargs)
        master.wait_window(dlg)
        return dlg.result


class KeyCapture(ctk.CTkToplevel):
    """Waits for the next key / mouse button press (Esc cancels, 10 s timeout)."""

    TIMEOUT = 10

    def __init__(self, master, watcher, on_key):
        super().__init__(master, fg_color=BG)
        self.watcher, self.on_key = watcher, on_key
        self.q = queue.Queue()
        self.deadline = time.time() + self.TIMEOUT
        self._done = False

        self.title("Set key")
        self.resizable(False, False)
        self.transient(master)
        self.attributes("-topmost", True)
        ctk.CTkLabel(self, text="Press any key or mouse button", text_color=TEXT,
                     font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold")).pack(padx=36, pady=(24, 4))
        ctk.CTkLabel(self, text="Esc to cancel", text_color=MUTED,
                     font=ctk.CTkFont(family="Segoe UI", size=12)).pack(padx=36, pady=(0, 24))
        self.protocol("WM_DELETE_WINDOW", lambda: self._finish(None))
        _center_over(self, master)
        style_window(self)

        watcher.capture = self.q
        self.after(30, self._poll)

    def _poll(self):
        if self._done:
            return
        try:
            name = self.q.get_nowait()
        except queue.Empty:
            if time.time() > self.deadline:
                self._finish(None)
            else:
                self.after(30, self._poll)
            return
        self._finish(None if name == "Escape" else name)

    def _finish(self, name):
        if self._done:
            return
        self._done = True
        self.watcher.capture = None
        self.destroy()
        if name:
            self.on_key(name)


# ───────────────────────────────── main app ─────────────────────────────────


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        ctk.set_appearance_mode("dark")
        self.title("ED-M  ·  Elemental Dungeons Macro")
        self.resizable(False, False)
        self.attributes("-topmost", True)

        self.store = Store(DATA_PATH)
        self.events = queue.Queue()
        self.engine = MacroEngine(on_finish=lambda: self.events.put("refresh"))
        self.watcher = InputWatcher(self.events)

        self.current = self.store.general("LastProfile", "Default")
        if not self.store.has_profile(self.current):
            self.current = self.store.profiles()[0]
        self.hotkey = self._normalize_key(self.store.general("ActivationKey", "F1"))
        self.watcher.hotkey = self.hotkey
        self.fields = {}
        self._flash_job = None
        self._images = []  # keep references so Tk doesn't drop them

        self._build()
        self.load_profile(self.current)
        self._refresh_status()
        self._fit()
        style_window(self)

        self.watcher.start()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Control-s>", lambda e: self.save_profile())
        self.after(25, self._poll)

    # ── helpers ──
    @staticmethod
    def _normalize_key(name):
        return name.lower() if len(name) == 1 and name.isalpha() else name

    def _close(self):
        self.engine.stop()
        self.destroy()

    def _font(self, size, weight="normal", family="Segoe UI"):
        return ctk.CTkFont(family=family, size=size, weight=weight)

    def _fit(self):
        """Size the window to its content."""
        self.update_idletasks()
        try:
            scale = self._get_window_scaling()
        except Exception:
            scale = 1.0
        self.geometry(f"{round(self.winfo_reqwidth() / scale)}x{round(self.winfo_reqheight() / scale)}")

    def _image(self, pil, size):
        img = ctk.CTkImage(light_image=pil, dark_image=pil, size=size)
        self._images.append(img)
        return img

    def _card(self, parent, title, sub=""):
        outer = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14)
        head = ctk.CTkFrame(outer, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 9))
        ctk.CTkLabel(head, text=title, text_color=TEXT, font=self._font(15, family="Segoe UI Semibold")
                     ).pack(side="left")
        if sub:
            ctk.CTkLabel(head, text=sub, text_color=ACCENT, font=self._font(12)).pack(
                side="left", padx=(8, 0), pady=(2, 0))
        tk.Frame(outer, height=1, bd=0, highlightthickness=0, bg=DIVIDER).pack(fill="x", padx=16)
        body = ctk.CTkFrame(outer, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(12, 16))
        return outer, head, body

    # ── UI ──
    def _build(self):
        # header: logo + gradient wordmark on the left, status pill on the right
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(16, 14))
        text_col = ctk.CTkFrame(header, fg_color="transparent")
        text_col.pack(side="left")
        try:
            brand = make_brand_images()
            if not brand:
                raise RuntimeError("no brand images")
            wordmark, subtitle = brand
            ctk.CTkLabel(text_col, text="", image=self._image(*wordmark)).pack(anchor="w")
            ctk.CTkLabel(text_col, text="", image=self._image(*subtitle)).pack(anchor="w", pady=(5, 0))
        except Exception:  # plain-text header if images can't be created
            for child in header.winfo_children():
                child.destroy()
            text_col = ctk.CTkFrame(header, fg_color="transparent")
            text_col.pack(side="left")
            ctk.CTkLabel(text_col, text="ED-M", text_color=ACCENT, font=self._font(32, "bold")).pack(anchor="w")
            ctk.CTkLabel(text_col, text="Elemental Dungeons Macro", text_color=MUTED,
                         font=self._font(12)).pack(anchor="w")

        self.pill = ctk.CTkFrame(header, fg_color=CARD, corner_radius=18, height=36)
        self.pill.pack(side="right")
        self.pill_dot = ctk.CTkLabel(self.pill, text="●", width=14, font=self._font(13))
        self.pill_dot.pack(side="left", padx=(16, 6), pady=8)
        self.pill_text = ctk.CTkLabel(self.pill, text="", width=130, anchor="w", font=self._font(13, "bold"))
        self.pill_text.pack(side="left", padx=(0, 16), pady=8)

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=20, pady=(0, 20))
        content.columnconfigure((0, 1), weight=1, uniform="c")
        L, R = (0, 5), (5, 0)

        # Profile
        card, head, body = self._card(content, "Profile")
        card.grid(row=0, column=0, sticky="nsew", padx=L, pady=(0, 10))
        self.message = ctk.CTkLabel(head, text="", width=150, anchor="e", text_color=ACCENT_HI,
                                    font=self._font(12, "bold"))
        self.message.pack(side="right")
        self.profile_box = ctk.CTkComboBox(
            body, values=[], state="readonly", height=36, corner_radius=8, border_width=0,
            command=self._on_profile_picked,
            fg_color=FIELD, button_color=CHIP_OFF, button_hover_color=HOVER,
            dropdown_fg_color=CARD, dropdown_hover_color=HOVER, dropdown_text_color=TEXT,
            text_color=TEXT, font=self._font(13, "bold"), dropdown_font=self._font(13),
        )
        self.profile_box.pack(fill="x", pady=(0, 8))
        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x")
        btns.columnconfigure((0, 1, 2), weight=1, uniform="pb")
        ctk.CTkButton(btns, text="New Profile", width=80, height=34, fg_color=CHIP_OFF, hover_color=HOVER,
                      text_color=TEXT, font=self._font(12, "bold"), command=self.new_profile
                      ).grid(row=0, column=0, padx=(0, 3), sticky="ew")
        ctk.CTkButton(btns, text="Save Profile", width=80, height=34, fg_color=ACCENT, hover_color=ACCENT_HI,
                      text_color=ON_ACCENT, font=self._font(12, "bold"), command=self.save_profile
                      ).grid(row=0, column=1, padx=3, sticky="ew")
        ctk.CTkButton(btns, text="Delete Profile", width=80, height=34, fg_color=DANGER_BG,
                      hover_color=DANGER_HOVER, text_color=DANGER_TEXT, font=self._font(12, "bold"),
                      command=self.delete_profile).grid(row=0, column=2, padx=(3, 0), sticky="ew")

        # Keybind
        card, head, body = self._card(content, "Keybind")
        card.grid(row=0, column=1, sticky="nsew", padx=R, pady=(0, 10))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)
        self.key_label = ctk.CTkLabel(row, text="", height=36, corner_radius=8, fg_color=FIELD,
                                      text_color=ACCENT_HI, font=self._font(16, "bold", "Consolas"))
        self.key_label.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(row, text="Set Key", width=84, height=36, fg_color=CHIP_OFF, hover_color=HOVER,
                      text_color=TEXT, font=self._font(12, "bold"), command=self.set_key
                      ).grid(row=0, column=1)
        ctk.CTkLabel(body, text="Keyboard key or mouse button", text_color=MUTED, font=self._font(12)
                     ).pack(anchor="w", pady=(12, 0))

        # Sword (left) and Element (right)
        card, head, body = self._card(content, "Sword", "slot 1")
        card.grid(row=1, column=0, sticky="nsew", padx=L, pady=(0, 10))
        self._chip_grid(body, SWORD_ABILITIES)

        card, head, body = self._card(content, "Element", "slot 2")
        card.grid(row=1, column=1, sticky="nsew", padx=R, pady=(0, 10))
        self._chip_grid(body, ELEMENT_ABILITIES)

        # Timing: slot 1 / sword on the left, slot 2 / element on the right
        card, head, body = self._card(content, "Timing")
        card.grid(row=2, column=0, columnspan=2, sticky="ew")
        body.columnconfigure((0, 1), weight=1, uniform="tm")
        timing = [
            (0, 0, "SwordDuration", "Slot 1 Time"),
            (0, 1, "ElementDuration", "Slot 2 Time"),
            (1, 0, "SwordClickDelay", "Sword Click Delay"),
            (1, 1, "ElementClickDelay", "Element Click Delay"),
        ]
        for r, c, key, label in timing:
            f = NumberField(body, label)
            # padding lines the right column up with the Element card above
            f.grid(row=r, column=c, sticky="ew", padx=(0, 21) if c == 0 else (21, 0),
                   pady=(0, 8) if r == 0 else 0)
            self.fields[key] = f

    def _chip_grid(self, parent, abilities, per_row=5):
        """Equal-width chips; narrow spacer columns/rows give identical gaps."""
        grid = ctk.CTkFrame(parent, fg_color="transparent")
        grid.pack(fill="x")
        for c in range(per_row):
            grid.columnconfigure(2 * c, weight=1, uniform="chip")
            if c < per_row - 1:
                grid.columnconfigure(2 * c + 1, minsize=6)
        grid.rowconfigure(1, minsize=6)
        for i, (key, label) in enumerate(abilities):
            r, c = divmod(i, per_row)
            chip = Chip(grid, label)
            chip.grid(row=2 * r, column=2 * c, sticky="nsew")
            self.fields[key] = chip

    # ── settings <-> UI ──
    def gather(self):
        s = {key: field.value() for key, field in self.fields.items()}
        for key, minimum in MINIMUMS.items():
            if s[key] < minimum:
                s[key] = minimum
        self.apply_to_ui(s)  # show clamped values
        return s

    def apply_to_ui(self, s):
        for key, field in self.fields.items():
            field.put(s[key])

    def _refresh_profile_list(self):
        self.profile_box.configure(values=self.store.profiles())
        self.profile_box.set(self.current)

    def load_profile(self, name):
        self.current = name
        settings = self.store.read_profile(name)
        self.apply_to_ui(settings)
        self.engine.settings = settings
        self.store.set_general("LastProfile", name)
        self._refresh_profile_list()
        self.key_label.configure(text=self._key_display())

    def _on_profile_picked(self, name):
        self.load_profile(name)
        self.flash(f"Loaded “{name}”")

    # ── profile actions ──
    def save_profile(self):
        s = self.gather()
        self.store.write_profile(self.current, s)
        self.store.set_general("ActivationKey", self.hotkey)
        self.engine.settings = s
        self.flash(f"Saved “{self.current}”")

    def new_profile(self):
        name = Prompt.run(self, "New profile", "Name the new profile. It starts as a copy of your current settings.",
                          ask=True, ok="Create")
        if name is None:
            return
        if not valid_profile_name(name):
            Prompt.run(self, "Invalid name", "Profile names need to be 1 to 32 characters.", ok="OK", cancel=None)
            return
        if self.store.has_profile(name):
            Prompt.run(self, "Name taken", f"A profile named “{name}” already exists.", ok="OK", cancel=None)
            return
        s = self.gather()
        self.store.write_profile(name, s)
        self.load_profile(name)
        self.flash(f"Created “{name}”")

    def delete_profile(self):
        name = self.current
        if len(self.store.profiles()) <= 1:
            Prompt.run(self, "Can't delete", "You can't delete your only remaining profile.", ok="OK", cancel=None)
            return
        if not Prompt.run(self, "Delete profile", f"Delete “{name}”? This can't be undone.",
                          ok="Delete", danger=True):
            return
        self.store.delete_profile(name)
        self.load_profile(self.store.profiles()[0])
        self.flash(f"Deleted “{name}”")

    # ── keybind ──
    def set_key(self):
        KeyCapture(self, self.watcher, self._key_captured)

    def _key_captured(self, name):
        self.hotkey = self._normalize_key(name)
        self.watcher.hotkey = self.hotkey
        self.store.set_general("ActivationKey", self.hotkey)
        self.key_label.configure(text=self._key_display())
        self._refresh_status()
        self.flash(f"Keybind: {self._key_display()}")

    def _key_display(self):
        return self.hotkey.upper() if len(self.hotkey) == 1 else self.hotkey

    # ── running state ──
    def toggle_macro(self):
        if self.engine.running:
            self.engine.stop()
        else:
            self.engine.start()
        self._refresh_status()

    def _refresh_status(self):
        key = self._key_display()
        if self.engine.running:
            self.pill.configure(fg_color=GOOD_BG)
            self.pill_dot.configure(text_color=GOOD)
            self.pill_text.configure(text=f"Running · {key} to stop", text_color=GOOD)
        else:
            self.pill.configure(fg_color=CARD)
            self.pill_dot.configure(text_color=MUTED)
            self.pill_text.configure(text=f"Idle · {key} to start", text_color=LABEL)

    def _poll(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev == "toggle":
                    if self.focus_displayof() is None:  # ignore while this window is focused
                        self.toggle_macro()
                else:
                    self._refresh_status()
        except queue.Empty:
            pass
        self.after(25, self._poll)

    def flash(self, text):
        if len(text) > 22:
            text = text[:20] + "…”"
        self.message.configure(text=text)
        if self._flash_job:
            self.after_cancel(self._flash_job)
        self._flash_job = self.after(2500, lambda: self.message.configure(text=""))


def main():
    if sys.platform == "win32":
        try:  # own taskbar identity, so Windows shows our icon instead of Python's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EDM.ElementalDungeonsMacro")
        except Exception:
            pass
        try:  # 1 ms timer resolution so short delays are accurate
            ctypes.windll.winmm.timeBeginPeriod(1)
            atexit.register(lambda: ctypes.windll.winmm.timeEndPeriod(1))
        except Exception:
            pass
    App().mainloop()


if __name__ == "__main__":
    main()
