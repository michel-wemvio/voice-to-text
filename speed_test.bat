@echo off
REM VoiceRecord - Speed-Test zum Doppelklicken.
REM Oeffnet ein Fenster, nimmt einmal auf und vergleicht 3 Geschwindigkeiten.
cd /d "%~dp0"
".venv\Scripts\python.exe" speed_test.py
pause
