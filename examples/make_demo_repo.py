"""Build a small fake repository with a believable history, for trying the tool.

Usage:  python examples/make_demo_repo.py /path/to/new/demo-repo

The story it tells: one founder writes most of the code, two teammates join,
the founder leaves, and a big rewrite of ``engine.py`` happens midway.
"""
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta


def git(repo, who, when, *args):
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME=who, GIT_AUTHOR_EMAIL=who.lower() + "@example.com",
        GIT_COMMITTER_NAME=who, GIT_COMMITTER_EMAIL=who.lower() + "@example.com",
        GIT_AUTHOR_DATE=when.isoformat(), GIT_COMMITTER_DATE=when.isoformat(),
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
    )
    subprocess.run(["git", "-C", repo, *args], check=True, env=env,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def write(repo, path, lines):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full) or repo, exist_ok=True)
    with open(full, "w") as fh:
        fh.write("\n".join(lines) + "\n")


def main(repo):
    rng = random.Random(7)
    os.makedirs(repo, exist_ok=True)
    subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
    files = {"engine.py": 60, "api.py": 40, "legacy_import.py": 30,
             "utils.py": 20, "ui.py": 25, "README.md": 5}
    # 75 weeks of history ending about now, starting on a Monday
    start = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(weeks=75)
    start -= timedelta(days=start.weekday())

    def commit(who, when, name, size, msg):
        files[name] = max(5, size)
        write(repo, name, ["line %d of %s (%s)" % (i, name, when.date()) for i in range(files[name])])
        git(repo, who, when, "add", "-A")
        git(repo, who, when, "commit", "-q", "-m", msg)

    for week in range(70):
        when = start + timedelta(weeks=week, hours=rng.randint(0, 6))
        # the founder is active for the first 40 weeks, then leaves
        pool = ["Founder"] * 6 + ["Maya", "Ravi"] if week < 40 else ["Maya", "Ravi", "Maya", "Sam"]
        who = rng.choice(pool)
        name = rng.choice(["engine.py", "engine.py", "api.py", "utils.py", "ui.py"]
                          if who != "Founder" else
                          ["engine.py", "legacy_import.py", "legacy_import.py", "api.py"])
        commit(who, when, name, files[name] + rng.randint(-4, 12), "work on " + name)
        if week % 3 == 0:
            commit(who, when + timedelta(hours=1), "README.md", files["README.md"] + 1, "docs")

    # the big rewrite: engine.py is ripped out and rebuilt by Maya around week 45
    commit("Maya", start + timedelta(weeks=45), "engine.py", 900, "rewrite engine")
    commit("Maya", start + timedelta(weeks=45, days=1), "engine.py", 400, "trim engine")
    print("Demo repository created at %s" % repo)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python examples/make_demo_repo.py DEST_DIR")
    main(sys.argv[1])
