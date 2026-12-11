"""Opt-in offline GPU/CPU check using a synthetic German Windows voice.

Writes only a synthetic test WAV below ignored .venv; never opens the mic or
clipboard and never pastes. Not a substitute for a spoken hardware test.
"""
import os
import sys
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import win32com.client
import record_test as engine
from faster_whisper.audio import decode_audio


def main():
    target = Path(__file__).resolve().parents[1] / ".venv" / "voicerecord-stt-probe.wav"
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    german = [item for item in voice.GetVoices() if "407" in item.GetAttribute("Language")]
    if not german:
        raise RuntimeError("No installed German test voice")
    voice.Voice = german[0]
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    stream.Open(str(target), 3, False)
    try:
        voice.AudioOutputStream = stream
        voice.Speak("Das ist ein kurzer Test. Die Aufnahme funktioniert wieder.")
    finally:
        stream.Close()
    model, device = engine.load_model()
    audio = decode_audio(str(target), sampling_rate=engine.SAMPLE_RATE)
    text, _ = engine.transcribe_audio(model, audio)
    assert "kurzer test" in text.lower() and "aufnahme" in text.lower(), repr(text)
    print(f"STT_CHECK PASS backend={device} synthetic German speech: {text}")


if __name__ == "__main__":
    main()
