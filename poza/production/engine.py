"""Talk to a running VoiceStudio over its supported local HTTP API.

Only documented routes are used: GET /health, POST /generate (speech) and
POST /v1/audio/transcriptions (OpenAI-compatible, word timestamps) for the
optional subtitle cross-check. Nothing here imports VoiceStudio code, so a
VoiceStudio update only matters if these routes change.
"""
from __future__ import annotations

import io

import httpx
import numpy as np
import soundfile as sf

from common import ProductionError

START_HINT = ("VoiceStudio is not running. Start it with poza/voice-library/start-backend.sh "
              "(Git Bash), wait until it says it is ready, then try again.")


class Engine:
    def __init__(self, base_url: str, *, transport=None, timeout: float = 900):
        self.client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self.words_error = ""  # why the last words() call returned None, for reports

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _post(self, url, **kw):
        try:
            r = self.client.post(url, **kw)
        except httpx.ConnectError as e:
            raise ProductionError(START_HINT) from e
        except httpx.TimeoutException as e:
            raise ProductionError("VoiceStudio took too long on one sentence. Close other heavy "
                                  "programs and retry; finished sections are kept.") from e
        return r

    def health(self) -> dict:
        try:
            r = self.client.get("/health", timeout=10)
        except httpx.HTTPError as e:
            raise ProductionError(START_HINT) from e
        if r.status_code == 503:
            raise ProductionError("VoiceStudio is still starting. Try again in a minute.")
        if r.status_code != 200:
            raise ProductionError(f"VoiceStudio health check failed ({r.status_code}).")
        return r.json()

    def speak(self, text: str, *, engine: str, voice: str, speed: float,
              effect_preset: str, language: str = "en") -> tuple[np.ndarray, int]:
        form = dict(text=text, engine=engine, preset_voice=voice, language=language,
                    speed=f"{speed:.3f}", effect_preset=effect_preset, trim_engine_silence="true")
        r = self._post("/generate", data=form)
        if r.status_code != 200:
            raise ProductionError(f"VoiceStudio refused the request ({r.status_code}): {r.text[:300]}")
        try:
            wav, sr = sf.read(io.BytesIO(r.content), dtype="float32")
        except Exception as e:
            raise ProductionError("VoiceStudio returned audio that could not be read.") from e
        return (wav if wav.ndim == 1 else wav.mean(1)), sr

    def words(self, wav_bytes: bytes, language: str = "en") -> list[dict] | None:
        """Word timings from VoiceStudio's transcription route, or None (reason in ``words_error``)."""
        self.words_error = ""
        try:
            r = self.client.post(
                "/v1/audio/transcriptions",
                files={"file": ("master.wav", wav_bytes, "audio/wav")},
                data={"model": "whisper-1", "language": language, "response_format": "verbose_json",
                      "timestamp_granularities[]": "word"})
        except httpx.HTTPError as e:
            self.words_error = f"transcription request failed ({type(e).__name__})"
            return None
        if r.status_code != 200:
            self.words_error = f"VoiceStudio transcription returned {r.status_code}: {_detail(r)}"
            return None
        words = r.json().get("words")
        if not isinstance(words, list):
            self.words_error = "VoiceStudio transcription returned no word timings"
            return None
        return words


def _detail(r: httpx.Response) -> str:
    """The backend's error code and message (FastAPI or OpenAI-style), shortened."""
    try:
        body = r.json()
    except ValueError:
        return r.text[:200]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return f"{err.get('code') or err.get('type') or ''} {err.get('message') or ''}".strip()[:200]
    detail = body.get("detail") if isinstance(body, dict) else body
    if isinstance(detail, dict):
        return f"{detail.get('code') or detail.get('error') or ''} {detail.get('message') or ''}".strip()[:200]
    return str(detail)[:200]
