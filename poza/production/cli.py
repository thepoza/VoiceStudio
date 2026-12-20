"""POZA AUDIO command line. Run from Git Bash with VoiceStudio running:

    .venv/Scripts/python poza/production/cli.py --help

Every command prints JSON. Nothing here overwrites a production file.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import audio  # noqa: E402
import firstread  # noqa: E402
import ingest  # noqa: E402
import jobqueue  # noqa: E402
import licensing  # noqa: E402
import production as prod  # noqa: E402
import pronunciation  # noqa: E402
from common import ProductionError, brand as get_brand, load_config, slug, write_bytes  # noqa: E402
from engine import Engine  # noqa: E402

OWNER = "The Poza"


def make_client(cfg: dict, transport=None) -> Engine:
    return Engine(cfg["backend_url"], transport=transport)


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _exports(value: str | None) -> list[str] | None:
    return [x.strip().lower() for x in value.split(",") if x.strip()] if value else None


def preview_pronunciation(cfg: dict, client, spelling: str, brand_id: str) -> dict:
    """Two short clips in the brand voice: as written, and with the phonetic spelling."""
    reg = pronunciation.load()
    entry = pronunciation._find(reg, spelling)
    b = get_brand(cfg, brand_id)
    folder = Path(cfg["output_root"]) / "_poza" / "pronunciation-previews"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = {"spelling": entry["spelling"], "phonetic": entry["phonetic"], "status": entry["status"],
           "reference_audio": entry.get("reference_audio") or None, "files": {}}
    takes = {"as-written": entry["spelling"]}
    if entry.get("phonetic"):
        takes["phonetic"] = entry["phonetic"]
    for name, text in takes.items():
        wav, sr = client.speak(f"{text}.", engine=b["engine"], voice=b["voice"], speed=b["speed"],
                               effect_preset=b["effect_preset"])
        path = folder / f"{slug(entry['spelling'])}-{name}-{brand_id}-{stamp}.wav"
        write_bytes(path, audio.wav_bytes(audio.trim(wav, sr), sr, "PCM_16"), create_only=True)
        out["files"][name] = str(path)
    return out


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="poza-audio", description="POZA AUDIO production workflow")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("brands", help="brand voices, presets and defaults")

    g = sub.add_parser("generate", help="create a production and render it if it is ready")
    g.add_argument("brand")
    g.add_argument("project")
    src = g.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", type=Path)
    src.add_argument("--text")
    g.add_argument("--title", default="")
    g.add_argument("--mode", choices=["DRAFT", "NARRATE", "AUTO"], type=str.upper)
    g.add_argument("--auto", action="store_true", help="confirm that the owner explicitly asked for AUTO")
    g.add_argument("--type", dest="content_type", default="other")
    g.add_argument("--preset", default="explainer", help="ad-30s, short-60s, explainer, longform")
    g.add_argument("--loudness", help="standard or short-form (default follows the preset)")
    g.add_argument("--export", help="comma list: wav,mp3,m4a,srt,txt,md,json (default wav,mp3)")
    g.add_argument("--fallback", action="store_true", help="use the brand's KittenTTS backup voice")
    g.add_argument("--no-render", action="store_true", help="create and queue only")

    b = sub.add_parser("batch", help="one production per script file, rendered one after another")
    b.add_argument("brand")
    b.add_argument("project")
    b.add_argument("paths", nargs="+", type=Path, help="script files or folders of .txt/.md/.srt")
    b.add_argument("--type", dest="content_type", default="other")
    b.add_argument("--preset", default="explainer")
    b.add_argument("--export")
    b.add_argument("--fallback", action="store_true")

    for name, helptext in [("approve", "approve a DRAFT script"), ("render", "render or resume (retry)"),
                           ("recheck", "re-run the subtitle timing check on the latest master"),
                           ("status", "progress, estimate and last result"), ("pause", "pause after this section"),
                           ("cancel", "cancel after this sentence")]:
        p = sub.add_parser(name, help=helptext)
        p.add_argument("folder", type=Path)
        if name == "approve":
            p.add_argument("--by", default=OWNER)

    v = sub.add_parser("verify", help="record editorial verification for news content")
    v.add_argument("folder", type=Path)
    v.add_argument("--by", default=OWNER)
    v.add_argument("--source", action="append", default=[], required=True)
    v.add_argument("--notes", default="")

    e = sub.add_parser("edit", help="replace a DRAFT script's text (clears approval)")
    e.add_argument("folder", type=Path)
    e.add_argument("file", type=Path)
    e.add_argument("--by", default=OWNER)

    r = sub.add_parser("regen", help="regenerate only some sections")
    r.add_argument("folder", type=Path)
    r.add_argument("--section", type=int, nargs="+", required=True)

    t = sub.add_parser("take", help="choose which take of a section the master uses")
    t.add_argument("folder", type=Path)
    t.add_argument("--section", type=int, required=True)
    t.add_argument("--take", type=int, required=True)
    t.add_argument("--remaster", action="store_true")

    ls = sub.add_parser("list", help="recent productions")
    ls.add_argument("--brand")

    es = sub.add_parser("estimate", help="how long a script will take, without making anything")
    es.add_argument("brand")
    es.add_argument("file", type=Path)
    es.add_argument("--fallback", action="store_true")

    q = sub.add_parser("queue", help="list, run or retry queued jobs")
    q.add_argument("action", choices=["list", "run", "retry"])
    q.add_argument("job", nargs="?")

    pr = sub.add_parser("pron", help="pronunciation registry")
    pr.add_argument("action", choices=["list", "add", "set", "approve", "reject", "review", "reopen", "preview"])
    pr.add_argument("spelling", nargs="?")
    pr.add_argument("--category")
    pr.add_argument("--status")
    pr.add_argument("--phonetic")
    pr.add_argument("--recording", help="path to your reference WAV")
    pr.add_argument("--note")
    pr.add_argument("--brand", default="poza-digital")
    pr.add_argument("--by", default=OWNER)

    lc = sub.add_parser("licence", help="licence registry")
    lc.add_argument("action", choices=["list", "check"])
    lc.add_argument("engine", nargs="?")

    fr = sub.add_parser("first-read", help="Liberia First Read narration")
    fr.add_argument("action", choices=["list", "prepare", "narrate"])
    fr.add_argument("--edition")
    fr.add_argument("--date")
    fr.add_argument("--test", action="store_true", help="allow demonstration/unapproved editions as a test run")
    fr.add_argument("--export")
    return ap


def main(argv=None, *, transport=None) -> int:
    a = build_parser().parse_args(argv)
    cfg = load_config()
    try:
        with make_client(cfg, transport) as client:
            _print(dispatch(a, cfg, client))
        return 0
    except ProductionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("stopped: finished sections are saved; run `render FOLDER` to resume.", file=sys.stderr)
        return 130


def _progress(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def dispatch(a, cfg: dict, client):  # noqa: C901 - one branch per command
    if a.cmd == "brands":
        return {"brands": {k: {f: v[f] for f in ("name", "style", "engine", "voice", "speed")}
                           for k, v in cfg["brands"].items()},
                "voice_presets": cfg["voice_presets_detail"], "loudness_presets": cfg["loudness_presets"],
                "exports": cfg["exports"]["default"], "output_root": cfg["output_root"]}
    if a.cmd == "generate":
        folder = prod.create(cfg, brand_id=a.brand, project=a.project, text=a.text, file=a.file, title=a.title,
                             mode=a.mode, content_type=a.content_type, voice_preset=a.preset, loudness=a.loudness,
                             exports=_exports(a.export), requested_by=OWNER, auto_explicit=a.auto,
                             use_fallback=a.fallback)
        st = prod.status(cfg, folder)
        if st["status"] != "ready" or a.no_render:
            return {**st, "next": "approve the script (and verify it if it is news), then render"
                    if st["status"] != "ready" else "queued"}
        return prod.render(cfg, folder, client, progress=_progress)
    if a.cmd == "batch":
        files = []
        for p in a.paths:
            files += sorted(x for x in p.iterdir() if x.suffix.lower() in (".txt", ".md", ".srt")) if p.is_dir() else [p]
        made = []
        for f in files:
            folder = prod.create(cfg, brand_id=a.brand, project=a.project, file=f, content_type=a.content_type,
                                 voice_preset=a.preset, exports=_exports(a.export), requested_by=OWNER,
                                 use_fallback=a.fallback)
            st = prod.status(cfg, folder)
            if st["status"] == "ready":
                jobqueue.add(cfg, folder)
            made.append({"file": str(f), "folder": str(folder), "status": st["status"]})
        return {"created": made, "results": jobqueue.run(cfg, client, progress=_progress)}
    if a.cmd == "approve":
        prod.approve(a.folder, by=a.by)
        return prod.status(cfg, a.folder)
    if a.cmd == "verify":
        prod.verify_editorially(a.folder, by=a.by, sources=a.source, notes=a.notes)
        return prod.status(cfg, a.folder)
    if a.cmd == "edit":
        kind, text = ingest.read_file(a.file)
        prod.edit_script(cfg, a.folder, text, by=a.by)
        return prod.status(cfg, a.folder)
    if a.cmd == "render":
        return prod.render(cfg, a.folder, client, progress=_progress)
    if a.cmd == "regen":
        return prod.regenerate(cfg, a.folder, client, a.section, progress=_progress)
    if a.cmd == "take":
        prod.select_take(a.folder, a.section, a.take)
        return prod.finish(cfg, a.folder, client) if a.remaster else prod.status(cfg, a.folder)
    if a.cmd == "recheck":
        return prod.recheck_subtitles(cfg, a.folder, client)
    if a.cmd == "status":
        return prod.status(cfg, a.folder)
    if a.cmd in ("pause", "cancel"):
        prod.request(a.folder, a.cmd)
        return {"requested": a.cmd, "folder": str(a.folder)}
    if a.cmd == "list":
        return prod.find(cfg, brand_id=a.brand)
    if a.cmd == "estimate":
        kind, text = ingest.read_file(a.file)
        parsed = ingest.parse(text, kind)
        voice = prod.voice_for(cfg, a.brand, a.fallback)
        audio_s = parsed["estimated_speech_s"] / voice["speed"]
        f = prod.rtf(cfg, voice["engine"])
        return {"words": parsed["words"], "sections": len(parsed["sections"]), "audio_s": round(audio_s),
                "work_s": round(audio_s * f), "engine": voice["engine"], "rtf": f}
    if a.cmd == "queue":
        if a.action == "list":
            return jobqueue.load(cfg)
        if a.action == "run":
            return jobqueue.run(cfg, client, progress=_progress)
        if not a.job:
            raise ProductionError("Give the job id to retry.")
        return jobqueue.retry(cfg, a.job)
    if a.cmd == "pron":
        return _pron(a, cfg, client)
    if a.cmd == "licence":
        reg = licensing.load()
        if a.action == "list":
            return {k: {f: v.get(f) for f in ("licence", "commercial", "status", "purposes", "conditions")}
                    for k, v in reg["engines"].items()}
        return licensing.check(a.engine or "")
    if a.cmd == "first-read":
        return _first_read(a, cfg, client)
    raise ProductionError(f"Unknown command {a.cmd}")


def _pron(a, cfg, client):
    if a.action == "list":
        return pronunciation.entries(category=a.category, status=a.status)
    if not a.spelling:
        raise ProductionError("Give the spelling, e.g. pron approve Gbarnga.")
    if a.action == "add":
        return pronunciation.add(a.spelling, a.category or "personal-name", phonetic=a.phonetic or "",
                                 by=a.by, note=a.note or "")
    if a.action == "set":
        changes = {k: v for k, v in (("phonetic", a.phonetic), ("reference_audio", a.recording),
                                     ("note", a.note), ("category", a.category)) if v is not None}
        return pronunciation.update(a.spelling, by=a.by, **changes)
    if a.action == "preview":
        return preview_pronunciation(cfg, client, a.spelling, a.brand)
    status = {"approve": "approved", "reject": "rejected", "review": "in-review", "reopen": "draft"}[a.action]
    return pronunciation.set_status(a.spelling, status, by=a.by)


def _first_read(a, cfg, client):
    if a.action == "list":
        return firstread.editions(cfg)
    ed = firstread.prepare(cfg, edition_id=a.edition, date=a.date)
    if a.action == "prepare":
        return {**ed, "next": "edit narration.md, then run first-read narrate"}
    return narrate_first_read(cfg, client, ed, test_run=a.test, exports=_exports(a.export))


def narrate_first_read(cfg, client, ed: dict, *, test_run: bool, exports=None) -> dict:
    firstread.check_publishable(ed, test_run=test_run)
    over = cfg["brand_overrides"]["liberia-first-read"]
    # A narration.md the owner marked "status: approved" is narrated as written; a draft
    # (for example one POZA AUDIO prepared) waits for approval like any DRAFT script.
    mode = "NARRATE" if ed.get("narration_status") == "approved" else "DRAFT"
    title = f"{'TEST ' if test_run else ''}Liberia First Read {ed['date'] or ed['edition_id']}"
    folder = prod.create(cfg, brand_id=over["brand"], project=firstread.PROJECT, file=Path(ed["narration"]),
                         title=title, mode=mode, content_type=over["content_type"], voice_preset="explainer",
                         loudness=over["loudness"], exports=exports or [*cfg["exports"]["default"], "srt", "json"],
                         requested_by=OWNER)
    st = prod.status(cfg, folder)
    return {**st, "edition": ed["edition_id"], "suggested_sources": ed["sources"],
            "next": ("approve the narration, " if mode == "DRAFT" else "") +
                    "record editorial verification (verify FOLDER --source ...), then render FOLDER"}


if __name__ == "__main__":
    raise SystemExit(main())
