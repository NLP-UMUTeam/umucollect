from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def _cell(value: Any) -> Any:
    """CSV cell: lists and dicts as JSON, None as an empty cell; 0 and False are kept."""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def write_csv(path: str | Path, rows: list[dict[str, Any]], fields: list[str]) -> Path:
    """Write rows as CSV with the given columns (UTF-8, header row)."""
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)

    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        for row in rows:
            writer.writerow([_cell(row.get(field)) for field in fields])

    return output
