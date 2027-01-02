"""Shared by the tell-mcp tests: the fixture site, its overrides and a pinned clock."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import respx

from tell_mcp import server as srv

FIXTURES = Path(__file__).resolve().parents[2] / "packages" / "tell-mcp" / "tests" / "fixtures"
BASE = "https://tell-data.test/site"


def _serve_fixture(path: str) -> httpx.Response:
    file = FIXTURES / path.lstrip("/")
    if not path.startswith("/api/v0/") or not file.is_file():
        return httpx.Response(404, text="Not Found")
    return httpx.Response(
        200, content=file.read_bytes(), headers={"content-type": "application/json"}
    )


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Six hours after the fixture site's ``generated_at``, so its snapshot is ``current``."""
    monkeypatch.setattr(srv, "_now", lambda: datetime(2026, 10, 6, 18, tzinfo=UTC))


@pytest.fixture
def overrides() -> dict[str, httpx.Response | Exception]:
    """What replaces the fixture tree for one test, by path under ``BASE``."""
    return {}


@pytest.fixture
def site(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, httpx.Response | Exception]
) -> Iterator[respx.MockRouter]:
    """The static API at ``BASE``, served from the fixtures; everything else 404s."""
    monkeypatch.setenv("TELL_BASE_URL", BASE)

    def serve(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(urlsplit(BASE).path)
        replaced = overrides.get(path)
        if isinstance(replaced, Exception):
            raise replaced
        return _serve_fixture(path) if replaced is None else replaced

    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=BASE).mock(side_effect=serve)
        yield router
