"""The "wrong call" key, read while the game has focus (Windows only).

Only the key you picked is watched. All keys are read only during the few seconds when you pick a new one.
Nothing is recorded or sent anywhere.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time

XBOX = {0x1: "D-pad up", 0x2: "D-pad down", 0x4: "D-pad left", 0x8: "D-pad right", 0x10: "Start", 0x20: "Back",
        0x40: "Left stick click", 0x80: "Right stick click", 0x100: "LB", 0x200: "RB",
        0x1000: "A", 0x2000: "B", 0x4000: "X", 0x8000: "Y"}
KEYS = {**{0x70 + i: f"F{i + 1}" for i in range(12)}, **{c: chr(c) for c in range(0x30, 0x5B) if c <= 0x39 or c >= 0x41},
           **{0x60 + i: f"Numpad {i}" for i in range(10)}, 0x20: "Space", 0x2D: "Insert", 0x2E: "Delete", 0x24: "Home",
           0x23: "End", 0x21: "Page up", 0x22: "Page down", 0x13: "Pause"}
DPAD = {0: "D-pad up", 9000: "D-pad right", 18000: "D-pad down", 27000: "D-pad left"}


def label(code):
    src, _, v = code.partition(":")
    v = int(v)
    return {"key": KEYS, "xbox": XBOX, "dpad": DPAD}.get(src, {}).get(v) or f"Controller button {v.bit_length()}"


def valid(code):
    src, _, v = str(code).partition(":")
    return src in ("key", "xbox", "dpad", "pad") and v.isdigit()


class _Xinput(ctypes.Structure):
    _fields_ = [("packet", ctypes.c_uint32), ("buttons", ctypes.c_uint16), ("rest", ctypes.c_uint8 * 10)]


class _Joy(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ("size", "flags", "x", "y", "z", "r", "u", "v", "buttons", "num",
                                               "pov", "res1", "res2")]


class Reader:
    """Returns the set of codes being pressed, e.g. {"key:119"}."""

    def __init__(self):
        self.user = ctypes.windll.user32
        self.xi = None
        for d in ("xinput1_4", "xinput9_1_0", "xinput1_3"):
            try:
                self.xi = getattr(ctypes.windll, d)
                break
            except OSError:
                continue
        self.joy = ctypes.windll.winmm
        self.pads, self.checked = [], 0.0

    def read(self, codes=None):
        r = set()
        wanted = [int(c[4:]) for c in codes if c.startswith("key:")] if codes is not None else KEYS
        r.update(f"key:{k}" for k in wanted if self.user.GetAsyncKeyState(k) & 0x8000)
        if codes is not None and all(c.startswith("key:") for c in codes):
            return r
        search = time.monotonic() - self.checked > 3      # polling a missing pad is slow
        if search:
            self.checked = time.monotonic()
        xbox = False
        if self.xi:
            seen = []
            for i in range(4) if search else self.pads:
                e = _Xinput()
                if self.xi.XInputGetState(i, ctypes.byref(e)) == 0:
                    seen.append(i)
                    r.update(f"xbox:{b}" for b in XBOX if e.buttons & b)
            self.pads, xbox = seen, bool(seen)
        if not xbox:                                      # PlayStation or generic pad
            for i in range(2):
                e = _Joy(size=ctypes.sizeof(_Joy), flags=0x80 | 0x40)
                if self.joy.joyGetPosEx(i, ctypes.byref(e)) == 0:
                    r.update(f"pad:{1 << b}" for b in range(32) if e.buttons & (1 << b))
                    if e.pov in DPAD:
                        r.add(f"dpad:{e.pov}")
        return r


class Watcher(threading.Thread):
    """Calls action() each time the chosen key is pressed."""

    def __init__(self, code, action, picked, reader=None):
        super().__init__(daemon=True)
        self.code, self.action, self.picked, self.reader = code, action, picked, reader
        self.pick_end = 0.0

    def pick(self):
        self.pick_end = time.monotonic() + 8

    def run(self):
        try:
            rd = self.reader or Reader()
        except (AttributeError, OSError):
            return                                        # not on Windows
        before, was_picking = rd.read(), False
        while True:
            time.sleep(0.015)
            now = time.monotonic()
            picking = now < self.pick_end
            d = rd.read(None if picking else {self.code})
            if picking != was_picking:                         # start again from a clean state
                if was_picking and self.pick_end:
                    self.picked(None)
                    self.pick_end = 0.0
                before, was_picking = d, picking
                continue
            new = d - before
            before = d
            if picking and new:
                self.code = sorted(new)[0]
                self.pick_end, was_picking = 0.0, False
                self.picked(self.code)
            elif not picking and self.code in new:
                self.action()


def beep():
    if os.name == "nt":
        import winsound
        threading.Thread(target=lambda: (winsound.Beep(880, 90), winsound.Beep(1320, 120)), daemon=True).start()
