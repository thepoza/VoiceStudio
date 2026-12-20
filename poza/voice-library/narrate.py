"""POZA AUDIO: render a script in a brand voice through a running VoiceStudio.

Voices, presets and pronunciations live in brands.json; edit that, not this.
Command line:  python narrate.py BRAND PRESET SCRIPT.txt --title "My title"
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf

CONFIG = Path(__file__).with_name("brands.json")
SECTION_CHARS = 1500   # one request each, so long scripts never hit a timeout
SPEED_STEP = 0.10      # most that fit_to_length may change a brand's pace
LUFS = -14             # YouTube's playback level
RATE = 48000


class NarrationError(RuntimeError):
    """A problem the person can fix; the message says how."""


REGISTRY = Path(__file__).resolve().parents[1] / "production" / "pronunciations.json"


def _approved_registry() -> dict:
    """Approved entries from the POZA AUDIO pronunciation registry (Phase 3), the shared source."""
    if not REGISTRY.exists():
        return {}
    out = {}
    for e in json.loads(REGISTRY.read_text(encoding="utf-8"))["entries"]:
        if e["status"] == "approved" and e.get("phonetic"):
            for word in [e["spelling"], *e.get("variants", [])]:
                out[word] = {"say": e["phonetic"], "status": "user-approved"}
    return out


def load_config() -> dict:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    # Only approved pronunciations are applied; the registry wins where both list a word.
    approved = {k: v for k, v in cfg["pronunciation"].items() if v.get("status") == "user-approved"}
    cfg["pronunciation"] = {**approved, **_approved_registry()}
    cfg["backend_url"] = os.environ.get("POZA_VOICE_BACKEND", cfg["backend_url"])
    cfg["output_root"] = os.environ.get("POZA_VOICE_OUTPUT", cfg["output_root"])
    return cfg


def pick(table: dict, key: str, what: str) -> dict:
    if key not in table:
        raise NarrationError(f"Unknown {what} {key!r}. Choose one of: {', '.join(table)}.")
    return table[key]


def respell(text: str, lexicon: dict) -> str:
    """Swap whole words, in any case, for how they are said. Only the engine sees this."""
    if not lexicon:
        return text
    lower = {k.lower(): v["say"] for k, v in lexicon.items()}
    keys = "|".join(re.escape(k) for k in sorted(lexicon, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{keys})(?!\w)", lambda m: lower[m[0].lower()], text, flags=re.I)


def sections(text: str, limit: int = SECTION_CHARS) -> list[str]:
    """Whole paragraphs packed up to ``limit``; an oversized one splits at sentences."""
    out: list[str] = []
    for para in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not para:
            continue
        para = " ".join(para.split())
        if len(para) > limit:
            piece = ""
            for sentence in re.split(r"(?<=[.!?])\s+", para):
                if piece and len(piece) + len(sentence) > limit:
                    out.append(piece)
                    piece = ""
                piece = f"{piece} {sentence}".strip()
            out.append(piece)
        elif out and len(out[-1]) + len(para) < limit:
            out[-1] += "\n\n" + para
        else:
            out.append(para)
    return out


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "narration"


def _request(client, text, voice, brand, gap_ms, speed) -> tuple[np.ndarray, int]:
    form = dict(text=text, engine=voice["engine"], preset_voice=voice["voice"], language="en",
                speed=f"{speed:.3f}", effect_preset=brand["effect_preset"],
                paragraph_gap_ms=str(gap_ms), trim_engine_silence="true")
    try:
        r = client.post("/generate", data=form)
    except httpx.ConnectError as e:
        raise NarrationError(
            "VoiceStudio is not running. Start it with poza/voice-library/start-backend.sh, "
            "then try again.") from e
    except httpx.TimeoutException as e:
        raise NarrationError("VoiceStudio took too long on one section. Try again, or close "
                             "other heavy programs first.") from e
    if r.status_code != 200:
        raise NarrationError(f"VoiceStudio refused the request ({r.status_code}): {r.text[:300]}")
    wav, sr = sf.read(io.BytesIO(r.content), dtype="float32")
    return (wav if wav.ndim == 1 else wav.mean(1)), sr


def _ffmpeg(data: bytes, filters: str, *output: str) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise NarrationError("ffmpeg was not found on PATH; it sets the final loudness.")
    run = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-n", "-i", "pipe:0", "-af", filters, *output],
                         input=data, capture_output=True)
    log = run.stderr.decode(errors="replace")
    if run.returncode:
        raise NarrationError(f"ffmpeg failed: {log[-300:]}")
    return log


def _master(wav: np.ndarray, sr: int, out: Path) -> None:
    buf = io.BytesIO()
    sf.write(buf, wav, sr, format="WAV", subtype="FLOAT")
    data, gain, chain = buf.getvalue(), 0.0, "anull"
    # One-pass loudnorm left peaky voices up to 2.5 dB quiet. Limiting lowers the
    # level again, so measure (4x rate catches peaks between samples) and correct until it lands.
    for _ in range(8):
        log = _ffmpeg(data, f"{chain},ebur128=framelog=quiet", "-f", "null", "-")
        miss = LUFS - float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
        if chain != "anull" and abs(miss) < 0.2:
            break
        gain += miss
        chain = (f"aresample={RATE * 4},volume={gain:.2f}dB,"
                 "alimiter=limit=-2dB:attack=5:release=50:level=disabled")
    _ffmpeg(data, chain, "-ar", str(RATE), "-c:a", "pcm_s16le", str(out))


def narrate(brand_id: str, preset_id: str, script: str, title: str = "", *,
            use_fallback: bool = False, config: dict | None = None,
            transport=None, progress=lambda done, total: None) -> dict:
    """Render ``script`` and save WAV + JSON under output_root/BRAND/PRESET."""
    cfg = config or load_config()
    brand = pick(cfg["brands"], brand_id, "brand")
    preset = pick(cfg["presets"], preset_id, "preset")
    voice = brand["fallback"] if use_fallback else brand
    parts = sections(respell(script, cfg["pronunciation"]))
    if not re.search(r"\w", script):
        raise NarrationError("The script is empty.")
    gap = int(preset["paragraph_gap_ms"] * brand["gap_scale"])
    started = time.perf_counter()

    with httpx.Client(base_url=cfg["backend_url"], timeout=900, transport=transport) as client:
        def render(speed):
            pieces, rate = [], 0
            for i, part in enumerate(parts):
                wav, rate = _request(client, part, voice, brand, gap, speed)
                if pieces:
                    pieces.append(np.zeros(int(rate * gap / 1000), dtype=np.float32))
                pieces.append(wav)
                progress(i + 1, len(parts))
            return np.concatenate(pieces), rate

        speed = voice["speed"]
        wav, sr = render(speed)
        length = len(wav) / sr
        # Trim a small overrun by speaking slightly faster. A bigger one needs a shorter
        # script, and a short script is never slowed down: both are reported instead.
        faster = speed * length / (preset["max_s"] * 0.97)
        if preset["fit_to_length"] and length > preset["max_s"] and faster <= speed * (1 + SPEED_STEP):
            speed = faster
            wav, sr = render(speed)
            length = len(wav) / sr

    folder = Path(cfg["output_root"]) / brand_id / preset_id
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{datetime.now():%Y%m%d-%H%M%S}-{slug(title or script[:40])}.wav"
    _master(wav, sr, out)
    words = len(script.split())
    warning = None
    if not preset["min_s"] <= round(length) <= preset["max_s"]:
        low, high = (round(words * preset[k] / length) for k in ("min_s", "max_s"))
        warning = (f"{length:.0f} s is outside this preset's {preset['min_s']}-{preset['max_s']} s. "
                   f"Aim for about {low}-{high} words in this voice.")
    result = dict(file=str(out), brand=brand["name"], preset=preset["name"],
                  engine=voice["engine"], voice=voice["voice"], speed=round(speed, 3),
                  seconds=round(length, 1), words=words, sections=len(parts),
                  generation_s=round(time.perf_counter() - started, 1), warning=warning,
                  synthetic_voice=True)
    out.with_suffix(".json").write_text(
        json.dumps({**result, "script": script}, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("brand")
    ap.add_argument("preset")
    ap.add_argument("script", type=Path)
    ap.add_argument("--title", default="")
    ap.add_argument("--fallback", action="store_true", help="use the Apache-licensed KittenTTS voice")
    a = ap.parse_args()
    try:
        print(json.dumps(narrate(a.brand, a.preset, a.script.read_text(encoding="utf-8"),
                                 a.title or a.script.stem, use_fallback=a.fallback), indent=2))
    except NarrationError as e:
        raise SystemExit(f"error: {e}")
