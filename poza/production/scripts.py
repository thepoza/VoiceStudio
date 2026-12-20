"""Script modes, approvals and the editorial gate (owner decisions, 2026-12-20).

DRAFT    Claude writes the script; no audio until the owner approves it.
         Default for newly requested stories.
NARRATE  The supplied script is narrated word for word, never rewritten.
         Default for supplied scripts.
AUTO     Draft and narrate without a stop, only when the owner explicitly asks
         for AUTO in that request. Never a default, never remembered.

Political, civic and factual news needs an editorial-verification record
(who verified it, when, and the sources) before production, and can't run in AUTO.
"""
from __future__ import annotations

import hashlib

from common import ProductionError, Refused, now_iso

MODES = ("DRAFT", "NARRATE", "AUTO")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def default_mode(supplied: bool) -> str:
    return "NARRATE" if supplied else "DRAFT"


def is_news(content_type: str, cfg: dict) -> bool:
    return content_type in cfg["news_content_types"]


def new_record(text: str, *, mode: str | None, supplied: bool, content_type: str, cfg: dict,
               requested_by: str = "", auto_explicit: bool = False) -> dict:
    mode = (mode or default_mode(supplied)).upper()
    if mode not in MODES:
        raise ProductionError(f"Mode must be one of {', '.join(MODES)}.")
    if content_type not in cfg["content_types"]:
        raise ProductionError(f"Content type must be one of: {', '.join(cfg['content_types'])}.")
    if mode == "AUTO" and not auto_explicit:
        raise Refused("AUTO mode runs only when the owner explicitly asks for AUTO in this request.")
    if mode == "AUTO" and is_news(content_type, cfg):
        raise Refused(f"{content_type} content needs editorial verification, so it can't run in AUTO. "
                      "Use DRAFT, verify it, then narrate.")
    if mode == "NARRATE" and not supplied:
        raise ProductionError("NARRATE is for a script you supply. Use DRAFT for a script Claude writes.")
    rec = {"mode": mode, "content_type": content_type, "supplied": supplied,
           "requested_by": requested_by, "created_at": now_iso(), "text_sha256": text_hash(text),
           "status": "draft", "approved_by": "", "approved_at": "", "editorial": None}
    if mode == "NARRATE":
        rec.update(status="approved", approved_by="supplied by the requester (NARRATE)", approved_at=now_iso())
    elif mode == "AUTO":
        rec.update(status="approved", approved_by="AUTO mode, explicitly requested", approved_at=now_iso())
    return rec


def approve(rec: dict, text: str, *, by: str) -> dict:
    if not by:
        raise ProductionError("Say who approved the script.")
    return {**rec, "status": "approved", "approved_by": by, "approved_at": now_iso(),
            "text_sha256": text_hash(text)}


def verify_editorially(rec: dict, *, by: str, sources: list[str], notes: str = "") -> dict:
    if not by or not [s for s in sources if s.strip()]:
        raise ProductionError("Editorial verification needs who verified it and at least one source.")
    return {**rec, "editorial": {"verified_by": by, "verified_at": now_iso(),
                                 "sources": [s.strip() for s in sources if s.strip()], "notes": notes}}


def check_ready(rec: dict, text: str, cfg: dict) -> None:
    """Raise Refused unless this script may be turned into audio now."""
    if rec["text_sha256"] != text_hash(text):
        raise Refused("The script changed after it was approved. Approve the new version first.")
    if rec["status"] != "approved":
        raise Refused("This script is a DRAFT waiting for approval. Approve it before generating audio.")
    if is_news(rec["content_type"], cfg):
        if rec["mode"] == "AUTO":
            raise Refused("News content can't run in AUTO.")
        ed = rec.get("editorial")
        if not ed or not ed.get("verified_by") or not ed.get("sources"):
            raise Refused(f"This is {rec['content_type']} content. Record its editorial verification "
                          "(who verified it and the sources) before production.")
