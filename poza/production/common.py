"""Shared helpers for POZA AUDIO: configuration, errors and safe file writes.

POZA AUDIO is independent of the VoiceStudio core. It only talks to a running
VoiceStudio through its local HTTP API; nothing here imports backend code.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "production.json"


class ProductionError(RuntimeError):
    """A problem the person can fix; the message says how."""


class Refused(ProductionError):
    """A safeguard (licence, approval, editorial check) stopped the step on purpose."""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def slug(text: str, limit: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:limit].strip("-") or "untitled"


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, data, *, create_only: bool = False) -> None:
    write_bytes(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
                create_only=create_only)


def write_bytes(path: Path, data: bytes, *, create_only: bool = False) -> None:
    """Write via a temporary file then rename, so a crash never leaves half a file.

    ``create_only`` refuses to replace an existing file (production outputs are write-once).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if create_only and path.exists():
        raise ProductionError(f"{path} already exists; production files are never overwritten.")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if create_only:
            # link-then-unlink gives an atomic "create if absent" where the OS supports it.
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise ProductionError(f"{path} already exists; production files are never overwritten.")
            except OSError:
                if path.exists():
                    raise ProductionError(f"{path} already exists; production files are never overwritten.")
                os.replace(tmp, path)
                return
            os.unlink(tmp)
        else:
            os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_config(path: Path | None = None) -> dict:
    """production.json plus the Phase 2 brand voices, with environment overrides."""
    cfg = read_json(path or CONFIG)
    voices_path = (HERE / cfg["brand_voices"]).resolve()
    voices = read_json(voices_path)
    cfg["brands"] = voices["brands"]
    cfg["voice_presets_detail"] = voices.get("presets", {})
    cfg["backend_url"] = os.environ.get("POZA_VOICE_BACKEND", voices.get("backend_url", "http://127.0.0.1:3910"))
    cfg["output_root"] = os.environ.get("POZA_AUDIO_OUTPUT", cfg["output_root"])
    cfg["first_read_root"] = os.environ.get("POZA_FIRST_READ_ROOT", cfg["first_read_root"])
    return cfg


def brand(cfg: dict, brand_id: str) -> dict:
    if brand_id not in cfg["brands"]:
        raise ProductionError(f"Unknown brand {brand_id!r}. Choose one of: {', '.join(cfg['brands'])}.")
    return cfg["brands"][brand_id]


def finalize(tmp: Path, dest: Path) -> None:
    """Move a finished temporary file into place without ever replacing an existing file."""
    tmp, dest = Path(tmp), Path(dest)
    try:
        os.link(tmp, dest)
    except FileExistsError:
        tmp.unlink(missing_ok=True)
        raise ProductionError(f"{dest} already exists; production files are never overwritten.")
    except OSError:
        if dest.exists():
            tmp.unlink(missing_ok=True)
            raise ProductionError(f"{dest} already exists; production files are never overwritten.")
        os.replace(tmp, dest)
        return
    tmp.unlink()
