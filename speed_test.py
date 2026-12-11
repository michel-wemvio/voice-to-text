"""
VoiceRecord - Speed-Test (Geschwindigkeits-Vergleich)
=====================================================
Einfach 'speed_test.bat' doppelklicken. Dieses Skript:
  1. laedt das Modell einmal,
  2. du sprichst EINMAL (~10-15 s), ENTER stoppt die Aufnahme,
  3. es transkribiert DIESELBE Aufnahme mit 3 Einstellungen und zeigt
     Zeit + erkannten Text nebeneinander.

So siehst du auf einen Blick, was schneller ist UND ob die Genauigkeit leidet.
Aendert NICHTS an der eigentlichen App - reiner Vergleich.
"""

import time
import record_test as engine


def _run(model, audio, opts, batched):
    t0 = time.perf_counter()
    text, _info = engine.transcribe_audio(model, audio, opts=opts, batched=batched)
    return time.perf_counter() - t0, text


def main():
    print("=" * 64)
    print(" VoiceRecord - Speed-Test")
    print("=" * 64)

    model, device = engine.load_model()

    print("\n>>> Gleich sprechen. ENTER stoppt die Aufnahme. <<<")
    audio, _dur = engine.record_until_enter()
    if audio is None or len(audio) == 0:
        print("Keine Aufnahme erfasst - abgebrochen.")
        input("\nMit ENTER schliessen ...")
        return
    secs = len(audio) / engine.SAMPLE_RATE

    base = engine.TRANSCRIBE_OPTS
    bopt = engine.BATCHED_OPTS
    configs = [
        ("beam=1  (aktueller Standard)", {**base, "beam_size": 1}, False),
        ("beam=5  (alt, evtl. genauer)", {**base, "beam_size": 5}, False),
        ("batched beam=1 (experimentell)", {**bopt, "beam_size": 1}, True),
    ]

    # GPU einmal aufwaermen, damit die erste Messung nicht unfair langsam ist.
    print("\n... GPU aufwaermen (zaehlt nicht) ...")
    try:
        _run(model, audio, {**base, "beam_size": 1}, False)
    except Exception as e:
        print(f"   (Aufwaermen uebersprungen: {e})")

    results = []
    for label, opts, batched in configs:
        print(f"... messe: {label}")
        try:
            el, text = _run(model, audio, opts, batched)
            results.append((label, el, text))
        except Exception as e:
            results.append((label, None, f"FEHLER: {e}"))

    print("\n" + "=" * 64)
    print(f" ERGEBNIS   (Aufnahme: {secs:.1f}s gesprochen | Geraet: {device})")
    print("=" * 64)
    for label, el, text in results:
        if el is None:
            print(f"\n[{label}]\n   {text}")
            continue
        rtf = secs / el if el > 0 else 0.0
        print(f"\n[{label}]   {el:.2f}s   ({rtf:.1f}x Echtzeit)")
        print(f"   Text: {text if text else '(leer)'}")

    print("\n" + "=" * 64)
    print(" Schneller = weniger Sekunden / groesseres x.")
    print(" Vergleiche auch den Text: ist beam=1 genauso gut wie beam=5?")
    print("=" * 64)
    input("\nMit ENTER schliessen ...")


if __name__ == "__main__":
    main()
