"""A small local web app for Git-Archaeologist.

Run it with::

    python -m git_archaeologist.web

Then use the page in your browser to analyse a repository from a GitHub URL,
an uploaded .zip file, or a folder on your computer. It uses only the standard
library and listens on 127.0.0.1 (your own machine), never on the network.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional
from urllib.parse import parse_qs, urlparse

from .analysis import DEFAULT_EXCLUDES, analyze
from .parser import GitError, list_tracked_files, load_commits
from .report import render_html

MAX_UPLOAD = 200 * 1024 * 1024  # largest accepted .zip (bytes)
MAX_UNPACKED = 1024 * 1024 * 1024  # largest total size once unpacked
CLONE_TIMEOUT = 300  # seconds
GITHUB_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


class UserError(Exception):
    """A problem the user can fix; the message is shown on the page."""


# ------------------------------------------------------------------ core helpers


def build_report(repo: str, name: str) -> str:
    """Analyse the git repository at ``repo`` and return the HTML report."""
    try:
        commits = load_commits(repo)
    except GitError as exc:
        raise UserError("That is not a readable git repository (%s)." % exc) from exc
    if not commits:
        raise UserError("No commits were found in that repository.")
    try:
        existing = list_tracked_files(repo)
    except GitError:
        existing = None
    return render_html(analyze(commits, excludes=DEFAULT_EXCLUDES, existing=existing), name)


def clone_github(url: str, dest: str) -> str:
    """Clone a public GitHub repo (history only, no checkout). Returns 'owner/repo'."""
    match = GITHUB_RE.match((url or "").strip())
    if not match:
        raise UserError("Enter a GitHub address like https://github.com/pallets/flask")
    owner, repo = match.group(1), match.group(2)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "clone", "--bare", "--quiet", "--",
           "https://github.com/%s/%s.git" % (owner, repo), dest]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=CLONE_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        raise UserError("Cloning took longer than 5 minutes. Try a smaller repository.")
    except FileNotFoundError:
        raise UserError("git is not installed on this computer.")
    if proc.returncode != 0:
        raise UserError("Could not download that repository. Check the address, and that it is public.")
    return "%s/%s" % (owner, repo)


def extract_zip(data: bytes, dest: str) -> str:
    """Unpack a zip safely and return the path of the repository inside it."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UserError("That file is not a valid .zip archive.")
    root = os.path.realpath(dest)
    total = 0
    with archive:
        for info in archive.infolist():
            target = os.path.realpath(os.path.join(root, info.filename))
            if target != root and not target.startswith(root + os.sep):
                raise UserError("The zip contains an unsafe file path, so it was rejected.")
            total += info.file_size
            if total > MAX_UNPACKED:
                raise UserError("The zip is too large once unpacked (over 1 GB).")
        archive.extractall(root)

    candidates = [root] + [
        os.path.join(root, d) for d in sorted(os.listdir(root))
        if os.path.isdir(os.path.join(root, d))
    ]
    for folder in candidates:
        if os.path.exists(os.path.join(folder, ".git")):
            return folder
    raise UserError(
        "No .git folder found in the zip. Zip the whole project folder including the hidden "
        ".git folder (in Windows Explorer: View > Show > Hidden items)."
    )


def report_from_url(url: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        name = clone_github(url, os.path.join(tmp, "repo.git"))
        return build_report(os.path.join(tmp, "repo.git"), name)


def report_from_zip(data: bytes, filename: str) -> str:
    if not data:
        raise UserError("No file was received.")
    name = os.path.basename(filename or "upload")
    if name.lower().endswith(".zip"):
        name = name[:-4]
    with tempfile.TemporaryDirectory() as tmp:
        return build_report(extract_zip(data, tmp), name or "upload")


def report_from_path(path: str) -> str:
    path = os.path.expanduser((path or "").strip().strip('"'))
    if not path:
        raise UserError("Enter the path of a folder on this computer.")
    if not os.path.isdir(path):
        raise UserError("That folder does not exist: %s" % path)
    return build_report(path, os.path.basename(os.path.abspath(path)) or path)


# -------------------------------------------------------------------------- page

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Git-Archaeologist</title>
<style>
:root{--bg:#fafaf7;--card:#fff;--ink:#1d1d1b;--muted:#7d7d75;--line:#e6e4dc;--accent:#2f6f6b;--err:#b3361b}
@media (prefers-color-scheme:dark){:root{--bg:#161715;--card:#1f201e;--ink:#ecebe4;--muted:#91918a;
--line:#2e2f2b;--accent:#5fb3ab;--err:#f0794d}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 16px 64px}
h1{margin:0 0 4px;font-size:28px;letter-spacing:-.01em}
.sub{margin:0 0 24px;color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px}
.tabs{display:flex;gap:6px;margin-bottom:16px;flex-wrap:wrap}
.tabs button{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid var(--line);
background:transparent;color:var(--ink);cursor:pointer}
.tabs button[aria-selected=true]{background:var(--accent);border-color:var(--accent);color:#fff}
.panel{display:none}.panel.on{display:block}
label{display:block;margin-bottom:6px;font-weight:600}
.hint{color:var(--muted);font-size:13.5px;margin:6px 0 0}
.row{display:flex;gap:8px;flex-wrap:wrap}
input[type=text],input[type=file]{flex:1;min-width:220px;font:inherit;padding:9px 11px;border-radius:8px;
border:1px solid var(--line);background:var(--bg);color:var(--ink)}
.go{font:inherit;font-weight:600;padding:9px 18px;border:0;border-radius:8px;background:var(--accent);
color:#fff;cursor:pointer}
.go:disabled{opacity:.55;cursor:wait}
#status{min-height:1.6em;margin:14px 0 0;color:var(--muted)}
#status.err{color:var(--err)}
#result{display:none;margin-top:22px}
.bar{display:flex;gap:8px;margin-bottom:10px}
.bar button{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid var(--line);
background:var(--card);color:var(--ink);cursor:pointer}
iframe{width:100%;height:600px;border:1px solid var(--line);border-radius:10px;background:var(--bg)}
</style></head><body><main>
<h1>Git-Archaeologist</h1>
<p class="sub">Read a repository's history like a story: bus factor, risky files and rewrite eras.</p>
<div class="card">
  <div class="tabs" role="tablist">
    <button role="tab" aria-selected="true" data-tab="url">GitHub link</button>
    <button role="tab" aria-selected="false" data-tab="zip">Upload .zip</button>
    <button role="tab" aria-selected="false" data-tab="path">Folder on this computer</button>
  </div>
  <div class="panel on" id="p-url">
    <label for="url">Public GitHub repository</label>
    <div class="row"><input type="text" id="url" placeholder="https://github.com/pallets/flask">
    <button class="go" data-run="url">Analyze</button></div>
    <p class="hint">Downloads the full history, so big repositories can take a minute or two.</p>
  </div>
  <div class="panel" id="p-zip">
    <label for="zip">A .zip of your project folder</label>
    <div class="row"><input type="file" id="zip" accept=".zip">
    <button class="go" data-run="zip">Analyze</button></div>
    <p class="hint">The zip must include the hidden <b>.git</b> folder. In Windows Explorer turn on
    View &gt; Show &gt; Hidden items, then right-click the project folder &gt; Compress to ZIP file.</p>
  </div>
  <div class="panel" id="p-path">
    <label for="path">Folder path</label>
    <div class="row"><input type="text" id="path" placeholder="C:\\projects\\my-app">
    <button class="go" data-run="path">Analyze</button></div>
    <p class="hint">Works because this page runs on your own computer.</p>
  </div>
  <p id="status" role="status"></p>
</div>
<div id="result">
  <div class="bar"><button id="open">Open in new tab</button><button id="download">Download report</button></div>
  <iframe id="frame" sandbox="allow-same-origin" title="Report"></iframe>
</div>
</main>
<script>
const $ = (id) => document.getElementById(id);
let reportHtml = "";
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((x) => x.setAttribute("aria-selected", x === b));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("on", p.id === "p-" + b.dataset.tab));
}));
function say(text, isError) { const s = $("status"); s.textContent = text; s.className = isError ? "err" : ""; }
async function run(kind, button) {
  let init;
  if (kind === "url") {
    init = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: $("url").value }) };
  } else if (kind === "path") {
    init = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: $("path").value }) };
  } else {
    const file = $("zip").files[0];
    if (!file) { say("Choose a .zip file first.", true); return; }
    init = { method: "POST", headers: { "Content-Type": "application/zip" }, body: file };
    kind = "zip?name=" + encodeURIComponent(file.name);
  }
  document.querySelectorAll(".go").forEach((b) => (b.disabled = true));
  $("result").style.display = "none";
  say("Working on it... this can take a little while for big repositories.");
  try {
    const res = await fetch("/api/" + kind, init);
    if (!res.ok) {
      let msg = "Request failed (" + res.status + ").";
      try { msg = (await res.json()).error || msg; } catch (e) {}
      say(msg, true);
      return;
    }
    reportHtml = await res.text();
    const frame = $("frame");
    frame.onload = () => { try { frame.style.height = frame.contentDocument.documentElement.scrollHeight + 24 + "px"; } catch (e) {} };
    frame.srcdoc = reportHtml;
    $("result").style.display = "block";
    say("Done.");
  } catch (err) {
    say("Could not reach the local server. Is it still running?", true);
  } finally {
    document.querySelectorAll(".go").forEach((b) => (b.disabled = false));
  }
}
document.querySelectorAll(".go").forEach((b) => b.addEventListener("click", () => run(b.dataset.run, b)));
["url", "path"].forEach((id) => $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") run(id); }));
$("open").addEventListener("click", () => window.open(URL.createObjectURL(new Blob([reportHtml], { type: "text/html" }))));
$("download").addEventListener("click", () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([reportHtml], { type: "text/html" }));
  a.download = "git-archaeologist-report.html";
  a.click();
});
</script></body></html>
"""


# ------------------------------------------------------------------------ server


class Handler(BaseHTTPRequestHandler):
    server_version = "GitArchaeologist/0.1"

    def log_message(self, fmt: str, *args) -> None:  # keep the terminal quiet
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send(status, json.dumps({"error": message}).encode("utf-8"), "application/json")

    def _same_origin(self) -> bool:
        """Refuse requests that come from other websites or unexpected hostnames."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        origin = self.headers.get("Origin")
        if origin:
            return (urlparse(origin).hostname or "") in ("127.0.0.1", "localhost")
        return True

    def do_GET(self) -> None:
        if not self._same_origin():
            return self._error(403, "Forbidden")
        if urlparse(self.path).path == "/":
            return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        self._error(404, "Not found")

    def do_POST(self) -> None:
        if not self._same_origin():
            return self._error(403, "Forbidden")
        route = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error(400, "Bad request.")
        if length > MAX_UPLOAD:
            return self._error(413, "That file is larger than the 200 MB limit.")
        body = self.rfile.read(length) if length else b""
        try:
            if route.path == "/api/url":
                html = report_from_url(_json_field(body, "url"))
            elif route.path == "/api/path":
                html = report_from_path(_json_field(body, "path"))
            elif route.path == "/api/zip":
                name = parse_qs(route.query).get("name", ["upload"])[0]
                html = report_from_zip(body, name)
            else:
                return self._error(404, "Not found")
        except UserError as exc:
            return self._error(400, str(exc))
        except Exception as exc:  # pragma: no cover - last-resort safety net
            return self._error(500, "Something went wrong: %s" % exc)
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")


def _json_field(body: bytes, key: str) -> str:
    try:
        value = json.loads(body.decode("utf-8")).get(key, "")
    except (ValueError, AttributeError):
        raise UserError("Bad request.")
    return value if isinstance(value, str) else ""


def make_server(port: int = 8000) -> ThreadingHTTPServer:
    """Create (but don't start) the server. ``port=0`` picks any free port."""
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="git-archaeologist-web",
        description="Start the Git-Archaeologist web page on your own computer.",
    )
    parser.add_argument("--port", type=int, default=8000, help="port to listen on (default 8000)")
    parser.add_argument("--no-open", action="store_true", help="don't open the browser automatically")
    args = parser.parse_args(argv)

    try:
        server = make_server(args.port)
    except OSError:
        print("error: port %d is already in use. Try: --port %d" % (args.port, args.port + 1),
              file=sys.stderr)
        return 2
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("Git-Archaeologist is running at %s\nPress Ctrl+C to stop." % url)
    if not args.no_open:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
