#!/usr/bin/env python3
"""Behavioral unittest suite for lesson-workspace.py and frontend helpers."""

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

from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import mentor_common as mc  # noqa: E402

WORKSPACE_PY = ROOT_DIR / "skills" / "lesson" / "scripts" / "lesson-workspace.py"
APP_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "app.js"
D2H_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "vendor" / "diff2html-ui.min.js"
VENV_PYTHON = ROOT_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SERVE_PYTHON = str(VENV_PYTHON) if VENV_PYTHON.is_file() else sys.executable


def load_workspace_module():
    spec = importlib.util.spec_from_file_location("lesson_workspace_test", WORKSPACE_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


WORKSPACE_MOD = load_workspace_module()


def git(repo: Path, *args: str) -> str:
    return mc.run_git(list(args), repo, check=True).stdout.strip()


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
            "steps": [
                {
                    "id": "step-1",
                    "tag": "01 · Entry",
                    "title": "Greeting helper",
                    "file": "src/app.py",
                    "startLine": 1,
                    "endLine": 2,
                    "summary": "Simple greeting function.",
                    "cue": "Returns a formatted greeting string.",
                    "nodes": [
                        {"label": "greet", "file": "src/app.py", "lines": [1, 2], "detail": "Formats the name."}
                    ],
                }
            ],
        }

    def _client(self, repo: Path) -> TestClient:
        app = WORKSPACE_MOD.create_app(repo.resolve(), idle_timeout=0)
        return TestClient(app, base_url="http://127.0.0.1")

    def _env(self) -> dict[str, str]:
        return {**os.environ, "MENTOR_CACHE_DIR": str(self.cache_dir)}

    def push_json(self, repo: Path, lesson: dict[str, Any], file_path: Path | None = None) -> dict[str, Any]:
        cmd = [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(repo)]
        stdin_text = None
        if file_path is not None:
            cmd.append(str(file_path))
        else:
            stdin_text = json.dumps(lesson)
        proc = subprocess.run(cmd, input=stdin_text, env=self._env(), text=True, encoding="utf-8", capture_output=True, check=True)
        return json.loads(proc.stdout)

    def _start_server(self, repo: Path, extra_args: list[str] | None = None) -> tuple[subprocess.Popen[str], int, str]:
        cmd = [SERVE_PYTHON, str(WORKSPACE_PY), "serve", "--repo", str(repo), "--port", "0", *(extra_args or [])]
        proc = subprocess.Popen(
            cmd,
            env=self._env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        info = json.loads(line)
        port = info["port"]
        self.assertEqual(info["url"], f"http://127.0.0.1:{port}/")
        return proc, port, f"http://127.0.0.1:{port}"

    def _stop_server(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
                self.fail("Server did not exit cleanly within 2s after SIGTERM")
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()

    def test_assets_removed_routes_and_raw_file_endpoint(self) -> None:
        unicode_file = self.repo / "src" / "日本語.py"
        unicode_file.write_text("# unicode\nprint('ok')\n", encoding="utf-8")

        with self._client(self.repo) as client:
            self.assertEqual(client.post("/api/lesson", json=self.initial_lesson).status_code, 200)

            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertEqual(home.headers.get("Cache-Control"), "no-store")
            html = home.text
            for expected in (
                "/vendor/hljs-light.min.css",
                "/vendor/hljs-dark.min.css",
                "/vendor/diff2html.min.css",
                "/vendor/diff2html-ui.min.js",
                "/style.css",
                "/app.js",
            ):
                self.assertIn(expected, html)
            self.assertNotIn("/pygments.css", html)
            self.assertNotIn("/user.css", html)
            self.assertNotIn('style="display:none"', html)

            for asset, content_type, expect_no_store in (
                ("/style.css", "text/css", True),
                ("/vendor/hljs-dark.min.css", "text/css", False),
                ("/vendor/hljs-light.min.css", "text/css", False),
                ("/vendor/diff2html.min.css", "text/css", False),
                ("/vendor/diff2html-ui.min.js", "javascript", False),
                ("/app.js", "javascript", True),
            ):
                with self.subTest(asset=asset):
                    resp = client.get(asset)
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn(content_type, resp.headers.get("Content-Type", ""))
                    if expect_no_store:
                        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                    else:
                        self.assertNotEqual(resp.headers.get("Cache-Control"), "no-store")

            for removed in ("/pygments.css", "/user.css", "/api/history", "/api/health"):
                with self.subTest(removed=removed):
                    self.assertEqual(client.get(removed).status_code, 404)

            lesson_resp = client.get("/api/lesson")
            self.assertEqual(lesson_resp.status_code, 200)
            self.assertEqual(lesson_resp.headers.get("Cache-Control"), "no-store")
            lesson_payload = lesson_resp.json()
            self.assertEqual(lesson_payload["repoName"], "sample-repo")
            self.assertEqual(lesson_payload["repoRoot"], str(self.repo.resolve()))
            self.assertEqual(lesson_payload["lesson"]["title"], "Sample Walkthrough")
            self.assertNotIn("allFiles", lesson_payload)

            file_resp = client.get(f"/api/file?path={quote('src/app.py')}")
            self.assertEqual(file_resp.status_code, 200)
            self.assertIn("text/plain", file_resp.headers.get("Content-Type", ""))
            self.assertEqual(file_resp.headers.get("Cache-Control"), "no-store")
            self.assertNotIn("X-Lesson-Path", file_resp.headers)
            self.assertEqual(file_resp.text, "def greet(name):\n    return f'hi {name}'\n")

            uni_resp = client.get(f"/api/file?path={quote('src/日本語.py')}")
            self.assertEqual(uni_resp.status_code, 200)
            self.assertIn("text/plain", uni_resp.headers.get("Content-Type", ""))
            self.assertNotIn("X-Lesson-Path", uni_resp.headers)
            self.assertEqual(uni_resp.text, "# unicode\nprint('ok')\n")

    def test_origin_and_host_validation(self) -> None:
        with self._client(self.repo) as client:
            evil = client.post("/api/lesson", json={"title": "Hack"}, headers={"Origin": "https://evil.example"})
            self.assertEqual(evil.status_code, 403)

            for extra_headers, title in (({}, "No Origin"), ({"Origin": "http://127.0.0.1:8000"}, "Local Origin")):
                ok = client.post("/api/lesson", json={"title": title}, headers=extra_headers)
                self.assertEqual(ok.status_code, 200)
                self.assertEqual(ok.json()["lesson"]["title"], title)

            bad_json = client.post("/api/lesson", content=b"{bad", headers={"Content-Type": "application/json"})
            self.assertEqual(bad_json.status_code, 400)

            bad_host = client.get("/api/lesson", headers={"Host": "evil.example"})
            self.assertEqual(bad_host.status_code, 400)

    def test_read_only_sandbox_and_file_guards(self) -> None:
        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))

        with self._client(self.repo) as client:
            for bad_path in ("../outside.txt", ".git/HEAD", "src", ""):
                with self.subTest(bad_path=bad_path):
                    self.assertEqual(client.get(f"/api/file?path={quote(bad_path)}").status_code, 403)
            self.assertEqual(client.get(f"/api/file?path={quote('does-not-exist.py')}").status_code, 404)
            self.assertEqual(client.get(f"/api/file?path={quote('src/bin.dat')}").status_code, 415)
            self.assertEqual(client.get(f"/api/file?path={quote('src/big.txt')}").status_code, 413)

    def test_diff_endpoint_unborn_and_end_of_options_defense(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")

        # Unborn repo: `working` diff must show staged + modified content against empty tree.
        (git_repo / "app.py").write_text("v0-staged\n", encoding="utf-8")
        git(git_repo, "add", "app.py")
        (git_repo / "app.py").write_text("v0-working\n", encoding="utf-8")

        with self._client(git_repo) as client:
            self.assertEqual(client.post("/api/lesson", json={**self.initial_lesson, "title": "Unborn Lesson"}).status_code, 200)
            unborn_diff = client.get("/api/diff?spec=working")
            self.assertEqual(unborn_diff.status_code, 200)
            self.assertNotIn("X-Lesson-Path", unborn_diff.headers)
            self.assertIn("+v0-working", unborn_diff.text)

            # Commit c1, add c2, staged v3, working v4; verify SQLite cache exists.
            (git_repo / "app.py").write_text("v1\n", encoding="utf-8")
            (git_repo / "old.py").write_text("gone soon\n", encoding="utf-8")
            git(git_repo, "add", "-A")
            git(git_repo, "commit", "-q", "-m", "c1")
            self.assertEqual(client.post("/api/lesson", json={**self.initial_lesson, "title": "Committed Lesson"}).status_code, 200)
            self.assertTrue((self.cache_dir / "lessons.db").is_file())

            (git_repo / "app.py").write_text("v2\n", encoding="utf-8")
            (git_repo / "old.py").unlink()
            git(git_repo, "add", "-A")
            git(git_repo, "commit", "-q", "-m", "c2")

            (git_repo / "app.py").write_text("v3-staged\n", encoding="utf-8")
            git(git_repo, "add", "app.py")
            (git_repo / "app.py").write_text("v4-working\n", encoding="utf-8")

            self.assertIn("+v4-working", client.get("/api/diff?spec=working").text)
            self.assertIn("+v3-staged", client.get("/api/diff?spec=staged").text)
            old_diff = client.get(f"/api/diff?spec={quote('HEAD~1..HEAD')}&path={quote('old.py')}")
            self.assertEqual(old_diff.status_code, 200)
            self.assertIn("-gone soon", old_diff.text)

            injected_file = self.tmp / "should-not-exist"
            bad_spec = client.get(f"/api/diff?spec={quote(f'--output={injected_file}')}")
            self.assertEqual(bad_spec.status_code, 400)
            self.assertFalse(injected_file.exists())

    def test_worktrees_share_history_with_isolated_live_files(self) -> None:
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
            self.assertEqual(c1.post("/api/lesson", json={**self.initial_lesson, "title": "Shared Lesson"}).status_code, 200)
            self.assertEqual(c1.get("/api/lesson").json()["lesson"]["title"], "Shared Lesson")
            self.assertEqual(c2.get("/api/lesson").json()["lesson"]["title"], "Shared Lesson")
            self.assertEqual(c1.get("/api/file?path=code.txt").text, "main version\n")
            self.assertEqual(c2.get("/api/file?path=code.txt").text, "worktree version\n")

    def test_cli_push_serve_reuse_sse_reconnect_and_sigterm(self) -> None:
        self.push_json(self.repo, self.initial_lesson)
        proc, port, base_url = self._start_server(self.repo)
        self.addCleanup(lambda: self._stop_server(proc))

        # Starting `serve` again for the same checkout reuses the running server.
        reuse_proc = subprocess.run(
            [SERVE_PYTHON, str(WORKSPACE_PY), "serve", "--repo", str(self.repo), "--port", "0"],
            env=self._env(),
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=True,
            timeout=3,
        )
        reuse_info = json.loads(reuse_proc.stdout.strip())
        self.assertEqual((reuse_info["port"], reuse_info["reused"]), (port, True))

        # First client connects and disconnects immediately (simulates tab close/refresh).
        with urlopen(f"{base_url}/events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")

        # Second client connects, receives live pushed update, and stays connected for SIGTERM check.
        received: dict[str, str] = {}
        connected = threading.Event()
        got_event = threading.Event()

        def consume_sse() -> None:
            event_name = ""
            try:
                with urlopen(f"{base_url}/events", timeout=5) as resp:
                    for raw in resp:
                        line = raw.decode("utf-8").rstrip("\r\n")
                        if line == ": connected":
                            connected.set()
                        elif line.startswith("event: "):
                            event_name = line[len("event: "):]
                        elif line.startswith("data: "):
                            received["event"] = event_name
                            received["data"] = line[len("data: "):]
                            got_event.set()
            except OSError:
                return

        reader = threading.Thread(target=consume_sse, daemon=True)
        reader.start()
        self.assertTrue(connected.wait(timeout=3), "Second SSE client did not connect")

        lesson_path = self.tmp / "pushed-lesson.json"
        updated = {**self.initial_lesson, "title": "Live Pushed Walkthrough"}
        lesson_path.write_text(json.dumps(updated), encoding="utf-8")
        res = self.push_json(self.repo, updated, file_path=lesson_path)
        self.assertEqual((res["status"], res["running"], res["port"]), ("pushed", True, port))

        self.assertTrue(got_event.wait(timeout=3), "Second SSE client did not receive pushed lesson")
        self.assertEqual(received.get("event"), "lesson")
        payload = json.loads(received["data"])
        self.assertEqual(payload["lesson"]["title"], "Live Pushed Walkthrough")
        self.assertEqual([h["title"] for h in payload["history"]], ["Live Pushed Walkthrough", "Sample Walkthrough"])

        # Stop server while SSE client is still connected — _stop_server asserts SIGTERM < 2s.
        self._stop_server(proc)

    def test_idle_auto_exit_after_sse_disconnect(self) -> None:
        other_repo = self.tmp / "idle-repo"
        other_repo.mkdir()
        proc, _, base = self._start_server(other_repo, extra_args=["--idle-timeout", "0.4"])
        self.addCleanup(lambda: self._stop_server(proc))

        with urlopen(f"{base}/events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")

        self.assertEqual(proc.wait(timeout=3), 0)

    def test_push_recovers_from_stale_server_state(self) -> None:
        stale_repo = self.tmp / "stale-repo"
        stale_repo.mkdir()
        sf = WORKSPACE_MOD.server_state_path(stale_repo.resolve())
        mc.write_json_atomic(sf, {"port": 1, "url": "http://127.0.0.1:1/", "repo": str(stale_repo.resolve())})
        res = self.push_json(stale_repo, {**self.initial_lesson, "title": "Recovered Lesson"})
        self.assertEqual(res, {"status": "saved", "running": False})
        self.assertFalse(sf.exists())
        self.assertTrue((self.cache_dir / "lessons.db").is_file())

    def test_missing_vendor_assets_fails_fast(self) -> None:
        empty_vendor = self.tmp / "empty-vendor"
        empty_vendor.mkdir()
        err = io.StringIO()
        with mock.patch.object(WORKSPACE_MOD, "ensure_venv_python"), mock.patch.object(WORKSPACE_MOD, "VENDOR_DIR", empty_vendor), redirect_stderr(err):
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
assert.equal(app.countLines("a"), 1);
assert.equal(app.countLines("a\\n"), 1);
assert.equal(app.countLines("a\\nb\\n"), 2);
assert.equal(app.countLines("a\\n\\n"), 2);

assert.deepEqual(app.normalizeRange([10, 4]), [4, 10]);
assert.deepEqual(app.normalizeRange([7]), [7, 7]);
assert.equal(app.normalizeRange(["bad", "nope"]), null);

const entries = app.computeStepEntries([{{ title: "a" }}, {{ id: "dup" }}, {{ id: "dup" }}, null]);
assert.deepEqual(entries.map(e => e.key), ["0", "dup", "dup-2", "3"]);

assert.equal(app.detectLang("src/app.py", hljs), "py");
assert.equal(app.detectLang("Dockerfile", hljs), "dockerfile");
assert.equal(app.detectLang("foo.tsx", hljs), "tsx");
assert.equal(app.detectLang("unknown.zzz", hljs), "plaintext");

assert.deepEqual(app.resolveNodeTarget({{ diff: "working" }}, {{ file: "src/a.py" }}), {{
  file: "src/a.py", lines: null, diff: "working", locText: "a.py",
}});
assert.deepEqual(app.resolveNodeTarget({{ diff: "working" }}, {{ file: "src/a.py", lines: [10, 20] }}), {{
  file: "src/a.py", lines: [10, 20], diff: "", locText: "a.py:10-20",
}});
assert.deepEqual(app.resolveNodeTarget({{ diff: "working" }}, {{}}), {{
  file: "", lines: null, diff: "working", locText: "diff:working",
}});
"""
        subprocess.run(["node", "-e", script], check=True, text=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
