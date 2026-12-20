"""SRT subtitles with verified timing.

Cue text comes from the approved script, never from speech recognition, so
spelling stays exactly as written. Each sentence is rendered on its own, so its
start and end in the master are known to the sample. A sentence too long for one
cue is split at word boundaries with time shared by characters.

Verification:
  1. structure: cues in order, no overlaps, inside the audio, readable length/speed;
  2. speech recognition cross-check: VoiceStudio's transcription route returns
     word timings for the finished master; every cue's first and last word must
     land within the tolerance. Without that check the SRT is marked unverified.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher


def _wrap(text: str, width: int) -> list[str]:
    """Two balanced lines when it doesn't fit on one."""
    if len(text) <= width:
        return [text]
    words = text.split()
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, [a, b])
    return best[1]


def _chunks(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    words, out, cur = text.split(), [], ""
    n = -(-len(text) // limit)  # even pieces read better than full-then-scrap
    target = len(text) / n
    for w in words:
        if cur and (len(cur) + 1 + len(w) > limit or len(cur) >= target):
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def _fits(text: str, width: int, lines: int) -> bool:
    wrapped = _wrap(text, width)
    return len(wrapped) <= lines and all(len(line) <= width for line in wrapped)


def _fit(text: str, width: int, lines: int) -> list[str]:
    """Pieces that each wrap into at most ``lines`` lines of at most ``width`` characters.

    84 characters don't always wrap into two 42-character lines on a word boundary, so a
    piece that doesn't fit is halved at the word nearest its middle until it does.
    """
    out = []
    for piece in _chunks(text, width * lines):
        stack = [piece]
        while stack:
            p = stack.pop(0)
            words = p.split()
            if _fits(p, width, lines) or len(words) < 2:
                out.append(p)
                continue
            mid = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(p) / 2))
            stack[:0] = [" ".join(words[:mid]), " ".join(words[mid:])]
    return out


def build_cues(timeline: list[dict], cfg_subs: dict) -> list[dict]:
    """timeline: [{"text", "start", "end"}] per sentence, seconds in the master."""
    width, lines = cfg_subs["max_line_chars"], cfg_subs["max_lines"]
    cues = []
    for t in timeline:
        pieces = _fit(t["text"], width, lines)
        total = sum(len(p) for p in pieces) or 1
        at = t["start"]
        for p in pieces:
            dur = (t["end"] - t["start"]) * len(p) / total
            cues.append({"text": p, "lines": _wrap(p, width), "start": round(at, 3),
                         "end": round(at + dur, 3), "estimated_split": len(pieces) > 1})
            at += dur
    # Hold very short cues on screen a little longer when there is room.
    for i, c in enumerate(cues):
        if c["end"] - c["start"] < cfg_subs["min_cue_s"]:
            limit = cues[i + 1]["start"] if i + 1 < len(cues) else c["start"] + cfg_subs["min_cue_s"]
            c["end"] = round(min(c["start"] + cfg_subs["min_cue_s"], limit), 3)
    for i, c in enumerate(cues, 1):
        c["index"] = i
    return cues


def _ts(s: float) -> str:
    ms = int(round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(cues: list[dict]) -> str:
    return "\n".join(f"{c['index']}\n{_ts(c['start'])} --> {_ts(c['end'])}\n" + "\n".join(c["lines"]) + "\n"
                     for c in cues)


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower().replace("\u2019", "'"))


def verify(cues: list[dict], duration: float, cfg_subs: dict, words: list[dict] | None,
           asr_error: str = "") -> dict:
    problems, notes = [], []
    prev_end = 0.0
    for c in cues:
        if c["start"] < prev_end - 1e-3:
            problems.append(f"cue {c['index']} overlaps the previous cue")
        if c["end"] <= c["start"]:
            problems.append(f"cue {c['index']} has no duration")
        if c["end"] > duration + 0.05:
            problems.append(f"cue {c['index']} ends after the audio")
        if any(len(line) > cfg_subs["max_line_chars"] for line in c["lines"]) or len(c["lines"]) > cfg_subs["max_lines"]:
            problems.append(f"cue {c['index']} is too long to read")
        cps = len(c["text"]) / max(c["end"] - c["start"], 1e-3)
        if cps > cfg_subs["max_cps"]:
            notes.append(f"cue {c['index']} reads fast ({cps:.0f} characters per second)")
        prev_end = c["end"]

    asr = {"ran": False, "error": asr_error}
    if words:
        tol = cfg_subs["asr_tolerance_s"]
        hyp = [(_norm(w.get("word", "")), float(w["start"]), float(w["end"])) for w in words if _norm(w.get("word", ""))]
        ref = [(_norm(w), c["index"]) for c in cues for w in c["text"].split() if _norm(w)]
        matcher = SequenceMatcher(None, [r[0] for r in ref], [h[0] for h in hyp], autojunk=False)
        hit: dict[int, list[tuple[float, float]]] = {}
        matched = 0
        for a, b, size in matcher.get_matching_blocks():
            for k in range(size):
                matched += 1
                hit.setdefault(ref[a + k][1], []).append(hyp[b + k][1:])
        deltas, off = [], []
        by_index = {c["index"]: c for c in cues}
        for idx, times in hit.items():
            c = by_index[idx]
            # Recognised words sit inside the cue's audio, allowing the tolerance either side.
            d_start = max(0.0, c["start"] - times[0][0])
            d_end = max(0.0, times[-1][1] - c["end"])
            worst = max(d_start, d_end)
            deltas.append(worst)
            if worst > tol:
                off.append(f"cue {idx} is {worst:.2f} s off the recognised speech")
        coverage = matched / max(len(ref), 1)
        asr = {"ran": True, "word_match": round(coverage, 3), "cues_checked": len(hit),
               "worst_offset_s": round(max(deltas, default=0.0), 3), "tolerance_s": tol, "off": off}
        if coverage < 0.6:
            problems.append(f"speech recognition matched only {coverage:.0%} of the words, so timing "
                            "could not be confirmed")
        problems.extend(off)
    verified = not problems and asr["ran"]
    reason = ("all checks passed" if verified else
              "; ".join(problems) if problems else
              "speech-recognition cross-check was not available, so timing is unverified"
              + (f" ({asr_error})" if asr_error else ""))
    return {"verified": verified, "status": "verified" if verified else "unverified", "reason": reason,
            "cues": len(cues), "problems": problems, "notes": notes, "asr": asr}
