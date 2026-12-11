"""
VoiceRecord - lokales Diktieren mit F13, Audio-Recovery und Review
===============================================================
Endziel-UX: kein PowerShell noetig. Tool sitzt im Tray, du drueckst eine
Maus-Seitentaste (oder den Tastatur-Hotkey), sprichst, drueckst nochmal ->
Text liegt in der Zwischenablage und wird (bei harmlosem Text) automatisch
eingefuegt.

Phase 4:
  - Gefahren-Scan: riskante Befehle (rm -rf, git reset --hard, Remove-Item,
    format C:, ...) werden NIE automatisch eingefuegt. Stattdessen startet
    ein eigenstaendiges, schlichtes REVIEW-FENSTER (review_window.py, ein
    HTML/CSS-Fenster via pywebview, siehe assets/review.html). Dort ist der
    Text editierbar; du entscheidest: Einfuegen / Nur kopieren / Verwerfen.
  - Cleanup-Buttons im Review-Fenster:
      * "Fuellwoerter raus"  -> aeh/aehm/halt/sozusagen, Wort-Dopplungen
      * "Diktat-Befehle"     -> "neue Zeile"->Umbruch, "Komma"->",", usw.

Architektur: Das Review-Fenster laeuft als eigener Subprozess (genau ein
pywebview-Fenster pro Prozess). Der Hauptprozess bleibt dadurch schlank und
blockiert nur im Tray-Loop - kein GUI auf dem Main-Thread noetig.

Ausloeser: F13 (Standard), Maustaste optional per Einstellungen.

Tray-Icon:  gruen = bereit | rot = nimmt auf | gelb = transkribiert
            Rechtsklick -> Beenden.

Start fensterlos:  pythonw.exe voicerecord.py   (siehe start_voicerecord.vbs)

Sicherheit: fuegt riskante Befehle nie automatisch ein, drueckt nie Enter.
Engine (Modell, Vokabular, CUDA-DLL-Fix) kommt aus record_test.py.
Gemeinsame Helfer (Regex, Cleanup, Clipboard, Paste) aus vrcommon.py.
"""

import os
import sys
import time
import queue
import tempfile
import threading
import subprocess
from dataclasses import dataclass

# --- Frueh-Dispatch: Review-Fenster-Modus (VOR allen schweren Imports!) ------
# In der gepackten .exe gibt es kein separates pythonw + review_window.py mehr.
# Stattdessen ruft die EXE sich selbst mit  --review <tempfile>  auf. Diese
# Verzweigung MUSS vor dem Import von faster-whisper/sounddevice/pystray stehen,
# damit das Review-Fenster leichtgewichtig und schnell startet (kein Modell-Load).
if "--review" in sys.argv:
    _i = sys.argv.index("--review")
    _path = sys.argv[_i + 1] if len(sys.argv) > _i + 1 else ""
    import review_window
    _target = None
    if "--target" in sys.argv:
        try:
            _ti = sys.argv.index("--target")
            _target = (int(sys.argv[_ti + 1]), int(sys.argv[_ti + 2]))
        except (ValueError, IndexError):
            pass
    review_window.main(_path, target=_target)
    sys.exit(0)

def _rotate_log(path, max_bytes=1_000_000, keep=3):
    """Beim Start: ist das Log groesser als max_bytes, wird es zu .1 (alte .1 -> .2
    usw.); mehr als ``keep`` Altdateien gibt es nie. So waechst es nicht endlos."""
    try:
        if os.path.getsize(path) <= max_bytes:
            return
    except OSError:
        return
    try:
        for i in range(keep - 1, 0, -1):
            older = f"{path}.{i}"
            if os.path.exists(older):
                os.replace(older, f"{path}.{i + 1}")
        os.replace(path, f"{path}.1")
    except OSError:
        pass   # Log weiter anhaengen ist besser als gar nicht starten


# Unter pythonw.exe / .exe (--noconsole) gibt es kein stdout/stderr -> print() crasht.
if sys.stdout is None or sys.stderr is None:
    # In der .exe neben die EXE loggen, im Dev-Modus neben das Skript.
    _logdir = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
               else os.path.dirname(os.path.abspath(__file__)))
    _logpath = os.path.join(_logdir, "voicerecord.log")
    _rotate_log(_logpath)
    _logf = open(_logpath, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _logf
    if sys.stderr is None:
        sys.stderr = _logf

import numpy as np

try:
    import sounddevice as sd
    from pynput import keyboard, mouse
    import pystray
    from PIL import Image, ImageDraw
    import win32event
    import win32api
    import win32gui
    import winerror
except Exception as e:
    print(f"FEHLER beim Import einer Abhaengigkeit: {e}")
    print("-> pip install -r requirements.txt")
    sys.exit(1)


# --- Single-Instance-Lock ----------------------------------------------------
# Mehrere Autostart-Quellen (shell:startup, evtl. Registry) koennen das Tool
# doppelt starten -> doppelter Hotkey, jede Aufnahme doppelt. Eine named Mutex
# stellt sicher, dass nur die erste Instanz weiterlaeuft.
_SINGLE_INSTANCE_MUTEX = None


def _is_first_instance():
    global _SINGLE_INSTANCE_MUTEX
    _SINGLE_INSTANCE_MUTEX = win32event.CreateMutex(
        None, False, "VoiceRecord_SingleInstance_Mutex")
    return win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS

import record_test as engine   # registriert CUDA-DLLs, liefert Modell-Helfer
import vrcommon as C           # DANGEROUS, set_clipboard, paste
import vrsettings as S         # settings.json (Load-once, editierbar neben EXE)
import overlay as OVL          # visuelles Aufnahme-Overlay (fehlertolerant, tkinter)


# --- Konfiguration (aus settings.json, editierbar neben der EXE) -------------
# Werte werden EINMAL beim Start gelesen (vrsettings, Load-once). Aenderungen an
# settings.json wirken erst nach einem Neustart von VoiceRecord.
HOTKEY = S.get("hotkey")             # Tastatur-Toggle
MOUSE_BUTTON = S.get("mouse_button") # "x2"=vorwaerts(Btn5), "x1"=zurueck(Btn4), None=aus
OVERLAY_POSITION = S.get("overlay_position")  # "window"=unten mittig im Fenster, "cursor"=an der Maus, "off"=aus

AUTO_PASTE = S.get("auto_paste")  # harmlosen Text automatisch einfuegen
PASTE_DELAY = 0.15                # Sekunden warten, bis Clipboard sicher gesetzt ist
SLOW_WARN_SECONDS = 20            # so lange Transkription -> sichtbarer Hinweis "verzoegert"
RETRY_DELAY_SECONDS = 2.0         # Pause vor dem einen neuen Versuch nach STT-Fehler
# NIEMALS automatisch Enter druecken - es wird nur eingefuegt, nie ausgefuehrt.
# settings.json kann das NICHT aendern; Gefahren-Scan/Review bleibt immer aktiv.

# Auto-Stop bei Stille: 1x druecken = Start, nach SILENCE_SECONDS Stille automatisch
# fertig -> normaler Transkriptions-/Auto-Paste-Pfad. Maus/Hotkey bleibt Override.
# AUTO_STOP ist der Startwert (aus settings.json); per Tray-Menue live umschaltbar.
AUTO_STOP = S.get("auto_stop")
SILENCE_SECONDS = S.get("silence_seconds")   # so lange Stille -> Auto-Stop (justierbar)
SILENCE_RMS = S.get("silence_rms")           # Lautstaerke-Schwelle (RMS float32); mic-abhaengig
MIN_RECORD_SECONDS = S.get("min_record_seconds")  # Schutz: nicht stoppen, bevor gesprochen wurde

_HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.abspath(__file__)))
REVIEW_SCRIPT = os.path.join(_HERE, "review_window.py")

COLOR_READY = (60, 200, 60)       # gruen
COLOR_REC = (220, 60, 60)         # rot
COLOR_BUSY = (230, 180, 40)       # gelb
COLOR_PAUSE = (130, 130, 130)     # grau = pausiert (Ausloeser aus)


@dataclass(frozen=True)
class RecordingJob:
    audio: np.ndarray
    target: tuple | None
    stopped_at: float = 0.0   # time.perf_counter() beim Stopp (Tippen danach -> kein Auto-Paste)


def make_icon(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 56, 56), fill=color)
    return img


def _pythonw():
    """pythonw.exe (ohne Konsole) neben dem aktuellen Interpreter."""
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return cand if os.path.exists(cand) else sys.executable


class VoiceRecorder:
    def __init__(self, model):
        self.model = model
        self.recording = False
        self.paused = False        # True = Auslöser (Maus/Hotkey) ignorieren
        self.auto_stop = AUTO_STOP # True = Aufnahme nach Stille selbst beenden
        self.frames = []
        self.stream = None
        self._last_voice = 0.0     # monotone Zeit der letzten Sprach-Erkennung
        self._speech_seen = False  # erst nach echtem Sprechen darf Auto-Stop greifen
        self._rec_start = 0.0      # monotoner Startzeitpunkt der Aufnahme
        self._last_level_push = 0.0  # Drossel fuer Overlay-Pegel (Live-Waveform)
        self.lock = threading.RLock()
        self.jobs = queue.Queue()
        self._pending_jobs = 0
        self._session = 0
        self._closed = False
        self._choosing_microphone = False
        self._mic_selection_thread = None
        self._dialog_cancel = threading.Event()
        self.tray = None
        self.overlay = None        # visuelles Overlay (in main() gesetzt); None = aus
        self._paste_target = None  # Fokus beim Aufnahme-Start (Paste-Ziel)
        threading.Thread(target=self._worker_loop, daemon=True).start()

    # --- Tray-Status ----------------------------------------------------------
    def _tray(self, color, title):
        if self.tray is not None:
            try:
                self.tray.icon = make_icon(color)
                self.tray.title = title
            except Exception:
                pass

    def _idle_status(self, mic_silent=False, notice=None):
        """Called under lock: an old result must never hide a new recording.
        ``notice``: kurzer Overlay-Hinweis (z. B. "Diktat verloren")."""
        if self.recording or self._closed:
            return
        if self.paused:
            self._tray(COLOR_PAUSE, "VoiceRecord - pausiert (Ausloeser aus)")
        elif self._choosing_microphone:
            self._tray(COLOR_BUSY, "VoiceRecord - bitte Mikrofon auswaehlen")
        elif self._pending_jobs:
            self._tray(COLOR_BUSY, "VoiceRecord - transkribiert ...")
        elif mic_silent:
            self._tray(COLOR_BUSY, "VoiceRecord - Mikro liefert kein Signal!")
        elif notice:
            self._tray(COLOR_READY, f"VoiceRecord - bereit ({notice})")
        else:
            self._tray(COLOR_READY, "VoiceRecord - bereit")
        if self.overlay is not None:
            try:
                if notice and not self.paused:
                    self.overlay.warn(notice)
                elif self._pending_jobs:
                    self.overlay.processing()
                elif mic_silent and not self.paused:
                    self.overlay.warn()
                else:
                    self.overlay.clear()
            except Exception:
                pass

    def close(self):
        """Release the microphone on quit; never paste queued text after quit."""
        with self.lock:
            if self._closed:
                return
            self._closed = True
            self._dialog_cancel.set()
            self._session += 1
            self.recording = False
            self._close_stream()
            self.frames = []
            self.jobs.put(None)

    # --- Audio sammeln (PortAudio-Thread) ------------------------------------
    def _audio_cb(self, indata, frames, time_info, status):
        if status:
            print(f"[Audio] {status}", file=sys.stderr)
        self.frames.append(indata.copy())
        # Live-Pegel fuer Auto-Stop (billig, nur numpy). Ueber der Schwelle =
        # Sprache -> Stille-Uhr zuruecksetzen und Auto-Stop scharf schalten.
        rms = float(np.sqrt(np.mean(np.square(indata))))
        if rms >= SILENCE_RMS:
            self._last_voice = time.monotonic()
            self._speech_seen = True
        # Live-Pegel ans Overlay (gedrosselt ~30x/s) -> Sprechwelle. Nur queue.put,
        # blockiert den PortAudio-Thread nicht.
        if self.overlay is not None:
            now = time.monotonic()
            if now - self._last_level_push >= 0.033:
                self._last_level_push = now
                try:
                    self.overlay.level(rms)
                except Exception:
                    pass

    # --- Toggle (Hotkey-/Maus-Thread, muss schnell sein) ---------------------
    def toggle(self):
        with self.lock:
            if self._closed or self._choosing_microphone:
                return
            print(f"[Trigger] {time.strftime('%H:%M:%S')} "
                  f"Aufnahme={self.recording} Pause={self.paused}")
            if self.paused:
                print("[Hotkey] Ignoriert: VoiceRecord ist pausiert.")
                return
            if not self.recording:
                if self._pending_jobs >= 2:
                    print("[Hotkey] Verarbeitung ausgelastet; bitte fertiges Transkript abwarten.")
                    self._idle_status(notice="Bitte warten")
                    return
                try:
                    self._start()
                except Exception as exc:
                    self.recording = False
                    if self.stream is not None:
                        try:
                            self.stream.close()
                        except Exception:
                            pass
                    self.stream = None
                    self.frames = []
                    self._tray(COLOR_BUSY, "VoiceRecord - Mikrofonfehler; F13 versucht erneut")
                    if self.overlay is not None:
                        try:
                            self.overlay.warn()
                        except Exception:
                            pass
                    print(f"[Audio] Aufnahme fehlgeschlagen: {exc}")
                    self._request_microphone_selection()
            else:
                self._stop()

    def _request_microphone_selection(self):
        """One explicit selection after recovery failed; never starts recording."""
        with self.lock:
            if self._closed or self.recording or self._choosing_microphone:
                return
            self._choosing_microphone = True
            self._mic_selection_thread = threading.Thread(
                target=self._select_microphone, daemon=True)
            self._mic_selection_thread.start()

    def _select_microphone(self):
        failed = True
        try:
            import microphone_dialog as dialog
            message = None
            while not self._dialog_cancel.is_set():
                with self.lock:
                    if self._closed:
                        return
                    try:
                        names = engine.available_input_devices(refresh=True)
                    except Exception as exc:
                        names = []
                        message = "Windows konnte die Mikrofone nicht auflisten. Bitte erneut suchen."
                        print(f"[Audio] Geraetesuche fehlgeschlagen: {type(exc).__name__}.")
                # No recorder lock while waiting for the user's decision.
                choice = dialog.choose_microphone(
                    S.get("input_device") or "Windows-Standard", names,
                    message=message, cancel_event=self._dialog_cancel)
                with self.lock:
                    if self._closed:
                        return
                    if choice is dialog.RETRY:
                        message = None
                        continue
                    if choice is None:
                        return
                    if choice not in names:
                        message = "Dieses Mikrofon ist nicht mehr in der Auswahl. Bitte erneut waehlen."
                        continue
                    try:
                        engine.resolve_input_device(choice)
                        S.save_input_device(choice)
                    except Exception as exc:
                        message = ("Das Mikrofon konnte nicht gespeichert werden. "
                                   "Bitte die Verbindung und Schreibrechte pruefen oder abbrechen.")
                        print(f"[Audio] Mikrofonauswahl fehlgeschlagen: {type(exc).__name__}.")
                        continue
                    failed = False
                    print("[Audio] Mikrofon gespeichert. Naechster Hotkey startet die Aufnahme.")
                    return
        except Exception as exc:
            print(f"[Audio] Mikrofonauswahl nicht verfuegbar: {type(exc).__name__}.")
        finally:
            with self.lock:
                self._choosing_microphone = False
                self._idle_status(mic_silent=failed)

    def _foreground_anchor(self):
        """(center_x, bottom_y) des aktiven Fensters fuer die Overlay-Platzierung
        'unten mittig im Fenster'. None, wenn kein brauchbares Fenster im Vordergrund
        (dann faellt _start auf die Mausposition zurueck)."""
        try:
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if (right - left) < 60 or (bottom - top) < 60:
                return None   # zu klein/degeneriert
            return ((left + right) // 2, bottom)
        except Exception:
            return None

    def _start(self):
        # Fokus JETZT merken — vor Tray/Overlay, die ihn stehlen koennen.
        # Paste geht nach der STT zurueck in genau dieses Feld.
        self._paste_target = C.capture_focus()
        self.frames = []
        now = time.monotonic()
        self._rec_start = now
        self._last_voice = now
        self._speech_seen = False
        self.stream = engine.open_input_stream(self._audio_cb)
        self.recording = True
        self._session += 1
        self._tray(COLOR_REC, "VoiceRecord - nimmt auf ...")
        if self.overlay is not None:
            try:
                anchor = self._foreground_anchor() if OVERLAY_POSITION == "window" else None
                if anchor is not None:
                    self.overlay.record(anchor[0], anchor[1], "window")   # unten mittig im Fenster
                else:
                    self.overlay.record(*win32api.GetCursorPos(), "cursor")  # Fallback: an der Maus
            except Exception:
                pass
        threading.Thread(target=self._silence_watch, args=(self._session,), daemon=True).start()
        print("\n● AUFNAHME LAEUFT - sprich. (Ausloeser erneut = Stopp)")

    def _silence_watch(self, session):
        """Beendet die Aufnahme selbst, wenn nach echtem Sprechen SILENCE_SECONDS
        Stille verstreichen. Maus/Hotkey bleibt manueller Override; bei manuellem
        Stopp sieht der Watcher recording=False und endet. Endet auch bei Pause."""
        while True:
            time.sleep(0.1)
            with self.lock:
                if not self.recording or session != self._session:
                    return
                now = time.monotonic()
                try:
                    lost_device = self.stream is None or not self.stream.active
                except Exception as exc:
                    # Pa_IsStreamActive can itself fail after USB/driver loss.
                    # The watcher must still close/reset this recording.
                    print(f"[Audio] Geraetestatus fehlgeschlagen: {type(exc).__name__}.")
                    lost_device = True
                duration_limit = now - self._rec_start >= 1800
                silence = (self.auto_stop and self._speech_seen
                           and now - self._rec_start >= MIN_RECORD_SECONDS
                           and now - self._last_voice >= SILENCE_SECONDS)
                if lost_device or duration_limit or silence:
                    reason = "Audiogeraet getrennt" if lost_device else (
                        "30-Minuten-Sicherheitsgrenze" if duration_limit else "Stille")
                    print(f"[Audio] Aufnahme beendet: {reason}.")
                    self._stop()
                    if lost_device:
                        self._request_microphone_selection()
                    return

    def _close_stream(self):
        stream, self.stream = self.stream, None
        if stream is None:
            return
        try:
            stream.stop()
        except Exception as exc:
            print(f"[Audio] Stopp nach Geraetefehler: {exc}")
        finally:
            try:
                stream.close()
            except Exception as exc:
                print(f"[Audio] Schliessen nach Geraetefehler: {exc}")

    def _stop(self):
        self.recording = False
        self._session += 1
        self._close_stream()
        if not self.frames:
            self._idle_status()
            print("  (nichts aufgenommen)")
            return
        audio = np.concatenate(self.frames, axis=0).flatten().astype(np.float32)
        self.frames = []
        secs = len(audio) / engine.SAMPLE_RATE
        if secs < 0.35:
            # Ultrakurzer Klick (versehentliches Doppel-Tippen) -> nichts Sinnvolles
            # aufgenommen. NICHT transkribieren und NICHT die "Mikro still"-Warnung
            # ausloesen (die wuerde faelschlich in Gelb haengen bleiben).
            self._idle_status()
            print(f"  (zu kurz: {secs:.2f}s - verworfen)")
            return
        print(f"■ Gestoppt ({secs:.1f}s). Transkribiere ...")
        # Erst einreihen, dann anzeigen: ein Overlay-Fehler darf kein Diktat kosten.
        self._pending_jobs += 1
        self.jobs.put(RecordingJob(audio, self._paste_target, time.perf_counter()))
        self._tray(COLOR_BUSY, "VoiceRecord - transkribiert ...")
        if self.overlay is not None:
            try:
                self.overlay.processing()   # gleiches Badge -> gelb "verarbeite"
            except Exception:
                pass

    # --- Review-Fenster als Subprozess starten -------------------------------
    def _review_command(self, path, target=None):
        """Kommando fuer den Review-Subprozess (genau EIN pywebview-Fenster
        pro Prozess -> stabil). In der gepackten .exe ruft sich die EXE selbst
        mit --review auf; im Dev-Modus startet pythonw das review_window.py."""
        args = ["--target", str(target[0]), str(target[1])] if target else []
        if getattr(sys, "frozen", False):
            return [sys.executable, "--review", path, *args]
        return [_pythonw(), REVIEW_SCRIPT, path, *args]

    def _open_review(self, text, target=None):
        path = None
        try:
            fd, path = tempfile.mkstemp(prefix="vr_", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            creationflags = 0x08000000  # CREATE_NO_WINDOW
            subprocess.Popen(
                self._review_command(path, target),
                cwd=_HERE, creationflags=creationflags, close_fds=True,
            )
        except Exception as e:
            print(f"  FEHLER beim Starten des Review-Fensters: {type(e).__name__}")
            # Kein Fenster -> niemand liest die Datei; Diktat nicht liegen lassen.
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

    # --- Worker: Transkription + Zwischenablage ------------------------------
    def _slow_hint(self, done):
        """Dauert die Transkription ungewoehnlich lange (z. B. GPU von einem
        anderen Programm belegt), sichtbar Bescheid geben statt still zu haengen."""
        if done.wait(SLOW_WARN_SECONDS):
            return
        with self.lock:
            if self._closed or self.recording or done.is_set():
                return
            print(f"[STT] Laeuft seit {SLOW_WARN_SECONDS}s - GPU ausgelastet? Text kommt verzoegert.")
            self._tray(COLOR_BUSY, "VoiceRecord - GPU ausgelastet, Text kommt verzögert")
            if self.overlay is not None:
                try:
                    self.overlay.warn("Text kommt verzögert")
                except Exception:
                    pass
        if done.wait(4.5):   # Warnung blendet nach 4 s aus -> wieder "verarbeite"
            return
        with self.lock:
            if not (self._closed or self.recording) and self.overlay is not None:
                try:
                    self.overlay.processing()
                except Exception:
                    pass

    def _transcribe_with_retry(self, audio):
        """Ein neuer Versuch aus dem Arbeitsspeicher; das Audio landet nie auf Platte."""
        try:
            return engine.transcribe_audio(self.model, audio)
        except Exception as exc:
            print(f"  FEHLER bei Transkription ({type(exc).__name__}: {exc}) - neuer Versuch ...")
        time.sleep(RETRY_DELAY_SECONDS)
        if self._closed:
            raise RuntimeError("VoiceRecord wird beendet")
        return engine.transcribe_audio(self.model, audio)

    def _worker_loop(self):
        while True:
            job = self.jobs.get()
            if job is None:
                self.jobs.task_done()
                return
            audio, target = job.audio, job.target
            mic_silent = False
            notice = None
            delivery_locked = False
            done = threading.Event()
            try:
                if self._closed:
                    continue
                secs = len(audio) / engine.SAMPLE_RATE
                t0 = time.perf_counter()
                threading.Thread(target=self._slow_hint, args=(done,), daemon=True).start()
                text, info = self._transcribe_with_retry(audio)
                done.set()
                el = time.perf_counter() - t0
                rtf = secs / el if el > 0 else 0.0
                # Quit and a newer recording cannot race the result delivery.
                # The expensive transcription remains outside this lock.
                self.lock.acquire()
                delivery_locked = True
                if self._closed:
                    continue
                # Klare Mess-Zeile fuer den Speed-Schritt (absolute Sekunden zaehlen).
                # Zeichenzahl mit ausgeben: zeigt, dass die Wartezeit an der STT-Dauer
                # haengt (laengeres Audio = laenger), NICHT am Einfuegen (Paste ist O(1)).
                print(f"[STT] {secs:.1f}s Audio -> {el:.2f}s Transkription "
                      f"({rtf:.1f}x Echtzeit | {len(text or '')} Zeichen | "
                      f"beam={engine.BEAM_SIZE} | batched={engine.USE_BATCHED})")
                if text:
                    if C.DANGEROUS.search(text) or any(ord(c) < 32 for c in text):
                        # Riskanter Befehl -> NICHT auto-einfuegen, Review-Fenster.
                        C.set_clipboard(text)   # liegt schon mal bereit
                        self._open_review(text, target)
                        print(f"[{rtf:.1f}x | RISKANTER BEFEHL erkannt -> Review-Fenster, "
                              f"nicht automatisch eingefuegt]\n")
                    else:
                        ok = C.set_clipboard(text)
                        tag = "in Zwischenablage" if ok else "Clipboard-FEHLER"
                        if ok and AUTO_PASTE and not self._choosing_microphone:
                            if self.overlay is not None and not self.recording:
                                try:
                                    self.overlay.clear()
                                except Exception:
                                    pass
                            time.sleep(PASTE_DELAY)
                            pasted = C.paste(target=target, expected_text=text,
                                             typed_after=job.stopped_at)
                            if not pasted:
                                notice = "Strg+V drücken"
                            suffix = "Einfuege-Tastenkombination gesendet" if pasted else "in Zwischenablage (Paste nicht sicher moeglich)"
                            print(f"[{tag} | {rtf:.1f}x Echtzeit | {suffix}]\n")
                        else:
                            print(f"[{tag} | {rtf:.1f}x Echtzeit]  ->  Strg+V\n")
                else:
                    # Kein Text: pruefen, ob ueberhaupt Signal ankam. Nahezu Null-RMS
                    # => falsches/stummes Aufnahmegeraet (z.B. Windows-Standard auf eine
                    # stille Capture-Karte umgesprungen). Nicht mehr lautlos scheitern.
                    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0
                    # Dead-Mic-Warnung NUR bei laenger Aufnahme (>= 1 s). Kurze, leise
                    # Schnipsel (z.B. schnelles Doppel-Tippen) sind KEIN totes Mikro und
                    # duerfen nicht faelschlich in Gelb haengen bleiben.
                    if rms < 0.0008 and secs >= 1.0:
                        mic_silent = True
                        print(f"  [!] MIKRO STILL (RMS {rms:.5f}): Es kam praktisch kein "
                              f"Audiosignal an. Wahrscheinlich falsches Aufnahmegeraet "
                              f"(Windows-Standard auf Capture-Karte umgesprungen?) oder "
                              f"Mikro stumm. -> settings.json 'input_device' pruefen.\n")
                    else:
                        print(f"  (kein Text erkannt, {secs:.1f}s)\n")
            except Exception as e:
                print(f"  FEHLER bei Transkription, Diktat verloren: {type(e).__name__}: {e}\n")
                notice = "Diktat verloren"
            finally:
                done.set()
                if delivery_locked:
                    self.lock.release()
                with self.lock:
                    self._pending_jobs -= 1
                    self._idle_status(mic_silent, notice=None if self._closed else notice)
                    self.jobs.task_done()


# --- Tastatur-Hotkey-Matcher -------------------------------------------------
# pynput.keyboard.GlobalHotKeys loest bei den Zusatz-Funktionstasten F13-F24
# NICHT aus: HotKey.parse("<f13>") liefert KeyCode(vk=124), gedrueckt kommt aber
# das Enum Key.f13 an, und Key.f13 != KeyCode(vk=124) -> kein Treffer. Genau diese
# Tasten sind aber ideal fuers Stream Deck (belegt keine App). Darum ein eigener,
# vk-basierter Matcher: er vergleicht ueber den virtuellen Tastencode und fasst
# linke/rechte Modifier zusammen -> funktioniert fuer <f13> UND <ctrl>+<alt>+<space>.
_MOD_NAMES = {
    keyboard.Key.ctrl_l: "ctrl", keyboard.Key.ctrl_r: "ctrl", keyboard.Key.ctrl: "ctrl",
    keyboard.Key.alt_l: "alt", keyboard.Key.alt_r: "alt", keyboard.Key.alt_gr: "alt",
    keyboard.Key.alt: "alt",
    keyboard.Key.shift_l: "shift", keyboard.Key.shift_r: "shift", keyboard.Key.shift: "shift",
    keyboard.Key.cmd_l: "cmd", keyboard.Key.cmd_r: "cmd", keyboard.Key.cmd: "cmd",
}


def _hotkey_token(key):
    """Vergleichbare Form einer Taste: Modifier generisch, sonst per vk (Fallback char)."""
    try:
        if key in _MOD_NAMES:
            return ("mod", _MOD_NAMES[key])
    except Exception:
        pass
    char = getattr(key, "char", None)
    if char:
        return ("char", char.casefold())
    vk = getattr(key, "vk", None)
    if vk is None:
        val = getattr(key, "value", None)
        vk = getattr(val, "vk", None)
    if vk is not None:
        return ("vk", vk)
    return ("char", getattr(key, "char", None))


class _HotkeyMatcher:
    """Feuert callback, sobald ALLE Tasten der Kombi gleichzeitig gedrueckt sind.
    Genau ein Treffer pro Druck (kein Doppel-Feuern bei Tasten-Wiederholung)."""

    def __init__(self, spec, callback):
        self.required = frozenset(_hotkey_token(k) for k in keyboard.HotKey.parse(spec))
        self._callback = callback
        self._down = set()

    def press(self, key):
        tok = _hotkey_token(key)
        if tok in self.required and tok not in self._down:
            self._down.add(tok)
            if self._down == self.required:
                self._callback()

    def release(self, key):
        self._down.discard(_hotkey_token(key))


# --- vkCode-basiertes Matching + Schlucken (Windows) -------------------------
# Die Hotkey-Taste soll nach dem Ausloesen NICHT noch an Cursor & Co. durchlaufen
# (sonst oeffnet z.B. F13 dort das Terminal / stiehlt den Fokus). pynput kann per
# win32_event_filter + suppress_event() eine Taste systemweit schlucken -- aber dann
# feuert on_press nicht mehr. Darum laeuft BEIDES (Matching + Schlucken) im Filter,
# ueber vkCodes. Geschluckt werden NUR die "toten" Tasten F13-F24 (die tippt keine
# App); normale Tasten (Space, Buchstaben, Modifier) werden NIE global geschluckt.
_MOD_VKS = {
    "ctrl":  frozenset({0x11, 0xA2, 0xA3}),  # VK_CONTROL, L-Ctrl, R-Ctrl
    "alt":   frozenset({0x12, 0xA4, 0xA5}),  # VK_MENU, L-Alt, R-Alt
    "shift": frozenset({0x10, 0xA0, 0xA1}),  # VK_SHIFT, L-Shift, R-Shift
    "cmd":   frozenset({0x5B, 0x5C}),        # L-Win, R-Win
}
_SUPPRESSABLE_VKS = frozenset(range(0x7C, 0x88))  # F13..F24 (124..135)
_WM_KEYDOWN = frozenset({0x0100, 0x0104})  # WM_KEYDOWN, WM_SYSKEYDOWN
_WM_KEYUP = frozenset({0x0101, 0x0105})    # WM_KEYUP, WM_SYSKEYUP
_LLKHF_INJECTED = 0x10                     # Taste kam per SendInput, nicht von der Tastatur


def _required_vk_groups(spec):
    """Je Taste der Kombi eine Menge akzeptierter vkCodes (Modifier: L/R/generisch).
    Leere Liste -> nicht rein vk-basiert matchbar (z.B. Buchstabe ohne vk)."""
    groups = []
    for k in keyboard.HotKey.parse(spec):
        kind, val = _hotkey_token(k)
        if kind == "mod":
            groups.append(_MOD_VKS[val])
        elif kind == "vk" and val is not None:
            groups.append(frozenset({val}))
        else:
            return []  # char o. Ae. -> Fallback ohne Schlucken
    return groups


def _make_fallback_listener(spec, callback):
    """Alter, Key-basierter Matcher OHNE Schlucken - fuer exotische Hotkeys
    (z.B. Buchstaben), die sich nicht sauber ueber vkCodes abbilden lassen."""
    try:
        matcher = _HotkeyMatcher(spec, callback)
    except Exception as e:
        print(f"[Hotkey] Ungueltiger Hotkey {spec!r} ({e}) -> Tastatur-Ausloeser aus.")
        return None
    if not matcher.required:
        print(f"[Hotkey] Leerer Hotkey {spec!r} -> Tastatur-Ausloeser aus.")
        return None
    print(f"[Hotkey] {spec!r}: Fallback-Modus (Taste wird NICHT systemweit geschluckt).")
    def dispatch():
        threading.Thread(target=callback, daemon=True).start()
    matcher._callback = dispatch

    def on_press(key):
        if _hotkey_token(key) not in matcher.required:
            C.note_user_key()
        matcher.press(key)
    return keyboard.Listener(on_press=on_press, on_release=matcher.release)


def make_hotkey_listener(spec, callback):
    """keyboard.Listener fuer den Hotkey. F13-F24 werden systemweit geschluckt, damit
    die Taste nach dem Ausloesen nicht noch an andere Apps (Cursor) durchlaeuft.
    None bei ungueltigem/leerem spec."""
    try:
        groups = _required_vk_groups(spec)
    except Exception as e:
        print(f"[Hotkey] Ungueltiger Hotkey {spec!r} ({e}) -> Tastatur-Ausloeser aus.")
        return None
    if not groups:
        return _make_fallback_listener(spec, callback)

    suppress_vks = frozenset().union(*groups) & _SUPPRESSABLE_VKS
    pressed = set()
    state = {"active": False}
    listener = None

    def _satisfied():
        return all(any(vk in pressed for vk in g) for g in groups)

    hotkey_vks = frozenset().union(*groups)

    def _win32_filter(msg, data):
        vk = data.vkCode
        if msg in _WM_KEYDOWN:
            # Echtes Tippen merken (nicht Ausloeser, nicht kuenstliche Tasten wie
            # Stream Deck oder unser eigenes Strg+V) -> spaetes Auto-Paste sperren.
            if vk not in hotkey_vks and not (getattr(data, "flags", 0) & _LLKHF_INJECTED):
                C.note_user_key()
            pressed.add(vk)
            if not state["active"] and _satisfied():
                state["active"] = True
                # Callback in eigenem Thread -> Hook bleibt schnell (sonst droht
                # Windows-Hook-Timeout); Toggle laeuft nie im Hook-Kontext.
                threading.Thread(target=callback, daemon=True).start()
        elif msg in _WM_KEYUP:
            pressed.discard(vk)
            if not _satisfied():
                state["active"] = False
        if vk in suppress_vks:
            listener.suppress_event()

    listener = keyboard.Listener(
        on_press=lambda k: None, on_release=lambda k: None,
        win32_event_filter=_win32_filter)
    if suppress_vks:
        print(f"[Hotkey] {spec!r}: aktiv, Taste wird systemweit geschluckt "
              f"(vk {sorted(suppress_vks)}).")
    else:
        print(f"[Hotkey] {spec!r}: aktiv (Kombi, kein systemweites Schlucken).")
    return listener


def main():
    print(f"[Start] {time.strftime('%Y-%m-%d %H:%M:%S')} PID={os.getpid()} "
          f"Version=2026-09-23 Audio-Recovery | {_HERE}")
    print("=" * 60)
    print(" VoiceRecord - Phase 4 (Review + Cleanup + Gefahren-Scan)")
    print("=" * 60)
    if not _is_first_instance():
        print("Es laeuft bereits eine VoiceRecord-Instanz -> diese wird beendet.")
        return
    try:
        model, device = engine.load_model()
    except Exception as exc:
        print(f"[Start] Sprachmodell nicht verfuegbar: {exc}")
        win32api.MessageBox(0, "VoiceRecord konnte das Sprachmodell nicht laden. "
                           "Details stehen in voicerecord.log.", "VoiceRecord", 0x10)
        return
    app = VoiceRecorder(model)
    # Visuelles Aufnahme-Overlay (auf jedem Monitor sichtbar). Fehlertolerant:
    # faellt tkinter/win32 weg, laeuft die App einfach ohne Overlay weiter.
    overlay = OVL.RecordingOverlay()
    if OVERLAY_POSITION != "off":
        overlay.start()
        app.overlay = overlay
    print(f"Bereit auf {device}.")
    trigger = f"Hotkey {HOTKEY}"
    if MOUSE_BUTTON:
        trigger = f"Maus-Button {MOUSE_BUTTON} ODER " + trigger
    print(f"Ausloeser: {trigger}\n")

    # Tastatur-Hotkey (eigener Thread). Eigener vk-basierter Matcher statt
    # pynput.GlobalHotKeys, weil Letzteres bei F13-F24 (Stream Deck) nicht ausloest.
    kb = make_hotkey_listener(HOTKEY, app.toggle)
    if kb:
        kb.start()
        kb.wait()

    # Maus-Seitentaste (eigener Thread)
    ms = None
    if MOUSE_BUTTON:
        target_btn = getattr(mouse.Button, MOUSE_BUTTON, None)

        def on_click(x, y, button, pressed):
            if pressed and button == target_btn:
                app.toggle()

        ms = mouse.Listener(on_click=on_click)
        ms.start()

    # Tray-Icon (Hauptthread; blockiert bis "Beenden")
    def on_quit(icon, item):
        print("Beende ...")
        app.close()
        icon.stop()

    def on_autostop(icon, item):
        app.auto_stop = not app.auto_stop
        print("Auto-Stop bei Stille: " + ("an" if app.auto_stop else "aus"))

    def on_pause(icon, item):
        with app.lock:
            app.paused = not app.paused
            if app.paused:
                if app.recording:
                    app._stop()
            app._idle_status()
            print("Pausiert: Ausloeser ignoriert." if app.paused else "Fortgesetzt: Ausloeser wieder aktiv.")

    tray = pystray.Icon(
        "voicerecord", make_icon(COLOR_READY), "VoiceRecord - bereit",
        menu=pystray.Menu(
            pystray.MenuItem(
                "Auto-Stop bei Stille", on_autostop,
                checked=lambda item: app.auto_stop),
            pystray.MenuItem(
                "Pausiert (Auslöser aus)", on_pause,
                checked=lambda item: app.paused),
            pystray.MenuItem("Beenden", on_quit),
        ),
    )
    app.tray = tray
    try:
        tray.run()
    finally:
        app.close()

    # Cleanup
    try:
        if kb:
            kb.stop()
        if ms:
            ms.stop()
        overlay.stop()
    except Exception:
        pass
    print("Beendet.")


if __name__ == "__main__":
    main()
