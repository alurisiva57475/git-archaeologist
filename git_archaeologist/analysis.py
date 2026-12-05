"""Turn raw commit history into insights.

Three questions are answered:

* **Bus factor**: how few people hold most of the knowledge?
* **Risky files**: which files change a lot *and* are touched by many people?
* **Rewrite eras**: when did the codebase go through unusual bursts of change?
"""
from __future__ import annotations

import fnmatch
import math
import posixpath
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .parser import Commit, FileChange

# Files that would drown out the real signal (lockfiles, minified/vendored code, media).
DEFAULT_EXCLUDES: List[str] = [
    "*.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "go.sum",
    "*.min.js", "*.min.css", "*.map", "*.snap",
    "node_modules/*", "*/node_modules/*", "vendor/*", "*/vendor/*",
    "dist/*", "*/dist/*", "build/*", "*/build/*",
    "*.png", "*.jpg", "*.jpeg", "*.gif", "*.ico", "*.pdf",
    "*.woff", "*.woff2", "*.ttf",
]

ERA_LABELS = {
    "rewrite": "rewrite / refactor",
    "growth": "growth burst",
    "cleanup": "big cleanup",
}


# --------------------------------------------------------------------------- data


@dataclass
class FileStat:
    path: str
    commits: int = 0
    added: int = 0
    deleted: int = 0
    first: Optional[datetime] = None
    last: Optional[datetime] = None
    author_commits: Counter = field(default_factory=Counter)
    risk: float = 0.0

    @property
    def churn(self) -> int:
        return self.added + self.deleted

    @property
    def author_count(self) -> int:
        return len(self.author_commits)

    @property
    def top_author(self) -> str:
        return self.author_commits.most_common(1)[0][0] if self.author_commits else ""

    @property
    def top_share(self) -> float:
        if not self.commits:
            return 0.0
        return self.author_commits.most_common(1)[0][1] / self.commits


@dataclass
class AuthorStat:
    email: str
    name: str = ""
    commits: int = 0
    added: int = 0
    deleted: int = 0
    first: Optional[datetime] = None
    last: Optional[datetime] = None
    files: Set[str] = field(default_factory=set)
    share: float = 0.0
    active: bool = True

    @property
    def churn(self) -> int:
        return self.added + self.deleted


@dataclass
class WeekStat:
    week_start: date  # a Monday
    added: int = 0
    deleted: int = 0
    commits: int = 0

    @property
    def churn(self) -> int:
        return self.added + self.deleted


@dataclass
class Era:
    start: date
    end: date
    kind: str  # "rewrite" | "growth" | "cleanup"
    added: int
    deleted: int
    commits: int
    top_files: List[Tuple[str, int]]

    @property
    def churn(self) -> int:
        return self.added + self.deleted

    @property
    def label(self) -> str:
        return ERA_LABELS.get(self.kind, self.kind)


@dataclass
class Orphan:
    path: str
    author: str
    email: str
    last_active: datetime
    share: float
    commits: int


@dataclass
class Analysis:
    first_commit: datetime
    last_commit: datetime
    total_commits: int
    total_added: int
    total_deleted: int
    authors: List[AuthorStat]
    files: List[FileStat]  # sorted, riskiest first
    weeks: List[WeekStat]
    eras: List[Era]
    bus_factor: int
    active_authors: int
    silo_files: int
    silo_candidates: int
    orphans: List[Orphan]
    story: List[str]
    orphan_days: int

    @property
    def total_churn(self) -> int:
        return self.total_added + self.total_deleted

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly view of the analysis."""
        return {
            "first_commit": _iso(self.first_commit),
            "last_commit": _iso(self.last_commit),
            "total_commits": self.total_commits,
            "total_added": self.total_added,
            "total_deleted": self.total_deleted,
            "bus_factor": self.bus_factor,
            "active_authors": self.active_authors,
            "silo_files": self.silo_files,
            "silo_candidates": self.silo_candidates,
            "story": self.story,
            "authors": [
                {
                    "name": a.name, "email": a.email, "commits": a.commits,
                    "added": a.added, "deleted": a.deleted, "files": len(a.files),
                    "share": round(a.share, 4), "active": a.active,
                    "first": _iso(a.first), "last": _iso(a.last),
                }
                for a in self.authors
            ],
            "files": [
                {
                    "path": f.path, "risk": round(f.risk, 2), "commits": f.commits,
                    "authors": f.author_count, "added": f.added, "deleted": f.deleted,
                    "top_author": f.top_author, "top_share": round(f.top_share, 4),
                    "first": _iso(f.first), "last": _iso(f.last),
                }
                for f in self.files
            ],
            "weeks": [
                {"week_start": w.week_start.isoformat(), "added": w.added,
                 "deleted": w.deleted, "commits": w.commits}
                for w in self.weeks
            ],
            "eras": [
                {
                    "start": e.start.isoformat(), "end": e.end.isoformat(),
                    "kind": e.kind, "added": e.added, "deleted": e.deleted,
                    "commits": e.commits, "top_files": e.top_files,
                }
                for e in self.eras
            ],
            "orphans": [
                {
                    "path": o.path, "author": o.author, "email": o.email,
                    "last_active": _iso(o.last_active),
                    "share": round(o.share, 4), "commits": o.commits,
                }
                for o in self.orphans
            ],
        }


# ------------------------------------------------------------------------ helpers


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def is_excluded(path: str, patterns: Sequence[str]) -> bool:
    """True if ``path`` (or just its file name) matches any glob in ``patterns``."""
    base = posixpath.basename(path)
    return any(
        fnmatch.fnmatchcase(path, pat) or fnmatch.fnmatchcase(base, pat)
        for pat in patterns
    )


def _plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _human_span(days: int) -> str:
    if days >= 730:
        return "%.1f years" % (days / 365.25)
    if days >= 60:
        return _plural(round(days / 30.44), "month")
    return _plural(days, "day")


def compute_bus_factor(shares: Sequence[float]) -> int:
    """Smallest number of people whose combined share reaches 50%.

    ``shares`` must be sorted from largest to smallest.
    """
    total = 0.0
    for i, share in enumerate(shares, start=1):
        total += share
        if total >= 0.5 - 1e-9:
            return i
    return max(len(shares), 1)


def _normalise(value: float, maximum: float) -> float:
    """Log-scale a value into 0..1 so one monster file doesn't flatten the rest."""
    if maximum <= 0:
        return 0.0
    return math.log1p(value) / math.log1p(maximum)


def score_risk(files: Sequence[FileStat]) -> None:
    """Fill in ``FileStat.risk`` (0-100) for every file, in place.

    risk = 35% commit count + 35% lines churned + 30% number of distinct authors

    Commits and churn are log-scaled; authors are scaled linearly. In a
    single-author repo the author term is dropped and the rest re-weighted.
    """
    if not files:
        return
    max_commits = max(f.commits for f in files)
    max_churn = max(f.churn for f in files)
    max_authors = max(f.author_count for f in files)
    use_authors = max_authors > 1
    weights = (0.35, 0.35, 0.30) if use_authors else (0.50, 0.50, 0.0)
    for f in files:
        author_term = (
            (f.author_count - 1) / (max_authors - 1) if use_authors else 0.0
        )
        f.risk = 100.0 * (
            weights[0] * _normalise(f.commits, max_commits)
            + weights[1] * _normalise(f.churn, max_churn)
            + weights[2] * author_term
        )


def detect_eras(
    weeks: Sequence[WeekStat],
    kept: Sequence[Tuple[Commit, List[FileChange]]],
    *,
    min_active_weeks: int = 8,
    min_spike_lines: int = 200,
) -> List[Era]:
    """Find unusually busy stretches of history.

    A week is a "spike" when its churn exceeds ``median + 3 * robust-sigma`` of
    all active weeks (and at least ``min_spike_lines``). Spike weeks at most one
    quiet week apart are merged into one era, which is then labelled by how much
    of the churn was deletion: mostly additions = growth, balanced = rewrite,
    mostly deletions = cleanup.
    """
    active = [w for w in weeks if w.churn > 0]
    if len(active) < min_active_weeks:
        return []
    values = [w.churn for w in active]
    median = statistics.median(values)
    mad = statistics.median([abs(v - median) for v in values])
    sigma = 1.4826 * mad
    threshold = median + 3 * sigma if sigma > 0 else median * 4
    threshold = max(threshold, min_spike_lines)
    spikes = [w for w in active if w.churn > threshold]
    if not spikes:
        return []

    groups: List[List[WeekStat]] = [[spikes[0]]]
    for w in spikes[1:]:
        if (w.week_start - groups[-1][-1].week_start).days <= 14:
            groups[-1].append(w)
        else:
            groups.append([w])

    eras: List[Era] = []
    for group in groups:
        start = group[0].week_start
        end = group[-1].week_start + timedelta(days=6)
        added = sum(w.added for w in group)
        deleted = sum(w.deleted for w in group)
        churn = added + deleted
        ratio = deleted / churn if churn else 0.0
        kind = "cleanup" if ratio >= 0.65 else "rewrite" if ratio >= 0.35 else "growth"
        per_file: Counter = Counter()
        for commit, used in kept:
            if start <= commit.date.date() <= end:
                for fc in used:
                    per_file[fc.path] += fc.added + fc.deleted
        eras.append(
            Era(
                start=start, end=end, kind=kind, added=added, deleted=deleted,
                commits=sum(w.commits for w in group),
                top_files=per_file.most_common(3),
            )
        )
    return eras


# --------------------------------------------------------------------------- main


def analyze(
    commits: Sequence[Commit],
    *,
    excludes: Optional[Sequence[str]] = None,
    existing: Optional[Set[str]] = None,
    orphan_days: int = 180,
    now: Optional[datetime] = None,
) -> Analysis:
    """Analyse a list of commits.

    ``excludes``  glob patterns to ignore (defaults to ``DEFAULT_EXCLUDES``).
    ``existing``  if given, only files in this set appear in the file ranking
                  (so deleted files don't clutter the "risky files" list).
    ``orphan_days``  an author is "gone quiet" after this many days without a commit.
    ``now``       reference time for "days since last commit" (default: now, UTC).
    """
    if not commits:
        raise ValueError("no commits to analyze")
    patterns = DEFAULT_EXCLUDES if excludes is None else list(excludes)
    ordered = sorted(commits, key=lambda c: c.date)
    now = now or datetime.now(timezone.utc)

    authors: Dict[str, AuthorStat] = {}
    names: Dict[str, Counter] = defaultdict(Counter)
    files: Dict[str, FileStat] = {}
    kept: List[Tuple[Commit, List[FileChange]]] = []
    weekly: Dict[date, List[int]] = defaultdict(lambda: [0, 0, 0])

    for commit in ordered:
        key = (commit.email or commit.author).strip().lower()
        author = authors.setdefault(key, AuthorStat(email=key))
        names[key][commit.author] += 1
        author.commits += 1
        author.first = author.first or commit.date
        author.last = commit.date

        bucket = weekly[_week_start(commit.date.date())]
        bucket[2] += 1
        used: List[FileChange] = []
        for fc in commit.files:
            if is_excluded(fc.path, patterns):
                continue
            used.append(fc)
            author.added += fc.added
            author.deleted += fc.deleted
            author.files.add(fc.path)
            bucket[0] += fc.added
            bucket[1] += fc.deleted
            stat = files.get(fc.path)
            if stat is None:
                stat = files[fc.path] = FileStat(path=fc.path, first=commit.date)
            stat.commits += 1
            stat.added += fc.added
            stat.deleted += fc.deleted
            stat.last = commit.date
            stat.author_commits[key] += 1
        kept.append((commit, used))

    first_commit, last_commit = ordered[0].date, ordered[-1].date
    total_commits = len(ordered)

    # --- authors and bus factor
    author_list = list(authors.values())
    total_churn = sum(a.churn for a in author_list)
    quiet_cutoff = last_commit - timedelta(days=orphan_days)
    for a in author_list:
        a.name = names[a.email].most_common(1)[0][0]
        a.share = a.churn / total_churn if total_churn else a.commits / total_commits
        a.active = a.last >= quiet_cutoff
    author_list.sort(key=lambda a: (-a.share, -a.commits, a.email))
    bus_factor = compute_bus_factor([a.share for a in author_list])
    active_authors = sum(1 for a in author_list if a.active)

    # --- files
    if existing is not None:
        file_list = [f for p, f in files.items() if p in existing]
    else:
        file_list = list(files.values())
    score_risk(file_list)
    file_list.sort(key=lambda f: (-f.risk, -f.commits, f.path))

    frequent = [f for f in file_list if f.commits >= 3]
    silo_files = sum(1 for f in frequent if f.top_share >= 0.8)
    orphans: List[Orphan] = []
    for f in frequent:
        if f.top_share < 0.6:
            continue
        owner = authors[f.top_author]
        if owner.last < quiet_cutoff:
            orphans.append(
                Orphan(
                    path=f.path, author=owner.name, email=owner.email,
                    last_active=owner.last, share=f.top_share, commits=f.commits,
                )
            )
    orphans.sort(key=lambda o: (-o.commits, o.path))

    # --- weekly timeline and eras
    first_week = _week_start(first_commit.date())
    last_week = _week_start(last_commit.date())
    n_weeks = (last_week - first_week).days // 7 + 1
    weeks = [WeekStat(first_week + timedelta(days=7 * i)) for i in range(n_weeks)]
    for week_start, (added, deleted, count) in weekly.items():
        w = weeks[(week_start - first_week).days // 7]
        w.added, w.deleted, w.commits = added, deleted, count
    eras = detect_eras(weeks, kept)

    result = Analysis(
        first_commit=first_commit,
        last_commit=last_commit,
        total_commits=total_commits,
        total_added=sum(a.added for a in author_list),
        total_deleted=sum(a.deleted for a in author_list),
        authors=author_list,
        files=file_list,
        weeks=weeks,
        eras=eras,
        bus_factor=bus_factor,
        active_authors=active_authors,
        silo_files=silo_files,
        silo_candidates=len(frequent),
        orphans=orphans,
        story=[],
        orphan_days=orphan_days,
    )
    result.story = build_story(result, now)
    return result


def build_story(a: Analysis, now: datetime) -> List[str]:
    """Write the findings as a few plain-English sentences."""
    lines: List[str] = []
    span_days = (a.last_commit - a.first_commit).days
    since_last = max((now - a.last_commit).days, 0)
    if since_last <= 90:
        status = "still active"
    elif since_last <= 365:
        status = "slowing down"
    else:
        status = "dormant"
    lines.append(
        "The history starts on %s and spans %s: %s from %s. "
        "The last commit was %s ago, so the project looks %s."
        % (
            a.first_commit.strftime("%Y-%m-%d"), _human_span(span_days),
            _plural(a.total_commits, "commit"), _plural(len(a.authors), "author"),
            _plural(since_last, "day"), status,
        )
    )

    top = a.authors[0]
    if len(a.authors) == 1:
        lines.append("This is a solo project, so the bus factor is 1 by definition.")
    elif a.bus_factor == 1:
        lines.append(
            "Bus factor is 1: %s alone accounts for %d%% of all changed lines. "
            "If they walk away, most of the project's knowledge goes with them."
            % (top.name, round(top.share * 100))
        )
    else:
        lines.append(
            "Bus factor is %d: %d people account for over half of all changed lines "
            "(the biggest contributor, %s, holds %d%%)."
            % (a.bus_factor, a.bus_factor, top.name, round(top.share * 100))
        )

    if a.files:
        f = a.files[0]
        lines.append(
            "Riskiest file: %s, with %s by %s and %s lines churned."
            % (f.path, _plural(f.commits, "commit"), _plural(f.author_count, "author"),
               "{:,}".format(f.churn))
        )

    if a.eras:
        big = max(a.eras, key=lambda e: e.churn)
        where = ", ".join(p for p, _ in big.top_files) or "many files"
        extra = (
            " (%d eras of unusual activity in total)" % len(a.eras)
            if len(a.eras) > 1 else ""
        )
        lines.append(
            "Biggest %s: %s to %s, %s lines across %s, concentrated in %s%s."
            % (big.label, big.start, big.end, "{:,}".format(big.churn),
               _plural(big.commits, "commit"), where, extra)
        )
    else:
        lines.append("No unusual rewrite bursts were detected; change has been steady.")

    if a.silo_candidates and a.silo_files:
        lines.append(
            "Single-owner files: %d of %d frequently edited files (%d%%) have one person "
            "behind 80%%+ of their commits."
            % (a.silo_files, a.silo_candidates,
               round(100 * a.silo_files / a.silo_candidates))
        )
    if a.orphans:
        o = a.orphans[0]
        lines.append(
            "Orphaned files: %s mostly written by someone quiet for %d+ days. Biggest: %s "
            "(%s, last active %s)."
            % (_plural(len(a.orphans), "file") + (" is" if len(a.orphans) == 1 else " are"),
               a.orphan_days, o.path, o.author, o.last_active.strftime("%Y-%m-%d"))
        )
    return lines
