from __future__ import annotations

from pathlib import Path
from typing import Any

from umucollect.io.json import write_jsonl as _write_jsonl


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> Path:
    """Write rows as JSON Lines (one JSON object per line, UTF-8)."""
    return _write_jsonl(path, rows)
