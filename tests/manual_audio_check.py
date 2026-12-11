"""Explicit hardware check: real microphone, no files/clipboard/transcription.

Run manually: .venv/Scripts/python.exe tests/manual_audio_check.py
The 12 short recordings stay in RAM and are discarded. Not test-discovered.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import record_test as engine


def main():
    for run in range(12):
        samples = []

        def callback(data, frames, timing, status):
            samples.append(data.copy())

        stream = engine.open_input_stream(callback)
        try:
            time.sleep(.15)
            assert stream.active, "microphone became inactive"
        finally:
            try:
                stream.stop()
            finally:
                stream.close()
        count = sum(len(part) for part in samples)
        assert count > 0, "no audio callbacks arrived"
        rms = float(np.sqrt(np.mean(np.square(np.concatenate(samples)))))
        print(f"AUDIO_CHECK {run + 1}/12 samples={count} rms={rms:.6f} PASS")
    print("PASS: 12 real microphone opens, callbacks and closes; no transcript/paste.")


if __name__ == "__main__":
    main()
