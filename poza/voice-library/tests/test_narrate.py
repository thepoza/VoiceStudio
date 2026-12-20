import io
import json
import sys
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import narrate as n  # noqa: E402


def fake(seconds_at_speed_1, seen):
    """A backend whose audio length depends on the requested speed."""
    def handle(request):
        form = dict(httpx.QueryParams(request.content.decode()))
        seen.append(form)
        buf = io.BytesIO()
        t = np.arange(int(8000 * seconds_at_speed_1 / float(form["speed"])))
        sf.write(buf, 0.2 * np.sin(t / 6).astype("float32"), 8000, format="WAV")
        return httpx.Response(200, content=buf.getvalue())
    return httpx.MockTransport(handle)


@pytest.fixture
def cfg(tmp_path):
    return {**n.load_config(), "output_root": str(tmp_path)}


def test_every_profile_names_a_real_engine_voice():
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))
    from services.tts_backend import get_backend_class, preset_voices_of
    config = n.load_config()
    from services.audio_dsp import EFFECT_PRESETS
    for brand in config["brands"].values():
        assert brand["effect_preset"] in EFFECT_PRESETS
        for v in (brand, brand["fallback"]):
            # Engines silently swap an unknown voice for their default.
            assert v["voice"] in preset_voices_of(get_backend_class(v["engine"]))


def test_saves_in_the_brand_folder_with_the_brand_voice(cfg, tmp_path):
    seen = []
    r = n.narrate("ascend", "explainer", "Peace be with you, Weah.", "../../Evil: title",
                  config=cfg, transport=fake(200, seen))
    out = Path(r["file"])
    assert out.parent == tmp_path / "ascend" / "explainer" and out.exists()
    assert seen[0]["preset_voice"] == cfg["brands"]["ascend"]["voice"]
    assert "wee-yah" in seen[0]["text"]
    saved = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert "Weah" in saved["script"] and saved["synthetic_voice"] is True
    assert sf.info(out).samplerate == 48000 and r["warning"] is None


def test_short_overrun_is_refitted_and_large_one_is_reported(cfg):
    seen = []
    speed = cfg["brands"]["poza-digital"]["speed"]
    r = n.narrate("poza-digital", "ad-30s", "Hello there.", config=cfg, transport=fake(31.5 * speed, seen))
    assert len(seen) == 2 and 25 <= r["seconds"] <= 30 and r["warning"] is None
    for seconds in (60, 12):
        seen = []
        r = n.narrate("poza-digital", "ad-30s", "Hello there.", config=cfg,
                      transport=fake(seconds * speed, seen))
        assert len(seen) == 1 and r["speed"] == speed and "Aim for about" in r["warning"]


def test_long_script_is_split_without_losing_words():
    text = "\n\n".join(f"Paragraph {i}. " + "Some words follow here. " * 30 for i in range(12))
    text += "\n\n" + "One very long paragraph sentence. " * 100
    parts = n.sections(text)
    assert len(parts) > 5 and max(map(len, parts)) <= n.SECTION_CHARS
    assert " ".join(parts).split() == text.split()


def test_respelling_matches_whole_words_only():
    lexicon = n.load_config()["pronunciation"]
    assert n.respell("WEAH, wiah's, Weahville, Gbarpolu. GBARPOLUAN", lexicon) == \
        "wee-yah, wee-yah's, Weahville, bye-poo-lu. GBARPOLUAN"


@pytest.mark.parametrize("args, message", [
    (("nope", "ad-30s", "Hi"), "soccer-attitude"),
    (("ascend", "nope", "Hi"), "longform"),
    (("ascend", "ad-30s", " \n "), "empty"),
])
def test_bad_input_says_what_to_do(cfg, args, message):
    with pytest.raises(n.NarrationError, match=message):
        n.narrate(*args, config=cfg, transport=fake(1, []))


def test_backend_down_names_the_start_script(cfg):
    def refuse(request):
        raise httpx.ConnectError("refused")
    with pytest.raises(n.NarrationError, match="start-backend.sh"):
        n.narrate("ascend", "ad-30s", "Hi", config=cfg, transport=httpx.MockTransport(refuse))


def test_master_reaches_the_target_level_even_with_sharp_peaks(tmp_path):
    sr = 24000
    x = 0.05 * np.sin(np.arange(sr * 8) / 9).astype("float32")
    x[::sr // 2] = 0.9
    n._master(x, sr, tmp_path / "a.wav")
    log = n._ffmpeg((tmp_path / "a.wav").read_bytes(), "ebur128=peak=true:framelog=quiet", "-f", "null", "-")
    level = float(n.re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
    peak = float(n.re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)[-1])
    assert abs(level - n.LUFS) <= 0.5 and peak <= -1.0
