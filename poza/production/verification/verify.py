"""Phase 3 verification run (section G of the plan). Run on the PC with VoiceStudio up:

    .venv/Scripts/python poza/production/verification/verify.py [--quick]

Renders short, medium and long scripts through the real workflow, measures speed,
loudness, memory and subtitle timing, exercises failure recovery and the
safeguards, and writes results/REPORT.json. Productions land in the normal output
tree under project "phase3-verification".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import psutil  # noqa: E402

import licensing  # noqa: E402
import production as prod  # noqa: E402
from common import ProductionError, Refused, load_config, now_iso  # noqa: E402
from engine import Engine  # noqa: E402

PROJECT = "phase3-verification"
ALL = ["wav", "mp3", "m4a", "srt", "txt", "md", "json"]


class MemorySampler(threading.Thread):
    """Peak memory of VoiceStudio's backend process and this one, every half second."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop_flag = threading.Event()
        self.peak_backend = self.peak_self = 0
        self.min_available = psutil.virtual_memory().available
        self.cpu: list[float] = []
        self.me = psutil.Process()
        self.backend = [p for p in psutil.process_iter(["cmdline"])
                        if any("main.py" in c and "backend" in c for c in (p.info["cmdline"] or []))]

    def run(self):
        psutil.cpu_percent(None)
        while not self.stop_flag.wait(0.5):
            try:
                rss = sum(p.memory_info().rss + sum(c.memory_info().rss for c in p.children(recursive=True))
                          for p in self.backend)
            except psutil.Error:
                rss = 0
            self.peak_backend = max(self.peak_backend, rss)
            self.peak_self = max(self.peak_self, self.me.memory_info().rss)
            self.min_available = min(self.min_available, psutil.virtual_memory().available)
            self.cpu.append(psutil.cpu_percent(None))

    def result(self):
        self.stop_flag.set()
        self.join(2)
        return {"backend_peak_mb": round(self.peak_backend / 2**20), "tool_peak_mb": round(self.peak_self / 2**20),
                "min_free_ram_mb": round(self.min_available / 2**20),
                "cpu_avg_pct": round(sum(self.cpu) / max(len(self.cpu), 1)),
                "backend_found": bool(self.backend)}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_case(cfg, client, name, brand, script, content_type, preset, *, fallback=False, exports=ALL):
    folder = prod.create(cfg, brand_id=brand, project=PROJECT, file=HERE / "scripts" / script,
                         title=f"{name} {brand}{' fallback' if fallback else ''}", mode="NARRATE",
                         content_type=content_type, voice_preset=preset, exports=exports, requested_by="verify.py",
                         use_fallback=fallback)
    est = prod.estimate(cfg, prod.load(folder))
    mem = MemorySampler()
    mem.start()
    t0 = time.perf_counter()
    out = prod.render(cfg, folder, client, progress=lambda m: print(f"  {name}: {m}", end="\r", flush=True))
    wall = time.perf_counter() - t0
    print()
    state = prod.load(folder)
    meta = state["revisions"][-1]
    return {
        "case": name, "brand": brand, "engine": state["voice"]["engine"], "voice": state["voice"]["voice"],
        "folder": str(folder), "words": state["parsed"]["words"], "sections": len(state["sections"]),
        "audio_s": out["duration_s"], "wall_s": round(wall, 1), "rtf": round(wall / out["duration_s"], 3),
        "estimated_work_s": est["remaining_work_s"], "loudness": out["loudness"],
        "subtitles": meta["subtitles"], "files": sorted(out["files"]), "memory": mem.result(),
        "length_note": out["length_note"],
    }


def recovery(cfg, client) -> list[dict]:
    checks = []

    def check(name, fn):
        try:
            detail = fn()
            checks.append({"check": name, "passed": True, "detail": detail})
        except Exception as e:  # any failure is a result to report, not a reason to lose the run
            checks.append({"check": name, "passed": False, "detail": f"{type(e).__name__}: {e}"})
        print(f"  {'PASS' if checks[-1]['passed'] else 'FAIL'} {name}")

    script = HERE / "scripts" / "medium-ascend.md"

    def cancel_then_resume():
        folder = prod.create(cfg, brand_id="ascend", project=PROJECT, file=script, title="cancel resume",
                             mode="NARRATE", content_type="devotional", exports=["wav"])
        real = client.speak
        n = {"calls": 0}

        def speak(*a, **kw):
            n["calls"] += 1
            if n["calls"] == 3:
                prod.request(folder, "cancel")
            return real(*a, **kw)
        client.speak = speak
        try:
            st = prod.render(cfg, folder, client)
        finally:
            client.speak = real
        assert st["status"] == "cancelled", st
        done_before = st["sections_done"]
        out = prod.render(cfg, folder, client)
        state = prod.load(folder)
        assert all(len(s["takes"]) == 1 for s in state["sections"]), "a finished section was redone"
        return f"cancelled with {done_before} section(s) done, resumed to revision {out['revision']}"

    def pause_then_resume():
        folder = prod.create(cfg, brand_id="ascend", project=PROJECT, file=script, title="pause resume",
                             mode="NARRATE", content_type="devotional", exports=["wav"])
        real = client.speak
        client.speak = lambda *a, **kw: (prod.request(folder, "pause"), real(*a, **kw))[1]
        try:
            st = prod.render(cfg, folder, client)
        finally:
            client.speak = real
        assert st["status"] == "paused" and st["sections_done"] == 1, st
        prod.render(cfg, folder, client)
        return "paused after section 1, resumed to completion"

    def regenerate_one_section():
        folder = prod.create(cfg, brand_id="ascend", project=PROJECT, file=script, title="regen",
                             mode="NARRATE", content_type="devotional", exports=["wav", "mp3", "srt"])
        first = prod.render(cfg, folder, client)
        hashes = {k: sha(folder / v) for k, v in first["files"].items()}
        t0 = time.perf_counter()
        second = prod.regenerate(cfg, folder, client, [2])
        took = time.perf_counter() - t0
        assert {k: sha(folder / v) for k, v in first["files"].items()} == hashes, "revision 1 changed"
        state = prod.load(folder)
        assert [len(s["takes"]) for s in state["sections"]] == [1, 2] + [1] * (len(state["sections"]) - 2)
        return f"section 2 regenerated in {took:.0f} s; revision {second['revision']} written, revision 1 unchanged"

    def engine_down():
        with Engine("http://127.0.0.1:3999") as dead:
            try:
                dead.health()
            except ProductionError as e:
                assert "start-backend" in str(e)
                return str(e)
        raise AssertionError("no error for a stopped VoiceStudio")

    def blocked_model():
        try:
            licensing.check("omnivoice")
        except Refused as e:
            return str(e)
        raise AssertionError("OmniVoice was not blocked")

    def draft_and_news_gates():
        folder = prod.create(cfg, brand_id="liberia-unchained", project=PROJECT, text="The Senate met today.",
                             title="gate check", mode="DRAFT", content_type="civic", exports=["wav"])
        msgs = []
        for step in ("draft", "verify"):
            try:
                prod.render(cfg, folder, client)
                raise AssertionError(f"rendered without {step}")
            except Refused as e:
                msgs.append(str(e))
            if step == "draft":
                prod.approve(folder, by="verify.py (test)")
        return msgs

    def disk_floor():
        low = {**cfg, "resources": {**cfg["resources"], "min_free_disk_gb": 10 ** 6}}
        try:
            prod.check_resources(low)
        except ProductionError as e:
            return str(e)
        raise AssertionError("disk floor not enforced")

    for name, fn in [("cancel then resume", cancel_then_resume), ("pause then resume", pause_then_resume),
                     ("regenerate one section", regenerate_one_section), ("VoiceStudio stopped", engine_down),
                     ("non-commercial model blocked", blocked_model), ("draft and news gates", draft_and_news_gates),
                     ("disk floor", disk_floor)]:
        check(name, fn)
    return checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="short script only, plus the recovery checks")
    a = ap.parse_args()
    cfg = load_config()
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"REPORT-{time.strftime('%Y%m%d-%H%M%S')}.json"

    def save():  # after every step, so a crash keeps what finished
        path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    results = {"started_at": now_iso(), "machine": {
        "cpu": platform.processor(), "cores": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "os": platform.platform(),
        "free_disk_gb_before": round(psutil.disk_usage(cfg["output_root"][:3]).free / 2**30, 1)}}
    with Engine(cfg["backend_url"]) as client:
        results["health"] = client.health()
        cases = [("short", "soccer-attitude", "short-soccer-attitude.txt", "sports", "short-60s", False),
                 ("short", "soccer-attitude", "short-soccer-attitude.txt", "sports", "short-60s", True)]
        if not a.quick:
            cases += [("medium", "ascend", "medium-ascend.md", "devotional", "explainer", False),
                      ("long", "liberia-unchained", "long-liberia-unchained.md", "documentary", "longform", False)]
        results["cases"] = []
        for c in cases:
            print(f"{c[0]} / {c[1]}{' (KittenTTS)' if c[5] else ''}")
            try:
                results["cases"].append(run_case(cfg, client, *c[:5], fallback=c[5]))
            except Exception as e:
                results["cases"].append({"case": c[0], "brand": c[1], "error": f"{type(e).__name__}: {e}"})
            save()
        print("recovery checks")
        results["recovery"] = recovery(cfg, client)
        save()
    results["finished_at"] = now_iso()
    results["machine"]["free_disk_gb_after"] = round(psutil.disk_usage(cfg["output_root"][:3]).free / 2**30, 1)
    save()
    print(f"report: {path}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
