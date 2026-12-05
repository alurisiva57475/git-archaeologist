# Git-Archaeologist

Point it at any git repository and it tells you the **story** of the codebase:

- **Bus factor**: how few people hold most of the knowledge?
- **Risky files**: which files change constantly *and* are touched by many hands?
- **Rewrite eras**: when did the project go through unusual bursts of change?
- **Orphaned files**: which files were mostly written by someone who has gone quiet?

It prints a plain-English summary in the terminal and can write a single self-contained
HTML report (inline SVG, no external assets) or raw JSON.

![Sample report](docs/screenshot.png)

*Sample output on the demo repo. Open [`examples/sample_report.html`](examples/sample_report.html) in a browser to see it live.*

## Why it's built this way

- **Zero dependencies.** Only Python 3.8+ and the `git` binary. Nothing to `pip install`.
- **Robust parsing.** Uses `git log --numstat` with control-character separators, so odd
  commit messages and file names (spaces, unicode) can't break it.
- **Explainable scoring.** No black box; every number comes from a formula you can read in
  [`analysis.py`](git_archaeologist/analysis.py).

## Quick start: the web page

```bash
git clone https://github.com/<your-username>/git-archaeologist.git
cd git-archaeologist
python -m git_archaeologist.web
```

Your browser opens a page where you can analyze a repository in three ways:

1. **GitHub link**: paste `https://github.com/owner/repo` (public repos)
2. **Upload .zip**: a zip of your project folder, including the hidden `.git` folder
3. **Folder on this computer**: type a path

The report appears right on the page, and you can open or download it. The server listens on
`127.0.0.1` only (your own machine), validates GitHub URLs, rejects unsafe zip paths and refuses
requests from other websites.

![Web interface](docs/web-ui.png)

## Quick start: the command line

```bash
# analyse the current directory
python -m git_archaeologist .

# analyse any repo and write an HTML report
python -m git_archaeologist /path/to/repo --html report.html --open

# only the last year, as JSON too
python -m git_archaeologist /path/to/repo --since "1 year ago" --json report.json
```

Or install the command: `pip install .` and then run `git-archaeologist /path/to/repo`.

Try it without a repo of your own:

```bash
python examples/make_demo_repo.py /tmp/demo-repo
python -m git_archaeologist /tmp/demo-repo --html report.html --orphan-days 120
```

## Options

| Option | What it does |
| --- | --- |
| `--since`, `--until` | Limit the date range (`"6 months ago"`, `2025-01-01`) |
| `--branch` | Branch or ref to analyse (default `HEAD`) |
| `--top N` | Rows in the rankings (default 15) |
| `--exclude GLOB` | Ignore matching files; repeatable |
| `--no-default-excludes` | Include lockfiles, minified files, images and vendored code |
| `--include-deleted` | Also rank files that no longer exist at HEAD |
| `--orphan-days N` | Days of silence before an author counts as "quiet" (default 180) |
| `--html FILE` / `--json FILE` | Write a report |
| `--open` | Open the HTML report in your browser |
| `-q` | Don't print the terminal summary |

## How the numbers work

**Bus factor.** Each author's share is their added+deleted lines divided by the total.
The bus factor is the smallest number of people whose shares sum to at least 50%.

**Risk score (0-100).** `35% commit count + 35% lines churned + 30% distinct authors`.
Commits and churn are log-scaled so one huge file doesn't flatten the rest; the author term
is linear. In a one-author repo the author term is dropped and the weights re-balanced.

**Rewrite eras.** Lines changed are summed per week. A week is a spike when it exceeds
`median + 3 x robust sigma` (MAD-based) of all active weeks, and at least 200 lines. Spikes
within two weeks of each other merge into one era, labelled by the share of deleted lines:
under 35% = growth burst, 35-65% = rewrite / refactor, over 65% = big cleanup.

**Orphaned files.** Files with 3+ commits where one author wrote 60%+ of the commits and that
author's last commit is older than `--orphan-days` before the repo's latest commit.

**Defaults you might want to change.** Renames are not followed (a move counts as delete +
add), merge commits are skipped, and the same person with two emails counts as two authors
(`.mailmap` support is on the ideas list below).

## Project layout

```
git_archaeologist/
  parser.py     # run git, parse the log into Commit objects
  analysis.py   # bus factor, risk scoring, eras, orphans, the written story
  report.py     # HTML (inline SVG) and terminal output
  cli.py        # command-line arguments
  web.py        # local web page: GitHub URL, zip upload, folder path
tests/          # 35 tests, including ones that build real temporary git repos
examples/       # demo repo generator and a sample report
```

## Run the tests

```bash
python -m unittest discover -s tests -t . -v
```

## Ideas to extend it

- Merge identities through `.mailmap`
- Follow renames (`git log --follow`) for per-file history
- A per-directory view instead of per-file
- Compare two time windows ("before vs after the new hire")
- GitHub Action that posts the report as a PR comment

## What I learned

- Reading `git log --numstat` reliably (separators, binary files, `core.quotepath`)
- Why median/MAD beats mean/standard deviation for spike detection on spiky data
- Building a dependency-free report with inline SVG
- Testing code that depends on git by creating throwaway repos with fixed dates

## License

MIT
