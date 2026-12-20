"""poza-audio MCP server (stdio): natural-language POZA AUDIO productions for Claude.

Register (Git Bash, once):
    claude mcp remove --scope user poza-audio
    claude mcp add --scope user poza-audio -- 'C:\\POZA-DIGITAL\\VoiceStudio-dev\\.venv\\Scripts\\python.exe' 'C:\\POZA-DIGITAL\\VoiceStudio-dev\\poza\\production\\mcp_server.py'

It supersedes the Phase 2 server (poza/voice-library/mcp_server.py), whose
narrate_script tool has no licence, approval or editorial gate.
"""
from __future__ import annotations

import functools
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.fastmcp import FastMCP  # noqa: E402

import cli  # noqa: E402
import firstread  # noqa: E402
import jobqueue  # noqa: E402
import production as prod  # noqa: E402
import pronunciation  # noqa: E402
from common import ProductionError, load_config  # noqa: E402

INSTRUCTIONS = """POZA AUDIO makes brand voiceovers on the owner's PC. Rules set by the owner:
- Script modes. DRAFT (default for a story Claude writes): write the script, call create_production
  with mode DRAFT, show the owner the script and the estimate, and wait. Only call approve_script when
  the owner says it is approved. NARRATE (default for a script the owner supplies): narrate it word for
  word, never rewrite it. AUTO: only when the owner explicitly says AUTO in this request.
- Political, civic and factual news (including every Liberia First Read) needs editorial verification:
  ask the owner who verified it and which sources, then call record_editorial_verification. Never
  invent a verifier or sources. News can't run in AUTO.
- Pick content_type honestly: news, political, civic, factual, sports, devotional, commercial,
  documentary or other. If unsure whether it is news, treat it as news.
- Brands: soccer-attitude, ascend, liberia-unchained, poza-digital, crixworks. Liberia First Read uses
  first_read_* tools (POZA Digital news presenter).
- Several variations = several productions (e.g. three CRIXWORKS reads), each its own folder.
- Rendering runs in the background, one at a time on CPU. Report the folder, files, measured loudness,
  subtitle verification status and any length note. Narration is AI-generated; never claim otherwise."""

mcp = FastMCP("POZA AUDIO", instructions=INSTRUCTIONS)
WAIT_S = 40
_runner: threading.Thread | None = None
_runner_lock = threading.Lock()
_last_error: dict = {}


def _cfg() -> dict:
    return load_config()


def _out(obj) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False)


def _run_queue() -> None:
    cfg = _cfg()
    try:
        with cli.make_client(cfg) as client:
            jobqueue.run(cfg, client)
    except Exception as e:  # surfaced through production_status
        _last_error.update(error=str(e), at=time.time())


def _kick() -> None:
    global _runner
    with _runner_lock:
        if _runner is None or not _runner.is_alive():
            _runner = threading.Thread(target=_run_queue, name="poza-audio-runner", daemon=True)
            _runner.start()


def _queue_and_wait(folder: Path, *, action: str = "render", sections: list[int] | None = None) -> str:
    cfg = _cfg()
    jobqueue.add(cfg, folder, action=action, sections=sections)
    _kick()
    deadline = time.time() + WAIT_S
    while time.time() < deadline and _runner is not None and _runner.is_alive():
        time.sleep(1)
        if prod.load(folder)["status"] in ("done", "failed", "paused", "cancelled"):
            break
    return _status(folder)


def _status(folder: Path) -> str:
    cfg = _cfg()
    st = prod.status(cfg, folder)
    job = next((j for j in reversed(jobqueue.load(cfg)) if j["folder"] == str(folder)), None)
    if job:
        st["job"] = {k: job.get(k) for k in ("id", "status", "error")}
    if _last_error:
        st["runner_error"] = _last_error.get("error")
    return _out(st)


def _guard(fn):
    """Return a refusal or a fixable problem to Claude as a result it can read out."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except ProductionError as e:
            return _out({"error": str(e)})
    return wrapper


@mcp.tool(title="List brands, presets and formats")
def list_brands() -> str:
    """Brand voices, length presets, loudness presets, export formats and script modes."""
    cfg = _cfg()
    return _out({
        "brands": {k: {f: b[f] for f in ("name", "style", "engine", "voice", "writing_tips")}
                   for k, b in cfg["brands"].items()},
        "length_presets": {k: {f: p[f] for f in ("name", "min_s", "max_s")}
                           for k, p in cfg["voice_presets_detail"].items()},
        "loudness_presets": cfg["loudness_presets"], "default_exports": cfg["exports"]["default"],
        "available_exports": cfg["exports"]["available"], "modes": ["DRAFT", "NARRATE", "AUTO"],
        "content_types": cfg["content_types"], "disclosure": cfg["disclosure"]})


@mcp.tool(title="Create a voiceover production")
@_guard
def create_production(brand: str, project: str, script: str = "", file_path: str = "", title: str = "",
                      mode: str = "", content_type: str = "other", preset: str = "explainer",
                      exports: list[str] | None = None, use_fallback_voice: bool = False,
                      owner_explicitly_requested_auto: bool = False) -> str:
    """Create a production; if its script is approved (NARRATE, or AUTO) rendering starts in the background.

    Args:
        brand: soccer-attitude, ascend, liberia-unchained, poza-digital or crixworks.
        project: Project name, e.g. "matchday-previews". Becomes a folder.
        script: Script text (Markdown headings start sections; a blank line is a paragraph pause).
        file_path: Or a .txt, .md or .srt file on the PC.
        title: Short title for file names.
        mode: DRAFT (Claude wrote it; waits for approval), NARRATE (owner supplied it), AUTO (only if
            the owner explicitly asked for AUTO). Empty = NARRATE for a file, DRAFT otherwise.
        content_type: news, political, civic, factual, sports, devotional, commercial, documentary, other.
        preset: ad-30s, short-60s, explainer or longform (sets the loudness preset too).
        exports: Formats from wav, mp3, m4a, srt, txt, md, json. Default wav and mp3.
        use_fallback_voice: Use the brand's KittenTTS backup voice.
        owner_explicitly_requested_auto: True only if the owner said AUTO in this request.
    """
    cfg = _cfg()
    mode = (mode or ("NARRATE" if file_path else "DRAFT")).upper()
    folder = prod.create(cfg, brand_id=brand, project=project, text=script or None,
                         file=Path(file_path) if file_path else None, title=title, mode=mode,
                         content_type=content_type, voice_preset=preset, exports=exports,
                         requested_by="Claude for The Poza", auto_explicit=owner_explicitly_requested_auto,
                         use_fallback=use_fallback_voice, supplied=(mode == "NARRATE"))
    st = prod.status(cfg, folder)
    if st["status"] == "ready":
        try:
            from scripts import check_ready
            check_ready(prod.load(folder)["script"], prod.current_text(folder), cfg)
        except ProductionError as e:
            return _out({**st, "waiting_for": str(e)})
        return _queue_and_wait(folder)
    return _out({**st, "script": prod.current_text(folder),
                 "waiting_for": "the owner's approval of this script"})


@mcp.tool(title="Approve a draft script")
@_guard
def approve_script(folder: str, approved_by: str) -> str:
    """Record the owner's approval of a DRAFT script. Only call after the owner says it is approved."""
    prod.approve(Path(folder), by=approved_by)
    return _status(Path(folder))


@mcp.tool(title="Revise a draft script")
@_guard
def revise_draft(folder: str, script: str) -> str:
    """Replace a DRAFT's text with a revised version. Clears any earlier approval."""
    prod.edit_script(_cfg(), Path(folder), script, by="Claude for The Poza")
    return _status(Path(folder))


@mcp.tool(title="Record editorial verification")
@_guard
def record_editorial_verification(folder: str, verified_by: str, sources: list[str], notes: str = "") -> str:
    """Record who verified news/civic/political/factual content and the sources. Ask the owner; never invent."""
    prod.verify_editorially(Path(folder), by=verified_by, sources=sources, notes=notes)
    return _status(Path(folder))


@mcp.tool(title="Render or resume a production")
@_guard
def render_production(folder: str) -> str:
    """Start, resume or retry rendering (finished sections are kept). Runs in the background."""
    return _queue_and_wait(Path(folder))


@mcp.tool(title="Regenerate sections")
@_guard
def regenerate_sections(folder: str, sections: list[int]) -> str:
    """Re-render only these section numbers as new takes, then make a new master revision."""
    return _queue_and_wait(Path(folder), action="regen", sections=sections)


@mcp.tool(title="Production status")
@_guard
def production_status(folder: str) -> str:
    """Progress, time estimate, and the latest files, loudness and subtitle check."""
    return _status(Path(folder))


@mcp.tool(title="Pause or cancel a production")
@_guard
def control_production(folder: str, action: str) -> str:
    """action "pause" stops after the current section; "cancel" stops after the current sentence."""
    prod.request(Path(folder), action)
    return _status(Path(folder))


@mcp.tool(title="List productions")
def list_productions(brand: str = "") -> str:
    """Recent productions, newest first."""
    return _out(prod.find(_cfg(), brand_id=brand or None))


@mcp.tool(title="Estimate a script")
@_guard
def estimate_script(brand: str, script: str, use_fallback_voice: bool = False) -> str:
    """Words, sections, audio length and processing time for a script, without making anything."""
    import ingest
    cfg = _cfg()
    parsed = ingest.parse(script, "text")
    voice = prod.voice_for(cfg, brand, use_fallback_voice)
    audio_s = parsed["estimated_speech_s"] / voice["speed"]
    return _out({"words": parsed["words"], "sections": len(parsed["sections"]), "audio_s": round(audio_s),
                 "work_s": round(audio_s * prod.rtf(cfg, voice["engine"])), "engine": voice["engine"]})


@mcp.tool(title="Pronunciation registry")
@_guard
def pronunciations(action: str = "list", spelling: str = "", phonetic: str = "", category: str = "",
                   status: str = "", recording_path: str = "", note: str = "", brand: str = "poza-digital",
                   by: str = "The Poza") -> str:
    """Review and edit pronunciations. Only approved entries are used in productions.

    action: list (filter by category/status), add, set (phonetic, recording_path, note, category),
    preview (renders as-written and phonetic clips in a brand voice), approve, reject, review, reopen.
    Approve, reject or change an entry only when the owner says so; never invent a pronunciation as final.
    """
    if action == "list":
        return _out(pronunciation.entries(category=category or None, status=status or None))
    if not spelling:
        raise ProductionError("Give the spelling.")
    if action == "add":
        return _out(pronunciation.add(spelling, category or "personal-name", phonetic=phonetic, by=by, note=note))
    if action == "set":
        changes = {k: v for k, v in (("phonetic", phonetic), ("reference_audio", recording_path),
                                     ("note", note), ("category", category)) if v}
        return _out(pronunciation.update(spelling, by=by, **changes))
    if action == "preview":
        cfg = _cfg()
        with cli.make_client(cfg) as client:
            return _out(cli.preview_pronunciation(cfg, client, spelling, brand))
    target = {"approve": "approved", "reject": "rejected", "review": "in-review", "reopen": "draft"}.get(action)
    if not target:
        raise ProductionError("Unknown action.")
    return _out(pronunciation.set_status(spelling, target, by=by))


@mcp.tool(title="Liberia First Read editions")
@_guard
def first_read_editions() -> str:
    """Editions found in POZA Publishing House output, with approval and narration.md status."""
    return _out(firstread.editions(_cfg()))


@mcp.tool(title="Narrate a Liberia First Read")
@_guard
def first_read_narrate(edition_id: str = "", date: str = "", test_run: bool = False) -> str:
    """Prepare narration.md (drafted from the edition if missing) and create its production.

    Defaults to today's edition. A drafted narration.md waits for approval; every edition needs
    editorial verification before rendering. test_run allows demonstration or unapproved editions.
    """
    cfg = _cfg()
    ed = firstread.prepare(cfg, edition_id=edition_id or None, date=date or None)
    with cli.make_client(cfg) as client:
        out = cli.narrate_first_read(cfg, client, ed, test_run=test_run)
    out["narration_text"] = Path(ed["narration"]).read_text(encoding="utf-8")
    return _out(out)


if __name__ == "__main__":
    mcp.run()
