"""POZA AUDIO productions: create, approve, render, regenerate, master and export.

Folder (owner-approved layout, never overwritten):

    <output_root>/<brand>/<project>/<YYYY-MM-DD>/<slug>[-v2]/
        source/         the original script, untouched, read-only, with its sha256
        script/         current.md (the text being narrated) and script.json (mode, approval, editorial)
        sections/       sNN-<id>-takeNN.wav (48 kHz) + .json timings, one file per take
        master/         <slug>[-rN].wav/.mp3/.m4a/.srt/.txt/.md/.json  (rN after a regeneration)
        publish-rN.txt  suggested publication description with the AI disclosure
        production.json state and metadata (updated in place, atomically)
        control.json    pause / cancel requests from another window or from Claude
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import time
from pathlib import Path

import numpy as np
import soundfile as sf

import audio
import ingest
import licensing
import pronunciation
import scripts
import subtitles
from common import (ProductionError, Refused, brand as get_brand, now_iso, read_json, slug, today,
                    write_bytes, write_json)

SCHEMA = "poza-audio-production/1"
AUDIO_FORMATS = ("wav", "mp3", "m4a")


# ── helpers ────────────────────────────────────────────────────────────────

def _state_path(folder: Path) -> Path:
    return Path(folder) / "production.json"


def load(folder: Path) -> dict:
    p = _state_path(folder)
    if not p.exists():
        raise ProductionError(f"{folder} is not a POZA AUDIO production.")
    return read_json(p)


def save(folder: Path, state: dict) -> None:
    state["updated_at"] = now_iso()
    write_json(_state_path(folder), state)


def _new_folder(cfg: dict, brand_id: str, project: str, title: str) -> Path:
    base = Path(cfg["output_root"]) / brand_id / slug(project) / today()
    name = slug(title)
    for n in range(1, 1000):
        folder = base / (name if n == 1 else f"{name}-v{n}")
        try:
            folder.mkdir(parents=True, exist_ok=False)
            return folder
        except FileExistsError:
            continue
    raise ProductionError("Too many productions with this name today.")


def _read_only(path: Path) -> None:
    os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


def voice_for(cfg: dict, brand_id: str, use_fallback: bool) -> dict:
    b = get_brand(cfg, brand_id)
    v = b["fallback"] if use_fallback else b
    return {"engine": v["engine"], "voice": v["voice"], "speed": v["speed"],
            "effect_preset": b["effect_preset"], "gap_scale": b.get("gap_scale", 1.0),
            "fallback": use_fallback}


def rtf(cfg: dict, engine: str) -> float:
    """Seconds of work per second of audio: measured average, else the benchmark figure."""
    stats = Path(cfg["output_root"]) / "_poza" / "speed.json"
    if stats.exists():
        rec = read_json(stats).get(engine)
        if rec and rec.get("runs"):
            return rec["rtf"]
    return cfg["speed_estimates"].get(engine, 1.0)


def _record_speed(cfg: dict, engine: str, work_s: float, audio_s: float) -> None:
    if audio_s < 3:
        return
    stats = Path(cfg["output_root"]) / "_poza" / "speed.json"
    data = read_json(stats) if stats.exists() else {}
    rec = data.get(engine, {"rtf": cfg["speed_estimates"].get(engine, 1.0), "runs": 0})
    n = min(rec["runs"], 9)  # rolling average over about the last ten sections
    rec = {"rtf": round((rec["rtf"] * n + work_s / audio_s) / (n + 1), 3), "runs": rec["runs"] + 1}
    data[engine] = rec
    write_json(stats, data)


def check_resources(cfg: dict) -> dict:
    root = Path(cfg["output_root"])
    probe = root if root.exists() else next((p for p in root.parents if p.exists()), Path.cwd())
    free_gb = shutil.disk_usage(probe).free / 1e9
    if free_gb < cfg["resources"]["min_free_disk_gb"]:
        raise ProductionError(f"Only {free_gb:.1f} GB free on the output drive (minimum "
                              f"{cfg['resources']['min_free_disk_gb']} GB). Free some space, then retry.")
    out = {"free_disk_gb": round(free_gb, 1)}
    try:
        import psutil  # optional; VoiceStudio's environment ships it
        ram = psutil.virtual_memory().available / 1e9
        out["free_ram_gb"] = round(ram, 1)
        if ram < cfg["resources"]["min_free_ram_gb"]:
            raise ProductionError(f"Only {ram:.1f} GB of memory is free. Close other programs, then retry.")
    except ImportError:
        pass
    return out


def _control(folder: Path) -> str:
    p = Path(folder) / "control.json"
    if not p.exists():
        return ""
    try:
        return read_json(p).get("action", "")
    except (ValueError, OSError):
        return ""


def request(folder: Path, action: str) -> None:
    """Ask a running render to pause (after the current section) or cancel (after the current sentence)."""
    if action not in ("pause", "cancel", ""):
        raise ProductionError("Action must be pause or cancel.")
    write_json(Path(folder) / "control.json", {"action": action, "at": now_iso()})


# ── create and approve ─────────────────────────────────────────────────────

def create(cfg: dict, *, brand_id: str, project: str, text: str | None = None, file: Path | None = None,
           title: str = "", mode: str | None = None, content_type: str = "other",
           voice_preset: str = "explainer", loudness: str | None = None, exports: list[str] | None = None,
           requested_by: str = "", auto_explicit: bool = False, use_fallback: bool = False,
           supplied: bool | None = None) -> Path:
    get_brand(cfg, brand_id)
    if voice_preset not in cfg["voice_presets_detail"]:
        raise ProductionError(f"Unknown preset {voice_preset!r}. Choose one of: {', '.join(cfg['voice_presets_detail'])}.")
    loudness = loudness or cfg["voice_presets"].get(voice_preset, "standard")
    if loudness not in cfg["loudness_presets"]:
        raise ProductionError(f"Unknown loudness preset {loudness!r}. Choose one of: {', '.join(cfg['loudness_presets'])}.")
    exports = list(dict.fromkeys(exports or cfg["exports"]["default"]))
    bad = set(exports) - set(cfg["exports"]["available"])
    if bad:
        raise ProductionError(f"Unknown export {', '.join(sorted(bad))}. Choose from {', '.join(cfg['exports']['available'])}.")
    voice = voice_for(cfg, brand_id, use_fallback)
    licensing.check(voice["engine"])  # fail before any work is done

    if file is not None:
        kind, raw_text = ingest.read_file(file)
        source_name, source_bytes = Path(file).name, Path(file).read_bytes()
    elif text is not None and text.strip():
        kind, raw_text = "text", ingest.normalize_newlines(text)
        source_name, source_bytes = "script.md", text.encode("utf-8")
    else:
        raise ProductionError("Give a script: typed text or a .txt, .md or .srt file.")
    supplied = (file is not None or mode in (None, "NARRATE", "narrate")) if supplied is None else supplied
    parsed = ingest.parse(raw_text, kind, title=title, target_seconds=cfg["sections"]["target_seconds"],
                          max_chars=cfg["sections"]["max_utterance_chars"])
    title = title or parsed["title"] or Path(source_name).stem
    record = scripts.new_record(raw_text, mode=mode, supplied=supplied, content_type=content_type, cfg=cfg,
                                requested_by=requested_by, auto_explicit=auto_explicit)

    folder = _new_folder(cfg, brand_id, project, title)
    src = folder / "source" / source_name
    write_bytes(src, source_bytes, create_only=True)
    write_bytes(src.with_name(src.name + ".sha256"),
                f"{hashlib.sha256(source_bytes).hexdigest()}  {source_name}\n".encode(), create_only=True)
    _read_only(src)
    write_bytes(folder / "script" / "current.md", raw_text.encode("utf-8"))
    state = {
        "schema": SCHEMA, "created_at": now_iso(), "status": "",
        "brand": brand_id, "brand_name": get_brand(cfg, brand_id)["name"], "project": project, "title": title,
        "slug": folder.name, "source": {"file": f"source/{source_name}", "kind": kind,
                                         "sha256": hashlib.sha256(source_bytes).hexdigest()},
        "script": record, "voice": voice, "voice_preset": voice_preset, "loudness_preset": loudness,
        "exports": exports, "parsed": parsed,
        "sections": [{"number": s["number"], "id": s["id"], "title": s["title"], "status": "pending",
                      "takes": [], "selected": None} for s in parsed["sections"]],
        "revisions": [], "events": [],
    }
    state["status"] = "ready" if record["status"] == "approved" else "awaiting-approval"
    _event(state, "created", mode=record["mode"], content_type=content_type)
    save(folder, state)
    return folder


def _event(state: dict, what: str, **info) -> None:
    state.setdefault("events", []).append({"at": now_iso(), "event": what, **info})


def edit_script(cfg: dict, folder: Path, text: str, *, by: str) -> dict:
    """Replace a DRAFT's text (Claude's rewrite or the owner's edits). Clears any approval."""
    text = ingest.normalize_newlines(text)
    state = load(folder)
    if state["script"]["mode"] == "NARRATE":
        raise Refused("NARRATE scripts are narrated as supplied and are not rewritten.")
    parsed = ingest.parse(text, "text", title=state["title"], target_seconds=cfg["sections"]["target_seconds"],
                          max_chars=cfg["sections"]["max_utterance_chars"])
    write_bytes(Path(folder) / "script" / "current.md", text.encode("utf-8"))
    state["parsed"] = parsed
    state["sections"] = [{"number": s["number"], "id": s["id"], "title": s["title"], "status": "pending",
                          "takes": [], "selected": None} for s in parsed["sections"]]
    state["script"] = {**state["script"], "status": "draft", "approved_by": "", "approved_at": "",
                       "text_sha256": scripts.text_hash(text), "editorial": None}
    state["status"] = "awaiting-approval"
    _event(state, "script-edited", by=by)
    save(folder, state)
    return state


def current_text(folder: Path) -> str:
    # Bytes, not read_text(): no newline translation, so the text hashes as it was approved.
    return (Path(folder) / "script" / "current.md").read_bytes().decode("utf-8")


def approve(folder: Path, *, by: str) -> dict:
    state = load(folder)
    state["script"] = scripts.approve(state["script"], current_text(folder), by=by)
    if state["status"] == "awaiting-approval":
        state["status"] = "ready"
    _event(state, "script-approved", by=by)
    save(folder, state)
    return state


def verify_editorially(folder: Path, *, by: str, sources: list[str], notes: str = "") -> dict:
    state = load(folder)
    state["script"] = scripts.verify_editorially(state["script"], by=by, sources=sources, notes=notes)
    _event(state, "editorial-verified", by=by, sources=len(sources))
    save(folder, state)
    return state


# ── estimates and status ───────────────────────────────────────────────────

def estimate(cfg: dict, state: dict) -> dict:
    speed = state["voice"]["speed"] or 1.0
    per = {s["number"]: sum(len(u["text"].split()) for u in s["utterances"]) / ingest.WORDS_PER_SECOND / speed
           for s in state["parsed"]["sections"]}
    todo = sum(per[s["number"]] for s in state["sections"] if s["status"] != "done")
    factor = rtf(cfg, state["voice"]["engine"])
    return {"audio_s": round(sum(per.values()), 1), "remaining_audio_s": round(todo, 1),
            "remaining_work_s": round(todo * factor + 5 * len(state["sections"]), 0), "rtf": factor}


def status(cfg: dict, folder: Path) -> dict:
    state = load(folder)
    done = sum(s["status"] == "done" for s in state["sections"])
    last = state["revisions"][-1] if state["revisions"] else None
    return {"folder": str(folder), "title": state["title"], "brand": state["brand_name"],
            "status": state["status"], "mode": state["script"]["mode"],
            "script_status": state["script"]["status"], "content_type": state["script"]["content_type"],
            "editorial_verified": bool(state["script"].get("editorial")),
            "sections_done": done, "sections_total": len(state["sections"]),
            "progress": state.get("progress", ""), "estimate": estimate(cfg, state),
            "last_revision": last}


# ── render ─────────────────────────────────────────────────────────────────

def _gap_seconds(gap, cfg: dict, voice: dict) -> float:
    pacing = cfg["pacing"]
    if isinstance(gap, (int, float)):
        return gap / 1000
    ms = {"sentence": pacing["sentence_gap_ms"], "paragraph": pacing["paragraph_gap_ms"],
          "section": 0}[gap]
    return ms * voice["gap_scale"] / 1000


def _render_section(cfg, folder, state, section, client, lex, on_sentence, cancelled) -> bool:
    voice = state["voice"]
    pieces, timeline, t, sr_out = [], [], 0.0, audio.RATE
    started = time.perf_counter()
    utts = section["utterances"]
    for i, u in enumerate(utts):
        if cancelled():
            return False
        spoken = pronunciation.respell(u["text"], lex)
        wav, sr = client.speak(spoken, engine=voice["engine"], voice=voice["voice"], speed=voice["speed"],
                               effect_preset=voice["effect_preset"])
        wav = audio.to_rate(audio.trim(wav, sr), sr)
        if wav.size == 0:
            raise ProductionError(f"VoiceStudio returned silence for: {u['text'][:60]}")
        timeline.append({"text": u["text"], "start": round(t, 4), "end": round(t + len(wav) / sr_out, 4)})
        pieces.append(wav)
        t += len(wav) / sr_out
        if i + 1 < len(utts):
            gap = audio.silence(_gap_seconds(u["gap"], cfg, voice), sr_out)
            pieces.append(gap)
            t += len(gap) / sr_out
        on_sentence(i + 1, len(utts))
    data = np.concatenate(pieces)
    entry = next(s for s in state["sections"] if s["number"] == section["number"])
    take = len(entry["takes"]) + 1
    name = f"s{section['number']:02d}-{section['id']}-take{take:02d}"
    write_bytes(Path(folder) / "sections" / f"{name}.wav", audio.wav_bytes(data, sr_out), create_only=True)
    write_json(Path(folder) / "sections" / f"{name}.json",
               {"section": section["number"], "id": section["id"], "take": take, "timeline": timeline,
                "seconds": round(len(data) / sr_out, 3), "voice": voice, "rendered_at": now_iso()},
               create_only=True)
    work = time.perf_counter() - started
    entry["takes"].append({"take": take, "file": f"sections/{name}.wav", "seconds": round(len(data) / sr_out, 3),
                           "work_s": round(work, 1), "at": now_iso(), "voice": f"{voice['engine']}/{voice['voice']}"})
    entry["selected"] = take
    entry["status"] = "done"
    _record_speed(cfg, voice["engine"], work, len(data) / sr_out)
    return True


def render(cfg: dict, folder: Path, client, *, progress=lambda msg: None, only: list[int] | None = None) -> dict:
    """Render every section not done yet (or just ``only``), then master and export.

    Safe to stop at any time: finished sections are saved; Ctrl+C or a cancel
    request leaves the production resumable with ``render`` (retry).
    """
    folder = Path(folder)
    state = load(folder)
    scripts.check_ready(state["script"], current_text(folder), cfg)
    licence = licensing.check(state["voice"]["engine"])
    resources = check_resources(cfg)
    client.health()
    if _control(folder):
        request(folder, "")
    lex = pronunciation.lexicon()
    sections = {s["number"]: s for s in state["parsed"]["sections"]}
    todo = [s for s in state["sections"] if (only and s["number"] in only) or (not only and s["status"] != "done")]
    state.update(status="rendering", progress="")
    _event(state, "render-started", sections=[s["number"] for s in todo], resources=resources)
    save(folder, state)
    try:
        for n, entry in enumerate(todo, 1):
            if _control(folder) == "pause":
                state["status"] = "paused"
                _event(state, "paused")
                save(folder, state)
                return status(cfg, folder)
            label = f"section {entry['number']} ({n} of {len(todo)})"

            def on_sentence(i, total, label=label):
                state["progress"] = f"{label}, sentence {i} of {total}"
                progress(state["progress"])

            ok = _render_section(cfg, folder, state, sections[entry["number"]], client, lex, on_sentence,
                                 lambda: _control(folder) == "cancel")
            if not ok:
                state["status"] = "cancelled"
                _event(state, "cancelled", section=entry["number"])
                save(folder, state)
                return status(cfg, folder)
            save(folder, state)
    except KeyboardInterrupt:
        state["status"] = "interrupted"
        _event(state, "interrupted")
        save(folder, state)
        raise
    except Exception as e:
        state["status"] = "failed"
        _event(state, "failed", error=str(e)[:300])
        save(folder, state)
        raise
    return finish(cfg, folder, client, licence=licence)


def regenerate(cfg: dict, folder: Path, client, sections_: list[int], *, progress=lambda m: None) -> dict:
    """New takes for the given section numbers only, then a new master revision."""
    state = load(folder)
    numbers = {s["number"] for s in state["sections"]}
    bad = [n for n in sections_ if n not in numbers]
    if bad:
        raise ProductionError(f"No section {bad[0]}; this production has sections 1 to {len(numbers)}.")
    if any(s["status"] != "done" for s in state["sections"] if s["number"] not in sections_):
        raise ProductionError("Finish the other sections first (retry), then regenerate.")
    return render(cfg, folder, client, progress=progress, only=sections_)


def select_take(folder: Path, section: int, take: int) -> dict:
    state = load(folder)
    entry = next((s for s in state["sections"] if s["number"] == section), None)
    if not entry or not any(t["take"] == take for t in entry["takes"]):
        raise ProductionError(f"Section {section} has no take {take}.")
    entry["selected"] = take
    _event(state, "take-selected", section=section, take=take)
    save(folder, state)
    return state


# ── master and export ──────────────────────────────────────────────────────

def disclosure(cfg: dict, licence: dict, extra: list[str] | None = None) -> list[str]:
    lines = [cfg["disclosure"]]
    if licence.get("supplementary_disclosure"):
        lines.append(licence["supplementary_disclosure"])
    lines += [x for x in (extra or []) if x]
    return lines


def _relistener(client, audio_data, sr: int):
    """Transcribe one cue's stretch of the master on its own (padding 0.2 s each side)."""
    def relisten(start: float, end: float):
        lo, hi = max(0, int((start - 0.2) * sr)), min(len(audio_data), int((end + 0.2) * sr))
        if hi <= lo:
            return None
        try:
            return client.words(audio.wav_bytes(audio_data[lo:hi], sr, "PCM_16"))
        except Exception:
            return None
    return relisten


def finish(cfg: dict, folder: Path, client, *, licence: dict | None = None) -> dict:
    folder = Path(folder)
    state = load(folder)
    if any(s["status"] != "done" for s in state["sections"]):
        raise ProductionError("Some sections are not rendered yet; run retry first.")
    scripts.check_ready(state["script"], current_text(folder), cfg)
    licence = licence or licensing.check(state["voice"]["engine"])  # the export gate
    pacing = cfg["pacing"]
    voice = state["voice"]
    gap = pacing["section_gap_ms"] * voice["gap_scale"] / 1000
    parts, timeline, t = [audio.silence(pacing["lead_in_ms"] / 1000, audio.RATE)], [], pacing["lead_in_ms"] / 1000
    takes_used = []
    for i, entry in enumerate(state["sections"]):
        take = next(x for x in entry["takes"] if x["take"] == entry["selected"])
        wav, sr = sf.read(folder / take["file"], dtype="float32")
        meta = read_json((folder / take["file"]).with_suffix(".json"))
        for u in meta["timeline"]:
            timeline.append({"text": u["text"], "start": t + u["start"], "end": t + u["end"], "section": entry["number"]})
        parts.append(wav)
        t += len(wav) / sr
        if i + 1 < len(state["sections"]):
            parts.append(audio.silence(gap, audio.RATE))
            t += gap
        takes_used.append({"section": entry["number"], "take": take["take"], "file": take["file"]})
    parts.append(audio.silence(pacing["tail_ms"] / 1000, audio.RATE))
    raw = np.concatenate(parts)
    target = cfg["loudness_presets"][state["loudness_preset"]]
    mastered, levels = audio.master(raw, lufs=target["lufs"], true_peak_db=target["true_peak_db"])
    duration = len(mastered) / audio.RATE

    revision = len(state["revisions"]) + 1
    base = state["slug"] if revision == 1 else f"{state['slug']}-r{revision}"
    mdir = folder / "master"
    mdir.mkdir(exist_ok=True)
    work = mdir / f".{base}.master.wav"
    work.unlink(missing_ok=True)
    sf.write(work, mastered, audio.RATE, subtype="FLOAT")
    disclosures = disclosure(cfg, licence)
    tags = {"title": state["title"], "artist": state["brand_name"], "album": state["project"],
            "date": state["created_at"][:10], "comment": " ".join(disclosures),
            "AI_DISCLOSURE": disclosures[0], "encoded_by": "POZA AUDIO"}
    files, achieved = {}, {}
    try:
        for fmt in state["exports"]:
            if fmt in AUDIO_FORMATS:
                out = audio.export(work, mdir / f"{base}.{fmt}", fmt, tags=tags, cfg_exports=cfg["exports"])
                files[fmt] = str(out.relative_to(folder))
                achieved[fmt] = audio.measure_file(out)
    finally:
        work.unlink(missing_ok=True)

    # Subtitles are built and verified for every master; exported when selected.
    cues = subtitles.build_cues(timeline, cfg["subtitles"])
    words, asr_error = None, "no WAV export to check against"
    if "wav" in files:
        try:
            words = client.words((folder / files["wav"]).read_bytes())
            asr_error = getattr(client, "words_error", "")
        except Exception as e:
            words, asr_error = None, f"transcription failed: {e}"[:200]
    subtitles.refine_splits(cues, words, mastered, audio.RATE, min_cue_s=cfg["subtitles"]["min_cue_s"],
                            max_rate_cps=cfg["subtitles"]["hard_max_cps"])
    check = subtitles.verify(cues, duration, cfg["subtitles"], words, asr_error, audio=mastered, sr=audio.RATE,
                             relisten=_relistener(client, mastered, audio.RATE) if words else None)
    if "srt" in state["exports"]:
        write_bytes(mdir / f"{base}.srt", subtitles.to_srt(cues).encode("utf-8"), create_only=True)
        files["srt"] = f"master/{base}.srt"
    text = current_text(folder)
    for fmt in ("txt", "md"):
        if fmt in state["exports"]:
            write_bytes(mdir / f"{base}.{fmt}", text.encode("utf-8"), create_only=True)
            files[fmt] = f"master/{base}.{fmt}"

    in_spec = {fmt: (m["integrated_lufs"] is not None and abs(m["integrated_lufs"] - target["lufs"]) <= target["tolerance_lu"]
                     and m["true_peak_dbtp"] is not None and m["true_peak_dbtp"] <= target["true_peak_db"] + 0.05)
               for fmt, m in achieved.items()}
    lex = pronunciation.lexicon()
    preset = cfg["voice_presets_detail"][state["voice_preset"]]
    length_note = None
    if not preset["min_s"] <= round(duration) <= preset["max_s"]:
        length_note = (f"{duration:.0f} s is outside the {preset['name']} range of "
                       f"{preset['min_s']}-{preset['max_s']} s.")
    metadata = {
        "schema": SCHEMA, "revision": revision, "created_at": now_iso(),
        "title": state["title"], "brand": state["brand_name"], "brand_id": state["brand"], "project": state["project"],
        "duration_s": round(duration, 2), "files": files,
        "voice_profile": {**voice, "brand": state["brand_name"], "synthetic": True, "kind": "stock"},
        "engine": {"id": voice["engine"], "model": licence.get("model")},
        "license": licence, "disclosure": disclosures,
        "script": {k: state["script"].get(k) for k in ("mode", "content_type", "status", "approved_by",
                                                         "approved_at", "editorial", "text_sha256")},
        "source": state["source"],
        "loudness": {"preset": state["loudness_preset"], "target_lufs": target["lufs"],
                     "ceiling_dbtp": target["true_peak_db"], "achieved": achieved, "in_spec": in_spec,
                     "mastering": levels},
        "subtitles": check, "sections": takes_used,
        "pronunciations_applied": {k: lex[k] for k in pronunciation.used_in(text, lex)},
        "length_note": length_note,
    }
    if "json" in state["exports"]:
        write_json(mdir / f"{base}.json", metadata, create_only=True)
        files["json"] = f"master/{base}.json"
        metadata["files"] = files
    publish = (f"{state['title']}\n\n{state['brand_name']}\n\n" + "\n".join(disclosures) + "\n")
    write_bytes(folder / f"publish-r{revision}.txt", publish.encode("utf-8"), create_only=True)
    state["revisions"].append(metadata)
    state["status"] = "done"
    state["progress"] = ""
    _event(state, "mastered", revision=revision, duration_s=round(duration, 1))
    save(folder, state)
    return {"folder": str(folder), "revision": revision, "files": files, "duration_s": round(duration, 1),
            "loudness": {fmt: {**m, "in_spec": in_spec[fmt]} for fmt, m in achieved.items()},
            "subtitles": {k: check[k] for k in ("status", "reason")}, "length_note": length_note,
            "publish_description": f"publish-r{revision}.txt"}


def recheck_subtitles(cfg: dict, folder: Path, client) -> dict:
    """Re-run the subtitle timing check on the latest master without re-rendering anything.

    Useful after the recogniser becomes available. The result is saved as a new file next to
    the master; the master and its SRT are not touched.
    """
    folder = Path(folder)
    state = load(folder)
    if not state["revisions"]:
        raise ProductionError("This production has no master yet.")
    meta = state["revisions"][-1]
    if "wav" not in meta["files"]:
        raise ProductionError("The timing check needs the WAV export of this master.")
    pacing, voice = cfg["pacing"], state["voice"]
    gap = pacing["section_gap_ms"] * voice["gap_scale"] / 1000
    timeline, t = [], pacing["lead_in_ms"] / 1000
    for i, used in enumerate(meta["sections"]):
        take = read_json((folder / used["file"]).with_suffix(".json"))
        timeline += [{"text": u["text"], "start": t + u["start"], "end": t + u["end"]} for u in take["timeline"]]
        t += take["seconds"] + (gap if i + 1 < len(meta["sections"]) else 0)
    cues = subtitles.build_cues(timeline, cfg["subtitles"])
    wav_path = folder / meta["files"]["wav"]
    master_audio, sr = sf.read(wav_path, dtype="float32")
    words = client.words(wav_path.read_bytes())
    subtitles.refine_splits(cues, words, master_audio, sr, min_cue_s=cfg["subtitles"]["min_cue_s"],
                            max_rate_cps=cfg["subtitles"]["hard_max_cps"])
    check = subtitles.verify(cues, len(master_audio) / sr, cfg["subtitles"], words,
                             getattr(client, "words_error", ""), audio=master_audio, sr=sr,
                             relisten=_relistener(client, master_audio, sr) if words else None)
    stamp = now_iso().replace(":", "")[:17]
    out = folder / "master" / f"{Path(meta['files']['wav']).stem}.subtitle-check-{stamp}.json"
    write_json(out, {"revision": meta["revision"], "checked_at": now_iso(), **check}, create_only=True)
    # The re-timed subtitles go beside the original SRT as a new file; nothing is overwritten.
    srt_out = out.with_suffix(".srt")
    write_bytes(srt_out, subtitles.to_srt(cues).encode("utf-8"), create_only=True)
    meta.setdefault("subtitle_rechecks", []).append({"file": str(out.relative_to(folder)), "status": check["status"]})
    save(folder, state)
    return {"folder": str(folder), "revision": meta["revision"], "status": check["status"],
            "reason": check["reason"], "report": str(out), "srt": str(srt_out)}


def find(cfg: dict, *, brand_id: str | None = None, limit: int = 20) -> list[dict]:
    root = Path(cfg["output_root"])
    if not root.exists():
        return []
    paths = sorted(root.glob(f"{brand_id or '*'}/*/*/*/production.json"), key=lambda p: p.stat().st_mtime,
                   reverse=True)[:limit]
    out = []
    for p in paths:
        try:
            s = read_json(p)
        except (ValueError, OSError):
            continue
        out.append({"folder": str(p.parent), "title": s["title"], "brand": s["brand_name"],
                    "status": s["status"], "mode": s["script"]["mode"], "updated_at": s.get("updated_at")})
    return out


def dumps(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False)
