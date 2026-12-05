"""Tests for the local web app."""
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

from git_archaeologist import web
from tests.test_analysis import git


def make_repo(path):
    git(path, "init", "-q")
    for i, (who, text) in enumerate([("Alice", "a\n"), ("Bob", "a\nb\n"), ("Alice", "a\nb\nc\n")]):
        with open(os.path.join(path, "app.py"), "w") as fh:
            fh.write(text)
        when = "2025-01-%02dT10:00:00+00:00" % (6 + 7 * i)
        git(path, "add", "-A", date=when, who=who)
        git(path, "commit", "-q", "-m", "c%d" % i, date=when, who=who)


def zip_dir(path, prefix=""):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for base, _dirs, names in os.walk(path):
            for name in names:
                full = os.path.join(base, name)
                zf.write(full, prefix + os.path.relpath(full, path))
    return buf.getvalue()


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = os.path.join(cls._tmp.name, "my-project")
        os.makedirs(cls.repo)
        make_repo(cls.repo)
        cls.server = web.make_server(0)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmp.cleanup()

    def post(self, route, data, ctype, headers=None):
        req = urllib.request.Request(self.base + route, data=data, method="POST",
                                     headers=dict({"Content-Type": ctype}, **(headers or {})))
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def post_json(self, route, payload):
        return self.post(route, json.dumps(payload).encode(), "application/json")

    def test_home_page(self):
        with urllib.request.urlopen(self.base + "/") as resp:
            page = resp.read().decode("utf-8")
        self.assertIn("Git-Archaeologist", page)
        self.assertIn('type="file"', page)

    def test_unknown_route(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_analyze_local_folder(self):
        status, body = self.post_json("/api/path", {"path": self.repo})
        self.assertEqual(status, 200)
        self.assertIn("<svg", body)
        self.assertIn("my-project", body)
        self.assertIn("app.py", body)

    def test_missing_folder(self):
        status, body = self.post_json("/api/path", {"path": os.path.join(self.repo, "nope")})
        self.assertEqual(status, 400)
        self.assertIn("does not exist", json.loads(body)["error"])

    def test_folder_that_is_not_a_repo(self):
        with tempfile.TemporaryDirectory() as empty:
            status, body = self.post_json("/api/path", {"path": empty})
        self.assertEqual(status, 400)
        self.assertIn("not a readable git repository", json.loads(body)["error"])

    def test_zip_upload_repo_at_root(self):
        status, body = self.post("/api/zip?name=cool-app.zip", zip_dir(self.repo), "application/zip")
        self.assertEqual(status, 200)
        self.assertIn("cool-app", body)
        self.assertIn("app.py", body)

    def test_zip_upload_repo_inside_a_folder(self):
        status, body = self.post("/api/zip?name=x.zip", zip_dir(self.repo, prefix="my-project/"),
                                 "application/zip")
        self.assertEqual(status, 200)
        self.assertIn("<svg", body)

    def test_zip_without_git_folder(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("hello.txt", "hi")
        status, body = self.post("/api/zip?name=x.zip", buf.getvalue(), "application/zip")
        self.assertEqual(status, 400)
        self.assertIn(".git", json.loads(body)["error"])

    def test_not_a_zip(self):
        status, body = self.post("/api/zip?name=x.zip", b"this is not a zip", "application/zip")
        self.assertEqual(status, 400)
        self.assertIn("not a valid .zip", json.loads(body)["error"])

    def test_zip_path_traversal_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.txt", "boom")
        status, body = self.post("/api/zip?name=x.zip", buf.getvalue(), "application/zip")
        self.assertEqual(status, 400)
        self.assertIn("unsafe", json.loads(body)["error"])

    def test_bad_github_urls_rejected(self):
        for bad in ["", "not a url", "http://github.com/a/b", "https://evil.com/a/b",
                    "https://github.com/a/b/../../etc", "--upload-pack=x", "file:///etc"]:
            status, body = self.post_json("/api/url", {"url": bad})
            self.assertEqual(status, 400, bad)
            self.assertIn("GitHub address", json.loads(body)["error"])

    def test_foreign_origin_rejected(self):
        status, _ = self.post("/api/path", json.dumps({"path": self.repo}).encode(),
                              "application/json", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_github_regex(self):
        m = web.GITHUB_RE.match("https://github.com/pallets/flask.git")
        self.assertEqual((m.group(1), m.group(2)), ("pallets", "flask"))
        self.assertIsNotNone(web.GITHUB_RE.match("https://github.com/pallets/flask/"))


if __name__ == "__main__":
    unittest.main()
