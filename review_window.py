"""
VoiceRecord - Review-Fenster (Subprozess)
=========================================
Eigenstaendiges Fenster fuer riskante Befehle. Wird vom Hauptprozess per
subprocess gestartet (genau EIN pywebview-Fenster pro Prozess -> stabil).

Aufruf:
  pythonw.exe review_window.py <pfad-zur-textdatei> [--target <fg> <focus>]

Die Textdatei (UTF-8) enthaelt den zu pruefenden Text und wird nach dem
Einlesen geloescht. Das Fenster (assets/review.html) ist editierbar; nach
Klick wird die gewaehlte Aktion ausgefuehrt:
  - Einfuegen    -> Clipboard setzen + Strg+V ins zuletzt aktive Fenster
  - Nur kopieren -> nur Clipboard
  - Verwerfen    -> nichts
"""

import os
import sys
import tempfile
import time
import logging

# Unter pythonw.exe gibt es kein stdout/stderr -> ins Leere leiten, sonst
# koennen (pywebview-)Logging-Aufrufe crashen.
if sys.stdout is None or sys.stderr is None:
    _devnull = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = _devnull
    if sys.stderr is None:
        sys.stderr = _devnull

import webview

# pywebview/pythonnet erzeugt beim Serialisieren des Fensterobjekts harmlosen
# Error-Logspam ("window.native ... recursion") -> stummschalten.
logging.getLogger("pywebview").setLevel(logging.CRITICAL)

import vrcommon as C


def _resource(*parts):
    """Pfad zu mitgelieferten Dateien - funktioniert im Dev-Modus UND in der
    gepackten .exe (PyInstaller legt Daten unter sys._MEIPASS ab)."""
    base = getattr(sys, "_MEIPASS",
                   os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


HTML = _resource("assets", "review.html")


def _is_own_payload(path):
    """Nur die vom Hauptprozess angelegte vr_*.txt direkt im Temp-Ordner."""
    try:
        name = os.path.basename(path)
        folder = os.path.dirname(os.path.abspath(path))
        return (name.startswith("vr_") and name.endswith(".txt")
                and os.path.normcase(folder)
                == os.path.normcase(os.path.abspath(tempfile.gettempdir())))
    except Exception:
        return False


def _read_payload(path):
    # Fremde Pfade (falsche Verknuepfung o. Ae.) weder lesen noch loeschen.
    if not path or not _is_own_payload(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception:
        text = ""
    finally:
        try:
            os.remove(path)
        except Exception:
            pass
    return text


def _cli_args():
    """Direktaufruf lesen; unvollstaendiges Ziel bleibt absichtlich None."""
    args = sys.argv[1:]
    path = args[0] if args else ""
    target = None
    try:
        i = args.index("--target")
        fg, focus = int(args[i + 1]), int(args[i + 2])
        if fg > 0 and focus > 0:
            target = (fg, focus)
    except (ValueError, IndexError):
        pass
    return path, target


class Api:
    """Bruecke HTML <-> Python.

    Clipboard-Schreiben muss vor dem Schliessen gelingen, damit editierter
    Text bei einem Fehler im offenen Fenster erhalten bleibt. Nur der Paste-
    Versuch passiert danach, wenn der Fokus zum belegten Ziel zurueck kann.
    """

    def __init__(self, text):
        self.text = text
        self._window = None     # privat: pywebview gibt oeffentliche Attribute an die Seite frei
        self.action = None      # ("insert"|"copy"|"discard", payload)

    def get_payload(self):
        # Gefahren-Muster aus vrcommon -> Markierung im Fenster == Python-Scan.
        return {"text": self.text, "danger": C.DANGER_PATTERN}

    def fillers(self, t):
        return C.cleanup_fillers(t or "")

    def dictation(self, t):
        return C.cleanup_dictation(t or "")

    def _close(self):
        try:
            if self._window is not None:
                self._window.destroy()
        except Exception:
            pass

    def insert(self, t):
        payload = (t or "").strip()
        if payload and not C.set_clipboard(payload):
            return False
        self.action = ("insert", payload)
        self._close()
        return True

    def copy_only(self, t):
        payload = (t or "").strip()
        if payload and not C.set_clipboard(payload):
            return False
        self.action = ("copy", payload)
        self._close()
        return True

    def discard(self):
        self.action = ("discard", None)
        self._close()
        return True


def main(path=None, target=None):
    if path is None:
        path, cli_target = _cli_args()
        if target is None:
            target = cli_target
    text = _read_payload(path)
    api = Api(text)
    window = webview.create_window(
        "VoiceRecord", HTML, js_api=api,
        frameless=True, width=740, height=560,
        min_size=(560, 420), background_color="#0a0a0b",
        on_top=True,
    )
    api._window = window
    webview.start(gui="edgechromium")   # blockiert bis Fenster zu

    # Fenster ist zu -> gewaehlte Aktion ausfuehren
    if not api.action:
        return
    kind, payload = api.action
    if kind == "insert" and payload and target is not None:
        time.sleep(0.25)        # Fokus kehrt zum Zielfenster zurueck
        # Ausdruecklicher Klick auf "Einfuegen" -> Zielfenster darf zurueckgeholt werden.
        C.paste(target=target, expected_text=payload, force_focus=True)


if __name__ == "__main__":
    main()
