"""
VoiceRecord - Einstellungen (settings.json)
============================================
Leichtes Modul (nur Standardbibliothek). Wird von voicerecord.py und record_test.py
importiert, importiert selbst NICHTS Schweres (kein faster_whisper) -> kein
Zirkelimport, fruehe Nutzung sicher.

settings.json wird zuerst NEBEN der EXE/dem Skript gesucht (editierbar), sonst
greift die gebuendelte Default-Datei (frozen: sys._MEIPASS). Fehlt/kaputt ->
sichere Standardwerte; das Tool bricht davon NIE.

Zusaetzlich wird - falls vorhanden - settings.local.json neben der EXE/dem Skript
gelesen und ueber die normalen Werte gelegt (geraetespezifische Override-Datei,
nicht im Git). So laesst sich ein zweiter Rechner mit anderem Mikrofon/Hotkey
einstellen, ohne die versionierte settings.json zu veraendern. Fehlt die Datei,
verhaelt sich alles exakt wie vorher.

Load-once: Werte werden einmal beim Start gelesen. Aenderungen an settings.json
wirken erst nach einem Neustart von VoiceRecord.

Sicherheit: KEIN Schluessel darf den Gefahren-Scan schwaechen oder Auto-Enter/
Auto-Ausfuehren ermoeglichen. auto_paste betrifft nur HARMLOSEN Text; riskante
Befehle gehen unabhaengig davon immer ins Review-Fenster.
"""

import os
import sys
import json
import math
import tempfile

SETTINGS_FILE = "settings.json"
LOCAL_SETTINGS_FILE = "settings.local.json"   # geraetespezifisch, nicht im Git

# Single Source of Truth: alle erlaubten Schluessel + sichere Defaults.
# Die Typen hier bestimmen zugleich die Validierung (siehe _coerce).
DEFAULTS = {
    "hotkey": "<f13>",
    "mouse_button": None,
    "input_device": "",          # Name-Teilstring des Mikrofons; "" = Windows-Standard
    "auto_paste": True,
    "auto_stop": False,
    "silence_seconds": 2.5,
    "silence_rms": 0.015,
    "min_record_seconds": 0.6,
    "model_name": "large-v3",
    "model_fallback": "large-v3-turbo",
    "beam_size": 1,
    "overlay_position": "window", # Aufnahme-Waveform: "window"|"cursor"|"off"
}

_INVALID = object()   # Sentinel: Wert hat falschen Typ -> Default nehmen
_cache = None         # geladenes Dict (Load-once)

# Fachlich begrenzte Werte: Sekunden, normalisierter RMS-Pegel, Whisper-Beam.
_NUMERIC_LIMITS = {
    "silence_seconds": (0.1, 30.0),
    "silence_rms": (0.0001, 1.0),
    "min_record_seconds": (0.1, 600.0),
    "beam_size": (1, 10),
}

_NAMED_HOTKEYS = frozenset({
    "alt", "alt_gr", "alt_l", "alt_r", "backspace", "caps_lock", "cmd",
    "cmd_l", "cmd_r", "ctrl", "ctrl_l", "ctrl_r", "delete", "down",
    "end", "enter", "esc", "home", "insert", "left", "menu", "num_lock",
    "page_down", "page_up", "pause", "print_screen", "right", "scroll_lock",
    "shift", "shift_l", "shift_r", "space", "tab", "up",
    *(f"f{number}" for number in range(1, 25)),
})


def _base_dir():
    """Ordner neben der EXE (frozen) bzw. neben diesem Skript."""
    return (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))


def _settings_path():
    """Pfad zur settings.json: erst neben EXE/Skript (editierbar), sonst Bundle."""
    base = _base_dir()
    p = os.path.join(base, SETTINGS_FILE)
    if os.path.isfile(p):
        return p
    if getattr(sys, "frozen", False):
        mp = os.path.join(getattr(sys, "_MEIPASS", base), SETTINGS_FILE)
        if os.path.isfile(mp):
            return mp
    return None


def _local_settings_path():
    """Pfad zur optionalen settings.local.json (nur neben EXE/Skript, nie im Bundle).

    Geraete-Override: Werte hieraus gewinnen ueber settings.json. Gedacht fuer einen
    Zweitrechner mit anderem Mikrofon/Hotkey - die versionierte settings.json bleibt
    dabei unangetastet. Datei fehlt -> None -> Verhalten wie ohne diese Funktion.
    """
    p = os.path.join(_base_dir(), LOCAL_SETTINGS_FILE)
    return p if os.path.isfile(p) else None


def _coerce(key, value):
    """Prueft value gegen den Typ des Defaults. Falscher Typ -> _INVALID."""
    default = DEFAULTS[key]

    # Sonderfall Maustaste: None ("aus") oder "x1"/"x2".
    if key == "mouse_button":
        if value is None or (isinstance(value, str) and value in ("x1", "x2")):
            return value
        return _INVALID

    # Sonderfall Mikrofon: Name-Teilstring; None/"" = Windows-Standardgeraet.
    if key == "input_device":
        if value is None:
            return ""
        return value if isinstance(value, str) else _INVALID

    if key in ("model_name", "model_fallback"):
        return value.strip() if isinstance(value, str) and value.strip() else _INVALID

    if key == "hotkey":
        if not isinstance(value, str):
            return _INVALID
        spec = value.strip()
        if not spec:
            return _INVALID
        tokens = spec.split("+")
        if any(not token for token in tokens):
            return _INVALID
        normalized = []
        seen = set()
        for token in tokens:
            if token.startswith("<") and token.endswith(">"):
                name = token[1:-1].lower()
                if name not in _NAMED_HOTKEYS:
                    return _INVALID
                token = f"<{name}>"
            elif len(token) != 1 or not token.isprintable() or token in "<>":
                return _INVALID
            if token not in seen:
                normalized.append(token)
                seen.add(token)
        return "+".join(normalized)

    # Sonderfall Overlay-Position: genau einer von drei Werten.
    if key == "overlay_position":
        return value if value in ("window", "cursor", "off") else _INVALID

    # bool ZUERST (bool ist in Python Subklasse von int).
    if isinstance(default, bool):
        return value if isinstance(value, bool) else _INVALID
    if isinstance(default, int):
        if isinstance(value, bool):
            return _INVALID
        if not isinstance(value, int):
            return _INVALID
        number = value
    elif isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _INVALID
        try:
            number = float(value)
        except OverflowError:
            return _INVALID
    else:
        number = None

    if key in _NUMERIC_LIMITS:
        if number is None:
            return _INVALID
        lower, upper = _NUMERIC_LIMITS[key]
        if not lower <= number <= upper or not math.isfinite(number):
            return _INVALID
        return number if isinstance(default, int) else float(number)
    if isinstance(default, float):
        if number is not None and math.isfinite(number):
            return float(number)
        return _INVALID
    if isinstance(default, str):
        return value if isinstance(value, str) else _INVALID
    return _INVALID


def _merge_file(result, path):
    """Mergt die gueltigen Werte aus einer JSON-Datei in result. Nie Exception nach aussen."""
    name = os.path.basename(path)
    raw = None
    try:
        with open(path, encoding="utf-8-sig") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        print(f"[settings] Konnte {name} nicht lesen ({e}). "
              f"Nutze bisherige Werte.")
        return
    if not isinstance(raw, dict):
        print(f"[settings] {name} enthaelt kein JSON-Objekt. "
              f"Nutze bisherige Werte.")
        return
    for key, value in raw.items():
        if key.startswith("_"):
            continue  # Kommentar-/Hinweis-Key
        if key not in DEFAULTS:
            print(f"[settings] Unbekannter Schluessel '{key}' in {name} ignoriert.")
            continue
        coerced = _coerce(key, value)
        if coerced is _INVALID:
            print(f"[settings] Wert fuer '{key}' in {name} ungueltig ({value!r}). "
                  f"Nutze {result[key]!r}.")
            continue
        result[key] = coerced


def load_settings(force=False):
    """Liest settings.json (+ optional settings.local.json) einmal, gemergt ueber
    DEFAULTS. Reihenfolge: DEFAULTS < settings.json < settings.local.json.
    Nie Exception nach aussen."""
    global _cache
    if _cache is not None and not force:
        return _cache

    result = dict(DEFAULTS)
    local = _local_settings_path()
    for path in (_settings_path(), local):
        if path:
            _merge_file(result, path)
    if local:
        print(f"[settings] Geraete-Override aktiv: {LOCAL_SETTINGS_FILE}")

    _cache = result
    return result


def _reject_json_constant(value):
    raise ValueError(f"Ungueltige JSON-Konstante: {value}")


def save_input_device(name: str) -> None:
    """Speichert den Mikrofon-Namen in settings.local.json ohne andere Felder zu aendern.

    Der Schreibvorgang ersetzt die Datei atomar. Eine vorhandene, nicht lesbare oder
    ungueltige Datei bleibt unangetastet; Schreibfehler werden an den Aufrufer gegeben.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Der Mikrofonname muss ein nichtleerer Text sein.")
    device_name = name.strip()

    path = os.path.join(_base_dir(), LOCAL_SETTINGS_FILE)
    settings = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            settings = json.load(f, parse_constant=_reject_json_constant)
        if not isinstance(settings, dict):
            raise ValueError(f"{LOCAL_SETTINGS_FILE} enthaelt kein JSON-Objekt.")

    settings["input_device"] = device_name
    directory = os.path.dirname(path)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", dir=directory,
                prefix=f".{LOCAL_SETTINGS_FILE}.", suffix=".tmp", delete=False) as f:
            temp_path = f.name
            json.dump(settings, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
        os.replace(temp_path, path)
        temp_path = None
    except Exception:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise

    if _cache is not None:
        _cache["input_device"] = device_name


def get(key, default=None):
    """Wert aus den (einmal geladenen) Settings; faellt auf DEFAULTS zurueck."""
    settings = load_settings()
    if key in settings:
        return settings[key]
    return DEFAULTS.get(key, default)


if __name__ == "__main__":
    # Kleiner Selbsttest: zeigt Pfad + geladene Werte.
    print("settings.json-Pfad:", _settings_path())
    print("settings.local.json-Pfad:", _local_settings_path())
    for k, v in load_settings().items():
        print(f"  {k} = {v!r}")
