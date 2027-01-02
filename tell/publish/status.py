"""Snapshot status: what a published page or file says about its own age (ADR 0047).

A page produced at time T is read at any later time, so nothing on it may be true only at
T. Three layers, strongest first:

1. **A declared pause wins.** When the operator sets ``TELL_COLLECTION_STATUS=paused``,
   every page and ``health.json`` say so, whatever the artifact's age. A weekly page becomes
   an archive that no later build rewrites, so it says so in the past tense.
2. **Age is evaluated where the reading happens.** ``tell-mcp`` compares
   ``health.json``'s ``generated_at`` with its own clock; on a page, the inline script in
   ``base.html`` does the same. :func:`snapshot_state` is the rule both follow.
3. **The words are safe without either.** With scripts off and no pause declared, the
   text names an absolute time and says the page does not update itself.

:func:`stamp_site` applies the first layer to a site tree that already exists on disk. It
reads and writes files only: no database session is opened and no ``runs`` row is written,
so it can label a published snapshot while the publisher is off.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import jsonschema
from jinja2 import Template

from tell.collectors.base import parse_iso
from tell.config import get_settings
from tell.publish.health import STALE_AFTER

__all__ = [
    "END_MARKER",
    "INSERTED_MARKER",
    "STALE_AFTER",
    "START_MARKER",
    "Collection",
    "CollectionStatus",
    "SnapshotState",
    "StampError",
    "StampResult",
    "collection_from_settings",
    "snapshot_context",
    "snapshot_state",
    "stamp_site",
]

CollectionStatus = Literal["active", "paused", "demo"]
SnapshotState = Literal["demo", "paused", "stale", "current"]

START_MARKER = "<!-- tell:snapshot-status:start -->"
END_MARKER = "<!-- tell:snapshot-status:end -->"
"""The comments ``snapshot_status.html`` is wrapped in."""
INSERTED_MARKER = "<!-- tell:snapshot-status:inserted -->"
"""Written above a block :func:`stamp_site` added to a page that had none, so a later
``active`` stamp can take the block out again instead of leaving one the page never had."""

_RECORDED_TIME = re.compile(r'data-generated-at="([^"]*)" data-generated-label="([^"]*)"')
_MAIN = "<main>"


@dataclass(frozen=True)
class Collection:
    """Whether scheduled collection is running, as declared by the operator.

    ``demo`` is never a setting: only the synthetic demo declares it.
    """

    status: CollectionStatus
    since: date | None = None
    """When the pause began. ``None`` unless paused."""
    note: str | None = None
    """One optional sentence from the operator, shown after the pause."""

    def __post_init__(self) -> None:
        if self.status != "paused" and (self.since is not None or self.note is not None):
            msg = "since and note describe a pause; the status is not paused"
            raise ValueError(msg)
        if self.note is not None and not self.note.strip():
            msg = "note must not be blank"
            raise ValueError(msg)

    def to_dict(self) -> dict[str, str]:
        """The ``collection`` object of ``health.json``: absent facts are left out."""
        out: dict[str, str] = {"status": self.status}
        if self.since is not None:
            out["since"] = self.since.isoformat()
        if self.note is not None:
            out["note"] = self.note
        return out


def collection_from_settings() -> Collection:
    """``TELL_COLLECTION_STATUS`` and ``TELL_COLLECTION_PAUSED_SINCE``."""
    settings = get_settings()
    return Collection(
        status=settings.tell_collection_status, since=settings.tell_collection_paused_since
    )


def snapshot_state(generated_at: datetime, now: datetime, collection: Collection) -> SnapshotState:
    """What a snapshot generated at ``generated_at`` is when it is read at ``now``.

    ``demo``, then ``paused``, then ``stale`` once it is more than :data:`STALE_AFTER` old,
    else ``current``. The script in ``base.html`` applies the same rule.
    """
    if collection.status != "active":
        return collection.status
    return "stale" if now - generated_at > STALE_AFTER else "current"


def snapshot_context(
    generated_at: datetime,
    collection: Collection,
    *,
    exact: bool = True,
    weekly_edition: bool = False,
) -> dict[str, Any]:
    """The ``snapshot`` variable of ``base.html`` and ``snapshot_status.html``.

    ``exact`` is false when only the day is known: the label then names the day alone.
    ``weekly_edition`` marks a page that outlives the next build (``weekly/*.html``): a pause
    is then worded as a past fact, which stays true after collection resumes.

    ``generated_at`` keeps milliseconds, the precision of the browser clock it is compared
    with, so the script in ``base.html`` and :func:`snapshot_state` agree at the boundary.
    """
    return {
        "collection": collection.status,
        "since": collection.since.isoformat() if collection.since is not None else None,
        "note": collection.note,
        "generated_at": generated_at.isoformat(timespec="milliseconds"),
        "generated_label": generated_at.strftime(
            "%Y-%m-%d %H:%M UTC" if exact else "%Y-%m-%d (UTC)"
        ),
        "stale_after_hours": int(STALE_AFTER / timedelta(hours=1)),
        "weekly_edition": weekly_edition,
    }


# --- stamping a tree that already exists ----------------------------------------------------------


class StampError(ValueError):
    """The tree cannot be stamped. Raised before any file is written."""


@dataclass(frozen=True)
class StampResult:
    """What :func:`stamp_site` did."""

    status: str
    since: str | None
    pages_stamped: int
    """Pages that carry a status block after the stamp."""
    health_json: str
    """The JSON file rewritten, relative to the site directory."""
    skipped_archived_weekly: int
    """Archived weekly editions, which are never rewritten."""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read(path: Path) -> str:
    """The file's text with its line endings untouched."""
    return path.read_bytes().decode("utf-8")


def _load(path: Path, validate: Callable[[Any], None]) -> dict[str, Any]:
    try:
        obj: dict[str, Any] = json.loads(_read(path))
        validate(obj)
    except FileNotFoundError as exc:
        msg = f"{path} does not exist: not a published site"
        raise StampError(msg) from exc
    except (ValueError, jsonschema.ValidationError) as exc:
        reason = exc.message if isinstance(exc, jsonschema.ValidationError) else exc
        msg = f"{path}: {reason}"
        raise StampError(msg) from exc
    return obj


def _stamped(path: Path, text: str, snapshot: Mapping[str, Any], partial: Template) -> str:
    """``text`` with its status block saying ``snapshot``; every other character unchanged.

    ``snapshot`` carries the run time in ``health.json``. That file can be written without the
    pages, so its time is never given as a page's own. A page that records its generation
    time keeps it. A page published before the block existed records none: its block says so
    and names the health report's time as the health report's.
    """
    unrecorded = {
        "generated_at": None,
        "generated_label": None,
        "health_label": snapshot["generated_label"],
    }
    start, end = text.find(START_MARKER), text.find(END_MARKER)
    if start >= 0 and end > start:
        end += len(END_MARKER)
        recorded = _RECORDED_TIME.search(text, start, end)
        own = (
            {"generated_at": recorded.group(1), "generated_label": recorded.group(2)}
            if recorded is not None
            else unrecorded
        )
        inserted = text.rfind(INSERTED_MARKER, 0, start)
        if inserted >= 0 and snapshot["collection"] == "active":
            return text[:inserted] + text[end:].removeprefix("\n")
        return text[:start] + partial.render(snapshot={**snapshot, **own}).strip() + text[end:]
    if snapshot["collection"] == "active":
        return text
    main = text.find(_MAIN)
    if main < 0:
        msg = f"{path}: no status block and no {_MAIN} to put one before"
        raise StampError(msg)
    block = partial.render(snapshot={**snapshot, **unrecorded}).strip()
    return f"{text[:main]}{INSERTED_MARKER}\n{block}\n{text[main:]}"


def stamp_site(site_dir: Path, collection: Collection) -> StampResult:
    """Label the site tree at ``site_dir`` with ``collection``, without a database.

    Under ``site_dir``: ``api/v0/health.json`` gets the ``collection`` object and keeps every
    other value; ``health.html`` is rendered again from it; ``index.html``,
    ``form-d-filings.html``, every ``companies/*.html`` and the weekly page
    ``api/v0/weekly/latest.json`` names have their status block replaced (or added before
    ``<main>``); ``style.css`` is copied so the block is styled. Apart from ``health.html`` no
    page's own copy changes. Archived weekly pages, the redirect stub and every other JSON file
    are left alone. Running it twice writes the same bytes. A page that does not record when
    it was generated is labelled as such, not with the time in ``health.json``.

    The next active :func:`tell.publish.site.render_site` overwrites every stamped file except a
    weekly page whose week is over by then. That page is an archive, so its block is worded to
    stay true after collection resumes.

    Everything is computed before anything is written: :class:`StampError` means the tree
    is as it was.
    """
    # Lazy: both modules import this one for the status every page and health.json carry.
    from tell.publish import json_api, site  # noqa: PLC0415
    from tell.publish.weekly import IsoWeek  # noqa: PLC0415

    api = site_dir / "api" / "v0"
    health = _load(api / "health.json", json_api.validate_health_json)
    try:
        generated_at = parse_iso(health["generated_at"])
    except ValueError as exc:
        msg = f"{api / 'health.json'}: generated_at is not a timestamp"
        raise StampError(msg) from exc
    health = {key: value for key, value in health.items() if key != "collection"}
    health["collection"] = collection.to_dict()
    json_api.validate_health_json(health)

    latest = api / "weekly" / "latest.json"
    if latest.is_file():
        week = str(_load(latest, json_api.validate_weekly_json)["week"])
    else:
        week = IsoWeek.containing(generated_at.date()).previous().label

    env = site.environment()
    snapshot = snapshot_context(generated_at, collection)
    source = str(health["generated_by"])
    sha = source.rpartition("/commit/")[2] if "/commit/" in source else None
    context = site.page_context(generated_at.date(), sha, week, "", generated_at=generated_at) | {
        "snapshot": snapshot
    }
    if sha is not None:
        context["generated_by_url"] = source
    pages = {site_dir / "health.html": env.get_template("health.html").render(**context, h=health)}

    partial = env.get_template("snapshot_status.html")
    weekly_page = site_dir / "weekly" / f"{week}.html"
    for path in (
        site_dir / "index.html",
        site_dir / site.FILINGS_PAGE,
        weekly_page,
        *sorted((site_dir / "companies").glob("*.html")),
    ):
        if path.is_file():
            pages[path] = _stamped(
                path, _read(path), snapshot | {"weekly_edition": path == weekly_page}, partial
            )

    for path, text in pages.items():
        path.write_bytes(text.encode("utf-8"))
    site.write_json(api / "health.json", health)
    shutil.copyfile(site.TEMPLATE_DIR / "style.css", site_dir / "style.css")
    return StampResult(
        status=collection.status,
        since=collection.since.isoformat() if collection.since is not None else None,
        pages_stamped=sum(START_MARKER in text for text in pages.values()),
        health_json="api/v0/health.json",
        skipped_archived_weekly=sum(
            path != weekly_page for path in (site_dir / "weekly").glob("*.html")
        ),
    )
