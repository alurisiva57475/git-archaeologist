"""Command-line interface for Git-Archaeologist."""
from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser
from pathlib import Path
from typing import List, Optional

from . import __version__
from .analysis import DEFAULT_EXCLUDES, analyze
from .parser import GitError, list_tracked_files, load_commits
from .report import render_html, render_text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="git-archaeologist",
        description="Read a git repository's history like a story: bus factor, "
                    "risky files and rewrite eras.",
    )
    p.add_argument("repo", nargs="?", default=".", help="path to a git repository (default: .)")
    p.add_argument("--since", help='only commits after this date, e.g. "1 year ago" or 2025-01-01')
    p.add_argument("--until", help="only commits before this date")
    p.add_argument("--branch", help="branch or ref to analyse (default: HEAD)")
    p.add_argument("--top", type=int, default=15, help="rows to show in rankings (default: 15)")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="ignore files matching this glob (repeatable)")
    p.add_argument("--no-default-excludes", action="store_true",
                   help="also analyse lockfiles, minified files, images, vendored code")
    p.add_argument("--include-deleted", action="store_true",
                   help="rank files that no longer exist at HEAD too")
    p.add_argument("--orphan-days", type=int, default=180,
                   help="days of silence before an author counts as 'quiet' (default: 180)")
    p.add_argument("--html", metavar="FILE", help="write a self-contained HTML report")
    p.add_argument("--json", metavar="FILE", help="write the raw analysis as JSON")
    p.add_argument("--open", action="store_true", help="open the HTML report in a browser")
    p.add_argument("-q", "--quiet", action="store_true", help="don't print the terminal summary")
    p.add_argument("--version", action="version", version="git-archaeologist " + __version__)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.open and not args.html:
        print("error: --open needs --html FILE", file=sys.stderr)
        return 2

    try:
        commits = load_commits(args.repo, since=args.since, until=args.until, branch=args.branch)
    except GitError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if not commits:
        print("error: no commits matched (check --since/--until/--branch)", file=sys.stderr)
        return 1

    existing = None
    if not args.include_deleted:
        try:
            existing = list_tracked_files(args.repo, args.branch or "HEAD")
        except GitError as exc:
            print("warning: could not list current files (%s); including deleted files" % exc,
                  file=sys.stderr)

    patterns = ([] if args.no_default_excludes else list(DEFAULT_EXCLUDES)) + args.exclude
    analysis = analyze(commits, excludes=patterns, existing=existing, orphan_days=args.orphan_days)
    repo_name = os.path.basename(os.path.abspath(args.repo)) or args.repo

    if not args.quiet:
        print(render_text(analysis, repo_name, top=min(args.top, 10)))

    if args.html:
        Path(args.html).write_text(render_html(analysis, repo_name, top=args.top), encoding="utf-8")
        print("\nHTML report written to %s" % args.html)
        if args.open:
            webbrowser.open(Path(args.html).resolve().as_uri())
    if args.json:
        Path(args.json).write_text(json.dumps(analysis.to_dict(), indent=2), encoding="utf-8")
        print("JSON written to %s" % args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
