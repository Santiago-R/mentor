#!/usr/bin/env python3
"""Integration tests for lesson-workspace.py and frontend helpers."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import quote
from urllib.request import urlopen

from repopin import run_git
from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_PY = ROOT_DIR / "skills" / "lesson" / "scripts" / "lesson-workspace.py"
APP_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "app.js"
D2H_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "vendor" / "diff2html-ui.min.js"


def load_workspace_module():
    spec = importlib.util.spec_from_file_location("lesson_workspace_test", WORKSPACE_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


WORKSPACE_MOD = load_workspace_module()


def git(repo: Path, *args: str) -> str:
    return run_git(list(args), repo, check=True).stdout.strip()


class MentorWorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cache_dir = self.tmp / "cache"

        env_patcher = mock.patch.dict(os.environ, {"MENTOR_CACHE_DIR": str(self.cache_dir)})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

        self.repo = self.tmp / "sample-repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
        (self.repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.tmp / "outside.txt").write_text("secret outside repo\n", encoding="utf-8")

        self.initial_lesson: dict[str, Any] = {
            "title": "Sample Walkthrough",
            "subtitle": "Inspecting app.py",
            "focusedFiles": [{"path": "src/app.py", "label": "app.py", "role": "Entry point"}],
            "steps": [{"id": "step-1", "title": "Greeting", "file": "src/app.py", "startLine": 1, "endLine": 2}],
        }

    def _client(self, repo: Path) -> TestClient:
        return TestClient(WORKSPACE_MOD.create_pane(repo.resolve(), idle_timeout=0), base_url="http://127.0.0.1")

    def _stop_server(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                self.fail("Server did not exit cleanly within 2s after SIGTERM")
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

    def test_assets_unicode_file_and_sandbox_guards(self) -> None:
        (self.repo / "src" / "日本語.py").write_text("# unicode\nprint('ok')\n", encoding="utf-8")
        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))

        with self._client(self.repo) as client:
            self.assertEqual(client.post("/api/lesson", json=self.initial_lesson).status_code, 200)
            html = client.get("/").text
            self.assertIn("/vendor/diff2html-ui.min.js", html)
            self.assertNotIn('style="display:none"', html)
            self.assertEqual(client.get("/style.css").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get("/vendor/diff2html.min.css").headers.get("Cache-Control"), "no-store")

            lesson_payload = client.get("/api/lesson").json()
            self.assertEqual(lesson_payload["repoName"], "sample-repo")
            self.assertEqual(lesson_payload["lesson"]["title"], "Sample Walkthrough")

            self.assertEqual(client.get(f"/api/file?path={quote('src/日本語.py')}").text, "# unicode\nprint('ok')\n")
            for bad_path in ("../outside.txt", ".git/HEAD", "src", ""):
                self.assertEqual(client.get(f"/api/file?path={quote(bad_path)}").status_code, 403)
            self.assertEqual(client.get(f"/api/file?path={quote('does-not-exist.py')}").status_code, 404)
            self.assertEqual(client.get(f"/api/file?path={quote('src/bin.dat')}").status_code, 415)
            self.assertEqual(client.get(f"/api/file?path={quote('src/big.txt')}").status_code, 413)

    def test_diff_unborn_staged_working_and_end_of_options(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")

        (git_repo / "app.py").write_text("v0-staged\n", encoding="utf-8")
        git(git_repo, "add", "app.py")
        (git_repo / "app.py").write_text("v0-working\n", encoding="utf-8")

        with self._client(git_repo) as client:
            self.assertIn("+v0-working", client.get("/api/diff?spec=working").text)

            (git_repo / "app.py").write_text("v1\n", encoding="utf-8")
            (git_repo / "old.py").write_text("gone soon\n", encoding="utf-8")
            git(git_repo, "add", "-A")
            git(git_repo, "commit", "-q", "-m", "c1")
            (git_repo / "app.py").write_text("v2\n", encoding="utf-8")
            (git_repo / "old.py").unlink()
            git(git_repo, "add", "-A")
            git(git_repo, "commit", "-q", "-m", "c2")
            (git_repo / "app.py").write_text("v3-staged\n", encoding="utf-8")
            git(git_repo, "add", "app.py")
            (git_repo / "app.py").write_text("v4-working\n", encoding="utf-8")

            self.assertIn("+v4-working", client.get("/api/diff?spec=working").text)
            self.assertIn("+v3-staged", client.get("/api/diff?spec=staged").text)
            self.assertIn("-gone soon", client.get(f"/api/diff?spec={quote('HEAD~1..HEAD')}&path={quote('old.py')}").text)

            injected = self.tmp / "should-not-exist"
            self.assertEqual(client.get(f"/api/diff?spec={quote(f'--output={injected}')}").status_code, 400)
            self.assertFalse(injected.exists())

    def test_worktrees_share_lesson_history_with_isolated_live_files(self) -> None:
        repo = self.tmp / "SharedRepo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")
        (repo / "code.txt").write_text("main version\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial")

        wt = self.tmp / "other-worktree"
        git(repo, "worktree", "add", "-q", "-b", "feat/other", str(wt))
        (wt / "code.txt").write_text("worktree version\n", encoding="utf-8")

        with self._client(repo) as c1, self._client(wt) as c2:
            self.assertEqual(c1.post("/api/lesson", json={**self.initial_lesson, "title": "Shared"}).status_code, 200)
            self.assertEqual(c2.get("/api/lesson").json()["lesson"]["title"], "Shared")
            self.assertEqual(c1.get("/api/file?path=code.txt").text, "main version\n")
            self.assertEqual(c2.get("/api/file?path=code.txt").text, "worktree version\n")

    def test_cli_push_serve_sse_and_sigterm_smoke(self) -> None:
        env = {**os.environ, "MENTOR_CACHE_DIR": str(self.cache_dir)}
        proc = subprocess.Popen(
            [sys.executable, str(WORKSPACE_PY), "serve", "--repo", str(self.repo), "--port", "0"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: self._stop_server(proc))
        assert proc.stdout is not None
        info = json.loads(proc.stdout.readline().strip())
        base_url, port = info["url"], info["port"]

        connected = threading.Event()
        got = threading.Event()
        received: dict[str, str] = {}

        def reader() -> None:
            try:
                with urlopen(f"{base_url}events", timeout=5) as resp:
                    for raw in resp:
                        ln = raw.decode("utf-8").rstrip("\r\n")
                        if ln == ": connected":
                            connected.set()
                        elif ln.startswith("event: "):
                            received["event"] = ln[7:]
                        elif ln.startswith("data: "):
                            received["data"] = ln[6:]
                            got.set()
            except OSError:
                return

        threading.Thread(target=reader, daemon=True).start()
        self.assertTrue(connected.wait(timeout=3))

        pushed = json.loads(
            subprocess.run(
                [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(self.repo)],
                input=json.dumps({**self.initial_lesson, "title": "Live Lesson"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
            ).stdout
        )
        self.assertEqual((pushed["status"], pushed["running"], pushed["port"]), ("pushed", True, port))
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(received["event"], "lesson")
        self.assertEqual(json.loads(received["data"])["lesson"]["title"], "Live Lesson")
        self._stop_server(proc)

    def test_missing_vendor_assets_fails_fast(self) -> None:
        empty_vendor = self.tmp / "empty-vendor"
        empty_vendor.mkdir()
        err = io.StringIO()
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_DIR", empty_vendor), redirect_stderr(err):
            rc = WORKSPACE_MOD.cmd_serve(self.repo, port=0, open_browser=False, idle_timeout=10.0)
        self.assertEqual(rc, 1)
        self.assertIn("missing vendor asset", err.getvalue())

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_frontend_pure_helpers_with_node(self) -> None:
        script = f"""
const assert = require("node:assert/strict");
const app = require({json.dumps(str(APP_JS))});
const d2h = require({json.dumps(str(D2H_JS))});
const hljs = new d2h.Diff2HtmlUI({{}}, "", {{}}).hljs;

assert.equal(app.normPath("./src/app.py"), "src/app.py");
assert.equal(app.normPath("src\\\\app.py"), "src/app.py");
assert.equal(app.countLines(""), 0);
assert.equal(app.countLines("a\\nb\\n"), 2);
assert.deepEqual(app.normalizeRange([10, 4]), [4, 10]);
assert.deepEqual(app.computeStepEntries([{{ title: "a" }}, {{ id: "dup" }}, {{ id: "dup" }}, null]).map(e => e.key), ["0", "dup", "dup-2", "3"]);
assert.equal(app.detectLang("Dockerfile", hljs), "dockerfile");
assert.equal(app.detectLang("unknown.zzz", hljs), "plaintext");
assert.deepEqual(app.resolveNodeTarget({{ diff: "working" }}, {{ file: "src/a.py" }}), {{
  file: "src/a.py", lines: null, diff: "working", locText: "a.py",
}});
"""
        subprocess.run(["node", "-e", script], check=True, text=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
