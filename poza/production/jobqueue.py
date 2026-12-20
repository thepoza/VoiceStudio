"""Durable generation queue: one production at a time (the PC renders on CPU).

The queue lives in <output_root>/_poza/queue.json and survives restarts. A
runner holds _poza/runner.lock with a heartbeat; a lock whose heartbeat is
older than STALE_S is treated as left over from a crash.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

import production as prod
from common import ProductionError, now_iso, read_json, write_json

STALE_S = 600


def _paths(cfg: dict) -> tuple[Path, Path]:
    base = Path(cfg["output_root"]) / "_poza"
    return base / "queue.json", base / "runner.lock"


def load(cfg: dict) -> list[dict]:
    q, _ = _paths(cfg)
    return read_json(q)["jobs"] if q.exists() else []


def _save(cfg: dict, jobs: list[dict]) -> None:
    q, _ = _paths(cfg)
    write_json(q, {"jobs": jobs[-500:]})


def add(cfg: dict, folder: Path, *, action: str = "render", sections: list[int] | None = None) -> dict:
    jobs = load(cfg)
    if any(j["folder"] == str(folder) and j["status"] in ("queued", "running") for j in jobs):
        raise ProductionError("This production is already queued.")
    job = {"id": uuid.uuid4().hex[:8], "folder": str(folder), "action": action, "sections": sections or [],
           "status": "queued", "added_at": now_iso(), "error": ""}
    jobs.append(job)
    _save(cfg, jobs)
    return job


def _update(cfg: dict, job_id: str, **changes) -> None:
    jobs = load(cfg)
    for j in jobs:
        if j["id"] == job_id:
            j.update(changes)
    _save(cfg, jobs)


def _lock(cfg: dict) -> bool:
    _, lock = _paths(cfg)
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        try:
            beat = read_json(lock).get("heartbeat", 0)
        except (ValueError, OSError):
            beat = 0
        if time.time() - beat < STALE_S:
            return False
    write_json(lock, {"heartbeat": time.time(), "since": now_iso()})
    return True


def _beat(cfg: dict) -> None:
    _, lock = _paths(cfg)
    write_json(lock, {"heartbeat": time.time()})


def _unlock(cfg: dict) -> None:
    _paths(cfg)[1].unlink(missing_ok=True)


def run(cfg: dict, client, *, progress=lambda msg: None, once: bool = False) -> list[dict]:
    """Work through queued jobs in order. Returns what happened to each."""
    if not _lock(cfg):
        raise ProductionError("Another POZA AUDIO runner is already working through the queue.")
    results, last_beat = [], 0.0
    try:
        while True:
            job = next((j for j in load(cfg) if j["status"] == "queued"), None)
            if job is None:
                break
            _update(cfg, job["id"], status="running", started_at=now_iso())

            def tick(msg, job=job):
                nonlocal last_beat
                if time.time() - last_beat > 20:
                    _beat(cfg)
                    last_beat = time.time()
                progress(f"{Path(job['folder']).name}: {msg}")

            try:
                if job["action"] == "regen":
                    out = prod.regenerate(cfg, Path(job["folder"]), client, job["sections"], progress=tick)
                else:
                    out = prod.render(cfg, Path(job["folder"]), client, progress=tick)
                state = prod.load(Path(job["folder"]))["status"]
                final = {"done": "done", "paused": "paused", "cancelled": "cancelled"}.get(state, "done")
                _update(cfg, job["id"], status=final, finished_at=now_iso())
                results.append({"job": job["id"], "status": final, "result": out})
            except Exception as e:  # recorded on the job; the queue moves on
                _update(cfg, job["id"], status="failed", error=str(e), finished_at=now_iso())
                results.append({"job": job["id"], "status": "failed", "error": str(e)})
            if once:
                break
    finally:
        _unlock(cfg)
    return results


def retry(cfg: dict, job_id: str) -> dict:
    jobs = load(cfg)
    job = next((j for j in jobs if j["id"] == job_id), None)
    if not job:
        raise ProductionError(f"No job {job_id}.")
    if job["status"] not in ("failed", "paused", "cancelled"):
        raise ProductionError(f"Job {job_id} is {job['status']}; only failed, paused or cancelled jobs can be retried.")
    return add(cfg, Path(job["folder"]), action=job["action"], sections=job["sections"])
