# src/umucollect/progress.py

from __future__ import annotations

import sys
from collections.abc import Iterable, Iterator
from typing import TypeVar

from tqdm import tqdm

T = TypeVar("T")


def progress(
    iterable: Iterable[T],
    *,
    desc: str | None = None,
    unit: str = "it",
    total: int | None = None,
    enabled: bool | None = None,
) -> Iterator[T]:
    """Wrap an iterable with tqdm when running interactively.

    Progress bars are disabled automatically when stderr is not a TTY,
    which avoids noisy logs in cron jobs and redirected outputs.
    """
    if enabled is None:
        enabled = sys.stderr.isatty()

    if not enabled:
        yield from iterable
        return

    yield from tqdm(
        iterable,
        desc=desc,
        unit=unit,
        total=total,
    )