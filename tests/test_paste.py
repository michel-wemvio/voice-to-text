"""Paste muss im Feld landen, das beim Diktat-Start Fokus hatte - aber nur
nach ausdruecklichem Klick (force_focus); Auto-Paste holt nie ein Fenster zurueck.

Symptom: Ctrl+V geht nach der Transkription oft ins Leere, weil Cursor/Windows
den Fokus geklaut hat. paste() hat das bisher nicht gemerkt.
"""
from __future__ import annotations

import time
import unittest

import vrcommon as C


_MARKER = "vr-paste-fokus-probe-7f3a"


def _hwnd_title(hwnd) -> str:
    import win32gui
    try:
        return win32gui.GetWindowText(hwnd) or ""
    except Exception:
        return ""


class ClipboardTests(unittest.TestCase):
    def test_set_clipboard_liest_sich_zurueck(self):
        self.assertTrue(C.set_clipboard(_MARKER))
        self.assertEqual(C.get_clipboard(), _MARKER)


class PasteAfterFocusStealTests(unittest.TestCase):
    def test_paste_landet_im_ursprungsfeld_nach_fokusklau(self):
        import tkinter as tk
        import win32gui

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.title("VR-Paste-Ziel")
        root.geometry("360x120+80+80")
        target_text = tk.Text(root, width=40, height=4)
        target_text.pack()
        root.update_idletasks()
        root.update()
        target_text.focus_force()
        root.lift()
        root.attributes("-topmost", True)
        root.update()
        time.sleep(0.15)
        root.update()

        root_hwnd = win32gui.GetAncestor(root.winfo_id(), 2)
        if not C._force_foreground(root_hwnd):
            self.skipTest("Windows hat das eigene Test-Zielfenster nicht freigegeben")
        target_text.focus_force()
        root.update()

        captured = C.capture_focus()
        self.assertIsNotNone(captured, "Fokus am Ziel-Fenster nicht eingefangen")
        self.assertEqual(captured[0], root_hwnd, "Kein fremdes Fenster als Testziel zulassen")

        thief = tk.Toplevel(root)
        thief.title("VR-Paste-Dieb")
        thief.geometry("360x80+80+240")
        entry = tk.Entry(thief)
        entry.pack()
        entry.focus_force()
        thief.lift()
        thief.attributes("-topmost", True)
        root.update()
        thief_hwnd = win32gui.GetAncestor(thief.winfo_id(), 2)
        C._force_foreground(thief_hwnd)
        entry.focus_force()
        root.update()
        time.sleep(0.15)
        root.update()

        fg_title = _hwnd_title(win32gui.GetForegroundWindow())
        if "Dieb" not in fg_title:
            # Fokusklau hat nicht gegriffen — Test waere gruen aus dem falschen Grund
            self.skipTest("Windows hat das eigene Fokusklau-Testfenster nicht freigegeben")

        self.assertTrue(C.set_clipboard(_MARKER))
        # Auto-Paste: anderes Fenster vorn -> nie zurueckholen, nichts einfuegen.
        self.assertFalse(C.paste(target=captured, expected_text=_MARKER))
        root.update()
        time.sleep(0.15)
        root.update()
        self.assertEqual(target_text.get("1.0", "end-1c"), "",
                         "Auto-Paste darf nach Fokuswechsel nichts einfuegen")
        self.assertIn("Dieb", _hwnd_title(win32gui.GetForegroundWindow()),
                      "Auto-Paste darf das Fenster nicht gewaltsam zurueckholen")
        # Ausdruecklicher Klick im Review-Fenster darf das Ziel zurueckholen.
        self.assertTrue(C.paste(target=captured, expected_text=_MARKER, force_focus=True))
        root.update()
        time.sleep(0.25)
        root.update()

        got = target_text.get("1.0", "end-1c")
        self.assertEqual(
            got, _MARKER,
            "Text muss nach Fokusklau trotzdem im Ursprungsfeld stehen",
        )


if __name__ == "__main__":
    unittest.main()
