"""SRT subtitles with verified timing.

Cue text comes from the approved script, never from speech recognition, so
spelling stays exactly as written. Each sentence is rendered on its own, so its
start and end in the master are known to the sample. A sentence too long for one
cue is split at word boundaries with time shared by characters.

Verification:
  1. structure: cues in order, no overlaps, inside the audio, readable length/speed;
  2. speech edges: where a cue starts or ends at a pause, the master's own level must
     show speech starting (or stopping) within the tolerance of the cue;
  3. speech recognition: VoiceStudio's transcription route returns word timings for the
     master; each cue's words, matched locally, must lie inside the cue. This covers
     cues that split one sentence, whose boundary is otherwise an estimate.
  Without the recognition check the SRT is marked unverified.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

import numpy as np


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
            c["held"] = True  # kept on screen past the speech for readability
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


def _frames_db(audio, sr: int) -> "np.ndarray":
    frame = sr // 100  # 10 ms
    n = len(audio) // frame
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms)


def _edge_checks(cues: list[dict], audio, sr: int, tol: float) -> tuple[list[str], dict]:
    """Where a cue starts or ends at a pause, the speech itself must start or stop there.

    Measured on the master's level (10 ms frames), not on recogniser word times, which
    small Whisper models place up to a second early inside a preceding pause.
    """
    db = _frames_db(audio, sr)
    if db.size == 0:
        return ["the master is empty"], {}
    loud = db >= max(-50.0, float(np.percentile(db, 95)) - 30.0)
    problems, starts, ends = [], [], []
    for i, c in enumerate(cues):
        prev_gap = c["start"] - cues[i - 1]["end"] if i else 1.0
        next_gap = cues[i + 1]["start"] - c["end"] if i + 1 < len(cues) else 1.0
        if prev_gap >= 0.1:
            # Search no earlier than the previous cue's end, so its speech isn't mistaken for this one's.
            earliest = max(0.0, c["start"] - 0.5, cues[i - 1]["end"] if i else 0.0)
            lo, hi = int(round(earliest * 100)), int((c["start"] + 0.5) * 100)
            hits = np.nonzero(loud[lo:hi])[0]
            if hits.size == 0:
                problems.append(f"cue {c['index']}: no speech near its start")
            else:
                d = (lo + hits[0]) / 100 - c["start"]
                starts.append(abs(d))
                if abs(d) > tol:
                    problems.append(f"cue {c['index']} starts {d:+.2f} s from the speech")
        if next_gap >= 0.1 and not c.get("held"):
            latest = min(c["end"] + 0.5, cues[i + 1]["start"] if i + 1 < len(cues) else c["end"] + 0.5)
            lo, hi = int(max(0, c["end"] - 0.5) * 100), int(round(latest * 100))
            hits = np.nonzero(loud[lo:hi])[0]
            if hits.size:
                d = (lo + hits[-1] + 1) / 100 - c["end"]  # speech running past the cue's end
                ends.append(max(0.0, d))
                if d > tol:
                    problems.append(f"cue {c['index']} ends {d:.2f} s before the speech stops")
    return problems, {"starts_checked": len(starts), "worst_start_s": round(max(starts, default=0.0), 3),
                      "ends_checked": len(ends), "worst_end_overrun_s": round(max(ends, default=0.0), 3)}


_COMMON = {"a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "is", "it", "for", "as",
           "by", "we", "he", "she", "you", "i", "so", "be", "was", "are", "that", "this", "with", "from"}


def _asr_checks(cues: list[dict], words: list[dict], tol: float,
                relisten=None) -> tuple[list[str], list[str], dict]:
    """Each cue's words, matched only to recognised words near that cue, must fall inside it.

    Matching is local (within 1.5 s of the cue) so a script that repeats a passage can't
    match the wrong repetition. A word only fails when it lies wholly outside its cue by more
    than the tolerance, which catches drift without trusting early word starts. When a match
    falls outside but the same word was also recognised inside the cue, that one is used; a
    lone common word (the, and, but...) outside a side of the cue that meets a pause is a note,
    since the edge checks already confirm the timing there.
    """
    hyp = [(_norm(w.get("word", "")), float(w["start"]), float(w["end"])) for w in words
           if _norm(w.get("word", ""))]
    problems, notes, matched, total, worst, checked = [], [], 0, 0, 0.0, 0
    outside = lambda h, c: max(0.0, c["start"] - h[2]) + max(0.0, h[1] - c["end"])  # noqa: E731
    for i, c in enumerate(cues):
        pause_before = i == 0 or c["start"] - cues[i - 1]["end"] >= 0.1
        pause_after = i + 1 == len(cues) or cues[i + 1]["start"] - c["end"] >= 0.1
        ref = [_norm(w) for w in c["text"].split() if _norm(w)]
        total += len(ref)
        near = [h for h in hyp if c["start"] - 1.5 <= (h[1] + h[2]) / 2 <= c["end"] + 1.5]
        sm = SequenceMatcher(None, ref, [h[0] for h in near], autojunk=False)
        hits = []
        for a, b, size in sm.get_matching_blocks():
            for k in range(size):
                h = near[b + k]
                if outside(h, c) > tol:
                    inside = [x for x in near if x[0] == h[0] and outside(x, c) <= tol]
                    h = inside[0] if inside else h
                hits.append(h)
        matched += len(hits)
        inside_share = sum(outside(h, c) <= tol for h in hits) / max(len(ref), 1)
        if len(ref) >= 4 and inside_share < 0.5:
            # A long transcription sometimes skips a sentence. Listen to just this cue's audio:
            # if its words are there, the cue is right and the skip was the recogniser's.
            heard = relisten(c["start"], c["end"]) if relisten else None
            got = [_norm(w.get("word", "")) for w in heard or [] if _norm(w.get("word", ""))]
            share = (sum(size for _, _, size in SequenceMatcher(None, ref, got, autojunk=False)
                         .get_matching_blocks()) / len(ref)) if got else 0.0
            if share >= 0.7:
                # Those words were heard, in this cue: count them toward overall coverage.
                matched += max(0, round(share * len(ref)) - len(hits))
                notes.append(f"cue {c['index']}: skipped by the full transcription; confirmed by "
                             f"listening to the cue alone ({share:.0%} of its words)")
            else:
                problems.append(f"cue {c['index']}: only {inside_share:.0%} of its words were recognised "
                                "inside it")
        if not hits:
            continue
        checked += 1
        bad = [h for h in hits if outside(h, c) > tol]
        miss = max(outside(h, c) for h in hits)
        # The edge checks confirm timing only where the cue meets a pause, so a stray common
        # word is excused only on such a side; at a mid-sentence split it counts.
        side_ok = bool(bad) and ((bad[0][2] < c["start"] and pause_before) or (bad[0][1] > c["end"] and pause_after))
        if bad and len(bad) == 1 and bad[0][0] in _COMMON and side_ok:
            notes.append(f"cue {c['index']}: the common word {bad[0][0]!r} was recognised "
                         f"{outside(bad[0], c):.2f} s outside it (ignored)")
            miss = max((outside(h, c) for h in hits if h is not bad[0]), default=0.0)
        elif bad:
            problems.append(f"cue {c['index']}: a recognised word lies {miss:.2f} s outside it")
        worst = max(worst, miss)
    coverage = matched / max(total, 1)
    if coverage < 0.75:
        problems.append(f"speech recognition matched only {coverage:.0%} of the words, so timing "
                        "could not be confirmed")
    return problems, notes, {"word_match": round(coverage, 3), "cues_checked": checked,
                             "worst_word_outside_s": round(worst, 3)}


def refine_splits(cues: list[dict], words: list[dict] | None, audio=None, sr: int = 48000, *,
                  min_cue_s: float = 0.8, max_rate_cps: float = 30.0, max_word_gap_s: float = 0.6) -> int:
    """Move each mid-sentence split from its character estimate to where the word really starts.

    The whole sentence (all its pieces) is aligned to the recognised words near it. A split
    moves only when the alignment is anchored there: two consecutive script words matched
    consecutively across the boundary or at the start of the second piece. Otherwise the
    estimate stays. The new time is the recognised start of the second piece's first word,
    nudged to the quietest 10 ms frame from 30 ms before to 80 ms after it (never further
    back, so the end of the previous word isn't clipped). Returns how many splits moved.
    """
    if not words:
        return 0
    hyp = [(_norm(w.get("word", "")), float(w["start"]), float(w["end"])) for w in words
           if _norm(w.get("word", ""))]
    db = _frames_db(audio, sr) if audio is not None else None
    groups, cur = [], [cues[0]] if cues else []
    for prev, c in zip(cues, cues[1:]):
        if c.get("estimated_split") and abs(prev["end"] - c["start"]) < 1e-3:
            cur.append(c)
        else:
            groups.append(cur)
            cur = [c]
    if cur:
        groups.append(cur)
    moved = 0
    for g in groups:
        if len(g) < 2:
            continue
        ref, first_idx = [], []
        for c in g:
            first_idx.append(len(ref))
            ref += [_norm(w) for w in c["text"].split() if _norm(w)]
        near = [h for h in hyp if g[0]["start"] - 1.5 <= (h[1] + h[2]) / 2 <= g[-1]["end"] + 1.5]
        pairs = {}
        for a, b, size in SequenceMatcher(None, ref, [h[0] for h in near], autojunk=False).get_matching_blocks():
            for k in range(size):
                pairs[a + k] = b + k
        for j in range(1, len(g)):
            k = first_idx[j]
            def tight(x, y):  # consecutive script words heard consecutively AND close in time
                return (x in pairs and y in pairs and pairs[y] == pairs[x] + 1
                        and near[pairs[y]][1] - near[pairs[x]][2] <= max_word_gap_s)

            # A recogniser that skipped a passage leaves neighbours seconds apart; those don't anchor.
            if not (tight(k - 1, k) or tight(k, k + 1)):
                continue
            t = near[pairs[k]][1]
            if db is not None and db.size:
                lo, hi = max(0, int(round((t - 0.03) * 100))), min(db.size, int(round((t + 0.08) * 100)) + 1)
                if hi > lo:
                    t = (lo + int(np.argmin(db[lo:hi]))) / 100
            prev, c = g[j - 1], g[j]
            # Never leave a piece too short to read or faster than anyone speaks.
            if (t - prev["start"] < min_cue_s or c["end"] - t < min_cue_s
                    or len(prev["text"]) / (t - prev["start"]) > max_rate_cps
                    or len(c["text"]) / (c["end"] - t) > max_rate_cps):
                continue
            if prev["start"] + 0.2 < t < c["end"] - 0.2:
                prev["end"] = c["start"] = round(t, 3)
                c["split_source"] = "recognised"
                moved += 1
    return moved


def verify(cues: list[dict], duration: float, cfg_subs: dict, words: list[dict] | None,
           asr_error: str = "", audio=None, sr: int = 48000, relisten=None) -> dict:
    """Structure, then speech edges from the audio, then recognised words (see module doc)."""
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
        dur = c["end"] - c["start"]
        cps = len(c["text"]) / max(dur, 1e-3)
        if cps > cfg_subs.get("hard_max_cps", 30) or (dur < cfg_subs.get("min_problem_cue_s", 0.5) and not c.get("held")):
            problems.append(f"cue {c['index']} is on screen {dur:.2f} s for {len(c['text'])} characters; "
                            "its timing can't be right")
        elif cps > cfg_subs["max_cps"]:
            notes.append(f"cue {c['index']} reads fast ({cps:.0f} characters per second)")
        prev_end = c["end"]

    tol = cfg_subs["asr_tolerance_s"]
    edges = {"ran": audio is not None}
    if audio is not None:
        p, info = _edge_checks(cues, audio, sr, tol)
        problems += p
        edges.update(info)
    asr = {"ran": False, "error": asr_error}
    if words:
        p, n, info = _asr_checks(cues, words, tol, relisten)
        problems += p
        notes += n
        asr = {"ran": True, **info, "tolerance_s": tol}
    verified = not problems and asr["ran"]
    reason = ("all checks passed" if verified else
              "; ".join(problems[:6]) + (f" (and {len(problems) - 6} more)" if len(problems) > 6 else "")
              if problems else
              "speech-recognition cross-check was not available, so timing is unverified"
              + (f" ({asr_error})" if asr_error else ""))
    return {"verified": verified, "status": "verified" if verified else "unverified", "reason": reason,
            "cues": len(cues), "problems": problems, "notes": notes, "edges": edges, "asr": asr}
