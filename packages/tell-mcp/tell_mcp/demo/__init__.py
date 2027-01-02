"""The packaged synthetic demo: two dated snapshots of three invented accounts (ADR 0048).

``<date>/api/v0/`` holds the same files the public static API serves, produced by replaying
``tell/demo/inputs.json`` through tell's shipped scoring, source policy and enrichment gate.
Nothing here is real: every company is invented and sits on a reserved ``.example`` domain.
Do not edit the JSON by hand. ``tell demo freeze`` writes it, and a test replays the inputs and
compares.

Files are read through :mod:`importlib.resources`, so this works from an installed wheel.
"""

from __future__ import annotations

import json
import re
from importlib.resources import files
from typing import Any, Final

__all__ = ["DATES", "DEFAULT_DATE", "WATCHLIST", "ledger", "read"]

DATES: Final[tuple[str, ...]] = ("2026-10-06", "2026-10-20")
"""The days a snapshot exists for, oldest first."""
DEFAULT_DATE: Final = DATES[-1]
WATCHLIST: Final = "demo"
"""The slug of the demo's one watchlist."""

_SEGMENT = re.compile(r"[a-z0-9-][a-z0-9.-]*")


def read(date: str, path: str) -> bytes | None:
    """The file at ``api/v0/<path>`` in the snapshot of ``date``, or ``None``.

    ``None`` covers everything that is not a packaged file, a path that tries to leave the
    snapshot included: no segment may start with a dot.
    """
    segments = path.split("/")
    if date not in DATES or not all(_SEGMENT.fullmatch(s) for s in segments):
        return None
    found = files("tell_mcp").joinpath("demo", date, "api", "v0", *segments)
    return found.read_bytes() if found.is_file() else None


def ledger() -> dict[str, Any]:
    """Decisions, changes between the two dates, and inputs the source policy excluded."""
    data: dict[str, Any] = json.loads(
        files("tell_mcp").joinpath("demo", "ledger.json").read_text(encoding="utf-8")
    )
    return data
