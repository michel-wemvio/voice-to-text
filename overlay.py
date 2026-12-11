r"""
overlay.py - Live-Aufnahme-Overlay fuer VoiceRecord (weiches Pegel-Band).

Zeigt beim Aufnehmen direkt neben dem Mauszeiger (auf dem aktiven Monitor) eine
kleine Live-Waveform: ein Band, dessen Hoehe der aktuellen Lautstaerke folgt -
sichtbar auf JEDEM Monitor, unabhaengig vom Tray-Icon.

States:
  - record(x, y): Waveform neben (x, y) zeigen, Pegel-Puffer zuruecksetzen
  - level(rms):   aktuellen Lautstaerke-Wert einspeisen (Band waechst/faellt)
  - processing(): sanft wanderndes Band waehrend der Transkription
  - warn(text):   gelbe Warnung (auto-weg nach ein paar Sekunden)
  - clear():      ausblenden
  - stop():       Overlay-Thread beenden

Design / harte Anforderungen:
  - Eigener Thread mit eigenem tkinter-mainloop; alle tkinter-Zugriffe NUR dort
    (thread-sichere API ueber eine Queue).
  - Klaut NIE den Fokus, klick-durchlaessig (WS_EX_NOACTIVATE | _TRANSPARENT |
    _LAYERED). Sonst wuerde das Overlay das Einfuegen (Paste ins fokussierte Fenster)
    stoeren.
  - Transparenz ueber Colorkey (SetLayeredWindowAttributes) - selbst gesetzt, damit
    das Fenster NICHT als schwarzer Kasten rendert (reines WS_EX_LAYERED ohne
    Layer-Attribute erscheint schwarz).
    - Voll fehlertolerant: fehlt tkinter/win32, ist start() ein No-Op; die App laeuft
    ohne Overlay weiter. Zeichenpfad: Pillow (schon im Projekt) + UpdateLayeredWindow.
"""
import threading
import queue
import collections
import math
import ctypes
from ctypes import wintypes

try:
    import tkinter as tk
except Exception:
    tk = None

try:
    import win32gui
    import win32con
    import win32api
except Exception:
    win32gui = None
    win32con = None
    win32api = None

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    Image = None
    ImageDraw = None
    ImageFont = None


# Erweiterte Fenster-Stile: klick-durchlaessig, nie aktivieren, nicht in Alt-Tab.
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080

# Hallmark · component: waveform · genre: modern-minimal · theme: studied-DNA
# DNA: weiches Pegel-Band + branding_apple-clean-smooth
# states: rec · busy · warn · hidden
# Farben
_KEY = "#010203"          # Colorkey -> diese Pixel werden voll transparent
_BACKDROP = "#1C1C1E"     # iOS grouped-bg dunkel
_COL_REC = "#FFFFFF"      # schlicht weiss — Michel, 2026-09-05
_COL_BUSY = "#FFFFFF"
_COL_WARN = "#FFFFFF"
_COL_LED = "#FFFFFF"

_W, _H = 140, 32          # kleiner als 168x40 — Michel: immer noch zu gross
_N = 12                   # Pegelpunkte fuer das Band
_PAD_L, _PAD_R = 20, 12   # links Platz fuer Rec-Punkt
_ALPHA = 230              # Gesamt-Deckkraft (0..255)
_SMOOTH = 0.38            # Pegel-Lerp pro Tick (~30 fps)
_SS = 2                   # Supersample gegen tkinter-Saegezahn
_RIBBON_DENS = 10         # Catmull-Rom-Samples je Segment


def _norm(rms):
    """RMS -> 0..1 mit leichter Kurve, damit auch leise Sprache sichtbar ist."""
    try:
        return min(1.0, (max(0.0, float(rms)) / 0.14) ** 0.6)
    except Exception:
        return 0.0


def capsule_layout(width, height, n, left_inset, right_inset):
    """Mitten-X, Balkenbreite, Mittel-Y, max. Halbhoehe. Luft > Dichte."""
    left = float(left_inset)
    right = float(width) - float(right_inset)
    n = max(1, int(n))
    slot = (right - left) / n
    bw = max(3.5, min(8.0, slot * 0.42))
    midy = float(height) / 2.0
    max_half = max(8.0, midy - 10.0)
    xs = [left + slot * i + slot / 2.0 for i in range(n)]
    return xs, bw, midy, max_half


def bar_half_height(level, max_half, min_half=2.0):
    lv = max(0.0, min(1.0, float(level)))
    return float(min_half) + lv * float(max_half)


def busy_level(phase, index):
    """Sanfte Wanderwelle, kein Disco-Equalizer."""
    return 0.22 + 0.28 * abs(math.sin(float(phase) * 0.18 + float(index) * 0.55))


def _catmull_rom(p0, p1, p2, p3, u):
    u2, u3 = u * u, u * u * u
    return 0.5 * (
        (2 * p1)
        + (-p0 + p2) * u
        + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2
        + (-p0 + 3 * p1 - 3 * p2 + p3) * u3
    )


def ribbon_polygon(width, height, levels, left_inset, right_inset,
                   min_half=2.0, dens=_RIBBON_DENS):
    """Gefuelltes, oben/unten gespiegeltes Band. Catmull-Rom, nicht gezackt."""
    seq = [max(0.0, min(1.0, float(lv))) for lv in levels]
    if len(seq) < 2:
        seq = (seq + [0.0, 0.0])[:2]
    n = len(seq)
    left = float(left_inset)
    right = float(width) - float(right_inset)
    midy = float(height) / 2.0
    max_half = max(8.0, midy - 10.0)
    xs = [left + (right - left) * i / (n - 1) for i in range(n)]
    raw = [float(min_half) + lv * max_half for lv in seq]
    floor = max(1.0, float(min_half) * 0.75)
    steps = max(2, int(dens))
    top, bot = [], []
    for i in range(n - 1):
        p0 = raw[max(0, i - 1)]
        p1 = raw[i]
        p2 = raw[i + 1]
        p3 = raw[min(n - 1, i + 2)]
        x0, x1 = xs[i], xs[i + 1]
        for t in range(steps):
            u = t / steps
            hh = max(floor, _catmull_rom(p0, p1, p2, p3, u))
            x = x0 + (x1 - x0) * u
            top.append((x, midy - hh))
            bot.append((x, midy + hh))
    hh = raw[-1]
    top.append((xs[-1], midy - hh))
    bot.append((xs[-1], midy + hh))
    return top + list(reversed(bot))


def _rgb(hex_color):
    h = str(hex_color).lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def paint_wave(width, height, levels, state="rec", warn_text="", supersample=_SS):
    """RGBA-Pille, antialiased. Ecken alpha=0, weisses Band. Kein tkinter."""
    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow fehlt")
    s = max(1, int(supersample))
    w, h = int(width), int(height)
    W, H = w * s, h * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    back = _rgb(_BACKDROP) + (255,)
    ink = _rgb(_COL_REC) + (255,)
    inset = 2 * s
    radius = max(8 * s, int(round(12 * s * (h / 32.0))))
    draw.rounded_rectangle(
        [inset, inset, W - inset - 1, H - inset - 1],
        radius=min(radius, (H - 2 * inset) // 2),
        fill=back,
    )
    if state == "warn":
        try:
            font = ImageFont.truetype("segoeui.ttf", max(10, 8 * s))
        except Exception:
            font = ImageFont.load_default()
        draw.text((W / 2, H / 2), warn_text or "", fill=ink, font=font, anchor="mm")
    else:
        midy = H / 2.0
        led_r = 2.5 * s
        cx = 7 * s
        draw.ellipse([cx - led_r, midy - led_r, cx + led_r, midy + led_r], fill=ink)
        seq = list(levels) if levels is not None else [0.0] * _N
        while len(seq) < _N:
            seq.append(0.0)
        poly = ribbon_polygon(
            W, H, seq[:_N], _PAD_L * s, _PAD_R * s, min_half=2.0 * s,
        )
        draw.polygon(poly, fill=ink)
    if s > 1:
        img = img.resize((w, h), Image.Resampling.LANCZOS)
    return img


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


_AC_SRC_OVER = 0
_AC_SRC_ALPHA = 1
_ULW_ALPHA = 2
_BI_RGB = 0
_DIB_RGB_COLORS = 0


def _enable_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def display_scale():
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 96:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def pixel_size(scale=None):
    sc = float(display_scale() if scale is None else scale)
    return max(_W, int(round(_W * sc))), max(_H, int(round(_H * sc)))


def update_layered_rgba(hwnd, image):
    """Per-Pixel-Alpha auf WS_EX_LAYERED. Kein Colorkey-Saegezahn."""
    if Image is None or hwnd is None:
        return False
    w, h = image.size
    raw = image.convert("RGBA").tobytes()
    bgra = bytearray(w * h * 4)
    for y in range(h):
        src = y * w * 4
        dst = (h - 1 - y) * w * 4
        for x in range(w):
            i = src + x * 4
            r, g, b, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
            j = dst + x * 4
            bgra[j] = b * a // 255
            bgra[j + 1] = g * a // 255
            bgra[j + 2] = r * a // 255
            bgra[j + 3] = a
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    bmi = _BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = _BI_RGB
    hdc_screen = user32.GetDC(0)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(
        hdc_mem, ctypes.byref(bmi), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
    if not hbmp or not bits.value:
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        if hdc_screen:
            user32.ReleaseDC(0, hdc_screen)
        return False
    ctypes.memmove(bits, bytes(bgra), len(bgra))
    old = gdi32.SelectObject(hdc_mem, hbmp)
    blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, _ALPHA, _AC_SRC_ALPHA)
    psz = _SIZE(w, h)
    src = _POINT(0, 0)
    ok = bool(user32.UpdateLayeredWindow(
        int(hwnd), hdc_screen, None, ctypes.byref(psz),
        hdc_mem, ctypes.byref(src), 0, ctypes.byref(blend), _ULW_ALPHA))
    gdi32.SelectObject(hdc_mem, old)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(0, hdc_screen)
    return ok


class RecordingOverlay:
    """Thread-sichere Fassade. Oeffentliche Methoden posten nur ein Kommando in die
    Queue; die tkinter-Arbeit passiert im Overlay-Thread."""

    def __init__(self):
        self._q = queue.Queue()
        self._thread = None
        self._root = None
        self._canvas = None
        self._state = None                       # "rec" | "busy" | "warn" | None
        self._levels = collections.deque([0.0] * _N, maxlen=_N)
        self._shown = collections.deque([0.0] * _N, maxlen=_N)
        self._phase = 0
        self._warn_text = ""
        self._hide_job = None
        self._pw, self._ph = _W, _H
        self._use_ulw = False
        self._photo = None

    # ---- oeffentliche, thread-sichere API -----------------------------------
    def start(self):
        if tk is None or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="overlay", daemon=True)
        self._thread.start()

    def record(self, x, y, mode="window"):
        self._post(("show", int(x), int(y), mode))

    def level(self, rms):
        self._post(("level", _norm(rms)))

    def processing(self):
        self._post(("state", "busy"))

    def warn(self, text="kein Mikro-Signal!"):
        self._post(("warn", text))

    def clear(self):
        self._post(("hide",))

    def stop(self):
        self._post(("quit",))
        t = self._thread
        if t is not None:
            try:
                t.join(timeout=1.5)
            except Exception:
                pass

    # ---- intern (nur Overlay-Thread) ----------------------------------------
    def _post(self, cmd):
        if self._thread is not None:
            self._q.put(cmd)

    def _run(self):
        try:
            _enable_dpi()
            self._pw, self._ph = pixel_size()
            self._root = tk.Tk()
            self._root.withdraw()
            self._root.overrideredirect(True)
            self._root.attributes("-topmost", True)
            self._root.configure(bg=_KEY)
            self._canvas = tk.Canvas(
                self._root, width=self._pw, height=self._ph, bg=_KEY,
                highlightthickness=0, bd=0,
            )
            self._canvas.pack()
            self._apply_window_style()
            print("[Overlay] aktiv (Live-Waveform bereit).", flush=True)
            self._root.after(33, self._tick)
            self._root.mainloop()
        except Exception as e:
            print(f"[Overlay] konnte nicht starten ({e}) -> App laeuft ohne Overlay.",
                  flush=True)
        finally:
            # Alles auf DIESEM Thread aufloesen (sonst 'Tcl_AsyncDelete ... wrong
            # thread' -> Tcl_Panic -> abort beim Prozess-Ende).
            root = self._root
            self._root = None
            self._canvas = None
            try:
                if root is not None:
                    root.destroy()
            except Exception:
                pass
            root = None
            try:
                import gc
                gc.collect()
            except Exception:
                pass

    def _apply_window_style(self):
        """Layered + klick-durch auf das Tk-Toplevel, nicht auf winfo_id-Kind."""
        hwnd = self._hwnd()
        if hwnd is None:
            return
        try:
            ex = win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE)
            ex |= (_WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE |
                   _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW)
            win32gui.SetWindowLong(hwnd, _GWL_EXSTYLE, ex)
            # Kein SetLayeredWindowAttributes: UpdateLayeredWindow braucht
            # per-Pixel-Alpha. Colorkey nur als Fallback in _draw.
        except Exception:
            pass

    def _hwnd(self):
        if self._root is None or win32gui is None:
            return None
        try:
            hwnd = int(self._root.winfo_id())
            root = win32gui.GetAncestor(hwnd, 2)
            return int(root) if root else hwnd
        except Exception:
            return None

    # ---- Queue-Verarbeitung + Zeichnen --------------------------------------
    def _tick(self):
        try:
            while True:
                self._handle(self._q.get_nowait())
        except queue.Empty:
            pass
        except Exception:
            pass
        if self._state in ("rec", "busy"):
            self._draw()
        if self._root is not None:
            self._root.after(33, self._tick)

    def _handle(self, cmd):
        kind = cmd[0]
        if kind == "show":
            self._cancel_hide()
            self._state = "rec"
            self._levels = collections.deque([0.0] * _N, maxlen=_N)
            self._shown = collections.deque([0.0] * _N, maxlen=_N)
            self._place(cmd[1], cmd[2], cmd[3] if len(cmd) > 3 else "cursor")
            self._show()
        elif kind == "level":
            if self._state == "rec":
                self._levels.append(cmd[1])
        elif kind == "state":
            self._cancel_hide()
            self._state = cmd[1]
        elif kind == "warn":
            self._cancel_hide()
            self._state = "warn"
            self._warn_text = cmd[1]
            self._show()
            self._draw()
            self._hide_job = self._root.after(4000, self._hide)
        elif kind == "hide":
            self._hide()
        elif kind == "quit":
            try:
                self._root.quit()
            except Exception:
                pass

    def _draw(self):
        c = self._canvas
        if c is None:
            return
        try:
            if self._state in ("rec", "busy"):
                for i in range(_N):
                    target = (busy_level(self._phase, i) if self._state == "busy"
                              else self._levels[i])
                    self._shown[i] = self._shown[i] + (target - self._shown[i]) * _SMOOTH
                self._phase += 1
            if Image is not None:
                im = paint_wave(
                    self._pw, self._ph, list(self._shown),
                    state=self._state or "rec",
                    warn_text=self._warn_text,
                )
                hwnd = self._hwnd()
                try:
                    if hwnd is not None and update_layered_rgba(hwnd, im):
                        self._use_ulw = True
                        return
                except Exception:
                    pass
                self._draw_photo(im)
                return
            self._draw_canvas_fallback()
        except Exception:
            pass

    def _draw_photo(self, im):
        """Fallback: RGB auf Canvas, Colorkey fuer Ecken."""
        c = self._canvas
        if c is None or Image is None:
            return
        try:
            from PIL import ImageTk
        except Exception:
            self._draw_canvas_fallback()
            return
        bg = Image.new("RGB", im.size, _rgb(_KEY))
        bg.paste(im, mask=im.split()[-1])
        self._photo = ImageTk.PhotoImage(bg)
        c.delete("all")
        c.create_image(0, 0, image=self._photo, anchor="nw")
        if win32gui is not None and win32api is not None and win32con is not None:
            try:
                hwnd = self._hwnd()
                if hwnd:
                    key = win32api.RGB(1, 2, 3)
                    win32gui.SetLayeredWindowAttributes(
                        hwnd, key, _ALPHA,
                        win32con.LWA_COLORKEY | win32con.LWA_ALPHA)
            except Exception:
                pass

    def _draw_canvas_fallback(self):
        c = self._canvas
        if c is None:
            return
        pw, ph = self._pw, self._ph
        c.delete("all")
        self._round_rect(2, 2, pw - 2, ph - 2, 12, _BACKDROP)
        if self._state == "warn":
            c.create_text(pw / 2, ph / 2, text=self._warn_text,
                          fill=_COL_WARN, font=("Segoe UI", 8))
            return
        color = _COL_REC if self._state == "rec" else _COL_BUSY
        midy = ph / 2.0
        led_r = 2.5
        led = _COL_LED if self._state == "rec" else _COL_BUSY
        c.create_oval(7, midy - led_r, 7 + 2 * led_r, midy + led_r,
                      fill=led, outline=led)
        flat = []
        for x, y in ribbon_polygon(pw, ph, list(self._shown), _PAD_L, _PAD_R):
            flat.extend((x, y))
        if len(flat) >= 6:
            c.create_polygon(*flat, fill=color, outline=color)

    def _round_rect(self, x1, y1, x2, y2, r, fill):
        """Abgerundetes Rechteck aus Rechtecken + Viertelkreisen (crisp, colorkey-tauglich)."""
        c = self._canvas
        c.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline=fill)
        c.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline=fill)
        c.create_arc(x1, y1, x1 + 2 * r, y1 + 2 * r, start=90, extent=90,
                     fill=fill, outline=fill, style="pieslice")
        c.create_arc(x2 - 2 * r, y1, x2, y1 + 2 * r, start=0, extent=90,
                     fill=fill, outline=fill, style="pieslice")
        c.create_arc(x1, y2 - 2 * r, x1 + 2 * r, y2, start=180, extent=90,
                     fill=fill, outline=fill, style="pieslice")
        c.create_arc(x2 - 2 * r, y2 - 2 * r, x2, y2, start=270, extent=90,
                     fill=fill, outline=fill, style="pieslice")

    def _place(self, x, y, mode="cursor"):
        """mode 'window': (x, y) = Fenster-Mitte-unten -> Waveform horizontal zentriert,
        knapp ueber der Unterkante. mode 'cursor': unter-rechts vom Mauszeiger.
        Danach auf die Work-Area des Monitors unter dem Ankerpunkt clampen."""
        try:
            pw, ph = self._pw, self._ph
            if mode == "window":
                px, py = x - pw / 2, y - ph - 12
            else:
                px, py = x + 18, y + 22
            if win32api is not None and win32con is not None:
                mon = win32api.MonitorFromPoint((int(x), int(y)),
                                                win32con.MONITOR_DEFAULTTONEAREST)
                left, top, right, bottom = win32api.GetMonitorInfo(mon)["Work"]
                if mode != "window":  # Cursor-Modus: bei Rand auf die andere Seite kippen
                    if px + pw > right:
                        px = x - pw - 18
                    if py + ph > bottom:
                        py = y - ph - 22
                px = max(left, min(px, right - pw))
                py = max(top, min(py, bottom - ph))
            self._root.geometry(f"{pw}x{ph}+{int(px)}+{int(py)}")
        except Exception:
            pass

    def _show(self):
        try:
            self._root.deiconify()
            self._apply_window_style()   # nach deiconify Colorkey/Stile erneut sichern
            self._root.attributes("-topmost", True)
        except Exception:
            pass

    def _hide(self):
        self._cancel_hide()
        self._state = None
        try:
            self._root.withdraw()
        except Exception:
            pass

    def _cancel_hide(self):
        if self._hide_job is not None:
            try:
                self._root.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None
