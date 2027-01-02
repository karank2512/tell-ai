"""Which archive lines the ``tell-data`` remote already holds, read from the local checkout.

An appended line is only as durable as the disk it sits on, and a CI runner's disk goes away
with the job. :func:`read_receipt` therefore answers a narrower question than "is the line
in the file": is it in the commit that the checkout's **remote-tracking ref** points to? In
a fresh checkout that commit is what the remote holds; in a long-lived one it is what the
remote held at the last fetch or push. Lines that are only in the working tree, or in a
commit that was never pushed, do not count. :mod:`tell.ops.prune` deletes an event only
when the receipt has its id.

Anything that cannot be established counts as not pushed: no ``git``, a directory that is
not the top level of a work tree, a detached HEAD, a branch with no remote-tracking ref. The
only commands run are ``git rev-parse`` and ``git show``. Nothing is written, and nothing is
fetched: every git transport is refused whatever the checkout's own configuration allows, so
a partial clone cannot fetch a missing blob on demand either. Replacement objects
(``refs/replace/``) are ignored, because they are local and could put an unpushed commit in
the pushed one's place.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from tell.publish.data_repo import parse_event_ids

__all__ = ["ArchiveReceipt", "read_receipt"]

_TIMEOUT_S = 60
_BRANCHES = "refs/heads/"
_REMOTES = "refs/remotes/"


@dataclass(frozen=True)
class ArchiveReceipt:
    """What one remote-tracking commit holds of the day files asked for."""

    ref: str
    """The remote-tracking ref, for example ``refs/remotes/origin/main``."""
    commit: str
    """The commit that ref resolved to."""
    event_ids: frozenset[str]
    """Every ``event_id`` in the requested files at that commit."""


def _git(git: str, cwd: Path, *args: str) -> str | None:
    """Standard output of one local git command, or ``None`` when it fails."""
    # Inherited GIT_* variables (GIT_DIR inside a hook) could point git at another repository.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    # Empty allows no protocol, and unlike protocol.allow it outranks protocol.<name>.allow in
    # the checkout's configuration.
    env["GIT_ALLOW_PROTOCOL"] = ""
    try:
        # Fixed argv (absolute git path; the arguments are constants, or ref names and day-file
        # paths this module and data_repo built); no shell, no user input.
        out = subprocess.run(  # noqa: S603
            [git, "-c", "protocol.allow=never", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def _rev_parse(git: str, cwd: Path, *args: str) -> str | None:
    out = _git(git, cwd, "rev-parse", *args)
    return (out.removesuffix("\n") or None) if out is not None else None


def _pushed_commit(git: str, cwd: Path) -> tuple[str, str] | None:
    """The current branch's remote-tracking ref and its commit: upstream, else ``origin``."""
    head = _rev_parse(git, cwd, "--symbolic-full-name", "HEAD")
    if head is None or not head.startswith(_BRANCHES):  # unborn branch or detached HEAD
        return None
    upstream = _rev_parse(git, cwd, "--symbolic-full-name", "@{upstream}")
    for ref in (upstream, f"{_REMOTES}origin/{head.removeprefix(_BRANCHES)}"):
        # An upstream can be another local branch, which says nothing about the remote.
        if ref is None or not ref.startswith(_REMOTES):
            continue
        commit = _rev_parse(git, cwd, "--verify", "--quiet", f"{ref}^{{commit}}")
        if commit is not None:
            return ref, commit
    return None


def read_receipt(out_dir: Path, files: Collection[str]) -> ArchiveReceipt | None:
    """The event ids that ``files`` hold in the commit last seen on ``out_dir``'s remote.

    ``files`` are day-file paths relative to ``out_dir``. Returns ``None`` when nothing can
    be verified (see the module docstring). ``out_dir`` must itself be the top level of the
    work tree, so a scratch directory inside another repository is never mistaken for the
    archive. A file missing at that commit contributes nothing. Raises ``ValueError`` on a
    malformed line there, as :func:`tell.publish.data_repo.read_event_ids` does on disk.
    """
    git = shutil.which("git")
    if git is None:
        return None
    top = _rev_parse(git, out_dir, "--show-toplevel")
    if top is None or Path(top) != out_dir.resolve():
        return None
    pushed = _pushed_commit(git, out_dir)
    if pushed is None:
        return None
    ref, commit = pushed
    ids: set[str] = set()
    for name in files:
        text = _git(git, out_dir, "show", "--no-textconv", f"{commit}:{name}")
        if text is not None:
            ids.update(parse_event_ids(text, f"{ref}:{name}"))
    return ArchiveReceipt(ref=ref, commit=commit, event_ids=frozenset(ids))
