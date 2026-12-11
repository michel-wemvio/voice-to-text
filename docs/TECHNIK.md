# VoiceRecord — Technik-Handbuch


## Tech Stack

- Sprache: **Python 3.12** (Windows-only Tool, kein Web/Backend)
- STT-Engine: **faster-whisper** (CTranslate2) auf **CUDA 12 / cuDNN 9**, `language="de"`
- Audio: **sounddevice** (16 kHz mono float32)
- Hotkey/Maustaste: **pynput**
- Zwischenablage/Paste: **pywin32** (`win32clipboard`) + `SendInput` (VK_CONTROL+VK_V); Fokus wird beim Aufnahme-Start gesichert (`vrcommon.capture_focus` / `paste(target=…)`)
- Tray-Icon: **pystray** + **Pillow**
- Review-Fenster: **pywebview** (nutzt WebView2, auf Win11 vorinstalliert) mit HTML/CSS
- Packaging: **PyInstaller** (onedir, `--noconsole`)
- GPU: NVIDIA GTX 1070 Ti (Pascal) → **int8/int8_float16**, kein effizientes float16
- Keine Datenbank, kein Hosting (rein lokales Desktop-Tool)

## Wichtige Befehle

```powershell
# Dev-Start (mit Konsole)
.\.venv\Scripts\python.exe voicerecord.py

# Fensterlos starten (Alltag, ohne PowerShell-Fenster)
# -> Doppelklick auf start_voicerecord.vbs

# Phase-1-Engine-Test (aufnehmen -> ENTER -> Transkript + Timing in Konsole)
.\.venv\Scripts\python.exe record_test.py

# Als VoiceRecord.exe bauen (Ergebnis: dist\VoiceRecord\)
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm voicerecord.spec

# Abhängigkeiten
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# GPU-Pfad einmalig zusätzlich:
.\.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

Paste-Regression: `.\.venv\Scripts\python.exe -m unittest tests.test_paste`
Sonst: `record_test.py` und der echte Mic→Text-Round-Trip. Kein `npm test`.

## Wichtige Dateien

- `voicerecord.py` — Hauptprogramm (Tray, Hotkey/Maus, Worker-Thread, Review-Dispatch, Pause). Enthält Früh-Dispatch `--review` ganz oben (vor schweren Imports) + Single-Instance-Mutex.
- `record_test.py` — Engine: Modell-Load, CUDA-DLL-Fix (`_register_cuda_dll_dirs`), `transcribe_audio`, `TRANSCRIBE_OPTS`, Anti-Halluzination.
- `review_window.py` — Review-Fenster (pywebview), läuft als eigener Subprozess / via `EXE --review`.
- `vrcommon.py` — leichte Helfer: Gefahren-Regex, Cleanup, Clipboard, Paste (kein faster-whisper).
- `voicerecord.spec` — PyInstaller-Build (CUDA-DLLs, Assets, hiddenimports).
- `diag.py` — Diagnose-Skript.
- `requirements.txt` — Dependencies.
- `start_voicerecord.vbs` — fensterloser Start. Der Projektordner wird seit 2026-08-12
  aus dem Ort der Datei selbst bestimmt (vorher fest verdrahtet → schlug auf dem
  Zweitrechner still fehl).

## Wichtige Ordner

- `assets/` — `review.html`, `make_icon.py` (erzeugt `voicerecord.ico/png` vor dem EXE-Bau; nicht im Repo)
- `docs/` — `TECHNIK.md` (diese Datei)
- `dist/`, `build/` — PyInstaller-Output (generiert, nicht von Hand bearbeiten)

## Technische Fallen (nicht vergessen)

- **CUDA-DLLs** müssen vor dem `faster_whisper`-Import auffindbar sein
  (`_register_cuda_dll_dirs()`); im frozen-Modus liegen sie flach im `_internal`-Root.
- **pywebview:** genau **ein Fenster pro Prozess** (sonst Recursion-Logspam) → Subprozess/Self-Invoke.
- **Pascal-GPU (1070 Ti):** kein effizientes float16 → `int8`/`int8_float16`.
- Hotkey-Callback (pynput) darf **nie blockieren** → Aufnahme/STT auf Worker-Thread, Modell 1× beim Start laden.
