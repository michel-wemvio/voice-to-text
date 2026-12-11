@echo off
REM Stream-Deck-Diagnose starten (Dev-Hilfe). Doppelklick genuegt.
cd /d "%~dp0"
".\.venv\Scripts\python.exe" "streamdeck_diag.py"
echo.
echo (Diagnose beendet.)
pause
