"""Score rendered WAVs against script.txt with Whisper base.en.

Usage: score.py FOLDER [script.txt]. Prints one JSON line per WAV:
word error rate, words misheard, pitch spread (semitones), loudness range.
A recogniser's error rate is a proxy for clear pronunciation, not a listener.
"""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import torchaudio.functional as F
from faster_whisper import WhisperModel

folder = Path(sys.argv[1])
script = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).parent / "script.txt"
SAME = {"26th": "26", "twentysixth": "26", "okay": "ok"}


def words(t):
    t = t.lower().replace("\u2019", "'").replace("-", " ")
    found = (w.strip(".'") for w in re.findall(r"[a-z0-9.']+", t))
    return [SAME.get(w, w) for w in found if w]


ref = words(script.read_text(encoding="utf-8"))
model = WhisperModel("base.en", device="cpu", compute_type="int8", cpu_threads=4)
for wav in sorted(folder.glob("*.wav")):
    x, sr = sf.read(wav, dtype="float32")
    x = x if x.ndim == 1 else x.mean(1)
    y = F.resample(torch.from_numpy(x), sr, 16000)
    segs, _ = model.transcribe(y.numpy(), beam_size=5, language="en")
    hyp = words(" ".join(s.text for s in segs))
    edits, bad = 0, []
    for op, a, b, c, d in SequenceMatcher(None, ref, hyp, autojunk=False).get_opcodes():
        if op != "equal":
            edits += max(b - a, d - c)
            bad.append(f"{' '.join(ref[a:b])}>{' '.join(hyp[c:d])}")
    f0 = F.detect_pitch_frequency(y.unsqueeze(0), 16000, freq_low=60, freq_high=400)[0].numpy()
    n = 160
    rms = np.sqrt(np.mean(y.numpy()[: len(y) // n * n].reshape(-1, n) ** 2, 1) + 1e-12)
    db = 20 * np.log10(rms)
    k = min(len(f0), len(db))
    voiced = db[:k] > np.percentile(db, 95) - 25
    st = 12 * np.log2(f0[:k][voiced] / np.median(f0[:k][voiced]))
    print(json.dumps(dict(
        file=wav.name, seconds=round(len(x) / sr, 1), wer_pct=round(100 * edits / len(ref), 1),
        median_hz=round(float(np.median(f0[:k][voiced]))),
        pitch_spread_st=round(float(np.percentile(st, 90) - np.percentile(st, 10)), 1),
        level_range_db=round(float(np.percentile(db[:k][voiced], 95) - np.percentile(db[:k][voiced], 10)), 1),
        peak=round(float(np.abs(x).max()), 2), misheard=bad)), flush=True)
