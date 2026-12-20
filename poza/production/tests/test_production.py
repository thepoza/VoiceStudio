import hashlib
import json
import subprocess
from pathlib import Path

import httpx
import pytest
import soundfile as sf

import jobqueue
import production as prod
from common import ProductionError, Refused
from conftest import FakeVoiceStudio, read
from engine import Engine

SCRIPT = """# Kick-off

Weah leads the Lone Star tonight. The crowd in Monrovia is ready.

The match starts at four.

# Full time

What a night for Liberian football. See you next week.
"""


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _tags(path):
    out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams",
                          str(path)], capture_output=True, text=True).stdout
    return json.loads(out)


def test_supplied_script_renders_to_tagged_wav_and_mp3_at_target_loudness(cfg, client, fake, tmp_path):
    src = tmp_path / "matchday.md"
    src.write_text(SCRIPT, encoding="utf-8")
    folder = prod.create(cfg, brand_id="soccer-attitude", project="Matchday Previews", file=src,
                         content_type="sports", voice_preset="explainer")
    assert prod.load(folder)["status"] == "ready"  # supplied file -> NARRATE
    rel = folder.relative_to(cfg["output_root"]).parts
    assert rel[0] == "soccer-attitude" and rel[1] == "matchday-previews" and len(rel[2]) == 10

    out = prod.render(cfg, folder, client)
    wav, mp3 = folder / out["files"]["wav"], folder / out["files"]["mp3"]
    info = sf.info(wav)
    assert info.samplerate == 48000 and info.subtype == "PCM_24"
    assert _tags(mp3)["streams"][0]["bit_rate"] == "192000"
    for fmt, m in out["loudness"].items():
        assert abs(m["integrated_lufs"] + 16) <= 1.0 and m["true_peak_dbtp"] <= -0.95 and m["in_spec"], m

    disclosure = cfg["disclosure"]
    assert disclosure in json.dumps(_tags(mp3)["format"]["tags"])
    assert disclosure in json.dumps(_tags(wav)["format"].get("tags", {}))
    assert disclosure in (folder / "publish-r1.txt").read_text(encoding="utf-8")

    # The engine heard the approved respelling; the saved script kept the original.
    assert any("wee-yah" in c["text"] for c in fake.calls)
    assert "Weah" in prod.current_text(folder)
    state = prod.load(folder)
    meta = state["revisions"][-1]
    assert meta["engine"]["id"] == "supertonic3" and meta["license"]["licence"] == "OpenRAIL-M"
    assert meta["disclosure"][0] == disclosure and meta["voice_profile"]["synthetic"] is True
    assert meta["pronunciations_applied"] == {"Weah": "wee-yah"}
    assert meta["subtitles"]["status"] == "unverified"  # no transcription route in the fake
    assert "returned 404" in meta["subtitles"]["reason"]  # and the report says why

    # Source preserved read-only with its hash.
    copy = folder / "source" / "matchday.md"
    assert copy.read_bytes() == src.read_bytes() and not copy.stat().st_mode & 0o222
    assert _sha(copy) in (folder / "source" / "matchday.md.sha256").read_text()


def test_same_title_same_day_never_overwrites(cfg, client):
    a = prod.create(cfg, brand_id="ascend", project="devotions", text="Be still.", title="Psalm 46",
                    mode="NARRATE", content_type="devotional")
    b = prod.create(cfg, brand_id="ascend", project="devotions", text="Be still.", title="Psalm 46",
                    mode="NARRATE", content_type="devotional")
    assert a.name == "psalm-46" and b.name == "psalm-46-v2"


def test_regenerating_one_section_keeps_everything_else(cfg, client, fake):
    folder = prod.create(cfg, brand_id="poza-digital", project="demo", text=SCRIPT, mode="NARRATE",
                         content_type="sports", exports=["wav", "mp3", "srt", "json"])
    first = prod.render(cfg, folder, client)
    r1 = {f: _sha(folder / p) for f, p in first["files"].items()}
    takes_before = {s["number"]: list(s["takes"]) for s in prod.load(folder)["sections"]}
    calls = len(fake.calls)

    second = prod.regenerate(cfg, folder, client, [2])
    section2 = prod.load(folder)["parsed"]["sections"][1]["utterances"]
    assert len(fake.calls) - calls == len(section2)  # only section 2 was re-synthesised
    assert second["revision"] == 2 and second["files"]["wav"].endswith("-r2.wav")
    assert {f: _sha(folder / p) for f, p in first["files"].items()} == r1  # revision 1 untouched
    state = prod.load(folder)
    assert state["sections"][0]["takes"] == takes_before[1]
    assert [t["take"] for t in state["sections"][1]["takes"]] == [1, 2] and state["sections"][1]["selected"] == 2
    srt = (folder / second["files"]["srt"]).read_text(encoding="utf-8")
    assert srt.startswith("1\n00:00:00,") and "Full time." in srt

    prod.select_take(folder, 2, 1)  # back to the first take, as a third revision
    third = prod.finish(cfg, folder, client)
    assert third["revision"] == 3


def test_failure_keeps_finished_sections_and_retry_resumes(cfg, tmp_path):
    flaky = FakeVoiceStudio(fail_after=5)
    folder = prod.create(cfg, brand_id="crixworks", project="ads", text=SCRIPT, mode="NARRATE",
                         content_type="commercial")
    with Engine("http://x", transport=httpx.MockTransport(flaky)) as c, pytest.raises(ProductionError):
        prod.render(cfg, folder, c)
    state = prod.load(folder)
    assert state["status"] == "failed" and state["sections"][0]["status"] == "done"
    assert state["sections"][1]["status"] == "pending"

    good = FakeVoiceStudio()
    with Engine("http://x", transport=httpx.MockTransport(good)) as c:
        out = prod.render(cfg, folder, c)
    assert out["revision"] == 1
    assert len(good.calls) == len(state["parsed"]["sections"][1]["utterances"])  # section 1 not redone


def test_cancel_and_pause(cfg, client):
    folder = prod.create(cfg, brand_id="crixworks", project="ads", text=SCRIPT, mode="NARRATE",
                         content_type="commercial")

    calls = {"n": 0}
    real = client.speak

    def speak_then_pause(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            prod.request(folder, "pause")
        return real(*a, **kw)

    client.speak = speak_then_pause
    st = prod.render(cfg, folder, client)
    assert st["status"] == "paused" and st["sections_done"] == 1

    def speak_then_cancel(*a, **kw):
        prod.request(folder, "cancel")
        return real(*a, **kw)

    client.speak = speak_then_cancel
    st = prod.render(cfg, folder, client)
    assert st["status"] == "cancelled" and st["sections_done"] == 1
    client.speak = real
    assert prod.render(cfg, folder, client)["revision"] == 1


def test_draft_waits_for_approval_and_news_for_verification(cfg, client, fake):
    folder = prod.create(cfg, brand_id="liberia-unchained", project="civic", text="The Senate met today.",
                         mode="DRAFT", content_type="civic")
    with pytest.raises(Refused, match="DRAFT"):
        prod.render(cfg, folder, client)
    prod.edit_script(cfg, folder, "The Senate met today in Monrovia.", by="Claude")
    prod.approve(folder, by="The Poza")
    with pytest.raises(Refused, match="editorial verification"):
        prod.render(cfg, folder, client)
    assert fake.calls == []
    prod.verify_editorially(folder, by="The Poza", sources=["Senate press release, 2026-12-18"])
    assert prod.render(cfg, folder, client)["revision"] == 1


def test_blocked_engine_stops_before_any_work(cfg, client, monkeypatch, fake):
    cfg["brands"]["ascend"] = {**cfg["brands"]["ascend"], "engine": "omnivoice"}
    with pytest.raises(Refused):
        prod.create(cfg, brand_id="ascend", project="x", text="Hello.", mode="NARRATE", content_type="other")
    assert fake.calls == []


def test_short_form_preset_masters_to_minus_14_and_m4a_option(cfg, client):
    folder = prod.create(cfg, brand_id="soccer-attitude", project="shorts", text="Goal! What a strike from Weah.",
                         mode="NARRATE", content_type="sports", voice_preset="short-60s", exports=["mp3", "m4a"])
    out = prod.render(cfg, folder, client)
    assert set(out["files"]) == {"mp3", "m4a"}
    assert all(abs(m["integrated_lufs"] + 14) <= 1.0 for m in out["loudness"].values())
    assert out["length_note"]  # 2 seconds is far below a 45-60 s Short, and it says so


def test_subtitles_verified_when_speech_recognition_agrees(cfg, client):
    folder = prod.create(cfg, brand_id="poza-digital", project="demo", text=SCRIPT, mode="NARRATE",
                         content_type="sports", exports=["wav", "srt"])

    def words(_):  # what a recogniser would hear: each word inside its sentence's audio
        out = []
        state = prod.load(folder)
        lead = 0.3
        t0 = lead
        for i, s in enumerate(state["sections"]):
            meta = read((folder / s["takes"][-1]["file"]).with_suffix(".json"))
            for u in meta["timeline"]:
                ws = u["text"].split()
                step = (u["end"] - u["start"]) / len(ws)
                out += [{"word": w, "start": t0 + u["start"] + k * step, "end": t0 + u["start"] + (k + 1) * step}
                        for k, w in enumerate(ws)]
            t0 += meta["seconds"] + 1.1 * 0.9
        return out

    client.words = words
    out = prod.render(cfg, folder, client)
    assert out["subtitles"]["status"] == "verified", out["subtitles"]


def test_queue_runs_a_batch_one_at_a_time(cfg, client, tmp_path):
    folders = [prod.create(cfg, brand_id="ascend", project="batch", text=f"Day {i}. Be still.", title=f"day {i}",
                           mode="NARRATE", content_type="devotional") for i in (1, 2)]
    for f in folders:
        jobqueue.add(cfg, f)
    with pytest.raises(ProductionError, match="already queued"):
        jobqueue.add(cfg, folders[0])
    results = jobqueue.run(cfg, client)
    assert [r["status"] for r in results] == ["done", "done"]
    assert all(prod.load(f)["status"] == "done" for f in folders)


def test_second_runner_is_refused_while_first_holds_the_lock(cfg, client):
    assert jobqueue._lock(cfg)
    with pytest.raises(ProductionError, match="already working"):
        jobqueue.run(cfg, client)
    jobqueue._unlock(cfg)


def test_low_disk_is_refused(cfg, client):
    cfg["resources"]["min_free_disk_gb"] = 10 ** 9
    folder = prod.create(cfg, brand_id="ascend", project="x", text="Hello.", mode="NARRATE", content_type="other")
    with pytest.raises(ProductionError, match="free on the output drive"):
        prod.render(cfg, folder, client)


def test_windows_line_endings_do_not_void_the_approval(cfg, client, tmp_path):
    # Regression: a CRLF script was hashed with \r\n at creation but read back with \n,
    # so every Windows-saved file was refused as "changed after it was approved".
    src = tmp_path / "crlf.txt"
    src.write_bytes(b"Line one is here.\r\n\r\nLine two is here.\r\n")
    folder = prod.create(cfg, brand_id="ascend", project="crlf", file=src, content_type="devotional")
    assert prod.render(cfg, folder, client)["revision"] == 1
    assert (folder / "source" / "crlf.txt").read_bytes() == src.read_bytes()  # original kept byte for byte
    typed = prod.create(cfg, brand_id="ascend", project="crlf", text="Typed.\r\nDraft.", mode="DRAFT",
                        content_type="devotional")
    prod.approve(typed, by="The Poza")
    assert prod.render(cfg, typed, client)["revision"] == 1


def test_every_cue_wraps_within_the_line_limit():
    # Regression: an 84-character piece can't always wrap into two 42-character lines on a
    # word boundary, which produced 43-character lines that failed verification.
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "asr_tolerance_s": 0.25}
    texts = ["Supercalifragilistic expialidocious wordsmiths gather near the extraordinarily long riverbanks today.",
             "The quick brown fox jumps over the lazy dog while forty-two characters line up exactly, then more words follow."]
    texts.append("a" * 20 + " " + "b" * 22 + " " + "c" * 40)  # 84 chars; best two-line wrap is 43 + 40
    for i in range(30):
        texts.append(" ".join(["abcdefghij"[: 3 + (i + k) % 8] for k in range(18)]) + ".")
    cues = subtitles.build_cues([{"text": t, "start": n * 10.0, "end": n * 10.0 + 9} for n, t in enumerate(texts)], subs)
    assert all(len(c["lines"]) <= 2 and all(len(line) <= 42 for line in c["lines"]) for c in cues)
    assert " ".join(c["text"] for c in cues).split() == " ".join(texts).split()


def test_licence_refusal_from_the_recogniser_is_reported(cfg, tmp_path):
    def handler(request):
        if request.url.path == "/v1/audio/transcriptions":
            return httpx.Response(403, json={"detail": {"code": "model_licence_required",
                                                        "message": "Accept the licence first."}})
        return FakeVoiceStudio()(request)
    folder = prod.create(cfg, brand_id="ascend", project="x", text="Be still.", mode="NARRATE",
                         content_type="devotional", exports=["wav", "srt"])
    with Engine("http://x", transport=httpx.MockTransport(handler)) as c:
        out = prod.render(cfg, folder, c)
    assert "403" in out["subtitles"]["reason"] and "model_licence_required" in out["subtitles"]["reason"]


def _speech_track(segments, sr=48000):
    import numpy as np
    total = max(e for _, e in segments) + 1.0
    audio = np.zeros(int(total * sr), dtype="float32")
    for s, e in segments:
        t = np.arange(int((e - s) * sr)) / sr
        audio[int(s * sr): int(s * sr) + len(t)] = 0.3 * np.sin(2 * np.pi * 200 * t)
    return audio


def _check_case(shift=0.0, early=0.6):
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "asr_tolerance_s": 0.25}
    passage = ["The river carried salt and cloth.", "Towns grew at the crossings."]
    timeline, t, segments = [], 0.3, []
    for _ in range(6):  # the same passage repeated, as in the long verification script
        for text in passage:
            d = len(text.split()) * 0.4
            timeline.append({"text": text, "start": t, "end": t + d})
            segments.append((t, t + d))
            t += d + 0.6
    cues = subtitles.build_cues([{**x, "start": x["start"] + shift, "end": x["end"] + shift} for x in timeline], subs)
    words = []
    for x in timeline:  # a small recogniser: right words, but starts placed early inside the pause
        ws = x["text"].split()
        step = (x["end"] - x["start"]) / len(ws)
        for k, w in enumerate(ws):
            s = x["start"] + k * step
            words.append({"word": w, "start": s - (early if k == 0 else 0), "end": s + step})
    audio = _speech_track(segments)
    return subtitles.verify(cues, len(audio) / 48000, subs, words, audio=audio)


def test_checker_accepts_correct_timing_despite_repeats_and_early_word_starts():
    # Regression: global matching paired cues with the wrong repetition (120 s off) and early
    # recogniser word starts were read as timing errors, so correct subtitles were flagged.
    result = _check_case()
    assert result["status"] == "verified", result["problems"]


def test_checker_still_catches_drifted_subtitles():
    result = _check_case(shift=0.6)
    assert result["status"] == "unverified" and any("from the speech" in p for p in result["problems"])


def test_recheck_reruns_the_timing_check_without_touching_the_master(cfg, client):
    folder = prod.create(cfg, brand_id="poza-digital", project="demo", text=SCRIPT, mode="NARRATE",
                         content_type="sports", exports=["wav", "srt"])
    out = prod.render(cfg, folder, client)
    before = {k: _sha(folder / v) for k, v in out["files"].items()}
    again = prod.recheck_subtitles(cfg, folder, client)
    assert again["status"] == "unverified" and "404" in again["reason"]
    assert Path(again["report"]).exists()
    assert {k: _sha(folder / v) for k, v in out["files"].items()} == before


def test_mid_sentence_split_moves_to_the_recognised_word_and_lone_common_words_are_notes():
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "asr_tolerance_s": 0.25}
    text = ("When the first motor roads were cut through the forest the map of the country began "
            "to change and the towns along the road grew quickly.")
    cues = subtitles.build_cues([{"text": text, "start": 1.0, "end": 9.0}], subs)
    assert len(cues) >= 2 and cues[1]["estimated_split"]
    ws = text.split()
    # Real speech: the first half is spoken slowly, so the true split is 1.4 s after the estimate.
    est = cues[1]["start"]
    first_second = cues[1]["text"].split()[0]
    k = ws.index(first_second)
    words, t = [], 1.0
    for i, w in enumerate(ws):
        d = (est + 1.4 - 1.0) / k if i < k else (9.0 - est - 1.4) / (len(ws) - k)
        words.append({"word": w, "start": t, "end": t + d})
        t += d
    words.append({"word": "the", "start": cues[0]["start"] - 1.2, "end": cues[0]["start"] - 1.1})
    assert subtitles.refine_splits(cues, words) == 1
    assert abs(cues[1]["start"] - (est + 1.4)) < 0.02 and cues[1]["split_source"] == "recognised"
    after = subtitles.verify(cues, 10.0, subs, words)
    assert after["status"] == "verified", after["problems"]


def _split_case(sentence, skip=(), est_shift=0.0):
    """One sentence split in two; recognised words as spoken, minus any the recogniser skipped."""
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "asr_tolerance_s": 0.25}
    cues = subtitles.build_cues([{"text": sentence, "start": 0.0, "end": len(sentence.split()) * 0.4}], subs)
    ws = sentence.split()
    words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, w in enumerate(ws) if i not in skip]
    true_start = ws.index(cues[1]["text"].split()[0]) * 0.4
    cues[0]["end"] = cues[1]["start"] = true_start + est_shift
    return subtitles, cues, words, true_start


def test_split_is_left_alone_when_the_recognised_words_do_not_anchor_it():
    # Regression (First Read cue 17/18): the recogniser skipped the words at the split and the
    # nearest "the" elsewhere pulled the boundary 1.3 s early.
    sentence = ("Editors replace this text in the Editorial Desk and the layout follows whatever they "
                "write on the page every single week.")
    subtitles, cues, words, true_start = _split_case(sentence)
    k = len(cues[0]["text"].split())
    subtitles_, cues, words, true_start = _split_case(sentence, skip=set(range(k - 1, k + 3)))
    est = cues[1]["start"]
    assert subtitles.refine_splits(cues, words) == 0 and cues[1]["start"] == est


def test_split_moves_only_with_an_anchored_match_not_the_nearest_common_word():
    # Regression (long cue 156/157): "a" matched the "a" of "a hill" instead of "a river".
    sentence = ("Some names come from local languages and describe a hill or a tree while others "
                "describe a river crossing that people used.")
    subtitles, cues, words, true_start = _split_case(sentence, est_shift=0.5)
    subtitles.refine_splits(cues, words)
    assert abs(cues[1]["start"] - true_start) < 0.05


def test_split_is_not_moved_by_a_pair_heard_seconds_apart():
    # Regression (First Read cue 18): the full-file transcript skipped a sentence, leaving
    # "desk" at 51.40 and a stray "the" at 54.36 adjacent; they anchored a 2-second move
    # that left a 0.21 s cue, which the checker then passed.
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "hard_max_cps": 30,
            "min_problem_cue_s": 0.5, "asr_tolerance_s": 0.25}
    cues = [{"index": 1, "text": "Editors replace this text in the Editorial Desk", "lines": ["x"],
             "start": 49.0, "end": 52.30, "estimated_split": True},
            {"index": 2, "text": "the layout follows whatever they write.", "lines": ["x"],
             "start": 52.30, "end": 54.607, "estimated_split": True}]
    words = [{"word": w, "start": 49.0 + i * 0.3, "end": 49.25 + i * 0.3}
             for i, w in enumerate("Editors replace this text in the Editorial".split())]
    words += [{"word": "desk", "start": 51.20, "end": 51.40}, {"word": "the", "start": 54.36, "end": 54.45},
              {"word": "a", "start": 55.00, "end": 55.1}]
    assert subtitles.refine_splits(cues, words, min_cue_s=0.8, max_rate_cps=30) == 0
    assert cues[1]["start"] == 52.30
    # And a cue squeezed that short, or with its words missing, is a problem, not a note.
    squeezed = [dict(cues[0], end=54.40), dict(cues[1], start=54.40)]
    result = subtitles.verify(squeezed, 56.0, subs, words)
    assert result["status"] == "unverified"
    assert any("can't be right" in p for p in result["problems"])
    assert any("recognised inside it" in p for p in subtitles.verify(cues, 56.0, subs, words)["problems"])


def test_a_cue_the_full_transcript_skipped_is_confirmed_by_listening_to_it_alone():
    import subtitles
    subs = {"max_line_chars": 42, "max_lines": 2, "min_cue_s": 0.8, "max_cps": 21, "hard_max_cps": 30,
            "min_problem_cue_s": 0.5, "asr_tolerance_s": 0.25}
    cues = [{"index": 1, "text": "From Example Research Institute, placeholder.", "lines": ["x"],
             "start": 1.0, "end": 3.5}]
    words = [{"word": "unrelated", "start": 5.0, "end": 5.3}]
    assert subtitles.verify(cues, 6.0, subs, words)["status"] == "unverified"
    heard = [{"word": w, "start": 0, "end": 0} for w in "From example research institute placeholder".split()]
    ok = subtitles.verify(cues, 6.0, subs, words, relisten=lambda s, e: heard)
    assert ok["status"] == "verified" and "confirmed by listening" in ok["notes"][0]
    wrong = subtitles.verify(cues, 6.0, subs, words, relisten=lambda s, e: [{"word": "hello", "start": 0, "end": 0}])
    assert wrong["status"] == "unverified"
