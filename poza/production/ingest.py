"""Read a script (typed text, TXT, Markdown or SRT) and split it for narration.

The result is a plain dict so it can be saved with the production:

    {"title", "source_kind", "front_matter", "sections": [
        {"id", "title", "utterances": [{"text", "gap"}]}]}

``gap`` is what follows the utterance: "sentence", "paragraph", "section" or a
number of milliseconds from a ``[pause 800ms]`` marker. Utterances are single
sentences (long ones split at commas or semicolons), which gives exact subtitle
timing and lets one section be regenerated on its own.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from common import ProductionError

WORDS_PER_SECOND = 2.5
_ABBREV = {"mr", "mrs", "ms", "dr", "st", "no", "vs", "jr", "sr", "rev", "hon", "gen", "col", "lt",
           "capt", "prof", "e.g", "i.e", "etc", "u.s", "jan", "feb", "aug", "sept", "oct", "nov", "dec"}
_PAUSE = re.compile(r"\[pause(?:\s+(\d+(?:\.\d+)?)\s*(ms|s))?\]", re.I)
_SRT_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def normalize_newlines(text: str) -> str:
    """Windows (CRLF) and old Mac (CR) line endings become LF, so approval hashes match on every OS."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def decode(raw: bytes) -> str:
    """UTF-8, UTF-16 (with BOM) or Windows-1252, as Windows tools save them; LF line endings."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return normalize_newlines(raw.decode("utf-16"))
    try:
        return normalize_newlines(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return normalize_newlines(raw.decode("cp1252", errors="replace"))


def read_file(path: Path) -> tuple[str, str]:
    path = Path(path)
    if not path.is_file():
        raise ProductionError(f"Script file {path} was not found.")
    kind = {".txt": "txt", ".md": "md", ".markdown": "md", ".srt": "srt"}.get(path.suffix.lower())
    if kind is None:
        raise ProductionError(f"{path.name}: use a .txt, .md or .srt file.")
    return kind, decode(path.read_bytes())


def front_matter(text: str) -> tuple[dict, str]:
    """Simple ``key: value`` YAML header between --- lines (no nesting needed)."""
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip("\"'")
    return meta, text[m.end():]


def _markdown_blocks(text: str) -> list[tuple[str, str]]:
    """[("heading"|"para", text)] with Markdown formatting removed."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    blocks, para = [], []

    def flush():
        if para:
            blocks.append(("para", " ".join(para)))
            para.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if m := re.match(r"^#{1,6}\s+(.*)$", line):
            flush()
            blocks.append(("heading", _inline(m.group(1))))
            continue
        if re.match(r"^(?:[-*+]|\d+[.)])\s+", line):
            flush()  # each list item reads as its own sentence group
            item = _inline(re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line))
            blocks.append(("para", item if re.search(r"[.!?]$", item) else item + "."))
            continue
        if re.match(r"^(?:-{3,}|\*{3,}|_{3,}|:::.*)$", line):
            flush()
            continue
        para.append(_inline(line.lstrip("> ")))
    flush()
    return [(k, t) for k, t in blocks if t.strip()]


def _inline(s: str) -> str:
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"(\*\*|__|\*|_|`)(\S(?:.*?\S)?)\1", r"\2", s)
    s = re.sub(r"\{[.#][^}]*\}", "", s)
    return " ".join(s.split())


def _srt_blocks(text: str) -> list[tuple[str, str]]:
    """Cue text, with a new paragraph where the speech gap is 1.5 s or more."""
    blocks, para, last_end = [], [], None
    for chunk in re.split(r"\n\s*\n", text.replace("\r", "")):
        m = _SRT_TIME.search(chunk)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        body = " ".join(re.sub(r"<[^>]+>", "", line).strip()
                        for line in chunk[m.end():].splitlines() if line.strip())
        if not body:
            continue
        if last_end is not None and start - last_end >= 1.5 and para:
            blocks.append(("para", " ".join(para)))
            para = []
        para.append(body)
        last_end = end
    if para:
        blocks.append(("para", " ".join(para)))
    if not blocks:
        raise ProductionError("No subtitle cues were found in the SRT file.")
    return blocks


def _plain_blocks(text: str) -> list[tuple[str, str]]:
    return [("para", " ".join(p.split())) for p in re.split(r"\n\s*\n", text) if p.strip()]


def sentences(para: str, max_chars: int) -> list[str]:
    parts, start = [], 0
    for m in re.finditer(r"[.!?\u2026]+[\"'\u201d\u2019)\]]*(?=\s+|$)", para):
        before = para[start:m.start()].split()
        word = before[-1].lower().rstrip(".") if before else ""
        if m.group(0) == "." and (word in _ABBREV or re.fullmatch(r"[a-z]", word)):
            continue
        parts.append(para[start:m.end()].strip())
        start = m.end()
    if para[start:].strip():
        parts.append(para[start:].strip())
    out = []
    for s in parts:
        while len(s) > max_chars:
            cut = max((m.end() for m in re.finditer(r"[,;:\u2014]\s", s[:max_chars])), default=0)
            if cut < max_chars // 3:
                cut = s.rfind(" ", 0, max_chars) + 1 or max_chars
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            out.append(s)
    return out


def _seconds(text: str) -> float:
    return len(text.split()) / WORDS_PER_SECOND


def _utterances(para: str, max_chars: int) -> list[dict]:
    """Speech pieces of one paragraph, with [pause] markers turned into gaps."""
    out: list[dict] = []
    pos = 0
    for m in [*_PAUSE.finditer(para), None]:
        chunk = para[pos:m.start() if m else len(para)]
        for s in sentences(" ".join(chunk.split()), max_chars):
            if re.search(r"\w", s):
                out.append({"text": s, "gap": "sentence"})
        if m:
            ms = 650 if m.group(1) is None else float(m.group(1)) * (1000 if m.group(2).lower() == "s" else 1)
            if out:
                out[-1]["gap"] = int(min(ms, 10000))
            pos = m.end()
    if out and out[-1]["gap"] == "sentence":
        out[-1]["gap"] = "paragraph"
    return out


def section_id(sec: dict) -> str:
    """Stable for the same text in the same place; repeated text in another place differs."""
    body = "\n".join(u["text"] for u in sec["utterances"])
    return hashlib.sha1(f"{sec['number']}\n{sec['title']}\n{body}".encode("utf-8")).hexdigest()[:10]


def parse(text: str, kind: str = "text", *, title: str = "", target_seconds: float = 75,
          max_chars: int = 260, speak_headings: bool | None = None) -> dict:
    meta = {}
    if kind in ("md", "text", "txt"):
        meta, text = front_matter(text)
    if speak_headings is None:
        speak_headings = str(meta.get("speak_headings", "true")).lower() != "false"
    blocks = {"md": _markdown_blocks, "srt": _srt_blocks}.get(kind, _plain_blocks)(text)
    if kind == "text" and any(k == "heading" for k, _ in _markdown_blocks(text)):
        blocks = _markdown_blocks(text)
    if not any(re.search(r"\w", t) for _, t in blocks):
        raise ProductionError("The script is empty.")

    sections: list[dict] = []
    current = {"title": "", "utterances": []}

    def close():
        if current["utterances"]:
            current["utterances"][-1]["gap"] = "section"
            sections.append(dict(current))

    for kind_, body in blocks:
        if kind_ == "heading":
            close()
            current = {"title": body, "utterances": []}
            if speak_headings:
                current["utterances"] = _utterances(body if re.search(r"[.!?]$", body) else body + ".", max_chars)
            continue
        utts = _utterances(body, max_chars)
        spoken = sum(_seconds(u["text"]) for u in current["utterances"])
        if current["utterances"] and spoken + sum(_seconds(u["text"]) for u in utts) > target_seconds * 1.3 \
                and spoken >= target_seconds * 0.5:
            close()
            current = {"title": current["title"] and f"{current['title']} (cont.)", "utterances": []}
        current["utterances"].extend(utts)
    close()
    for i, s in enumerate(sections, 1):
        s["number"] = i
        s["id"] = section_id(s)
    words = sum(len(u["text"].split()) for s in sections for u in s["utterances"])
    return {"title": title or meta.get("title") or (sections[0]["title"] if sections[0]["title"] else ""),
            "source_kind": kind, "front_matter": meta, "sections": sections, "words": words,
            "estimated_speech_s": round(words / WORDS_PER_SECOND, 1)}
