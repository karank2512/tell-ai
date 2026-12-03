"""Synthetic entity-match gap measurement (lane task 3, 2026-12-03).

Every company and issuer here is invented; the fixture is
``tests/resolve/synthetic_match_cases.json``. The harness seeds the companies,
replays each case's event through :func:`resolve_events` in order, and compares
the recorded decision with the desired outcome.

Setting ``SYNTHETIC_GAP_REPORT`` to a file path writes the per-case result and
the aggregate numbers as JSON, so the before/after diff lives outside the suite.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from tell.collectors.base import discover_collectors, start_run
from tell.models import Company, EventRow
from tell.resolve.match import (
    AUTO_LINK_RULES,
    add_aliases,
    backfill_aliases,
    resolve_events,
)

FIXTURE = Path(__file__).with_name("synthetic_match_cases.json")
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
REPORT_ENV = "SYNTHETIC_GAP_REPORT"


def _seed(db_session: Session, spec: dict[str, Any]) -> dict[str, int]:
    ids: dict[str, int] = {}
    for row in spec["companies"]:
        extra: dict[str, Any] = {
            "hq_city": row.get("hq_city"),
            "hq_state": row.get("hq_state"),
            "yc_batch": row.get("yc_batch"),
        }
        if row.get("yc_status"):
            extra["yc_status"] = row["yc_status"]
        else:
            extra["yc_status"] = None
        company = Company(domain=row["domain"], name=row["name"], **extra)
        db_session.add(company)
        db_session.flush()
        ids[row["key"]] = company.id
    for row in spec["companies"]:
        aliases = list(row.get("aliases", []))
        if aliases:
            add_aliases(db_session, ids[row["key"]], aliases, source="manual")
    backfill_aliases(db_session)
    return ids


def _payload(case: dict[str, Any]) -> dict[str, Any]:
    event = case["event"]
    if event["type"] == "form_d_filed":
        return {
            "accession_number": f"0009992000-26-{int(event['cik'][-4:]):06d}",
            "cik": event["cik"],
            "form_type": "D",
            "date_filed": "2026-12-01",
            "issuer_name": event["issuer_name"],
            "issuer_city": event.get("issuer_city"),
            "issuer_state": event.get("issuer_state"),
            "previous_names": event.get("previous_names", []),
            "jurisdiction_of_inc": event.get("jurisdiction_of_inc"),
            "year_of_inc": event.get("year_of_inc"),
            "entity_type": event.get("entity_type"),
            "industry_group_type": event.get("industry_group_type"),
            "amendments": [],
        }
    if event["type"] == "form_s1_filed":
        return {
            "accession_number": f"0009992000-26-{int(event['cik'][-4:]):06d}",
            "cik": event["cik"],
            "form_type": "S-1",
            "date_filed": "2026-12-01",
            "company_name": event["company_name"],
            "issuer_city": event.get("issuer_city"),
            "issuer_state": event.get("issuer_state"),
        }
    return {
        "title": event["title"],
        "query": event["query"],
        "match": {"rule": "news_query"},
        "key": f"news:{case['id']}",
    }


def _events(db_session: Session, spec: dict[str, Any]) -> list[EventRow]:
    rows: list[EventRow] = []
    for index, case in enumerate(spec["cases"]):
        event = case["event"]
        at = NOW + timedelta(minutes=index)
        row = EventRow(
            event_id=f"syn-{case['id']}",
            company_id=None,
            source=event.get("source", "edgar"),
            type=event["type"],
            occurred_at=at,
            observed_at=at,
            magnitude=Decimal(1),
            url=f"https://example.test/syn-{case['id']}",
            payload=_payload(case),
            run_id="synthetic-gaps",
        )
        db_session.add(row)
        rows.append(row)
    db_session.flush()
    return rows


def _action(rule: str) -> str:
    return "auto_link" if rule in AUTO_LINK_RULES else "review" if rule == "R5" else "unlinked"


def test_synthetic_gap_set(db_session: Session) -> None:
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ids = _seed(db_session, spec)
    rows = _events(db_session, spec)

    stats = resolve_events(db_session, now=NOW)

    records: list[dict[str, Any]] = []
    failures: list[str] = []
    for case, row in zip(spec["cases"], rows, strict=True):
        db_session.refresh(row)
        match = row.payload.get("match") or {}
        rule = match.get("rule", "R6")
        expect = case["expect"]
        linked_key = next((k for k, v in ids.items() if v == row.company_id), None)
        problems: list[str] = []
        if _action(rule) != expect["action"]:
            problems.append(f"action {rule}->{_action(rule)} != {expect['action']}")
        if "company" in expect and linked_key != expect["company"]:
            problems.append(f"linked {linked_key!r} != {expect['company']!r}")
        if "rules" in expect and rule not in expect["rules"]:
            problems.append(f"rule {rule} not in {expect['rules']}")
        record = {
            "id": case["id"],
            "category": case["category"],
            "expect": expect,
            "actual": {
                "rule": rule,
                "action": _action(rule),
                "company": linked_key,
                "guard_failed": match.get("guard_failed"),
                "proposed_company_id": match.get("proposed_company_id"),
                "candidates": match.get("candidates"),
            },
            "pass": not problems,
        }
        records.append(record)
        if problems:
            failures.append(f"{case['id']} [{case['category']}]: {'; '.join(problems)}")

    report_path = os.environ.get(REPORT_ENV)
    if report_path:
        report = {
            "total": len(records),
            "passed": sum(1 for r in records if r["pass"]),
            "stats": stats.to_dict(),
            "by_category": {
                category: {
                    "total": sum(1 for r in records if r["category"] == category),
                    "passed": sum(1 for r in records if r["category"] == category and r["pass"]),
                }
                for category in sorted({r["category"] for r in records})
            },
            "cases": records,
        }
        Path(report_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    assert not failures, "synthetic gap cases failed:\n" + "\n".join(failures)


def test_synthetic_fixtures_replay(db_session: Session) -> None:
    """Every ``normal_synthetic.json`` replays through the collector's own fixture path."""
    found = 0
    for spec in discover_collectors():
        path = spec.fixture_dir / "normal_synthetic.json"
        if not path.is_file():
            continue
        found += 1
        run = start_run(db_session, spec.source, now=NOW)
        result = spec.run_fixture(db_session, path, run_id=run, now=NOW)
        db_session.flush()
        assert result.fetched > 0, f"{spec.source}: fixture fetched nothing"
        assert result.inserted >= 1, f"{spec.source}: fixture inserted nothing"
        again = spec.run_fixture(
            db_session, path, run_id=start_run(db_session, spec.source, now=NOW), now=NOW
        )
        assert again.inserted == 0, f"{spec.source}: replay was not idempotent"
    assert found >= 7, f"expected >=7 synthetic source fixtures, found {found}"
