"""MCP tools that let Claude narrate in a POZA brand voice (stdio transport)."""
from __future__ import annotations

import asyncio
import json
import uuid

from mcp.server.fastmcp import FastMCP

import narrate as core

mcp = FastMCP("POZA AUDIO", instructions=(
    "Narrate scripts in a POZA brand voice. Call list_brands, then narrate_script. Long scripts "
    "return a job_id: call narration_status until it is done. Always tell the user the saved file "
    "path and any length warning. Voices are synthetic."))
WAIT_S = 45  # answer within a client's tool timeout; longer renders carry on as a job
_jobs: dict[str, dict] = {}
_lock = asyncio.Lock()  # the CPU can render one script at a time


async def _run(job_id: str, args: tuple, fallback: bool) -> None:
    job = _jobs[job_id]

    def progress(done, total):
        job["progress"] = f"section {done} of {total}"

    async with _lock:
        job["status"] = "running"
        try:
            job["result"] = await asyncio.to_thread(
                core.narrate, *args, use_fallback=fallback, progress=progress)
            job["status"] = "done"
        except Exception as e:  # reported to the caller, never lost in a task
            job.update(status="failed", error=str(e) or type(e).__name__)


def _view(job_id: str) -> str:
    return json.dumps({"job_id": job_id, **{k: v for k, v in _jobs[job_id].items() if k != "task"}})


@mcp.tool(title="List brand voices and presets")
def list_brands() -> str:
    """Brand profiles (id, style, voice, writing tips) and production presets (id, length)."""
    cfg = core.load_config()
    return json.dumps({
        "brands": {k: {f: b[f] for f in ("name", "style", "engine", "voice", "writing_tips")}
                   for k, b in cfg["brands"].items()},
        "presets": {k: {f: p[f] for f in ("name", "min_s", "max_s")}
                    for k, p in cfg["presets"].items()},
        "output_root": cfg["output_root"]})


@mcp.tool(title="Narrate a script in a brand voice")
async def narrate_script(brand: str, preset: str, script: str, title: str = "",
                         use_fallback_voice: bool = False) -> str:
    """Render a script and save a WAV in the brand's project folder.

    Args:
        brand: Brand id from list_brands, e.g. "liberia-unchained".
        preset: Preset id from list_brands, e.g. "short-60s".
        script: The words to speak. A blank line makes a pause.
        title: Short title used in the file name.
        use_fallback_voice: Use the KittenTTS voice instead of the main one.
    """
    cfg = core.load_config()
    core.pick(cfg["brands"], brand, "brand")
    core.pick(cfg["presets"], preset, "preset")
    job_id = uuid.uuid4().hex[:8]
    _jobs[job_id] = {"status": "queued"}
    task = asyncio.create_task(_run(job_id, (brand, preset, script, title), use_fallback_voice))
    _jobs[job_id]["task"] = task  # keep a reference so it is not collected mid-render
    await asyncio.wait({task}, timeout=WAIT_S)
    return _view(job_id)


@mcp.tool(title="Check a narration job")
def narration_status(job_id: str) -> str:
    """Status of a narrate_script job: queued, running, done or failed."""
    if job_id not in _jobs:
        raise ValueError(f"No job {job_id!r} since this server started. Finished files stay on disk.")
    return _view(job_id)


if __name__ == "__main__":
    mcp.run()
