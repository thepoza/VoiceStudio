import io
import json
import shutil
import sys
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile as sf

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import common  # noqa: E402


def tone(seconds: float, sr: int = 24000, lead: float = 0.2) -> bytes:
    """Speech-like audio with engine silence before and after, like a real engine."""
    t = np.arange(int(sr * seconds)) / sr
    body = (0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))).astype("float32")
    pad = np.zeros(int(sr * lead), dtype="float32")
    buf = io.BytesIO()
    sf.write(buf, np.concatenate([pad, body, pad]), sr, format="WAV")
    return buf.getvalue()


class FakeVoiceStudio:
    """/health, /generate (length follows the words and speed) and no transcription route."""

    def __init__(self, fail_after: int | None = None):
        self.calls: list[dict] = []
        self.fail_after = fail_after

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/generate":
            form = dict(httpx.QueryParams(request.content.decode()))
            self.calls.append(form)
            if self.fail_after is not None and len(self.calls) > self.fail_after:
                return httpx.Response(500, text="engine crashed")
            secs = max(0.3, len(form["text"].split()) / 2.5 / float(form["speed"]))
            return httpx.Response(200, content=tone(secs))
        return httpx.Response(404)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    # Work on copies of the registries so tests never touch the real files.
    for name in ("pronunciations.json", "licenses.json"):
        shutil.copy(HERE / name, tmp_path / name)
    import licensing
    import pronunciation
    monkeypatch.setattr(pronunciation, "REGISTRY", tmp_path / "pronunciations.json")
    monkeypatch.setattr(licensing, "REGISTRY", tmp_path / "licenses.json")
    c = common.load_config()
    c["output_root"] = str(tmp_path / "out")
    c["first_read_root"] = str(tmp_path / "first-read")
    c["resources"]["min_free_disk_gb"] = 0
    c["resources"]["min_free_ram_gb"] = 0
    return c


@pytest.fixture
def fake():
    return FakeVoiceStudio()


@pytest.fixture
def client(fake):
    from engine import Engine
    with Engine("http://voicestudio.test", transport=httpx.MockTransport(fake)) as c:
        yield c


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
