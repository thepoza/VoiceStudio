"""Render the benchmark script with one engine and report speed and memory.

Run one engine per process, one process at a time: parallel runs would skew the
timings. Usage: render.py ENGINE MODEL VOICE OUT_WAV
ENGINE is kittentts, piper or kokoro. MODEL is a HF id (kittentts) or folder.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np
import psutil
import soundfile as sf

engine, model, voice, out = sys.argv[1:5]
text = (Path(__file__).parent / "script.txt").read_text(encoding="utf-8")
text = " ".join(text.split())
proc = psutil.Process()
peak = 0
done = threading.Event()


def watch():
    global peak
    while not done.is_set():
        peak = max(peak, proc.memory_info().rss)
        time.sleep(0.05)


threading.Thread(target=watch, daemon=True).start()
t0 = time.perf_counter()
if engine == "kittentts":
    # The app's own adapter, so the numbers match what VoiceStudio does.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
    os.environ["OMNIVOICE_KITTENTTS_MODEL"] = model
    from services.tts_backend import KittenTTSBackend

    backend = KittenTTSBackend()

    def speak(t):
        return backend.generate(t, voice=voice).squeeze(0).numpy(), 24000
else:
    import sherpa_onnx as so

    m = Path(model)
    onnx = str(next(m.glob("*.onnx")))
    common = dict(tokens=str(m / "tokens.txt"), data_dir=str(m / "espeak-ng-data"))
    if engine == "piper":
        mc = so.OfflineTtsModelConfig(
            vits=so.OfflineTtsVitsModelConfig(model=onnx, **common), num_threads=4)
    else:
        mc = so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=onnx, voices=str(m / "voices.bin"), **common), num_threads=4)
    tts = so.OfflineTts(so.OfflineTtsConfig(model=mc))

    def speak(t):
        a = tts.generate(t, sid=int(voice), speed=1.0)
        return np.asarray(a.samples, dtype=np.float32), a.sample_rate

speak("Ready.")
load_s = time.perf_counter() - t0
t1 = time.perf_counter()
wav, sr = speak(text)
gen_s = time.perf_counter() - t1
done.set()
Path(out).parent.mkdir(parents=True, exist_ok=True)
sf.write(out, wav, sr, subtype="PCM_16")
dur = len(wav) / sr
print(json.dumps(dict(
    engine=engine, model=Path(model).name, voice=voice, sample_rate=sr,
    audio_s=round(dur, 1), load_s=round(load_s, 1), gen_s=round(gen_s, 1),
    rtf=round(gen_s / dur, 3), peak_ram_mb=round(peak / 1e6),
    file=os.path.basename(out))))
