"""``tell demo``: the offline synthetic demo (ADR 0048). No database, no network."""

from __future__ import annotations

import json
import shutil
from importlib.resources import as_file, files
from pathlib import Path
from typing import Annotated

import typer

from tell.demo.build import build, load_inputs
from tell.demo.render import render

__all__ = ["app", "freeze"]

app = typer.Typer(
    name="demo",
    help="The offline synthetic demo: invented accounts replayed through the shipped rules.",
    no_args_is_help=True,
    add_completion=False,
)


@app.command("render")
def render_command(
    out: Annotated[
        Path, typer.Option("--out", file_okay=False, help="Directory to write the pages to.")
    ],
) -> None:
    """Write the demo as static pages and print where index.html is."""
    typer.echo(json.dumps({"index": str(render(out))}))


def freeze(target: Path) -> list[str]:
    """Replace the JSON under ``target`` with a fresh replay; the paths written, sorted."""
    built = build(load_inputs())  # before anything is removed: bad inputs must change nothing
    for child in target.iterdir():
        if child.is_dir() and (child / "api").is_dir():
            shutil.rmtree(child)
    for path, data in built.items():
        file = target / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    return sorted(built)


@app.command("freeze")
def freeze_command() -> None:
    """Rewrite the packaged demo from inputs.json (maintainers, in a checkout)."""
    with as_file(files("tell_mcp").joinpath("demo")) as target:
        typer.echo(json.dumps({"written": len(freeze(target))}))
