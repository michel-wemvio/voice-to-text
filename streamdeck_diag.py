r"""
Stream-Deck-Diagnose fuer VoiceRecord (Dev-Hilfe, nicht Teil des Produkts).

Zeigt live, WELCHE Taste ankommt, wenn du deinen Stream-Deck-Button drueckst,
und ob VoiceRecords produktiver Hotkey-Mechanismus darauf ausloest. Der Treffer-
Callback protokolliert nur und startet keine Aufnahme.

Bedienung:
  Doppelklick auf streamdeck_diag.bat
  (oder:  .\.venv\Scripts\python.exe streamdeck_diag.py)
  -> Fenster offen lassen, Stream-Deck-Button druecken, Ausgabe ansehen.
  -> Strg+C oder Fenster schliessen beendet.
"""
from pynput import keyboard
from voicerecord import HOTKEY, make_hotkey_listener


def _vk(key):
    """Virtuellen Tastencode robust auslesen (Key-Enum oder KeyCode)."""
    if getattr(key, "vk", None) is not None:
        return key.vk
    val = getattr(key, "value", None)
    return getattr(val, "vk", None)


def on_press(key):
    print(f"[TASTE ANGEKOMMEN]  {key!r:24}  vk={_vk(key)}", flush=True)


def hotkey_fired():
    print(f">>> TREFFER: VoiceRecords Listener fuer {HOTKEY!r} hat ausgeloest "
          "(Diagnose-Callback protokolliert nur; keine Aufnahme) <<<", flush=True)


def main():
    # Dieselbe Listener-Funktion und derselbe konfigurierte Hotkey wie in der App.
    hk = make_hotkey_listener(HOTKEY, hotkey_fired)
    if hk is not None:
        hk.start()

    print("=" * 66, flush=True)
    print(" Stream-Deck-Diagnose laeuft.", flush=True)
    print(f" Aktueller VoiceRecord-Hotkey: {HOTKEY!r}", flush=True)
    print(" Druecke JETZT deinen Stream-Deck-Button.", flush=True)
    print("", flush=True)
    print(" Erwartung:", flush=True)
    print("   [TASTE ANGEKOMMEN] ... vk=124   = F13 kommt beim Diagnose-Listener an", flush=True)
    print("   >>> TREFFER ...                  = produktiver VoiceRecord-Listener greift", flush=True)
    print("", flush=True)
    print(" Kommt GAR nichts   -> Stream Deck sendet nichts / pynput sieht es nicht.", flush=True)
    print(" Andere vk-Zahl     -> Stream Deck sendet eine andere Taste.", flush=True)
    print(" Hinweis: VoiceRecords F13-F24-Hotkey wird systemweit geschluckt, solange der Listener laeuft.", flush=True)
    if hk is None:
        print(" Der konfigurierte Hotkey ist ungueltig; es gibt keinen VoiceRecord-Treffer-Listener.", flush=True)
    print(" Strg+C beendet.", flush=True)
    print("=" * 66, flush=True)
    print("", flush=True)

    try:
        with keyboard.Listener(on_press=on_press) as listener:
            listener.join()
    except KeyboardInterrupt:
        print("\nDiagnose beendet.", flush=True)
    finally:
        if hk is not None:
            hk.stop()


if __name__ == "__main__":
    main()
