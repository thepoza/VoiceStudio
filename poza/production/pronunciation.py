"""Editable pronunciation registry (owner spec, 2026-12-20).

Each entry: original spelling, phonetic spelling, optional recorded reference,
category and approval status. Only ``approved`` entries reach a production.
Nothing is locked: an approved entry can be reopened and corrected, and every
change is kept in ``history``.
"""
from __future__ import annotations

import re
from pathlib import Path

from common import HERE, ProductionError, now_iso, read_json, write_json

REGISTRY = HERE / "pronunciations.json"
STATUSES = ("draft", "in-review", "approved", "rejected")
FIELDS = ("spelling", "variants", "phonetic", "alternatives", "category", "status",
          "reference_audio", "approved_by", "approved_on", "note", "source")


def load(path: Path | None = None) -> dict:
    return read_json(path or REGISTRY)


def _lookup(reg: dict, spelling: str) -> dict | None:
    key = spelling.strip().lower()
    for e in reg["entries"]:
        if e["spelling"].lower() == key or key in (v.lower() for v in e.get("variants", [])):
            return e
    return None


def _find(reg: dict, spelling: str) -> dict:
    entry = _lookup(reg, spelling)
    if entry is None:
        raise ProductionError(f"No pronunciation entry for {spelling!r}.")
    return entry


def entries(reg: dict | None = None, *, category: str | None = None, status: str | None = None) -> list[dict]:
    reg = reg or load()
    return [e for e in reg["entries"]
            if (not category or e["category"] == category) and (not status or e["status"] == status)]


def lexicon(reg: dict | None = None, statuses: tuple[str, ...] = ("approved",)) -> dict[str, str]:
    """Spelling (and variants) -> phonetic, for entries in ``statuses`` that have one."""
    out: dict[str, str] = {}
    for e in (reg or load())["entries"]:
        if e["status"] in statuses and e.get("phonetic"):
            for word in [e["spelling"], *e.get("variants", [])]:
                out[word] = e["phonetic"]
    return out


def respell(text: str, lex: dict[str, str]) -> str:
    """Swap whole words/phrases, any case, for how they are said. Only the engine sees this."""
    if not lex:
        return text
    lower = {k.lower(): v for k, v in lex.items()}
    keys = "|".join(re.escape(k) for k in sorted(lex, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{keys})(?!\w)", lambda m: lower[m[0].lower()], text, flags=re.I)


def used_in(text: str, lex: dict[str, str]) -> list[str]:
    return sorted({k for k in lex if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", text, re.I)})


def _save(reg: dict, entry: dict, before: dict, by: str, action: str, path: Path | None) -> dict:
    reg.setdefault("history", []).append(
        {"at": now_iso(), "by": by, "action": action, "spelling": entry["spelling"],
         "before": before, "after": dict(entry)})
    write_json(path or REGISTRY, reg)
    return entry


def add(spelling: str, category: str, *, phonetic: str = "", by: str, note: str = "",
        path: Path | None = None) -> dict:
    reg = load(path)
    if category not in reg["categories"]:
        raise ProductionError(f"Unknown category {category!r}. Use one of: {', '.join(reg['categories'])}.")
    if _lookup(reg, spelling):
        raise ProductionError(f"{spelling!r} is already in the registry; edit it instead.")
    entry = {f: "" for f in FIELDS} | {"spelling": spelling.strip(), "variants": [], "alternatives": [],
                                         "category": category, "status": "draft", "phonetic": phonetic,
                                         "note": note, "source": f"added by {by}"}
    reg["entries"].append(entry)
    return _save(reg, entry, {}, by, "add", path)


def update(spelling: str, *, by: str, path: Path | None = None, **changes) -> dict:
    """Change phonetic spelling, variants, alternatives, note, category or reference audio.

    Changing what an approved entry says sends it back to ``in-review``.
    """
    reg = load(path)
    entry = _find(reg, spelling)
    before = dict(entry)
    bad = set(changes) - {"phonetic", "variants", "alternatives", "note", "category", "reference_audio"}
    if bad:
        raise ProductionError(f"Can't change {', '.join(sorted(bad))} here.")
    if "category" in changes and changes["category"] not in reg["categories"]:
        raise ProductionError(f"Unknown category {changes['category']!r}.")
    if "reference_audio" in changes and changes["reference_audio"] and not Path(changes["reference_audio"]).exists():
        raise ProductionError(f"Recording {changes['reference_audio']} was not found.")
    entry.update(changes)
    if entry["status"] == "approved" and entry.get("phonetic") != before.get("phonetic"):
        entry.update(status="in-review", approved_by="", approved_on="")
    return _save(reg, entry, before, by, "update", path)


def set_status(spelling: str, status: str, *, by: str, path: Path | None = None) -> dict:
    if status not in STATUSES:
        raise ProductionError(f"Status must be one of: {', '.join(STATUSES)}.")
    reg = load(path)
    entry = _find(reg, spelling)
    if status == "approved" and not entry.get("phonetic"):
        raise ProductionError(f"{entry['spelling']!r} has no phonetic spelling yet; add one before approving.")
    before = dict(entry)
    entry["status"] = status
    if status == "approved":
        entry.update(approved_by=by, approved_on=now_iso()[:10])
    else:
        entry.update(approved_by="", approved_on="")
    return _save(reg, entry, before, by, f"status:{status}", path)
