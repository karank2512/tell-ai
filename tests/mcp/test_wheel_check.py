"""``scripts/check_mcp_wheel.py``: what it accepts and what it refuses.

Each wheel here is a zip written from the source tree with generated metadata, so no build
backend and no network is needed; CI runs the script on a really built wheel.
"""

from __future__ import annotations

import shutil
import tomllib
import zipfile
from collections.abc import Mapping
from pathlib import Path

import pytest
from scripts import check_mcp_wheel as check

SOURCE = check.DEFAULT_SOURCE
VERSION = tomllib.loads((SOURCE / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]
SERVER = "tell_mcp/server.py"


def _wheel(
    tmp_path: Path,
    *,
    source: Path = SOURCE,
    version: str = VERSION,
    script: str = "tell-mcp = tell_mcp.server:main",
    leave_out: str | None = None,
    replace: Mapping[str, str] | None = None,
) -> Path:
    """A wheel-shaped zip of ``source``, optionally without one file or with others replaced."""
    path = tmp_path / f"tell_mcp-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        for name in check.source_files(source):
            if name == leave_out:
                continue
            changed = (replace or {}).get(name)
            zf.writestr(name, (source / name).read_bytes() if changed is None else changed)
        info = f"tell_mcp-{version}.dist-info"
        zf.writestr(
            f"{info}/METADATA", f"Metadata-Version: 2.4\nName: tell-mcp\nVersion: {version}\n"
        )
        zf.writestr(f"{info}/entry_points.txt", f"[console_scripts]\n{script}\n")
    return path


def _server_with(old: str, new: str) -> dict[str, str]:
    text = (SOURCE / SERVER).read_text(encoding="utf-8")
    assert old in text
    return {SERVER: text.replace(old, new)}


def test_a_faithful_wheel_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wheel = _wheel(tmp_path)
    assert check.main([str(wheel)]) == 0
    out, err = capsys.readouterr()
    assert wheel.name in out
    assert err == ""


def test_a_wheel_that_drops_the_feed_credit_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The regression in tell-mcp 0.1.0: the credit is gone from every ranked row and event."""
    wheel = _wheel(tmp_path, replace=_server_with('"summary", "url", "attribution")', '"url")'))
    assert check.main([str(wheel)]) == 1
    lines = capsys.readouterr().err.splitlines()
    for surface in ("select_in_market", "derive_events"):
        assert (
            f"mcp wheel: behaviour: wheel: {surface} drops `attribution` from a credited "
            "contribution"
        ) in lines
    assert not any("source: " in line for line in lines)  # the source itself keeps it


def test_a_source_that_drops_the_credit_fails_too(tmp_path: Path) -> None:
    """Parity alone would accept a wheel and a source that both lost it."""
    source = tmp_path / "tell-mcp"
    shutil.copytree(SOURCE, source, ignore=shutil.ignore_patterns("__pycache__"))
    for name, text in _server_with(', "attribution")', ")").items():
        (source / name).write_text(text, encoding="utf-8")
    failures = check.check_behaviour(_wheel(tmp_path, source=source), source)
    assert len(failures) == 4
    assert all("drops `attribution`" in line for line in failures)


def test_a_changed_description_fails(tmp_path: Path) -> None:
    replace = _server_with("Dated events behind", "Live events behind")
    assert check.check_behaviour(_wheel(tmp_path, replace=replace), SOURCE) == [
        "behaviour: probe.tools.events.description differs from the source"
    ]


def test_a_missing_data_file_fails(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path, leave_out="tell_mcp/py.typed")
    assert check.check_contents(wheel, SOURCE) == [
        "contents: tell_mcp/py.typed is missing from the wheel"
    ]


def test_contents_without_git(tmp_path: Path) -> None:
    """Outside a checkout every file counts, except compiled ones."""
    source = tmp_path / "tell-mcp"
    (source / "tell_mcp" / "__pycache__").mkdir(parents=True)
    (source / "tell_mcp" / "__init__.py").write_text("", encoding="utf-8")
    (source / "tell_mcp" / "data.json").write_text("{}", encoding="utf-8")
    (source / "tell_mcp" / "__pycache__" / "x.pyc").write_bytes(b"")
    wheel = _wheel(tmp_path, source=source, leave_out="tell_mcp/data.json")
    assert check.check_contents(wheel, source) == [
        "contents: tell_mcp/data.json is missing from the wheel"
    ]
    assert check.check_contents(wheel, tmp_path / "nowhere") == [
        f"contents: no tell_mcp/ files under {tmp_path / 'nowhere'}"
    ]


def test_one_changed_byte_fails(tmp_path: Path) -> None:
    name = "tell_mcp/client.py"
    text = (SOURCE / name).read_text(encoding="utf-8")
    wheel = _wheel(tmp_path, replace={name: text.replace("TIMEOUT_S = 20.0", "TIMEOUT_S = 30.0")})
    assert check.check_contents(wheel, SOURCE) == [
        "contents: tell_mcp/client.py differs from the source"
    ]


def test_a_different_metadata_version_fails(tmp_path: Path) -> None:
    (failure,) = check.check_metadata(_wheel(tmp_path, version="9.9.9"), SOURCE)
    assert failure.startswith("metadata: versions differ: wheel METADATA 9.9.9, ")
    assert f"pyproject.toml {VERSION}" in failure


def test_a_wrong_console_script_fails(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path, script="tell-mcp = tell_mcp.server:serve")
    assert check.check_metadata(wheel, SOURCE) == [
        "metadata: console script tell-mcp is tell_mcp.server:serve, expected tell_mcp.server:main"
    ]


def test_a_server_that_fails_to_import_fails_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wheel = _wheel(tmp_path, replace={SERVER: 'raise RuntimeError("broken build")\n'})
    assert check.main([str(wheel)]) == 1
    err = capsys.readouterr().err
    assert "behaviour: wheel: the probe failed: RuntimeError: broken build" in err
    (stdio,) = [line for line in err.splitlines() if "stdio:" in line]
    assert "the server stopped" in stdio
    assert "(RuntimeError: broken build)" in stdio


@pytest.mark.parametrize(
    ("main", "expected"),
    [
        ("import time; time.sleep(60)", "stdio: no reply to initialize within 5s"),
        ("print('hello', flush=True)", "stdio: stdout has a line that is not JSON: 'hello'"),
    ],
)
def test_a_server_that_never_answers_is_stopped(tmp_path: Path, main: str, expected: str) -> None:
    """A silent server costs the time limit, not the whole job."""
    wheel = _wheel(tmp_path, replace={SERVER: f"def main(argv):\n    {main}\n"})
    (failure,) = check.check_stdio(wheel, timeout=5)
    assert failure.startswith(expected)


def test_a_server_that_lacks_a_tool_fails_over_stdio(tmp_path: Path) -> None:
    wheel = _wheel(tmp_path, replace=_server_with('name="coverage"', 'name="seen"'))
    (failure,) = check.check_stdio(wheel)
    assert failure.startswith("stdio: tools are ['events', 'explain', 'in_market', 'seen', ")


def test_a_wheel_without_the_package_is_not_checked_against_the_source(tmp_path: Path) -> None:
    """The installed source must never stand in for a package the wheel does not have."""
    wheel = tmp_path / "empty.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("unrelated.py", "")
    (behaviour,) = check.check_behaviour(wheel, SOURCE)
    assert f"not the copy under {wheel}" in behaviour
    (stdio,) = check.check_stdio(wheel)
    assert f"not the copy under {wheel}" in stdio


def test_an_unreadable_wheel_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = tmp_path / "broken.whl"
    broken.write_bytes(b"not a zip")
    for wheel in (broken, tmp_path / "absent.whl"):
        assert check.main([str(wheel)]) == 1
        assert "cannot read the wheel or the source" in capsys.readouterr().err
