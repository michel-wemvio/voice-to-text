"""
VoiceRecord - gemeinsame, leichtgewichtige Helfer
=================================================
Wird sowohl vom Hauptprozess (voicerecord.py) als auch vom Review-Fenster-
Subprozess (review_window.py) importiert. Bewusst OHNE faster-whisper/torch,
damit das Review-Fenster sofort startet.

Enthaelt:
  - DANGEROUS         : Regex fuer riskante Befehle (synchron zu review.html)
  - cleanup_fillers   : Fuellwoerter / Wort-Dopplungen entfernen
  - cleanup_dictation : gesprochene Satzzeichen ("Komma", "neue Zeile") umsetzen
  - set_clipboard     : Text robust in die Zwischenablage legen (win32, mit Ruecklesung)
  - get_clipboard     : Unicode-Text aus der Zwischenablage
  - capture_focus     : Vordergrund + Tastatur-Fokus merken
  - restore_focus     : gemerktes Fenster wieder aktivieren
  - paste             : Strg+V per SendInput (VK, nie Enter); nur ins gemerkte Fenster
  - note_user_key     : echter Tastendruck des Nutzers (blockiert spaetes Auto-Paste)
"""

import ctypes
import re
import time
import unicodedata
from ctypes import wintypes

import win32api
import win32clipboard
import win32con
import win32gui
import win32process


# --- Gefahren-Scan -----------------------------------------------------------
# Bei Treffer wird NICHT automatisch eingefuegt, sondern das Review-Fenster
# geoeffnet. assets/review.html bekommt genau dieses Muster ueber die
# Review-API (DANGER_PATTERN), damit beide nie auseinanderlaufen.
# Nur Syntax, die Python UND JavaScript gleich verstehen (kein (?i) im Muster).
# [-–—]: PowerShell nimmt auch Gedankenstriche als Parameterstrich.
_DASH = "[-–—]"
DANGER_PATTERN = (
    r"(\brm\s+-[rf]+|\bdel\s|\brmdir\b|remove-item|rd\s+/s|"
    # Loeschbefehl + Rekursiv/Force-Schalter irgendwo in derselben Zeile
    r"\b(?:rm|ri|rd|erase)\b[^\r\n]*?\s" + _DASH + r"{1,2}(?:[a-z]*r[a-z]*f?|f[a-z]*|recurse|recursive|force)\b|"
    r"\brd\b[^\r\n]*?\s/s\b|"
    r"git\b[^\r\n]*?\breset\b[^\r\n]*?--hard|"
    r"git\b[^\r\n]*?\bclean\b[^\r\n]*(?:--force\b|-[a-z]*f[a-z]*\b)|"
    r"git\b[^\r\n]*?\bpush\b[^\r\n]*(?:--force(?:-with-lease)?\b|-f\b|\s\+\S)|"
    r"git\b[^\r\n]*?\bcheckout\b(?:\s+--)?\s+\.(?=\s|$)|"
    r"git\b[^\r\n]*?\brestore\s+\.(?=\s|$)|"
    r"git\b[^\r\n]*?\bbranch\b[^\r\n]*?\s-D\b|"
    # Fremden Code herunterladen und sofort ausfuehren
    r"\|\s*(?:iex|invoke-expression|sh|bash|zsh|pwsh|powershell)\b|"
    r"\biex\s*\(|\binvoke-expression\b|"
    r"format\s+[a-z]:|format-volume|clear-disk|\bmkfs\b|diskpart|"
    r"shutdown\b|stop-computer|restart-computer|"
    r"drop\s+table|drop\s+database|truncate\s+table|delete\s+from\b|"
    r":\s*>\s|>\s*/dev/sd|sudo\s+rm)"
)
DANGEROUS = re.compile(DANGER_PATTERN, re.IGNORECASE)


# --- Cleanup-Transformationen ------------------------------------------------
_FILLERS = re.compile(
    r"(?i)\b("
    r"ä+h+m*|ö+h+m*|h+m+|"            # aeh, aehm, oeh, hm
    r"halt|sozusagen|quasi|"
    r"irgendwie|im\s+prinzip|"
    r"sag\s+mal|weißt\s+du|"
    r"also\s+sozusagen"
    r")\b[,]?\s*"
)
_DOUBLES = re.compile(r"(?i)\b(\w+)(\s+\1\b)+")
_MULTISPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?])")


def cleanup_fillers(text: str) -> str:
    out = _FILLERS.sub(" ", text)
    out = _DOUBLES.sub(r"\1", out)
    out = _SPACE_BEFORE_PUNCT.sub(r"\1", out)
    out = _MULTISPACE.sub(" ", out)
    out = re.sub(r"^\s*[,;]\s*", "", out)
    out = re.sub(r"\s+\n", "\n", out)
    return out.strip()


_DICTATION = [
    (re.compile(r"(?i)\bneuer\s+absatz\b"), "\n\n"),
    (re.compile(r"(?i)\bneue\s+zeile\b"), "\n"),
    (re.compile(r"(?i)\bklammer\s+auf\b"), " ("),
    (re.compile(r"(?i)\bklammer\s+zu\b"), ")"),
    (re.compile(r"(?i)\banführungszeichen\b"), '"'),
    (re.compile(r"(?i)\bdoppelpunkt\b"), ":"),
    (re.compile(r"(?i)\bsemikolon\b"), ";"),
    (re.compile(r"(?i)\bfragezeichen\b"), "?"),
    (re.compile(r"(?i)\bausrufezeichen\b"), "!"),
    (re.compile(r"(?i)\bkomma\b"), ","),
    (re.compile(r"(?i)\bpunkt\b"), "."),
]


def cleanup_dictation(text: str) -> str:
    out = text
    for pat, repl in _DICTATION:
        out = pat.sub(repl, out)
    out = _SPACE_BEFORE_PUNCT.sub(r"\1", out)
    out = re.sub(r"([,.;:!?])(?=\S)(?![\"')\d])", r"\1 ", out)
    out = re.sub(r"\(\s+", "(", out)
    out = re.sub(r"\s+\)", ")", out)
    out = _MULTISPACE.sub(" ", out)
    out = re.sub(r"[ \t]*\n[ \t]*", "\n", out)
    return out.strip()


# --- Zwischenablage / Einfuegen ---------------------------------------------
# SendInput-Structs: alle drei INPUT-Arme noetig, sonst 64-bit-Alignment falsch.
_ULONG_PTR = ctypes.c_size_t
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_V = 0x56
_MODIFIER_VKS = (
    0x10, 0x11, 0x12, 0x5B, 0x5C,  # SHIFT, CONTROL, MENU, LWIN, RWIN
    0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5,  # L/R Shift, Ctrl, Alt
)


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    )


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    )


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUT(ctypes.Structure):
    class _UNION(ctypes.Union):
        _fields_ = (("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT))

    _anonymous_ = ("_u",)
    _fields_ = (("type", wintypes.DWORD), ("_u", _UNION))


class _RECT(ctypes.Structure):
    _fields_ = (
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    )


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", _RECT),
    )


_user32 = ctypes.windll.user32
_user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
_user32.SendInput.restype = wintypes.UINT
_user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
_user32.MapVirtualKeyW.restype = wintypes.UINT
_user32.GetGUIThreadInfo.argtypes = (wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO))
_user32.GetGUIThreadInfo.restype = wintypes.BOOL


def get_clipboard() -> str | None:
    for _ in range(3):
        try:
            win32clipboard.OpenClipboard()
            try:
                if not win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    return None
                data = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                return data if isinstance(data, str) else None
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass
            time.sleep(0.05)
    return None


def set_clipboard(text: str) -> bool:
    for _ in range(3):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            if get_clipboard() == text:
                return True
        except Exception:
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass
            time.sleep(0.05)
    return False


def capture_focus():
    """Vordergrund + Tastatur-Fokus sichern (hwnd-Paar). None wenn nichts da."""
    try:
        fg = win32gui.GetForegroundWindow()
        if not fg:
            return None
        focus = _gui_focus_hwnd(fg) or fg
        return (int(fg), int(focus))
    except Exception:
        return None


def restore_focus(target) -> bool:
    """Fokus auf das bei capture_focus() gesicherte Fenster zurueckholen."""
    if not target:
        return False
    try:
        fg, focus = target
    except (TypeError, ValueError):
        return False
    if (not fg or not focus or not win32gui.IsWindow(fg)
            or not win32gui.IsWindow(focus)):
        return False
    if not _force_foreground(fg):
        return False
    if focus != fg:
        _attach_set_focus(focus)
    return _target_has_focus((fg, focus))


# Zeitpunkt (time.perf_counter; monotonic hat unter Windows nur 15,6 ms) des letzten echten Tastendrucks des Nutzers.
# Gesetzt vom Tastatur-Hook in voicerecord.py; kuenstliche Tasten (Stream Deck,
# eigenes Strg+V) und die Ausloesetaste zaehlen nicht.
_last_user_key = 0.0


def note_user_key() -> None:
    global _last_user_key
    _last_user_key = time.perf_counter()


def _typed_since(moment) -> bool:
    return moment is not None and _last_user_key > moment


def paste(target=None, expected_text: str | None = None,
          typed_after: float | None = None, force_focus: bool = False) -> bool:
    """Strg+V sicher ins belegte Zielfeld senden (nie Enter).

    ``target`` ist das Paar aus :func:`capture_focus`. Ohne gueltiges und bis
    unmittelbar vor SendInput aktives Ziel wird nicht eingefuegt.
    ``expected_text`` bindet den Versuch an den zuvor geschriebenen
    Clipboard-Inhalt und verhindert das Einfuegen veralteter/fremder Daten.
    ``typed_after``: hat der Nutzer seit diesem Zeitpunkt getippt, wird nicht
    eingefuegt (er arbeitet inzwischen woanders weiter).
    ``force_focus``: nur nach ausdruecklichem Klick (Review "Einfuegen") darf
    das Zielfenster zurueckgeholt werden. Auto-Paste holt nie ein Fenster
    nach vorn - sonst landen die naechsten Tasten (Enter!) im falschen Fenster.
    """
    try:
        if target is None or _typed_since(typed_after):
            return False
        if not _wait_modifiers_idle(0.30):
            return False
        if force_focus:
            if not restore_focus(target):
                return False
        elif not _target_has_focus(target):
            return False
        time.sleep(0.04)
        if not _wait_modifiers_idle(0.30) or _typed_since(typed_after):
            return False
        clipboard = get_clipboard()
        if clipboard is None:
            return False
        if expected_text is not None and clipboard != expected_text:
            return False
        if _has_paste_control_character(clipboard):
            return False
        if not _target_has_focus(target):
            return False
        return _send_ctrl_v()
    except Exception:
        return False


def _has_paste_control_character(text: str) -> bool:
    """Terminal-wirksame Zeilen-/Steuerzeichen vom Auto-Paste ausschliessen."""
    return any(unicodedata.category(ch) in {"Cc", "Zl", "Zp"} for ch in text)


def _target_has_focus(target) -> bool:
    """Belegt Vordergrundfenster und konkretes Tastatur-Ziel gemeinsam."""
    try:
        fg, focus = target
    except (TypeError, ValueError):
        return False
    if (not fg or not focus or not win32gui.IsWindow(fg)
            or not win32gui.IsWindow(focus)):
        return False
    if win32gui.GetForegroundWindow() != fg:
        return False
    return focus == fg or _gui_focus_hwnd(fg) == focus


def _gui_focus_hwnd(fg_hwnd):
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    tid, _ = win32process.GetWindowThreadProcessId(fg_hwnd)
    if _user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return info.hwndFocus or info.hwndCaret or info.hwndActive or fg_hwnd
    return fg_hwnd


def _force_foreground(hwnd) -> bool:
    if win32gui.GetForegroundWindow() == hwnd:
        return True
    cur_tid = win32api.GetCurrentThreadId()
    fg = win32gui.GetForegroundWindow()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    tgt_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
    attached = []
    try:
        for tid in (fg_tid, tgt_tid):
            if tid and tid != cur_tid and tid not in attached:
                if win32process.AttachThreadInput(cur_tid, tid, True):
                    attached.append(tid)
        try:
            win32gui.BringWindowToTop(hwnd)
        except Exception:
            pass
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        # Alt-Tipp: Windows gibt Tray-Prozessen sonst oft keinen Vordergrund.
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        return win32gui.GetForegroundWindow() == hwnd
    finally:
        for tid in attached:
            try:
                win32process.AttachThreadInput(cur_tid, tid, False)
            except Exception:
                pass


def _attach_set_focus(hwnd) -> None:
    cur_tid = win32api.GetCurrentThreadId()
    tgt_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
    attached = False
    try:
        if tgt_tid and tgt_tid != cur_tid:
            attached = bool(win32process.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            win32gui.SetFocus(hwnd)
        except Exception:
            pass
    finally:
        if attached:
            try:
                win32process.AttachThreadInput(cur_tid, tgt_tid, False)
            except Exception:
                pass


def _key_down(vk: int) -> bool:
    return bool(win32api.GetAsyncKeyState(vk) & 0x8000)


def _wait_modifiers_idle(timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(_key_down(vk) for vk in _MODIFIER_VKS):
            return True
        time.sleep(0.02)
    return False


def _send_vk(vk: int, up: bool = False) -> bool:
    inp = _INPUT()
    inp.type = _INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.wScan = _user32.MapVirtualKeyW(vk, 0)
    inp.ki.dwFlags = _KEYEVENTF_KEYUP if up else 0
    return _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) == 1


def _send_ctrl_v() -> bool:
    """VK_CONTROL + VK_V, mit Pause — Electron (Cursor) schluckt Sofort-Combos."""
    if not _send_vk(_VK_CONTROL, up=False):
        return False
    time.sleep(0.015)
    if not _send_vk(_VK_V, up=False):
        _send_vk(_VK_CONTROL, up=True)
        return False
    time.sleep(0.015)
    ok_v = _send_vk(_VK_V, up=True)
    time.sleep(0.008)
    ok_c = _send_vk(_VK_CONTROL, up=True)
    return bool(ok_v and ok_c)
