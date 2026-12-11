# VoiceRecord

Lokales deutsches Diktierwerkzeug für Windows: **F13 drücken → sprechen → F13
nochmals drücken → Text erhalten.** Die Transkription läuft mit faster-whisper
auf der GPU, bei nicht nutzbarer GPU auf der CPU. Nur der erste Modelldownload
benötigt Internet; die Spracherkennung selbst bleibt lokal.

## Alltag

`start_voicerecord.vbs` startet fensterlos. Der aktuelle Autostart und die
Desktop-Verknüpfung verwenden `.venv/Scripts/pythonw.exe voicerecord.py` im
Projektordner. Die ältere separat abgelegte EXE ist ein anderer Softwarestand.

- Stream Deck: bestehende Transkript-Multiaktion sendet **F13**. VoiceRecord
  schluckt die konfigurierte F13-Taste, damit sie keine andere App auslöst.
- Grün = bereit, rot = Aufnahme, gelb = Verarbeitung oder Fehler.
- Rechtsklick aufs Tray-Icon: Pause, Auto-Stop bei Stille oder Beenden.
- Harmlose einzeilige Transkripte werden bei aktiviertem Auto-Paste ins beim
  Aufnahmestart gemerkte Feld eingefügt. Andernfalls bleiben sie im Clipboard.
- Riskante Texte öffnen ein Review. Zeilenumbrüche und Steuerzeichen werden
  nicht per Tastenkombination eingefügt, weil Terminals sie ausführen könnten.
- VoiceRecord sendet **nie Enter** und startet **keine erkannten Befehle**.
  Der Gefahren-Scan ist eine zusätzliche Heuristik, kein vollständiger Shellparser.

## Mikrofon und Fehlerbehebung

`settings.json` enthält gemeinsame Einstellungen; `settings.local.json` kann
sie für diesen Rechner überschreiben und bleibt außerhalb von Git. Manuelle
Dateiänderungen erfordern einen Neustart; die Mikrofon-Auswahl im Dialog gilt sofort.

`input_device` ist ein eindeutiger Namensbestandteil des gewünschten Mikrofons.
Leer (`""`) heißt: das Windows-Standardgerät. VoiceRecord löst das Gerät bei jeder
Aufnahme neu auf und bevorzugt Windows WASAPI im geteilten Modus. Nach einem
Audiofehler erneuert es die Geräteliste und versucht den Start einmal erneut.
Ein fehlendes festgelegtes Mikrofon wird nicht durch ein anderes ersetzt.

Scheitert auch der Wiederholungsversuch oder fällt das Gerät während der Aufnahme
aus, erscheint ein Windows-Auswahlfenster: Mikrofon auswählen und **Übernehmen**,
**Erneut suchen** oder **Abbrechen**. Die Auswahl bleibt lokal gespeichert; erst
der nächste F13-Druck startet eine neue Aufnahme. Andere Einstellungen bleiben
erhalten. Identisch benannte, nicht eindeutig unterscheidbare Geräte werden nicht
geraten; deren Namen gegebenenfalls in Windows unterscheiden.

Wenn F13 keine Aufnahme startet: Tray-Pause prüfen, Gerät verbinden, erneut F13
drücken. Bleibt der Fehler, steht er in `voicerecord.log`; neue Einträge enthalten
keinen Transkripttext und keinen Fenstertitel. Alte Logeinträge können noch
Transkripte enthalten. Das Log bleibt lokal und ist von Git ausgeschlossen.

`streamdeck_diag.bat` prüft denselben Hotkey-Listener wie die App, nimmt aber nicht
auf. Während dieser Diagnose kann die Taste nicht gleichzeitig die App bedienen.
Die Diagnose mit Strg+C schließen. Ein erfolgreiches CLI-Signal ersetzt nicht
den abschließenden Druck auf die physische Stream-Deck-Taste.

Eine Aufnahme endet spätestens nach 30 Minuten, damit der Arbeitsspeicher
begrenzt bleibt. Höchstens zwei Transkriptionen dürfen gleichzeitig ausstehen;
bei voller Warteschlange wartet ein neuer Start auf Verarbeitungskapazität.

## Entwicklung und Prüfung

Python 3.12 unter Windows. Vorhandene Umgebung nutzen:

```powershell
.\.venv\Scripts\python.exe voicerecord.py
.\.venv\Scripts\python.exe -m unittest tests.test_audio_recovery tests.test_recorder_lifecycle tests.test_microphone_recovery tests.test_microphone_dialog tests.test_hotkey tests.test_model_fallback tests.test_settings tests.test_paste_safety tests.test_review_safety tests.test_overlay_wave
```

Diese Tests simulieren Hardware-/Eingabegrenzen. Explizite Liveprüfungen:

```powershell
.\.venv\Scripts\python.exe tests/manual_audio_check.py
.\.venv\Scripts\python.exe tests/manual_stt_check.py
```

Der erste öffnet das Mikrofon zwölfmal kurz, ohne Audio zu speichern. Der zweite
prüft ein bereits lokal vorhandenes Modell mit einer synthetischen Windows-
Teststimme, ohne Mikrofon oder Clipboard. `tests/test_paste.py` ist dagegen ein
interaktiver Windows-Test: Er öffnet Testfenster und verändert das Clipboard.

## Aufbau

- `voicerecord.py`: Lebenszyklus, F13/Maus, Tray, Aufnahme und Transkriptionsqueue.
  Jeder Auftrag trägt sein eigenes Audio und ursprüngliches Einfügeziel.
- `record_test.py`: gemeinsam genutzte Audio-/Modellfunktionen, CUDA/CPU-Fallback,
  Transkription und Wörterbuch. Historischer Dateiname, produktiv verwendet.
- `vrcommon.py`: Clipboard, überprüfter Fokus, Einfügen und Gefahrenscan.
- `review_window.py` + `assets/review.html`: isolierter Review-Unterprozess.
- `vrsettings.py`: validierte Einstellungen; `overlay.py`: Aufnahmeindikator.
- `microphone_dialog.py`: native Windows-Mikrofonauswahl ohne zusätzliche Pakete.

## EXE bauen

```powershell
.\.venv\Scripts\python.exe assets/make_icon.py
.\.venv\Scripts\python.exe -m PyInstaller voicerecord.spec
```

Der erste Befehl erzeugt das App-Symbol (`assets/voicerecord.ico` und `.png`),
das der Build braucht. Die Symbol-Dateien liegen nicht im Repo.

Ergebnis: `dist/VoiceRecord/VoiceRecord.exe` samt zugehörigem Ordner. Ein Build
ändert den laufenden Prozess oder Autostart nicht. Keine Cloud, kein Installer
oder öffentlicher Vertrieb wird durch den Build eingerichtet.

Technische Details und bekannte Fallen: [Technik-Handbuch](docs/TECHNIK.md).
