"""Tests for Git-Archaeologist. Run with:  python -m unittest discover -s tests -v"""
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from git_archaeologist.analysis import (
    analyze, compute_bus_factor, is_excluded,
)
from git_archaeologist.cli import main
from git_archaeologist.parser import (
    Commit, FileChange, GitError, list_tracked_files, load_commits, parse_log,
)
from git_archaeologist.report import render_html, render_text

UTC = timezone.utc
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def mk(sha, author, when, files, email=None):
    email = email or author.lower() + "@example.com"
    return Commit(sha, author, email, when, "msg",
                  [FileChange(p, a, d) for p, a, d in files])


def day(n):
    return datetime(2025, 1, 6, 12, tzinfo=UTC) + timedelta(days=n)


class BusFactorTests(unittest.TestCase):
    def test_compute(self):
        self.assertEqual(compute_bus_factor([0.9, 0.1]), 1)
        self.assertEqual(compute_bus_factor([0.3, 0.3, 0.2, 0.2]), 2)
        self.assertEqual(compute_bus_factor([0.25] * 4), 2)

    def test_dominant_author(self):
        commits = [mk("a%d" % i, "Alice", day(i), [("core.py", 50, 5)]) for i in range(9)]
        commits.append(mk("b1", "Bob", day(10), [("core.py", 2, 1)]))
        result = analyze(commits, now=NOW)
        self.assertEqual(result.bus_factor, 1)
        self.assertEqual(result.authors[0].name, "Alice")
        self.assertIn("Bus factor is 1", " ".join(result.story))

    def test_solo_project_story(self):
        result = analyze([mk("a", "Solo", day(0), [("x.py", 1, 0)])], now=NOW)
        self.assertIn("solo project", " ".join(result.story))


class RiskTests(unittest.TestCase):
    def test_hot_file_ranks_first(self):
        commits = []
        for i in range(10):
            who = ["Alice", "Bob", "Cara", "Dev"][i % 4]
            commits.append(mk("h%d" % i, who, day(i), [("hot.py", 40, 30), ("cold.py", 1, 0)] if i == 0
                              else [("hot.py", 40, 30)]))
        result = analyze(commits, now=NOW)
        self.assertEqual(result.files[0].path, "hot.py")
        self.assertGreater(result.files[0].risk, result.files[1].risk)
        self.assertEqual(result.files[0].author_count, 4)

    def test_existing_filter_hides_deleted_files(self):
        commits = [mk("1", "A", day(0), [("gone.py", 99, 0), ("here.py", 5, 0)])]
        result = analyze(commits, existing={"here.py"}, now=NOW)
        self.assertEqual([f.path for f in result.files], ["here.py"])

    def test_excludes(self):
        commits = [mk("1", "A", day(0), [("package-lock.json", 9999, 0), ("src/app.py", 5, 0),
                                         ("web/node_modules/x/index.js", 50, 0)])]
        result = analyze(commits, now=NOW)
        self.assertEqual([f.path for f in result.files], ["src/app.py"])
        self.assertTrue(is_excluded("a/b/yarn.lock", ["*.lock"]))
        self.assertFalse(is_excluded("a/b/lockdown.py", ["*.lock"]))


class EraTests(unittest.TestCase):
    def _steady(self):
        return [mk("s%d" % i, "A", day(7 * i), [("a.py", 5, 5)]) for i in range(12)]

    def test_rewrite_burst_detected(self):
        commits = self._steady()
        commits.append(mk("big", "A", day(7 * 6 + 1), [("engine.py", 2500, 2500)]))
        result = analyze(commits, now=NOW)
        self.assertEqual(len(result.eras), 1)
        era = result.eras[0]
        self.assertEqual(era.kind, "rewrite")
        self.assertEqual(era.top_files[0][0], "engine.py")

    def test_cleanup_and_growth_labels(self):
        grow = self._steady() + [mk("g", "A", day(7 * 6), [("new.py", 4000, 100)])]
        self.assertEqual(analyze(grow, now=NOW).eras[0].kind, "growth")
        clean = self._steady() + [mk("c", "A", day(7 * 6), [("old.py", 100, 4000)])]
        self.assertEqual(analyze(clean, now=NOW).eras[0].kind, "cleanup")

    def test_steady_history_has_no_eras(self):
        self.assertEqual(analyze(self._steady(), now=NOW).eras, [])

    def test_too_little_history_has_no_eras(self):
        commits = [mk("x", "A", day(0), [("a.py", 9000, 0)])]
        self.assertEqual(analyze(commits, now=NOW).eras, [])


class OrphanTests(unittest.TestCase):
    def test_orphaned_file(self):
        commits = [mk("c%d" % i, "Carol", day(i), [("legacy.py", 20, 2)]) for i in range(5)]
        commits += [mk("a%d" % i, "Alice", day(400 + i), [("app.py", 10, 1)]) for i in range(5)]
        result = analyze(commits, now=NOW)
        self.assertEqual([o.path for o in result.orphans], ["legacy.py"])
        self.assertEqual(result.orphans[0].author, "Carol")
        carol = [a for a in result.authors if a.name == "Carol"][0]
        self.assertFalse(carol.active)
        self.assertEqual(result.active_authors, 1)


class ParserTests(unittest.TestCase):
    def test_parse_log(self):
        raw = ("\x1eabc\x1fAda\x1fada@x.org\x1f2025-03-01T10:00:00+05:30\x1ffix: thing\n\n"
               "3\t1\tsrc/a.py\n-\t-\timg/logo.bin\n")
        (c,) = parse_log(raw)
        self.assertEqual((c.sha, c.author, c.subject), ("abc", "Ada", "fix: thing"))
        self.assertEqual([(f.path, f.added, f.deleted) for f in c.files],
                         [("src/a.py", 3, 1), ("img/logo.bin", 0, 0)])


def git(repo, *args, date=None, who="Alice"):
    env = dict(os.environ, GIT_AUTHOR_NAME=who, GIT_AUTHOR_EMAIL=who.lower() + "@example.com",
               GIT_COMMITTER_NAME=who, GIT_COMMITTER_EMAIL=who.lower() + "@example.com",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", "-C", repo, *args], check=True, env=env,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class RealRepoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = cls._tmp.name
        git(cls.repo, "init", "-q")
        history = [
            ("Alice", "2025-01-06T10:00:00+00:00", "app.py", "a\nb\nc\n"),
            ("Bob", "2025-01-13T10:00:00+00:00", "app.py", "a\nb\nc\nd\ne\n"),
            ("Alice", "2025-01-20T10:00:00+00:00", "util.py", "x\n"),
            ("Alice", "2025-02-03T10:00:00+00:00", "app.py", "a\nb\nc\nd\ne\nf\n"),
        ]
        for who, when, path, text in history:
            with open(os.path.join(cls.repo, path), "w") as fh:
                fh.write(text)
            git(cls.repo, "add", "-A", date=when, who=who)
            git(cls.repo, "commit", "-q", "-m", "change " + path, date=when, who=who)
        os.remove(os.path.join(cls.repo, "util.py"))  # deleted at HEAD
        git(cls.repo, "add", "-A", date="2025-02-10T10:00:00+00:00")
        git(cls.repo, "commit", "-q", "-m", "drop util", date="2025-02-10T10:00:00+00:00")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_load_commits(self):
        commits = load_commits(self.repo)
        self.assertEqual(len(commits), 5)
        self.assertEqual({c.author for c in commits}, {"Alice", "Bob"})
        total_added = sum(f.added for c in commits for f in c.files)
        self.assertEqual(total_added, 3 + 2 + 1 + 1 + 0)

    def test_since_filter(self):
        self.assertEqual(len(load_commits(self.repo, since="2025-02-01")), 2)

    def test_tracked_files(self):
        self.assertEqual(list_tracked_files(self.repo), {"app.py"})

    def test_end_to_end_cli(self):
        with tempfile.TemporaryDirectory() as out:
            html_path = os.path.join(out, "r.html")
            json_path = os.path.join(out, "r.json")
            code = main([self.repo, "--html", html_path, "--json", json_path, "-q"])
            self.assertEqual(code, 0)
            with open(json_path, encoding="utf-8") as fh:
                data = json.load(fh)
            with open(html_path, encoding="utf-8") as fh:
                page = fh.read()
            self.assertEqual(data["total_commits"], 5)
            self.assertEqual([f["path"] for f in data["files"]], ["app.py"])  # util.py deleted
            self.assertIn("<svg", page)

    def test_include_deleted_flag(self):
        with tempfile.TemporaryDirectory() as out:
            json_path = os.path.join(out, "r.json")
            main([self.repo, "--include-deleted", "--json", json_path, "-q"])
            with open(json_path, encoding="utf-8") as fh:
                paths = {f["path"] for f in json.load(fh)["files"]}
            self.assertEqual(paths, {"app.py", "util.py"})

    def test_not_a_repo(self):
        with tempfile.TemporaryDirectory() as empty:
            with self.assertRaises(GitError):
                load_commits(empty)
            self.assertEqual(main([empty, "-q"]), 2)

    def test_no_commits_matched(self):
        self.assertEqual(main([self.repo, "--since", "2099-01-01", "-q"]), 1)


class ReportTests(unittest.TestCase):
    def test_html_escapes_untrusted_text(self):
        evil = "<script>alert(1)</script>.py"
        commits = [mk("1", "<b>Mallory</b>", day(0), [(evil, 5, 0)])]
        page = render_html(analyze(commits, now=NOW), "<img src=x onerror=1>")
        self.assertNotIn("<script>alert(1)", page)
        self.assertNotIn("<b>Mallory</b>", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;script&gt;", page)

    def test_text_report_mentions_top_file(self):
        commits = [mk("%d" % i, "A", day(i), [("core.py", 5, 1)]) for i in range(4)]
        text = render_text(analyze(commits, now=NOW), "demo")
        self.assertIn("core.py", text)
        self.assertIn("Riskiest files", text)

    def test_empty_input_rejected(self):
        with self.assertRaises(ValueError):
            analyze([])


if __name__ == "__main__":
    unittest.main()
