"""Check that a built ``tell-mcp`` wheel is the package the tests ran against.

The test suite imports ``packages/tell-mcp`` from the source tree, so it cannot see a wheel
that leaves a file out or was built from other code. ``tell-mcp`` 0.1.0 on PyPI is the example:
it drops the feed licence credit (``attribution``) that the source keeps. This script compares
one built wheel with the source tree, in four checks:

* ``metadata``: the wheel's ``METADATA`` and ``tell_mcp.__version__``, ``pyproject.toml`` and
  both versions in ``server.json`` agree, and the ``tell-mcp`` console script is declared.
* ``contents``: every tracked file under ``tell_mcp/`` is in the wheel with the same bytes.
* ``behaviour``: the wheel and the source, each imported in its own process, describe the same
  tools and prompts and return the same results for a small synthetic company, and both keep
  the credit on a credited contribution.
* ``stdio``: the server starts from the wheel, answers a short MCP session and exits cleanly.

Usage: ``python scripts/check_mcp_wheel.py WHEEL [--source packages/tell-mcp]``. Prints one line
per failure and exits 1, or exits 0. Standard library only, no network; the interpreter must
have the package's own dependencies (``mcp``, ``httpx``) installed.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import zipfile
from collections.abc import Iterator
from email.parser import Parser
from pathlib import Path
from typing import IO, Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "packages" / "tell-mcp"

PACKAGE = "tell_mcp"
ENTRY_POINT = ("tell-mcp", "tell_mcp.server:main")
TOOLS = ["coverage", "events", "explain", "in_market", "watch_accounts"]
PROMPTS = ["why_now_email"]
TIMEOUT_S = 60.0

CREDITED_URL = "https://feed.example/blog/synthetic-post"
ATTRIBUTION = {
    "source_name": "Synthetic Feed",
    "source_url": "https://feed.example/blog",
    "license_name": "Synthetic Licence",
    "license_url": "https://feed.example/licence",
    "license_note": "invented for this check",
}
COMPANY: dict[str, Any] = {
    "domain": "co.example",
    "name": "Co",
    "as_of": "2026-10-06",
    "score": 2.5,
    "heat": 50,
    "profile": "default",
    "sources": {"ats": "greenhouse", "edgar_cik": None, "news": True},
    "contributions": [
        {
            "type": "launch",
            "contribution": 1.5,
            "occurred_at": "2026-10-05",
            "summary": "Synthetic credited post",
            "url": CREDITED_URL,
            "attribution": ATTRIBUTION,
        },
        {
            "type": "expansion",
            "contribution": 1.0,
            "occurred_at": "2026-10-04",
            "summary": "Synthetic expansion",
            "url": "https://news.example/synthetic",
        },
    ],
}

_IMPORT = """
import os, sys
root = sys.argv[1]
sys.path.insert(0, root)
import tell_mcp
if not str(tell_mcp.__file__).startswith(root + os.sep):
    sys.exit(f"imported {tell_mcp.__file__}, not the copy under {root}")
"""
"""Puts one copy of the package first on the path and refuses to go on with any other. The
project environment has the source installed in editable mode, so a wheel without the package
would otherwise be checked against the source itself."""

_PROBE = (
    _IMPORT
    + """
import asyncio, json
from tell_mcp import server as srv

def dump(model, keys):
    data = model.model_dump(mode="json", by_alias=True)
    return {key: data.get(key) for key in keys}

company = json.loads(sys.argv[2])
watchlist = {"slug": "pilot", "as_of": company["as_of"], "companies": [company]}
tools = asyncio.run(srv.mcp.list_tools())
prompts = asyncio.run(srv.mcp.list_prompts())
print(json.dumps({
    "instructions": srv.mcp.instructions,
    "tools": {t.name: dump(t, ("description", "inputSchema")) for t in tools},
    "prompts": {p.name: dump(p, ("description", "arguments")) for p in prompts},
    "select_in_market": srv.select_in_market(watchlist, min_score=0),
    "derive_events": srv.derive_events(company),
    "why_now_text": srv.why_now_text(company["domain"], company),
    "coverage_row": srv.coverage_row(company["domain"], company),
    "coverage_row_unknown": srv.coverage_row(company["domain"], None),
}))
"""
)

_SERVE = _IMPORT + "from tell_mcp.server import main\nmain([])\n"


class CheckError(Exception):
    """A check could not go on; the message is its one failure line."""


def _command(code: str, *args: str) -> list[str]:
    # -I ignores PYTHONPATH and the working directory; -B writes no __pycache__ in the source.
    return [sys.executable, "-I", "-B", "-c", code, *args]


def _environment() -> dict[str, str]:
    """This process's environment without the variables that reconfigure tell-mcp."""
    return {key: value for key, value in os.environ.items() if not key.startswith("TELL_")}


def _last_line(text: str) -> str:
    lines = text.strip().splitlines()
    return lines[-1].strip() if lines else "no error output"


# --- metadata -------------------------------------------------------------------------------


def _dist_info(wheel: zipfile.ZipFile, name: str) -> str:
    """The text of ``*.dist-info/<name>``; empty when the wheel has none."""
    for entry in wheel.namelist():
        if re.fullmatch(rf"[^/]+\.dist-info/{re.escape(name)}", entry):
            return wheel.read(entry).decode("utf-8")
    return ""


def _wheel_dunder_version(wheel: zipfile.ZipFile) -> str | None:
    try:
        text = wheel.read(f"{PACKAGE}/__init__.py").decode("utf-8")
    except KeyError:
        return None
    match = re.search(r'^__version__ = "([^"]+)"$', text, re.MULTILINE)
    return match[1] if match else None


def check_metadata(wheel: Path, source: Path) -> list[str]:
    """Five version strings that must agree, and the console script."""
    server = json.loads((source / "server.json").read_text(encoding="utf-8"))
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    with zipfile.ZipFile(wheel) as zf:
        versions = {
            "wheel METADATA": Parser().parsestr(_dist_info(zf, "METADATA")).get("Version"),
            "wheel tell_mcp.__version__": _wheel_dunder_version(zf),
            "pyproject.toml": project["version"],
            "server.json": server["version"],
            "server.json package": server["packages"][0]["version"],
        }
        entry_points = configparser.ConfigParser(delimiters=("=",))
        entry_points.read_string(_dist_info(zf, "entry_points.txt"))
    failures = []
    if len(set(versions.values())) != 1:
        listed = ", ".join(f"{where} {version}" for where, version in versions.items())
        failures.append(f"metadata: versions differ: {listed}")
    script, target = ENTRY_POINT
    found = entry_points.get("console_scripts", script, fallback=None)
    if found != target:
        failures.append(f"metadata: console script {script} is {found}, expected {target}")
    return failures


# --- contents -------------------------------------------------------------------------------


def source_files(source: Path) -> list[str]:
    """Package files relative to ``source``: what git tracks, or all but ``__pycache__``."""
    try:
        listed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "-C", str(source), "ls-files", "-z", "--", PACKAGE],  # noqa: S607 - PATH git
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        listed = ""  # no git, or not a checkout
    if listed:
        return sorted(name for name in listed.split("\0") if name)
    return sorted(
        path.relative_to(source).as_posix()
        for path in (source / PACKAGE).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )


def check_contents(wheel: Path, source: Path) -> list[str]:
    """Every source file is in the wheel, byte for byte."""
    names = source_files(source)
    if not names:
        return [f"contents: no {PACKAGE}/ files under {source}"]
    failures = []
    with zipfile.ZipFile(wheel) as zf:
        shipped = set(zf.namelist())
        for name in names:
            if name not in shipped:
                failures.append(f"contents: {name} is missing from the wheel")
            elif zf.read(name) != (source / name).read_bytes():
                failures.append(f"contents: {name} differs from the source")
    return failures


# --- behaviour ------------------------------------------------------------------------------


def _probe(root: Path, timeout: float) -> dict[str, Any]:
    """What the copy of the package under ``root`` says and returns, as one JSON document."""
    try:
        done = subprocess.run(  # noqa: S603 - this interpreter, code from this file
            _command(_PROBE, str(root), json.dumps(COMPANY)),
            capture_output=True,
            encoding="utf-8",
            env=_environment(),
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CheckError(f"the probe did not finish within {timeout:g}s") from exc
    if done.returncode != 0:
        raise CheckError(f"the probe failed: {_last_line(done.stderr)}")
    try:
        document: dict[str, Any] = json.loads(done.stdout)
    except ValueError as exc:
        raise CheckError("importing the package printed to stdout") from exc
    return document


def _objects(value: Any) -> Iterator[dict[str, Any]]:
    """Every JSON object anywhere inside ``value``."""
    if isinstance(value, dict):
        yield value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _objects(item)


def _lost_credit(document: dict[str, Any]) -> list[str]:
    """The surfaces that show the credited contribution without its ``attribution``."""
    lost = []
    for surface in ("select_in_market", "derive_events"):
        shown = [o for o in _objects(document[surface]) if o.get("url") == CREDITED_URL]
        if not shown or any(o.get("attribution") != ATTRIBUTION for o in shown):
            lost.append(surface)
    if ATTRIBUTION["source_name"] not in document["why_now_text"]:
        lost.append("why_now_text")
    return lost


def _differences(wheel: Any, source: Any, where: str) -> Iterator[str]:
    """One line per place where two JSON values part ways."""
    if isinstance(wheel, dict) and isinstance(source, dict):
        for key in sorted(wheel.keys() | source.keys()):
            if key not in wheel:
                yield f"{where}.{key} is missing from the wheel"
            elif key not in source:
                yield f"{where}.{key} is only in the wheel"
            else:
                yield from _differences(wheel[key], source[key], f"{where}.{key}")
    elif isinstance(wheel, list) and isinstance(source, list) and len(wheel) == len(source):
        for i, (left, right) in enumerate(zip(wheel, source, strict=True)):
            yield from _differences(left, right, f"{where}[{i}]")
    elif wheel != source:
        yield f"{where} differs from the source"


def check_behaviour(wheel: Path, source: Path, timeout: float = TIMEOUT_S) -> list[str]:
    """The wheel and the source describe and return the same things, credit included."""
    documents: dict[str, dict[str, Any]] = {}
    failures = []
    for label, root in (("wheel", wheel), ("source", source)):
        try:
            documents[label] = _probe(root, timeout)
        except CheckError as exc:
            failures.append(f"behaviour: {label}: {exc}")
            continue
        failures += [
            f"behaviour: {label}: {surface} drops `attribution` from a credited contribution"
            for surface in _lost_credit(documents[label])
        ]
    if len(documents) == 2:
        found = _differences(documents["wheel"], documents["source"], "probe")
        failures += [f"behaviour: {line}" for line in found]
    return failures


# --- standard I/O ---------------------------------------------------------------------------


class _Session:
    """Newline-delimited JSON-RPC over a child process, with one deadline for all of it."""

    def __init__(self, process: subprocess.Popen[str], timeout: float) -> None:
        assert process.stdin is not None
        assert process.stdout is not None
        self._process = process
        self._stdin = process.stdin
        self._timeout = timeout
        self._deadline = time.monotonic() + timeout
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._ids = 0
        threading.Thread(target=self._read, args=(process.stdout,), daemon=True).start()

    def _read(self, stdout: IO[str]) -> None:
        for line in stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _remaining(self) -> float:
        return max(0.0, self._deadline - time.monotonic())

    def notify(self, method: str, **fields: Any) -> None:
        try:
            self._stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **fields}) + "\n")
            self._stdin.flush()
        except OSError as exc:
            raise CheckError(f"the server stopped before {method}") from exc

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send one request and wait for its reply; skips the server's own notifications."""
        self._ids += 1
        self.notify(method, id=self._ids, params=params)
        while True:
            try:
                line = self._lines.get(timeout=self._remaining())
            except queue.Empty as exc:
                raise CheckError(f"no reply to {method} within {self._timeout:g}s") from exc
            if line is None:
                raise CheckError(f"the server stopped without answering {method}")
            try:
                message = json.loads(line)
            except ValueError as exc:
                raise CheckError(f"stdout has a line that is not JSON: {line.strip()!r}") from exc
            if not isinstance(message, dict) or message.get("id") != self._ids:
                continue
            if "result" not in message:
                raise CheckError(f"{method} returned an error: {message.get('error')}")
            result: dict[str, Any] = message["result"]
            return result

    def finish(self) -> None:
        """Close stdin, which is how an MCP client ends a session; the server must exit 0."""
        self._stdin.close()
        try:
            code = self._process.wait(timeout=self._remaining())
        except subprocess.TimeoutExpired as exc:
            raise CheckError("the server kept running after its input closed") from exc
        if code != 0:
            raise CheckError(f"the server exited with code {code}")


def _exchange(session: _Session) -> list[str]:
    client = {"name": "check-mcp-wheel", "version": "1"}
    session.call(
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client},
    )
    session.notify("notifications/initialized")
    failures = []
    for kind, expected in (("tools", TOOLS), ("prompts", PROMPTS)):
        names = sorted(item["name"] for item in session.call(f"{kind}/list", {})[kind])
        if names != expected:
            failures.append(f"stdio: {kind} are {names}, expected {expected}")
    arguments = {"domains": [COMPANY["domain"]], "watchlist": "Wheel check"}
    result = session.call("tools/call", {"name": "watch_accounts", "arguments": arguments})
    if result.get("isError", False) is not False or not result.get("content"):
        failures.append("stdio: watch_accounts did not return a result")
    session.finish()
    return failures


def check_stdio(wheel: Path, timeout: float = TIMEOUT_S) -> list[str]:
    """Serve from the wheel and hold one short session. No tool used here reads the network."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as stderr:
        process = subprocess.Popen(  # noqa: S603 - this interpreter, code from this file
            _command(_SERVE, str(wheel)),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            encoding="utf-8",
            env=_environment(),
        )
        try:
            return _exchange(_Session(process, timeout))
        except CheckError as exc:
            process.kill()
            process.wait()
            stderr.seek(0)
            return [f"stdio: {exc} ({_last_line(stderr.read())})"]
        finally:
            process.kill()
            process.wait()
            if process.stdin is not None:
                with contextlib.suppress(OSError):  # a dead server leaves bytes unflushed
                    process.stdin.close()


# --- entry point ----------------------------------------------------------------------------


def check(wheel: Path, source: Path) -> list[str]:
    """All four checks; every failure is reported, not just the first."""
    try:
        return [
            *check_metadata(wheel, source),
            *check_contents(wheel, source),
            *check_behaviour(wheel, source),
            *check_stdio(wheel),
        ]
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"cannot read the wheel or the source: {exc}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("wheel", type=Path, help="the built tell_mcp-*.whl")
    parser.add_argument(
        "--source",
        default=DEFAULT_SOURCE,
        type=Path,
        help="the package's source directory (default: packages/tell-mcp)",
    )
    args = parser.parse_args(argv)
    failures = check(args.wheel.resolve(), args.source.resolve())
    for failure in failures:
        print(f"mcp wheel: {failure}", file=sys.stderr)
    if not failures:
        print(f"mcp wheel: {args.wheel.name} matches the source tree")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
