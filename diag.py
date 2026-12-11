"""Diagnose: erzwingt GPU-Encoder, um cublas/cudnn-Laden zu pruefen.
Kein Mikro noetig. vad_filter=False -> Encoder laeuft garantiert."""
import sys, time
import numpy as np
import record_test as rt  # registriert beim Import die CUDA-DLL-Pfade

print(">> compute:", rt.pick_compute_and_device(), flush=True)
model, device = rt.load_model()
print(f">> Modell ok, device={device}", flush=True)

# 3s Sinus-Ton (440 Hz) -> kein echtes Sprachsignal, aber zwingt den Encoder
t = np.linspace(0, 3, rt.SAMPLE_RATE * 3, endpoint=False)
audio = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)

t0 = time.perf_counter()
segments, info = model.transcribe(audio, language="de", vad_filter=False, beam_size=1)
text = " ".join(s.text.strip() for s in segments).strip()
print(f">> GPU-Encoder lief in {time.perf_counter()-t0:.2f}s OHNE cublas-Fehler.", flush=True)
print(f">> (Sinuston-Transkript, egal was: '{text[:60]}')", flush=True)
print(">> CUBLAS-FIX FUNKTIONIERT.", flush=True)
