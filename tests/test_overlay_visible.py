"""Live-Overlay muss Welle zeichnen, nicht nur ein dunkles 140x32-Loch.

Symptom 2026-09-05: Fenster da, keine Kapseln. Ursache: WS_EX_LAYERED
lag auf dem Tk-Kind, UpdateLayeredWindow auf dem Toplevel.
"""
from __future__ import annotations

import os
import time
import unittest

import win32gui
import win32process
from PIL import ImageGrab

import overlay as OVL

_WS_EX_LAYERED = 0x00080000


def _tk_toplevels(pid):
    found = []

    def _cb(hwnd, _):
        _tid, wpid = win32process.GetWindowThreadProcessId(hwnd)
        if wpid != pid:
            return True
        if win32gui.GetClassName(hwnd) != "TkTopLevel":
            return True
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        found.append((int(hwnd), (l, t, r, b), win32gui.GetWindowLong(hwnd, -20)))
        return True

    win32gui.EnumWindows(_cb, None)
    return found


class OverlayVisibleTests(unittest.TestCase):
    def test_toplevel_ist_layered_und_welle_hat_weiss(self):
        ov = OVL.RecordingOverlay()
        ov.start()
        time.sleep(0.45)
        ov.record(400, 300, "cursor")
        for _ in range(12):
            ov.level(0.5)
            time.sleep(0.04)
        time.sleep(0.3)
        wins = _tk_toplevels(os.getpid())
        self.assertTrue(wins, "kein TkTopLevel")
        hwnd, rect, ex = wins[0]
        self.assertTrue(ex & _WS_EX_LAYERED, f"Toplevel ohne WS_EX_LAYERED ex={hex(ex)}")
        l, t, r, b = rect
        grab = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
        white = sum(1 for p in grab.getdata() if p[0] > 200 and p[1] > 200 and p[2] > 200)
        ov.clear()
        self.assertGreater(white, 10, f"keine weissen Kapseln (white={white})")
