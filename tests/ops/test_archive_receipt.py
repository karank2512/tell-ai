"""``tell.ops.archive_receipt``: only a line in the remote-tracking commit counts as pushed.

A bare repository and a clone under ``tmp_path`` stand in for ``tell-data``; no database and
no network.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tell.ops.archive_receipt import ArchiveReceipt, read_receipt
from tests.ops.helpers import DataCheckout, data_checkout, run_git

DAY_FILE = "events/2026/03/01.jsonl"
OTHER_DAY = "events/2026/03/02.jsonl"
MAIN = "refs/remotes/origin/main"


@pytest.fixture
def checkout(tmp_path: Path) -> DataCheckout:
    return data_checkout(tmp_path)


def _append(root: Path, *ids: str, name: str = DAY_FILE) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps({"event_id": i}) + "\n" for i in ids)


def _ids(receipt: ArchiveReceipt | None) -> set[str]:
    assert receipt is not None
    return set(receipt.event_ids)


# --- what counts as pushed --------------------------------------------------------------------


def test_a_line_counts_only_once_it_is_pushed(checkout: DataCheckout) -> None:
    _append(checkout.path, "a")
    assert _ids(read_receipt(checkout.path, [DAY_FILE])) == set()  # work tree only
    sha = checkout.commit()
    unpushed = read_receipt(checkout.path, [DAY_FILE])
    assert _ids(unpushed) == set()  # committed, not pushed
    assert unpushed is not None
    assert unpushed.commit != sha
    checkout.git("push", "-q", "origin", "HEAD")
    assert read_receipt(checkout.path, [DAY_FILE]) == ArchiveReceipt(
        ref=MAIN, commit=sha, event_ids=frozenset({"a"})
    )
    _append(checkout.path, "b")  # appended after the push
    assert _ids(read_receipt(checkout.path, [DAY_FILE])) == {"a"}


def test_ids_come_from_the_requested_files_only(checkout: DataCheckout) -> None:
    _append(checkout.path, "a", "b")
    _append(checkout.path, "c", name=OTHER_DAY)
    checkout.push()
    assert _ids(read_receipt(checkout.path, [DAY_FILE])) == {"a", "b"}
    assert _ids(read_receipt(checkout.path, [DAY_FILE, OTHER_DAY])) == {"a", "b", "c"}
    assert _ids(read_receipt(checkout.path, ["events/2026/03/09.jsonl", OTHER_DAY])) == {"c"}
    assert _ids(read_receipt(checkout.path, [])) == set()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json\n", f"{MAIN}:{DAY_FILE}:1: not JSON"),
        ('{"event_id": "a"}\n{"id": 1}\n', f"{MAIN}:{DAY_FILE}:2: line has no event_id"),
        ('{"event_id": "a"}', "unterminated"),
    ],
)
def test_a_malformed_pushed_line_raises(checkout: DataCheckout, text: str, message: str) -> None:
    path = checkout.path / DAY_FILE
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    checkout.push()
    with pytest.raises(ValueError, match=message):
        read_receipt(checkout.path, [DAY_FILE])


# --- nothing verifiable -----------------------------------------------------------------------


def test_a_directory_that_is_not_the_top_of_a_work_tree(
    checkout: DataCheckout, tmp_path: Path
) -> None:
    _append(checkout.path, "a")
    checkout.push()
    plain = tmp_path / "plain"
    plain.mkdir()
    assert read_receipt(plain, [DAY_FILE]) is None
    assert read_receipt(tmp_path / "missing", [DAY_FILE]) is None
    assert read_receipt(checkout.path / "events", [DAY_FILE]) is None
    assert read_receipt(checkout.remote, [DAY_FILE]) is None  # bare: no work tree


def test_no_remote_tracking_ref(tmp_path: Path) -> None:
    run_git(tmp_path, "init", "-q", "-b", "main", "local")
    local = DataCheckout(path=tmp_path / "local", remote=tmp_path)
    assert read_receipt(local.path, [DAY_FILE]) is None  # no commit yet
    _append(local.path, "a")
    local.commit()
    assert read_receipt(local.path, [DAY_FILE]) is None


def test_a_detached_head_verifies_nothing(checkout: DataCheckout) -> None:
    _append(checkout.path, "a")
    checkout.push()
    checkout.git("checkout", "-q", "--detach")
    assert read_receipt(checkout.path, [DAY_FILE]) is None


def test_git_missing_or_failing(checkout: DataCheckout, monkeypatch: pytest.MonkeyPatch) -> None:
    def too_slow(*_: Any, **__: Any) -> None:
        raise subprocess.TimeoutExpired("git", 60)

    with monkeypatch.context() as patch:
        patch.setattr("tell.ops.archive_receipt.subprocess.run", too_slow)
        assert read_receipt(checkout.path, [DAY_FILE]) is None
    monkeypatch.setattr("tell.ops.archive_receipt.shutil.which", lambda _: None)
    assert read_receipt(checkout.path, [DAY_FILE]) is None


# --- which ref --------------------------------------------------------------------------------


def test_without_an_upstream_the_origin_branch_is_used(checkout: DataCheckout) -> None:
    _append(checkout.path, "a")
    sha = checkout.push()
    checkout.git("branch", "--unset-upstream")
    receipt = read_receipt(checkout.path, [DAY_FILE])
    assert receipt == ArchiveReceipt(ref=MAIN, commit=sha, event_ids=frozenset({"a"}))
    checkout.git("checkout", "-q", "-b", "never-pushed")
    assert read_receipt(checkout.path, [DAY_FILE]) is None


def test_the_upstream_wins_over_the_branch_name(checkout: DataCheckout) -> None:
    _append(checkout.path, "a")
    checkout.push()
    checkout.git("checkout", "-q", "-b", "work", "--track", "origin/main")
    receipt = read_receipt(checkout.path, [DAY_FILE])
    assert receipt is not None
    assert (receipt.ref, set(receipt.event_ids)) == (MAIN, {"a"})


def test_a_local_upstream_branch_is_not_a_remote(checkout: DataCheckout) -> None:
    """``@{upstream}`` may name a local branch; its commits were never pushed."""
    checkout.git("checkout", "-q", "-b", "work", "--track", "main")
    _append(checkout.path, "a")
    checkout.commit()
    checkout.git("branch", "-f", "main", "work")
    assert checkout.git("rev-parse", "--symbolic-full-name", "@{upstream}") == "refs/heads/main"
    assert read_receipt(checkout.path, [DAY_FILE]) is None


def test_a_replacement_object_cannot_stand_in_for_the_pushed_commit(checkout: DataCheckout) -> None:
    """``git replace`` is local: git then shows the unpushed commit under the pushed one's id."""
    _append(checkout.path, "a")
    pushed = checkout.push()
    _append(checkout.path, "unpushed")
    checkout.git("replace", pushed, checkout.commit())
    assert "unpushed" in checkout.git("show", f"{MAIN}:{DAY_FILE}")  # git itself is misled
    assert read_receipt(checkout.path, [DAY_FILE]) == ArchiveReceipt(
        ref=MAIN, commit=pushed, event_ids=frozenset({"a"})
    )


# --- how it reads -----------------------------------------------------------------------------


def test_relative_and_symlinked_paths(
    checkout: DataCheckout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _append(checkout.path, "a")
    checkout.push()
    _append(checkout.path, "unpushed")
    link = tmp_path / "link"
    link.symlink_to(checkout.path, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    for path in (link, Path("tell-data"), Path("link"), Path("tell-data/../link")):
        assert _ids(read_receipt(path, [DAY_FILE])) == {"a"}
    monkeypatch.chdir(checkout.path)
    assert _ids(read_receipt(Path(), [DAY_FILE])) == {"a"}


def test_git_variables_cannot_point_it_at_another_repository(
    checkout: DataCheckout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    decoy = data_checkout(other)
    _append(decoy.path, "a")
    decoy.push()
    monkeypatch.setenv("GIT_DIR", str(decoy.path / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(checkout.path))
    assert _ids(read_receipt(checkout.path, [DAY_FILE])) == set()


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Every file under ``root`` with its size and modification time."""
    return {
        str(Path(base, name).relative_to(root)): (stat.st_size, stat.st_mtime_ns)
        for base, _, names in os.walk(root)
        for name in names
        if (stat := Path(base, name).lstat())
    }


def test_it_never_writes_and_needs_no_remote(
    checkout: DataCheckout, monkeypatch: pytest.MonkeyPatch
) -> None:
    _append(checkout.path, "a")
    checkout.push()
    checkout.remote.rename(checkout.remote.with_name("gone.git"))
    verbs: list[str] = []
    real = subprocess.run

    def spy(argv: list[str], **kwargs: Any) -> Any:
        assert argv[1:3] == ["-c", "protocol.allow=never"]
        assert kwargs["env"]["GIT_ALLOW_PROTOCOL"] == ""
        assert kwargs["env"]["GIT_NO_REPLACE_OBJECTS"] == "1"
        verbs.append(argv[3])
        return real(argv, **kwargs)

    before = _snapshot(checkout.path)
    monkeypatch.setattr("tell.ops.archive_receipt.subprocess.run", spy)
    assert _ids(read_receipt(checkout.path, [DAY_FILE])) == {"a"}
    assert set(verbs) == {"rev-parse", "show"}
    assert _snapshot(checkout.path) == before


@pytest.mark.parametrize("allowed", [None, "protocol.allow", "protocol.file.allow"])
def test_a_partial_clone_never_fetches_a_missing_blob(
    checkout: DataCheckout, tmp_path: Path, allowed: str | None
) -> None:
    """Without the transport ban, ``git show`` would fetch the day file on demand.

    The checkout's configuration cannot lift the ban, not even for the one protocol it uses.
    """
    _append(checkout.path, "a")
    sha = checkout.push()
    run_git(checkout.remote, "config", "uploadpack.allowFilter", "true")
    run_git(
        tmp_path,
        *("clone", "-q", "--no-checkout", "--filter=blob:none"),
        *(checkout.remote.as_uri(), "partial"),
    )
    partial = tmp_path / "partial"
    if allowed is not None:
        run_git(partial, "config", allowed, "always")
    missing = f"?{checkout.git('rev-parse', f'{sha}:{DAY_FILE}')}"
    listing = ("rev-list", "--objects", "--missing=print", sha)
    before = _snapshot(partial)
    receipt = read_receipt(partial, [DAY_FILE])
    assert receipt == ArchiveReceipt(ref=MAIN, commit=sha, event_ids=frozenset())
    assert _snapshot(partial) == before  # no new pack or loose object
    assert missing in run_git(partial, *listing).splitlines()
    assert "event_id" in run_git(partial, "show", f"{sha}:{DAY_FILE}")  # git itself would fetch
    assert missing not in run_git(partial, *listing).splitlines()
    assert _ids(read_receipt(partial, [DAY_FILE])) == {"a"}
