"""Helpers shared by the ``tell.ops`` and CLI tests (synthetic data only, no PII).

Row builders, a throwaway ``tell-data`` checkout with its own remote, and a receipt that
calls every archived line pushed.
"""

from __future__ import annotations

import os
import secrets
import subprocess
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy.orm import Session

from tell.models import AtsBoard, Company, EventRow, Posting, Run, Signal
from tell.ops.archive_receipt import ArchiveReceipt
from tell.publish.data_repo import read_event_ids


def add_run(
    session: Session,
    source: str,
    started: datetime,
    status: str = "ok",
    *,
    minutes: int = 3,
    fetched: int = 1,
    inserted: int = 1,
) -> Run:
    """One finished (or ``running``) ``runs`` row."""
    run = Run(
        run_id=f"{source}-{started:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}",
        source=source,
        started_at=started,
        finished_at=None if status == "running" else started + timedelta(minutes=minutes),
        fetched=fetched,
        inserted=inserted,
        skipped=0,
        errors=0 if status != "failed" else 1,
        status=status,
    )
    session.add(run)
    session.flush()
    return run


def add_company(session: Session, domain: str, *, cik: str | None = None) -> Company:
    company = Company(domain=domain, name=domain.split(".", maxsplit=1)[0].title(), cik=cik)
    session.add(company)
    session.flush()
    return company


def add_board(
    session: Session,
    company: Company | None,
    identifier: str,
    *,
    vendor: str = "greenhouse",
    status: str = "active",
    last_polled_at: datetime | None = None,
) -> AtsBoard:
    board = AtsBoard(
        company_id=company.id if company is not None else None,
        vendor=vendor,
        identifier=identifier,
        confidence=Decimal("0.95"),
        status=status,
        last_polled_at=last_polled_at,
    )
    session.add(board)
    session.flush()
    return board


def add_posting(
    session: Session, board: AtsBoard, external_id: str, seen: datetime, *, closed: bool = False
) -> Posting:
    posting = Posting(
        board_id=board.id,
        external_id=external_id,
        fingerprint=f"fp-{external_id}",
        title="Account Executive",
        title_norm="account executive",
        role_family="sales",
        first_seen_at=seen,
        last_seen_at=seen,
        closed_at=seen if closed else None,
        url=f"https://boards.greenhouse.io/{board.identifier}/jobs/{external_id}",
    )
    session.add(posting)
    session.flush()
    return posting


def add_event(
    session: Session, event_id: str, observed: datetime, *, company: Company | None = None
) -> EventRow:
    row = EventRow(
        event_id=event_id,
        company_id=company.id if company is not None else None,
        source="edgar",
        type="form_d_filed",
        occurred_at=observed - timedelta(hours=6),
        observed_at=observed,
        magnitude=Decimal(1),
        url=f"https://www.sec.gov/Archives/edgar/data/{event_id}/",
        payload={"form_type": "D"},
        run_id="edgar-test",
    )
    session.add(row)
    session.flush()
    return row


def add_signal(session: Session, event: EventRow, company: Company) -> Signal:
    signal = Signal(
        company_id=company.id,
        event_id=event.event_id,
        signal_type="funding",
        role_family=None,
        weight=Decimal("3.0"),
        magnitude=Decimal(1),
        half_life_days=45,
        starts_at=event.occurred_at,
    )
    session.add(signal)
    session.flush()
    return signal


# --- tell-data checkout -----------------------------------------------------------------------


def run_git(cwd: Path, *args: str, check: bool = True) -> str:
    """One git command that ignores the developer's own configuration and environment."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    identity = ("-c", "user.name=tell-test", "-c", "user.email=tell-test@tell.example")
    out = subprocess.run(
        ["git", *identity, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=check,
    )
    return out.stdout.strip()


@dataclass(frozen=True)
class DataCheckout:
    """A clone at ``path`` on branch ``main``, and the bare repository it pushes to."""

    path: Path
    remote: Path

    def git(self, *args: str, check: bool = True) -> str:
        return run_git(self.path, *args, check=check)

    def commit(self, message: str = "ingest") -> str:
        """Commit everything in the work tree; return the new commit's sha."""
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def push(self) -> str:
        """Commit and push, as the ingest job does; return the pushed commit's sha."""
        sha = self.commit()
        self.git("push", "-q", "origin", "HEAD")
        return sha


def data_checkout(tmp_path: Path) -> DataCheckout:
    """A bare remote and a clone of it under ``tmp_path``, with one commit pushed."""
    remote = tmp_path / "tell-data.git"
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    run_git(tmp_path, "clone", "-q", str(remote), "tell-data")
    checkout = DataCheckout(path=tmp_path / "tell-data", remote=remote)
    (checkout.path / "README.md").write_text("synthetic tell-data\n", encoding="utf-8")
    checkout.push()
    return checkout


def everything_pushed(out_dir: Path, files: Collection[str]) -> ArchiveReceipt:
    """A receipt for tests about something else: every line on disk counts as pushed."""
    ids = frozenset(i for name in files for i in read_event_ids(out_dir / name))
    return ArchiveReceipt(ref="refs/remotes/origin/main", commit="synthetic", event_ids=ids)
