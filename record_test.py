"""
VoiceRecord - Phase 1: Walking Skeleton
========================================
Zweck: Beweisen, dass GPU + faster-whisper + Mikrofon zusammen funktionieren.

Ablauf:
  1. Skript starten
  2. Es nimmt vom Mikrofon auf
  3. ENTER druecken stoppt die Aufnahme
  4. Lokale Transkription (Deutsch) -> Text wird in der Konsole ausgegeben
     plus Timing (Real-Time-Factor), erkannte Sprache, gewaehltes Geraet.

Noch KEIN Hotkey, KEIN Tray, KEINE Zwischenablage, KEIN Auto-Paste.
Das kommt in Phase 2-4. Hier geht es nur um den Engine-/Mikro-/GPU-Nachweis.
"""

import os
import re
import sys
import time
import queue

import vrsettings as S   # settings.json (Load-once); leicht, kein faster_whisper

# Windows console code pages must not turn a successful recording into an error.
for _output in (sys.stdout, sys.stderr):
    if hasattr(_output, "reconfigure"):
        _output.reconfigure(errors="backslashreplace")


def _register_cuda_dll_dirs():
    """Macht die CUDA-DLLs aus den pip-Paketen (nvidia-*-cu12) auffindbar.

    Die Pakete legen cublas64_12.dll / cudnn*.dll unter
    site-packages/nvidia/<lib>/bin ab, aber dieser Ordner ist nicht im
    Windows-DLL-Suchpfad. Ohne diese Registrierung scheitert die GPU-
    Transkription mit 'cublas64_12.dll is not found or cannot be loaded'.
    Muss VOR dem Import von faster_whisper/ctranslate2 laufen.
    """
    if os.name != "nt":
        return

    def _add(d):
        if d and os.path.isdir(d):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")

    # Gepackte .exe: PyInstaller legt die CUDA-DLLs in den Bundle-Ordner
    # (sys._MEIPASS bzw. _internal). Dort liegen sie i.d.R. flach; zusaetzlich
    # die nvidia/<lib>/bin-Struktur abdecken, falls sie erhalten bleibt.
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        _add(base)                              # CUDA-DLLs liegen flach im Bundle
        _add(os.path.join(base, "ctranslate2"))  # ctranslate2.dll + cudnn64_9
        nvidia_root = os.path.join(base, "nvidia")
        if os.path.isdir(nvidia_root):
            for lib in os.listdir(nvidia_root):
                _add(os.path.join(nvidia_root, lib, "bin"))
        return

    # Dev-Modus: DLLs aus den pip-Paketen (nvidia-*-cu12) auffindbar machen.
    nvidia_root = os.path.join(os.path.dirname(__file__), ".venv", "Lib",
                               "site-packages", "nvidia")
    # Fallback: relativ zum laufenden Interpreter (falls anders gestartet)
    if not os.path.isdir(nvidia_root):
        nvidia_root = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    if not os.path.isdir(nvidia_root):
        return
    for lib in os.listdir(nvidia_root):
        _add(os.path.join(nvidia_root, lib, "bin"))


_register_cuda_dll_dirs()

import numpy as np

try:
    import sounddevice as sd
except Exception as e:
    print("FEHLER: 'sounddevice' nicht installiert. -> pip install -r requirements.txt")
    print(f"Details: {e}")
    sys.exit(1)

try:
    from faster_whisper import WhisperModel
except Exception as e:
    print("FEHLER: 'faster-whisper' nicht installiert. -> pip install -r requirements.txt")
    print(f"Details: {e}")
    sys.exit(1)


# --- Konfiguration (Phase 1 fest verdrahtet, spaeter in settings.json) -------
SAMPLE_RATE = 16000          # Whisper erwartet 16 kHz
CHANNELS = 1                 # Mono
MODEL_NAME = S.get("model_name")        # aus settings.json (Default large-v3)
MODEL_FALLBACK = S.get("model_fallback")  # falls MODEL_NAME nicht ladbar (VRAM/Download)
LANGUAGE = "de"              # Deutsch fest -> stabilisiert Code-Switching

# Vokabular-Bias: haeufige Coding-/Tool-Begriffe richtig schreiben lassen.
# Wichtigste Begriffe ans Ende (nur die letzten ~224 Tokens zaehlen).
INITIAL_PROMPT = (
    "Notiz auf Deutsch mit Fachbegriffen: Visual Studio Code, Repository, "
    "Commit, Branch, Merge-Konflikt, Pull Request, PowerShell, Terminal. "
    "Cursor, Claude Code, FounderOS, Git, git status, git push, git commit, "
    "npm run build, npm install. GPU, VRAM, CUDA, faster-whisper, large-v3, "
    "record_test.py, settings.json, Batched Inference Pipeline."
)


INPUT_DEVICE = S.get("input_device")   # Kompatibilitaet fuer Diagnose-Ausgaben


def refresh_audio_devices():
    """Refresh PortAudio only while this process has no open audio stream."""
    if sd._initialized:
        sd._terminate()
    sd._initialize()


def available_input_devices(refresh=False):
    """Names selectable without guessing an index or identically named endpoint.

    Windows exposes the same endpoints through several APIs. Prefer the complete
    shared WASAPI list; legacy names are often truncated and duplicated.
    """
    if refresh:
        refresh_audio_devices()
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    priority = {"Windows WASAPI": 0, "MME": 1, "Windows DirectSound": 2,
                "Windows WDM-KS": 3}
    inputs = [(priority.get(apis[d["hostapi"]]["name"], 2), d["name"])
              for d in devices if d.get("max_input_channels", 0) > 0]
    if not inputs:
        return []
    best_api = min(p for p, _ in inputs)
    names = [name for p, name in inputs if p == best_api]
    counts = {}
    for name in names:
        counts[name.casefold()] = counts.get(name.casefold(), 0) + 1
    return sorted((name for name in names if counts[name.casefold()] == 1),
                  key=str.casefold)


def resolve_input_device(name=None):
    """Resolve the configured microphone afresh; never silently change microphones.

    WASAPI shared mode is preferred over the legacy DirectSound backend. Device
    indices belong to the current PortAudio enumeration and must not be cached.
    """
    name = (name if name is not None else S.get("input_device")) or ""
    name = name.strip().lower()
    if not name:
        return None
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    exact = any(d.get("max_input_channels", 0) > 0
                and name == d["name"].lower() for d in devices)
    candidates = []
    priority = {"Windows WASAPI": 0, "MME": 1, "Windows DirectSound": 2,
                "Windows WDM-KS": 3}
    for i, d in enumerate(devices):
        matches = (name == d["name"].lower() if exact else name in d["name"].lower())
        if d.get("max_input_channels", 0) > 0 and matches:
            api = apis[d["hostapi"]]["name"]
            candidates.append((priority.get(api, 2), i, d["name"], api))
    if not candidates:
        raise RuntimeError(f"Konfiguriertes Mikrofon '{name}' nicht gefunden. "
                           "Geraet verbinden und F13 erneut druecken.")
    candidates.sort()
    best = [c for c in candidates if c[0] == candidates[0][0]]
    if len(best) != 1:
        raise RuntimeError(f"Mikrofonname '{name}' ist nicht eindeutig. "
                           "input_device in settings.local.json praezisieren.")
    _, index, device_name, api = best[0]
    print(f"[Audio] Eingangsgeraet: [{index}] '{device_name}' ({api}).")
    return index


def _ensure_com_for_thread():
    """WASAPI braucht COM im aufrufenden Thread. Jeder Hotkey-Druck laeuft in
    einem frischen Thread ohne COM -> der erste Stream-Start scheiterte immer
    (PaErrorCode -9999, belegt 14.10.2026). Mehrfachaufruf ist harmlos."""
    try:
        import pythoncom
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    except Exception:
        pass   # Thread hat bereits ein anderes COM-Modell -> so lassen


def open_input_stream(callback):
    """Open/start one input stream, with one recovery after a device/driver reset.

    Call only while no other stream in this process is active. sounddevice has
    no public refresh API; its paired PortAudio wrappers refresh the cached
    device list after a failed open. The live recorder serializes these calls.
    """
    _ensure_com_for_thread()
    for attempt in range(2):
        stream = None
        try:
            device = resolve_input_device()
            info = sd.query_devices(device, "input")
            api = sd.query_hostapis(info["hostapi"])["name"]
            extra = (sd.WasapiSettings(auto_convert=True)
                     if api == "Windows WASAPI" else None)
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                callback=callback, device=device, extra_settings=extra,
            )
            stream.start()
            return stream
        except Exception as exc:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
            if attempt:
                raise
            print(f"[Audio] Aufnahme konnte nicht starten ({type(exc).__name__}: {exc}); "
                  "erneuere Geraeteliste (1 Retry).")
            refresh_audio_devices()


def pick_compute_and_device():
    """Waehlt device/compute_type passend zur Hardware.

    Pascal-GPUs wie die GTX 1070 Ti unterstuetzen kein effizientes float16,
    daher 'int8' (von der Karte unterstuetzt) statt 'int8_float16'. Waehlt den
    besten verfuegbaren Typ dynamisch und faellt auf CPU/int8 zurueck.
    """
    try:
        import ctranslate2
        cuda_count = ctranslate2.get_cuda_device_count()
    except Exception:
        cuda_count = 0

    if cuda_count > 0:
        try:
            supported = ctranslate2.get_supported_compute_types("cuda")
        except Exception as exc:
            print(f"[Engine] CUDA nicht nutzbar ({type(exc).__name__}); nutze CPU.")
            return "cpu", "int8"
        # Reihenfolge nach Wunsch; erster unterstuetzter Typ gewinnt.
        for ct in ("int8_float16", "int8", "int8_float32", "float16", "float32"):
            if ct in supported:
                return "cuda", ct
        return "cuda", "int8"
    return "cpu", "int8"


def load_model():
    device, compute_type = pick_compute_and_device()
    t0 = time.perf_counter()
    backends = [(device, compute_type)]
    if device != "cpu":
        backends.append(("cpu", "int8"))
    failure = None
    for backend, compute in backends:
        for name in dict.fromkeys((MODEL_NAME, MODEL_FALLBACK)):
            print(f"[Engine] Lade '{name}' auf {backend} ({compute}) ...")
            try:
                # Nur lokal laden: kein Abgleich mit huggingface.co bei jedem Start.
                model = WhisperModel(name, device=backend, compute_type=compute,
                                     local_files_only=True)
                print(f"[Engine] Modell geladen in {time.perf_counter() - t0:.1f}s.")
                return model, backend
            except Exception as exc:
                failure = exc
                print(f"[Engine] '{name}' auf {backend} nicht ladbar: {type(exc).__name__}.")
    raise RuntimeError("Kein lokales Sprachmodell konnte geladen werden.") from failure


def record_until_enter():
    """Nimmt vom Standard-Mikrofon auf, bis der Nutzer ENTER drueckt."""
    frames = queue.Queue()

    def callback(indata, frames_count, time_info, status):
        if status:
            print(f"      [Audio-Status] {status}", file=sys.stderr)
        frames.put(indata.copy())

    dev_name = sd.query_devices(kind="input")["name"]
    print(f"[2/4] Mikrofon: {dev_name}")
    print("      >>> AUFNAHME LAEUFT - sprich jetzt. ENTER stoppt. <<<")

    chunks = []
    t0 = time.perf_counter()
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS,
                        dtype="float32", callback=callback):
        input()  # blockiert bis ENTER
    duration = time.perf_counter() - t0

    # Restliche Frames aus der Queue ziehen
    while not frames.empty():
        chunks.append(frames.get())

    if not chunks:
        print("      Keine Audiodaten erfasst (Mikro stumm/falsches Geraet?).")
        return None, 0.0

    audio = np.concatenate(chunks, axis=0).flatten().astype(np.float32)
    print(f"      Aufnahme: {duration:.1f}s ({len(audio)} Samples).")
    return audio, duration


# --- Performance / Geschwindigkeit -------------------------------------------
# beam_size: 1 (greedy) ist deutlich schneller als 5 und bei sauberem Diktat
# meist gleichwertig. Auf 5 zuruecksetzen, falls die Genauigkeit spuerbar leidet.
# Aus settings.json (Default 1).
BEAM_SIZE = S.get("beam_size")

# Batched-Pipeline (faster-whisper): buendelt die VAD-Segmente und decodiert sie
# gebuendelt -> auf der GPU oft 2-4x schneller bei GLEICHER Genauigkeit (nutzt
# dasselbe large-v3-Modell). EXPERIMENTELL: erst auf der echten GPU gegen den
# Normalpfad messen (Log-Zeile [STT]), dann hier dauerhaft auf True stellen.
USE_BATCHED = False
BATCH_SIZE = 8            # Anzahl gebuendelter Segmente; 8 ist fuer 8GB-VRAM sicher


# --- Transkriptions-Optionen (auf Genauigkeit + Anti-Halluzination getrimmt) --
# Whisper "erfindet" bei kurzen/leisen/stillen Clips gern Saetze aus seinen
# YouTube-Untertitel-Trainingsdaten ("Ich hoffe, dass wir uns wiedersehen, bis
# zum naechsten Mal", "Untertitel ...", englische Phantomsaetze). Diese Optionen
# unterdruecken das:
#   condition_on_previous_text=False -> jede Aufnahme unabhaengig, kein
#       Mitschleppen frueherer (evtl. falscher) Saetze.
#   vad_parameters -> echte Stille zuverlaessiger wegschneiden.
#   no_speech_/log_prob_threshold -> still erkannte Segmente verwerfen.
TRANSCRIBE_OPTS = dict(
    language=LANGUAGE,
    initial_prompt=INITIAL_PROMPT,
    beam_size=BEAM_SIZE,
    vad_filter=True,
    vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
    condition_on_previous_text=False,
    temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    compression_ratio_threshold=2.4,
    log_prob_threshold=-1.0,
    no_speech_threshold=0.6,
)

# Optionen fuer die Batched-Pipeline: gleiche Genauigkeits-/Anti-Halluzinations-
# Schwellen, aber OHNE vad_filter/condition_on_previous_text -- die Batched-
# Pipeline macht ihr VAD-Chunking selbst und decodiert jedes Segment unabhaengig.
BATCHED_OPTS = dict(
    language=LANGUAGE,
    initial_prompt=INITIAL_PROMPT,
    beam_size=BEAM_SIZE,
    vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
    temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
    compression_ratio_threshold=2.4,
    log_prob_threshold=-1.0,
    no_speech_threshold=0.6,
)

# Die Batched-Pipeline wird einmalig lazy ueber dem geladenen Modell aufgebaut.
_BATCHED_PIPELINE = None


def _get_batched(model):
    """Baut die BatchedInferencePipeline einmalig ueber dem Modell auf (lazy)."""
    global _BATCHED_PIPELINE
    if _BATCHED_PIPELINE is None:
        from faster_whisper import BatchedInferencePipeline
        _BATCHED_PIPELINE = BatchedInferencePipeline(model=model)
    return _BATCHED_PIPELINE

# Bekannte Halluzinationen aus Untertitel-Trainingsdaten. Nur wenn die GESAMTE
# (kurze) Ausgabe NICHTS ausser einer dieser Phrasen ist, war es mit hoher
# Wahrscheinlichkeit Stille -> verwerfen statt einfuegen. Bewusst konservativ,
# damit echte Saetze nie faelschlich geloescht werden.
_HALLUCINATION_ONLY = {
    "untertitel",
    "untertitelung des zdf, 2020",
    "untertitelung des zdf für funk, 2017",
    "vielen dank.",
    "vielen dank!",
    "bis zum nächsten mal.",
    "ich hoffe, dass wir uns wiedersehen, bis zum nächsten mal.",
    "tschüss.",
    "amara.org",
    "untertitel der amara.org-community",
}


def _looks_like_hallucination(text):
    t = text.strip().lower()
    return (not t) or (t in _HALLUCINATION_ONLY)


# --- Woerterbuch / Replacement-Rules (vocab.txt) -----------------------------
# Korrigiert nach der Transkription systematisch falsch erkannte Fachbegriffe
# (z.B. "Fahrraum" -> "VRAM"). Format pro Zeile:  falsch = richtig
# Vom Nutzer editierbar; Aenderungen wirken sofort (mtime-Reload, kein Neustart).
VOCAB_FILE = "vocab.txt"
_vocab_cache = {"mtime": None, "rules": []}
# Wortgrenzen, die auch deutsche Umlaute als "Wort" zaehlen, damit z.B. "GPU"
# nicht mitten in einem groesseren Wort ersetzt wird.
_VOCAB_BL = r"(?<![0-9A-Za-zÄÖÜäöüß])"
_VOCAB_BR = r"(?![0-9A-Za-zÄÖÜäöüß])"


def _vocab_path():
    base = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, VOCAB_FILE)
    if os.path.isfile(p):
        return p
    # Gepackte .exe: mitgelieferte Default-Liste im Bundle als Fallback.
    if getattr(sys, "frozen", False):
        mp = os.path.join(getattr(sys, "_MEIPASS", base), VOCAB_FILE)
        if os.path.isfile(mp):
            return mp
    return None


def _load_vocab():
    """Liest vocab.txt (gecached, reload bei Aenderung) -> Liste (regex, ersatz)."""
    path = _vocab_path()
    if not path:
        _vocab_cache["mtime"] = None
        _vocab_cache["rules"] = []
        return _vocab_cache["rules"]
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return _vocab_cache["rules"]
    if mtime == _vocab_cache["mtime"]:
        return _vocab_cache["rules"]

    rules = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                falsch, richtig = line.split("=", 1)
                falsch, richtig = falsch.strip(), richtig.strip()
                if not falsch:
                    continue
                pat = re.compile(_VOCAB_BL + re.escape(falsch) + _VOCAB_BR,
                                 re.IGNORECASE)
                rules.append((pat, richtig))
    except OSError:
        return _vocab_cache["rules"]

    # Laengere Muster zuerst -> Phrasen vor Einzelwoertern ersetzen.
    rules.sort(key=lambda r: -len(r[0].pattern))
    _vocab_cache["mtime"] = mtime
    _vocab_cache["rules"] = rules
    return rules


def apply_vocab(text):
    """Wendet die Replacement-Rules aus vocab.txt an (leerer Text -> unveraendert)."""
    if not text:
        return text
    for pat, repl in _load_vocab():
        # lambda statt String-Ersatz: vermeidet Sonderbedeutung von \\ und \1.
        text = pat.sub(lambda m: repl, text)
    return text


def transcribe_audio(model, audio, opts=None, batched=None):
    """Transkribiert float32-Audio (16kHz mono) -> (text, info).

    Verwendet die robusten TRANSCRIBE_OPTS und verwirft Segmente, die sehr
    wahrscheinlich Stille sind, sowie reine Untertitel-Halluzinationen.
    Eine Stelle fuer alle Aufrufer (record_test + voicerecord).

    opts/batched sind optional -> erlauben dem Speed-Test, Konfigurationen
    explizit zu vergleichen. Ohne Argumente gilt die Modul-Konfiguration.
    """
    if batched is None:
        batched = USE_BATCHED
    if batched:
        segments, info = _get_batched(model).transcribe(
            audio, batch_size=BATCH_SIZE, **(opts or BATCHED_OPTS))
    else:
        segments, info = model.transcribe(audio, **(opts or TRANSCRIBE_OPTS))
    parts = []
    for s in segments:
        nsp = getattr(s, "no_speech_prob", 0.0)
        lp = getattr(s, "avg_logprob", 0.0)
        # Hohe Stille-Wahrscheinlichkeit UND niedrige Confidence -> Halluzination.
        if nsp > 0.85 and lp < -0.4:
            continue
        if s.text.strip():
            parts.append(s.text.strip())
    text = " ".join(parts).strip()
    if _looks_like_hallucination(text):
        return "", info
    text = apply_vocab(text)   # Fachbegriffe korrigieren (vor Gefahren-Scan!)
    return text, info


def transcribe(model, audio):
    print("[3/4] Transkribiere ...")
    t0 = time.perf_counter()
    text, info = transcribe_audio(model, audio)
    elapsed = time.perf_counter() - t0
    return text, elapsed, info


def main():
    print("=" * 60)
    print(" VoiceRecord - Phase 1 (Walking Skeleton)")
    print("=" * 60)

    model, device = load_model()
    audio, audio_dur = record_until_enter()
    if audio is None or len(audio) == 0:
        sys.exit(1)

    text, t_elapsed, info = transcribe(model, audio)
    rtf = (audio_dur / t_elapsed) if t_elapsed > 0 else 0.0

    print("[4/4] Fertig.\n")
    print("-" * 60)
    print("ERKANNTER TEXT:")
    print(text if text else "(leer - nichts erkannt)")
    print("-" * 60)
    print(f"Sprache erkannt : {info.language} (p={info.language_probability:.2f})")
    print(f"Audio-Dauer     : {audio_dur:.1f}s")
    print(f"Transkription   : {t_elapsed:.1f}s")
    print(f"Geschwindigkeit : {rtf:.1f}x Echtzeit  (Geraet: {device})")
    print("-" * 60)


if __name__ == "__main__":
    main()
