"""Model and voice licence registry, and the export gate.

Every POZA brand is commercial-capable (owner decision 2026-12-20), so productions
are always checked for commercial use. There is no force flag: changing
licenses.json is the only way past the gate, and the change is logged there.
"""
from __future__ import annotations

from pathlib import Path

from common import HERE, Refused, now_iso, read_json, write_json

REGISTRY = HERE / "licenses.json"
PURPOSE = "commercial"


def load(path: Path | None = None) -> dict:
    return read_json(path or REGISTRY)


def check(engine: str, *, voice_kind: str = "stock", voice_id: str = "",
          purpose: str = PURPOSE, registry: dict | None = None) -> dict:
    """Return the licence record to store with the production, or raise Refused."""
    reg = registry or load()
    rec = reg["engines"].get(engine)
    if rec is None:
        raise Refused(f"Engine {engine!r} is not in the POZA licence registry, so it is blocked. "
                      "Review its licence and add it to poza/production/licenses.json first.")
    if rec.get("status") != "cleared" or purpose not in rec.get("purposes", []):
        raise Refused(f"Engine {engine!r} ({rec.get('licence')}) is not cleared for {purpose} use: "
                      f"{rec.get('conditions') or rec.get('status')}.")
    if purpose == "commercial" and not rec.get("commercial"):
        raise Refused(f"Engine {engine!r} ({rec.get('licence')}) does not allow commercial use.")
    kind = reg["voices"].get(voice_kind)
    if kind is None:
        raise Refused(f"Voice type {voice_kind!r} is not in the licence registry.")
    consent = None
    if kind.get("consent_required"):
        consent = reg.get("consents", {}).get(voice_id)
        if not consent or consent.get("status") != "granted" or purpose not in consent.get("purposes", []):
            raise Refused(f"Voice {voice_id!r} is a cloned voice with no granted consent for {purpose} use.")
    return {
        "engine": engine, "model": rec.get("model"), "licence": rec.get("licence"),
        "purpose": purpose, "status": rec.get("status"), "reviewed_by": rec.get("reviewed_by"),
        "reviewed_on": rec.get("reviewed_on"), "conditions": rec.get("conditions", ""),
        "voice_kind": voice_kind, "voice_consent": consent,
        "supplementary_disclosure": rec.get("supplementary_disclosure", ""),
    }


def set_engine(engine: str, changes: dict, *, by: str, path: Path | None = None) -> dict:
    """Edit one engine row and log the change (used by the CLI)."""
    path = path or REGISTRY
    reg = load(path)
    before = dict(reg["engines"].get(engine, {}))
    reg["engines"][engine] = {**before, **changes}
    reg.setdefault("history", []).append(
        {"at": now_iso(), "by": by, "engine": engine, "before": before, "after": reg["engines"][engine]})
    write_json(path, reg)
    return reg["engines"][engine]
