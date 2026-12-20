"""Silence trimming, pauses, loudness mastering, measurement and export (ffmpeg).

Masters are made at 48 kHz. Loudness targets come from the presets in
production.json (owner-approved: -16 LUFS standard, -14 LUFS short-form,
-1 dBTP ceiling); every finished file is measured afterwards and reported.
"""
from __future__ import annotations

import io
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from common import ProductionError, finalize

RATE = 48000


def ffmpeg_path() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ProductionError("ffmpeg was not found on PATH. In Git Bash, source "
                              "VoiceStudio-dev-data/env.sh first; it adds ffmpeg.")
    return exe


def _run(args: list[str], data: bytes | None = None) -> str:
    run = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostats", *args], input=data, capture_output=True)
    log = run.stderr.decode(errors="replace")
    if run.returncode:
        raise ProductionError(f"ffmpeg failed: {log[-400:]}")
    return log


def wav_bytes(wav: np.ndarray, sr: int, subtype: str = "FLOAT") -> bytes:
    buf = io.BytesIO()
    sf.write(buf, wav.astype(np.float32), sr, format="WAV", subtype=subtype)
    return buf.getvalue()


def trim(wav: np.ndarray, sr: int, threshold_db: float = -48.0, pad_ms: int = 25) -> np.ndarray:
    """Cut leading and trailing silence (10 ms frames below threshold), keeping a short pad."""
    if wav.size == 0:
        return wav
    frame = max(1, sr // 100)
    n = len(wav) // frame
    if n == 0:
        return wav
    rms = np.sqrt(np.mean(wav[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = np.nonzero(20 * np.log10(rms) > threshold_db)[0]
    if loud.size == 0:
        return wav[:0]
    pad = int(sr * pad_ms / 1000)
    return wav[max(0, loud[0] * frame - pad): min(len(wav), (loud[-1] + 1) * frame + pad)]


def silence(seconds: float, sr: int) -> np.ndarray:
    return np.zeros(int(round(seconds * sr)), dtype=np.float32)


def to_rate(wav: np.ndarray, sr: int, rate: int = RATE) -> np.ndarray:
    if sr == rate:
        return wav.astype(np.float32)
    out = _ffmpeg_pipe(wav_bytes(wav, sr), ["-af", f"aresample={rate}:resampler=soxr",
                                            "-ar", str(rate), "-f", "f32le", "-ac", "1", "pipe:1"])
    return np.frombuffer(out, dtype=np.float32).copy()


def _ffmpeg_pipe(data: bytes, args: list[str]) -> bytes:
    run = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostats", "-i", "pipe:0", *args],
                         input=data, capture_output=True)
    if run.returncode:
        # soxr is optional in some ffmpeg builds; fall back to the built-in resampler.
        if "soxr" in run.stderr.decode(errors="replace"):
            args = [a.replace(":resampler=soxr", "") for a in args]
            run = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostats", "-i", "pipe:0", *args],
                                 input=data, capture_output=True)
        if run.returncode:
            raise ProductionError(f"ffmpeg failed: {run.stderr.decode(errors='replace')[-400:]}")
    return run.stdout


def measure_bytes(data: bytes) -> dict:
    log = _run(["-i", "pipe:0", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], data)
    return _parse_ebur128(log)


def measure_file(path: Path) -> dict:
    log = _run(["-i", str(path), "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"])
    return _parse_ebur128(log)


def _parse_ebur128(log: str) -> dict:
    summary = log[log.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summary)
    lra = re.search(r"LRA:\s+(-?[\d.]+) LU", summary)
    tp = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary)
    val = lambda m: None if not m or m.group(1) == "-inf" else float(m.group(1))  # noqa: E731
    return {"integrated_lufs": val(i), "true_peak_dbtp": val(tp), "loudness_range_lu": val(lra)}


def master(wav: np.ndarray, *, lufs: float, true_peak_db: float, sr: int = RATE) -> tuple[np.ndarray, dict]:
    """Bring ``wav`` to the target loudness under the true-peak ceiling.

    Gain then a look-ahead limiter at 4x rate (catches peaks between samples),
    re-measured and corrected until within 0.2 LU, as in the Phase 2 narrator.
    """
    data = wav_bytes(wav, sr)
    first = measure_bytes(data)
    if first["integrated_lufs"] is None:
        raise ProductionError("The narration is silent; nothing to master.")
    gain, out, got = lufs - first["integrated_lufs"], None, first
    limit = true_peak_db - 1.0  # sample-peak limiter margin so the true peak stays under the ceiling
    for _ in range(8):
        chain = (f"aresample={sr * 4},volume={gain:.3f}dB,"
                 f"alimiter=limit={10 ** (limit / 20):.5f}:attack=5:release=50:level=disabled,aresample={sr}")
        out = _ffmpeg_pipe(data, ["-af", chain, "-ar", str(sr), "-ac", "1", "-f", "f32le", "pipe:1"])
        got = measure_bytes(wav_bytes(np.frombuffer(out, dtype=np.float32), sr))
        miss = lufs - got["integrated_lufs"]
        if abs(miss) < 0.2:
            break
        gain += miss
    return np.frombuffer(out, dtype=np.float32).copy(), {**got, "gain_db": round(gain, 2)}


def export(master_wav: Path, dest: Path, fmt: str, *, tags: dict, cfg_exports: dict) -> Path:
    """Write one export next to its final name, then move it into place (never overwrites)."""
    dest = Path(dest)
    if dest.exists():
        raise ProductionError(f"{dest} already exists; production files are never overwritten.")
    tmp = dest.with_name(f".{dest.stem}.part{dest.suffix}")
    tmp.unlink(missing_ok=True)
    meta = []
    for k, v in tags.items():
        if v:
            meta += ["-metadata", f"{k}={v}"]
    if fmt == "wav":
        bits = int(cfg_exports["wav"].get("bits", 24))
        codec = {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}[bits]
        args = ["-c:a", codec, "-ar", str(cfg_exports["wav"].get("sample_rate", RATE)), "-rf64", "auto"]
    elif fmt == "mp3":
        args = ["-c:a", "libmp3lame", "-b:a", cfg_exports["mp3"]["bitrate"], "-ar", str(RATE),
                "-id3v2_version", "3", "-write_id3v1", "1"]
    elif fmt == "m4a":
        args = ["-c:a", "aac", "-b:a", cfg_exports["m4a"]["bitrate"], "-ar", str(RATE), "-movflags", "+faststart"]
    else:
        raise ProductionError(f"{fmt} is not an audio export.")
    _run(["-n", "-i", str(master_wav), *meta, *args, str(tmp)])
    finalize(tmp, dest)
    return dest
