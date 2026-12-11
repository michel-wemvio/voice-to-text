# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller-Spec fuer VoiceRecord -> dist/VoiceRecord/VoiceRecord.exe (onedir).

Bauen:   .venv\\Scripts\\python.exe -m PyInstaller --noconfirm voicerecord.spec

Onedir (nicht onefile), weil:
  - die CUDA-DLLs gross sind (onefile entpackt sie bei jedem Start neu -> langsam)
  - das Modell ohnehin separat im HF-Cache landet (1. Start laedt large-v3)

Im Task-Manager erscheint der Prozess danach als "VoiceRecord.exe".
"""

import os
import glob
from PyInstaller.utils.hooks import (
    collect_all, collect_dynamic_libs, collect_data_files, collect_submodules,
)

SP = os.path.join(SPECPATH, ".venv", "Lib", "site-packages")

binaries = []
datas = []
hiddenimports = []

# --- App-Assets (review.html, voicerecord.ico/png) ---------------------------
datas += [(os.path.join(SPECPATH, "assets"), "assets")]

# --- Woerterbuch / Replacement-Rules (Default-Liste mitliefern) --------------
# record_test._vocab_path() liest zuerst vocab.txt NEBEN der .exe (editierbar),
# faellt sonst auf diese gebuendelte Default-Liste (_MEIPASS) zurueck.
if os.path.isfile(os.path.join(SPECPATH, "vocab.txt")):
    datas += [(os.path.join(SPECPATH, "vocab.txt"), ".")]

# --- Einstellungen (Default settings.json mitliefern) ------------------------
# vrsettings._settings_path() liest zuerst settings.json NEBEN der .exe
# (editierbar), sonst diese gebuendelte Default-Datei (_MEIPASS).
if os.path.isfile(os.path.join(SPECPATH, "settings.json")):
    datas += [(os.path.join(SPECPATH, "settings.json"), ".")]

# --- CUDA-DLLs flach in den Bundle-Root (cublas, cudnn, nvrtc) ----------------
# record_test._register_cuda_dll_dirs() ruft im frozen-Modus add_dll_directory()
# auf den Bundle-Root -> hier muessen die DLLs flach liegen.
for sub in ("cublas", "cudnn", "cuda_nvrtc"):
    for dll in glob.glob(os.path.join(SP, "nvidia", sub, "bin", "*.dll")):
        binaries.append((dll, "."))

# --- ctranslate2 (Engine; _ext.pyd + ctranslate2.dll + cudnn64_9 + iomp) ------
ct_d, ct_b, ct_h = collect_all("ctranslate2")
datas += ct_d; binaries += ct_b; hiddenimports += ct_h
# zusaetzlich die ctranslate2-eigenen DLLs flach in den Root (Suchpfad-Sicherheit)
for dll in glob.glob(os.path.join(SP, "ctranslate2", "*.dll")):
    binaries.append((dll, "."))

# --- faster-whisper (silero_vad_v6.onnx u. a.) -------------------------------
fw_d, fw_b, fw_h = collect_all("faster_whisper")
datas += fw_d; binaries += fw_b; hiddenimports += fw_h

# --- onnxruntime (VAD-Backend) -----------------------------------------------
ort_d, ort_b, ort_h = collect_all("onnxruntime")
datas += ort_d; binaries += ort_b; hiddenimports += ort_h

# --- PyAV (Audio-Codec-DLLs, von faster-whisper importiert) ------------------
av_d, av_b, av_h = collect_all("av")
datas += av_d; binaries += av_b; hiddenimports += av_h

# --- sounddevice / PortAudio -------------------------------------------------
datas += collect_data_files("sounddevice")
for dll in glob.glob(os.path.join(SP, "_sounddevice_data",
                                   "portaudio-binaries", "*.dll")):
    binaries.append((dll, os.path.join("_sounddevice_data", "portaudio-binaries")))

# --- pywebview + pythonnet (Review-Fenster via WebView2) ----------------------
# pywebview bringt einen eigenen Hook mit (webview/__pyinstaller); pythonnet
# ebenso. collect_all + ein paar hiddenimports als Sicherheitsnetz.
for pkg in ("webview", "pythonnet", "clr_loader"):
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hiddenimports += h
    except Exception:
        pass
hiddenimports += ["clr"]

# --- Tray / Hotkey / Clipboard Backends --------------------------------------
hiddenimports += ["pystray._win32"]
hiddenimports += collect_submodules("pynput")
hiddenimports += [
    "win32clipboard", "win32event", "win32api", "winerror",
    "win32gui", "win32con",
]

# --- eigene Module (review_window wird lazy importiert -> explizit listen) ----
hiddenimports += ["review_window", "record_test", "vrcommon", "vrsettings"]

a = Analysis(
    ["voicerecord.py"],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # tkinter wird fuers Aufnahme-Overlay (overlay.py) gebraucht -> NICHT ausschliessen.
    excludes=["matplotlib", "pytest", "PySide6", "PyQt5", "PyQt6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VoiceRecord",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,            # --noconsole: keine Konsole, laeuft im Tray
    icon=os.path.join(SPECPATH, "assets", "voicerecord.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="VoiceRecord",
)
