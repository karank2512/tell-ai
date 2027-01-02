"""The demo's static pages: packaged snapshots plus the ledger, rendered to HTML (ADR 0048).

Reads only what ``tell_mcp.demo`` ships and ``inputs.json``, so the pages show the bytes an
agent gets from ``tell-mcp --demo``. The stylesheet and the status banner are the real site's;
there is no script, no rating link and no link to a receipt, because none of them resolves.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from tell.demo.build import GENERATED_BY, load_inputs
from tell.publish.site import TEMPLATE_DIR as SITE_TEMPLATE_DIR
from tell.publish.status import Collection
from tell_mcp import demo

__all__ = ["render"]

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def _environment() -> Environment:
    """The demo's templates first, then the site's, for the shared status partial."""
    return Environment(
        loader=FileSystemLoader([str(TEMPLATE_DIR), str(SITE_TEMPLATE_DIR)]),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _packaged(date: str, path: str) -> bytes:
    data = demo.read(date, path)
    if data is None:
        msg = f"the packaged demo has no api/v0/{path} for {date}"
        raise FileNotFoundError(msg)
    return data


def render(out: Path) -> Path:
    """Write the demo site under ``out`` and return the path of its ``index.html``."""
    ledger = demo.ledger()
    env = _environment()
    common = {
        "snapshot": {"collection": Collection("demo").status},
        "dates": demo.DATES,
        "generated_by": GENERATED_BY,
    }

    def write(path: str, template: str, **context: Any) -> Path:
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        root = "../" * path.count("/")
        text = env.get_template(template).render(**common, root=root, **context)
        target.write_text(text, encoding="utf-8")
        return target

    for date in demo.DATES:
        copies = ["health.json", f"watchlists/{demo.WATCHLIST}.json"]
        for account in ledger["accounts"]:
            path = f"companies/{account['domain']}.json"
            company = json.loads(_packaged(date, path))
            write(
                f"{date}/{account['domain']}.html",
                "account.html",
                c=company,
                date=date,
                decision=account["snapshots"][date]["decision"],
                threshold=ledger["alert_threshold"],
            )
            copies.append(path)
        for path in copies:
            target = out / date / "api" / "v0" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_packaged(date, path))
    shutil.copyfile(SITE_TEMPLATE_DIR / "style.css", out / "style.css")
    write("inputs.html", "inputs.html", accounts=load_inputs()["accounts"])
    return write("index.html", "index.html", ledger=ledger)
