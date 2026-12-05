"""Read commit history out of a git repository (standard library only)."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Set

_RS = "\x1e"  # record separator: starts every commit in our custom log format
_US = "\x1f"  # unit separator: splits the header fields of one commit


class GitError(RuntimeError):
    """Raised when git cannot be run or the repository cannot be read."""


@dataclass
class FileChange:
    """Lines added/deleted in one file by one commit (binary files count as 0/0)."""

    path: str
    added: int
    deleted: int


@dataclass
class Commit:
    sha: str
    author: str
    email: str
    date: datetime
    subject: str
    files: List[FileChange] = field(default_factory=list)


def _run_git(repo: str, *args: str) -> str:
    cmd = ["git", "-C", repo, "-c", "core.quotepath=false", *args]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise GitError("the 'git' executable was not found; install git and retry") from exc
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(message or "git exited with status %d" % proc.returncode)
    return proc.stdout.decode("utf-8", "replace")


def parse_log(raw: str) -> List[Commit]:
    """Parse the output of ``git log --numstat`` in our custom format."""
    commits: List[Commit] = []
    for chunk in raw.split(_RS):
        if not chunk.strip():
            continue
        header, _, body = chunk.partition("\n")
        parts = header.split(_US)
        if len(parts) < 5:
            continue
        sha, name, email, iso = parts[0], parts[1], parts[2], parts[3]
        subject = _US.join(parts[4:])
        try:
            when = datetime.fromisoformat(iso)
        except ValueError:
            continue
        commit = Commit(sha=sha, author=name, email=email, date=when, subject=subject)
        for line in body.splitlines():
            bits = line.split("\t", 2)
            if len(bits) != 3:
                continue
            added, deleted, path = bits
            commit.files.append(
                FileChange(
                    path=path,
                    added=int(added) if added.isdigit() else 0,  # "-" means binary
                    deleted=int(deleted) if deleted.isdigit() else 0,
                )
            )
        commits.append(commit)
    return commits


def load_commits(
    repo: str = ".",
    *,
    since: Optional[str] = None,
    until: Optional[str] = None,
    branch: Optional[str] = None,
    include_merges: bool = False,
) -> List[Commit]:
    """Return the commits of ``repo`` (newest first, as git prints them).

    Renames are *not* followed (``--no-renames``): a moved file shows up as a
    deletion plus an addition. That keeps the numbers simple and predictable.
    """
    fmt = "--pretty=format:%s%%H%s%%an%s%%ae%s%%aI%s%%s" % (_RS, _US, _US, _US, _US)
    args = ["log", "--numstat", "--no-renames", fmt]
    if not include_merges:
        args.append("--no-merges")
    if since:
        args.append("--since=%s" % since)
    if until:
        args.append("--until=%s" % until)
    if branch:
        args.append(branch)
    return parse_log(_run_git(repo, *args))


def list_tracked_files(repo: str = ".", ref: str = "HEAD") -> Set[str]:
    """Paths that exist at ``ref`` (works in bare repositories too)."""
    out = _run_git(repo, "ls-tree", "-r", "--name-only", "-z", ref)
    return {p for p in out.split("\0") if p}
