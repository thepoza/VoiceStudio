"""Liberia First Read narration (owner decision 3, 2026-12-20).

POZA Publishing House is read, never changed. It writes each render to
<first_read_root>/<edition id>/<yyyymmdd-hhmmss>-<draft|approved>[-demonstration]/
with metadata.json and source/edition.qmd + edition.data.json, and has no
narration step. ``narration.md`` beside the render folders is the standard
narration source. (Checked 2026-12-20: Publishing House only reads render
folders it recorded itself, so a file at edition level is ignored by it.)

Rules: real narration only from an edition whose latest render is approved and
not a demonstration; news content also needs an editorial-verification record.
Voice: the POZA Digital professional news presenter.
"""
from __future__ import annotations

import re
from pathlib import Path

import ingest
from common import ProductionError, read_json, today, write_bytes

PROJECT = "liberia-first-read"


def _renders(edition: Path) -> list[Path]:
    return sorted(p for p in edition.iterdir() if p.is_dir() and (p / "metadata.json").exists())


def editions(cfg: dict) -> list[dict]:
    root = Path(cfg["first_read_root"])
    if not root.exists():
        raise ProductionError(f"First Read output folder {root} was not found.")
    out = []
    for ed in sorted(p for p in root.iterdir() if p.is_dir()):
        renders = _renders(ed)
        if not renders:
            continue
        meta = read_json(renders[-1] / "metadata.json")
        out.append({"edition_id": ed.name, "folder": str(ed), "date": meta["edition"].get("date", ""),
                     "title": meta["edition"].get("title", ""), "latest_render": renders[-1].name,
                     "status": meta.get("status"), "demonstration": bool(meta.get("demonstration")),
                     "narration_md": (ed / "narration.md").exists(),
                     "sources": [s.get("url") or s.get("title") for s in meta.get("sources", [])]})
    return out


def find(cfg: dict, *, edition_id: str | None = None, date: str | None = None) -> dict:
    eds = editions(cfg)
    if edition_id:
        match = [e for e in eds if e["edition_id"] == edition_id]
    else:
        day = date or today()
        match = [e for e in eds if e["date"] == day]
    if not match:
        what = edition_id or f"dated {date or today()}"
        raise ProductionError(f"No Liberia First Read edition {what} was found. Render it in POZA "
                              "Publishing House first.")
    return match[-1]


def _div_open(line: str):
    m = re.match(r"^:{3,}\s*\{\.([\w-]+)(?:\s+ref=\"([^\"]+)\")?[^}]*\}\s*$", line.strip())
    return m.groups() if m else None


def draft_from_render(render: Path) -> str:
    """A first narration draft from a render's Quarto source (read-only)."""
    src = render / "source"
    data = read_json(src / "edition.data.json")
    blocks, meta_ed = data.get("blocks", {}), read_json(render / "metadata.json")["edition"]
    lines = (src / "edition.qmd").read_text(encoding="utf-8").splitlines()
    out: list[str] = [
        "---",
        f"edition: {meta_ed.get('id', '')}",
        f"date: {meta_ed.get('date', '')}",
        f"title: Liberia First Read, {data.get('meta', {}).get('date-label', meta_ed.get('date', ''))}",
        f"source_render: {render.name}",
        "status: draft",
        "---",
        "",
        f"# Liberia First Read. {data.get('meta', {}).get('date-label', '')}",
        "",
    ]
    if meta_ed.get("title"):
        out += [meta_ed["title"].rstrip(".") + ".", ""]
    stack: list[tuple[str, str]] = []
    for raw in lines:
        if raw.strip() == "---":
            continue
        opened = _div_open(raw)
        if opened:
            cls, ref = opened[0], opened[1] or ""
            stack.append((cls, ref))
            b = blocks.get(ref, {})
            if cls == "poza-editor-note":
                out += [f"## {b.get('label', 'This week')}", ""]
            elif cls == "poza-research-item":
                out += [f"## {b.get('headline', '').strip()}", ""]
                if b.get("publisher"):
                    out += [f"From {b['publisher'].strip().rstrip('.')}.", ""]
            elif cls == "poza-field" and b.get("label"):
                out += [f"{b['label'].rstrip('.')}.", ""]
            elif cls == "poza-keyfindings" and b.get("title"):
                out += [f"{b['title'].rstrip('.')}.", ""]
            continue
        if re.match(r"^:{3,}\s*$", raw.strip()):
            if stack:
                stack.pop()
            continue
        if any(cls in ("poza-masthead", "poza-toc", "poza-sources", "poza-bibliography") for cls, _ in stack):
            continue
        if not stack or raw.lstrip().startswith(("pagetitle:", "filters:", "format:", "#")):
            continue
        if re.match(r"^\s*[-*]\s*\[[^\]]*\]\([^)]*\)\s*$", raw):
            continue  # further-reading links are for readers, not listeners
        out.append(raw.rstrip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
    return text


def prepare(cfg: dict, *, edition_id: str | None = None, date: str | None = None) -> dict:
    """Make sure the edition has a narration.md: create a draft one if missing (never replaced)."""
    ed = find(cfg, edition_id=edition_id, date=date)
    path = Path(ed["folder"]) / "narration.md"
    created = False
    if not path.exists():
        render = _renders(Path(ed["folder"]))[-1]
        write_bytes(path, draft_from_render(render).encode("utf-8"), create_only=True)
        created = True
    meta, _ = ingest.front_matter(path.read_text(encoding="utf-8"))
    return {**ed, "narration": str(path), "narration_created": created,
            "narration_status": meta.get("status", "draft")}


def check_publishable(ed: dict, *, test_run: bool) -> None:
    if test_run:
        return
    if ed["demonstration"]:
        raise ProductionError("This is a demonstration edition. Narrate it only as a test run.")
    if ed["status"] != "approved":
        raise ProductionError("The latest render of this edition is not approved in POZA Publishing House yet.")
