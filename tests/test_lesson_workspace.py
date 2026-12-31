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

from localpane.store import read_server_state, server_state_path
from repopin import identify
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
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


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
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test User")
        git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "initial")
        (self.tmp / "outside.txt").write_text("secret outside repo\n", encoding="utf-8")

        self.initial_lesson: dict[str, Any] = {
            "title": "Sample Walkthrough",
            "subtitle": "Inspecting app.py",
            "focusedFiles": [{"path": "src/app.py", "label": "app.py", "role": "Entry point"}],
            "steps": [{"id": "step-1", "title": "Greeting", "file": "src/app.py", "lines": [1, 2]}],
        }

    def _pane_and_client(self, repo: Path):
        pane, _ident = WORKSPACE_MOD.build_pane(repo.resolve(), idle_timeout=0)
        return pane, TestClient(pane, base_url="http://127.0.0.1")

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

    def _kill_pid(self, pid: int | None) -> None:
        if pid is None or pid <= 0:
            return
        try:
            os.kill(pid, 15)
        except OSError:
            pass

    def test_assets_unicode_file_null_byte_and_sandbox_guards(self) -> None:
        (self.repo / "src" / "日本語.py").write_text("# unicode\nprint('ok')\n", encoding="utf-8")
        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))

        pane, client_ctx = self._pane_and_client(self.repo)
        with client_ctx as client:
            self.assertEqual(client.post("/api/state", json=self.initial_lesson).status_code, 200)
            html = client.get("/").text
            self.assertIn("/vendor/diff2html-ui.min.js", html)
            self.assertIn('media="(prefers-color-scheme: light)"', html)
            self.assertIn('class="live-dot disconnected"', html)
            self.assertEqual(client.get("/api/state").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get("/vendor/diff2html.min.css").headers.get("Cache-Control"), "no-store")

            state_payload = client.get("/api/state").json()
            self.assertEqual(state_payload["state"]["title"], "Sample Walkthrough")

            self.assertEqual(client.get(f"/api/file?path={quote('src/日本語.py')}").text, "# unicode\nprint('ok')\n")
            for bad_path in ("../outside.txt", ".git/HEAD", "src", "", "foo\x00bar"):
                self.assertEqual(client.get(f"/api/file?path={quote(bad_path)}").status_code, 403)
            self.assertEqual(client.get(f"/api/file?path={quote('does-not-exist.py')}").status_code, 404)
            self.assertEqual(client.get(f"/api/file?path={quote('src/bin.dat')}").status_code, 415)
            self.assertEqual(client.get(f"/api/file?path={quote('src/big.txt')}").status_code, 413)

    def test_diff_unborn_unicode_staged_working_end_of_options_and_history_migration(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")

        # Save a pre-commit lesson under path:<id>.
        pane0, ctx0 = self._pane_and_client(git_repo)
        with ctx0 as c0:
            self.assertEqual(
                c0.post("/api/state", json={**self.initial_lesson, "title": "Before Commit 1"}).status_code,
                200,
            )

        (git_repo / "app.py").write_text("v0-staged\n", encoding="utf-8")
        (git_repo / "日本語.py").write_text("unicode\n", encoding="utf-8")
        git(git_repo, "add", "-A")
        (git_repo / "app.py").write_text("v0-working\n", encoding="utf-8")

        _pane_u, ctx_u = self._pane_and_client(git_repo)
        with ctx_u as client:
            working_diff = client.get("/api/diff?spec=working").text
            self.assertIn("+v0-working", working_diff)
            self.assertIn("日本語.py", working_diff)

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

        # After commit 1, lesson history migrates automatically from path:<id> to git:<root12>.
        _pane_after, ctx_after = self._pane_and_client(git_repo)
        with ctx_after as client_after:
            self.assertEqual(client_after.get("/api/state").json()["state"]["title"], "Before Commit 1")

    def test_worktrees_share_lesson_history_with_isolated_live_files(self) -> None:
        wt = self.tmp / "other-worktree"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/other", str(wt))
        (self.repo / "code.txt").write_text("main version\n", encoding="utf-8")
        (wt / "code.txt").write_text("worktree version\n", encoding="utf-8")

        p1, ctx1 = self._pane_and_client(self.repo)
        _p2, ctx2 = self._pane_and_client(wt)
        with ctx1 as c1, ctx2 as c2:
            self.assertEqual(
                c1.post("/api/state", json={**self.initial_lesson, "title": "Shared"}).status_code,
                200,
            )
            self.assertEqual(c2.get("/api/state").json()["state"]["title"], "Shared")
            self.assertEqual(c1.get("/api/file?path=code.txt").text, "main version\n")
            self.assertEqual(c2.get("/api/file?path=code.txt").text, "worktree version\n")

    def test_push_autostarts_detached_server_and_live_sse_updates(self) -> None:
        env = {**os.environ, "MENTOR_CACHE_DIR": str(self.cache_dir)}
        first_push = json.loads(
            subprocess.run(
                [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(self.repo)],
                input=json.dumps({**self.initial_lesson, "title": "Auto Started"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        self.assertEqual((first_push["status"], first_push["running"], first_push["reused"]), ("pushed", True, False))
        base_url, port = first_push["url"], first_push["port"]
        ident = identify(self.repo.resolve(), allow_non_git=True)
        assert ident is not None
        sf = server_state_path(self.cache_dir, WORKSPACE_MOD.instance_key(self.repo.resolve(), ident))
        info = read_server_state(sf)
        assert info is not None
        self.addCleanup(lambda: self._kill_pid(info.pid))

        with urlopen(f"{base_url}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"]["title"], "Auto Started")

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

        second_push = json.loads(
            subprocess.run(
                [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(self.repo)],
                input=json.dumps({**self.initial_lesson, "title": "Live Lesson"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        self.assertEqual((second_push["status"], second_push["running"], second_push["reused"], second_push["port"]), ("pushed", True, True, port))
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(received["event"], "state")
        self.assertEqual(json.loads(received["data"])["state"]["title"], "Live Lesson")

    def test_live_pre_commit_server_migrates_cleanly_on_commit_one(self) -> None:
        git_repo = self.tmp / "commit1-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")
        env = {**os.environ, "MENTOR_CACHE_DIR": str(self.cache_dir)}

        pre_push = json.loads(
            subprocess.run(
                [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(git_repo)],
                input=json.dumps({**self.initial_lesson, "title": "Before Commit"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        ident_pre = identify(git_repo.resolve(), allow_non_git=True)
        assert ident_pre is not None
        pre_info = read_server_state(server_state_path(self.cache_dir, WORKSPACE_MOD.instance_key(git_repo.resolve(), ident_pre)))
        assert pre_info is not None
        self.addCleanup(lambda: self._kill_pid(pre_info.pid))

        (git_repo / "README.md").write_text("# First\n", encoding="utf-8")
        git(git_repo, "add", "-A")
        git(git_repo, "commit", "-q", "-m", "first commit")

        post_push = json.loads(
            subprocess.run(
                [sys.executable, str(WORKSPACE_PY), "push", "--repo", str(git_repo)],
                input=json.dumps({**self.initial_lesson, "title": "After Commit"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        ident_post = identify(git_repo.resolve(), allow_non_git=True)
        assert ident_post is not None
        post_info = read_server_state(server_state_path(self.cache_dir, WORKSPACE_MOD.instance_key(git_repo.resolve(), ident_post)))
        assert post_info is not None
        self.addCleanup(lambda: self._kill_pid(post_info.pid))
        self.assertEqual(post_push["reused"], False)
        self.assertNotEqual(post_push["port"], pre_push["port"])

        with urlopen(f"{post_push['url']}api/state", timeout=3) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        self.assertEqual([h["title"] for h in payload["history"]], ["After Commit", "Before Commit"])

    def test_push_stays_stdlib_only_and_corrupt_manifest_fails_cleanly(self) -> None:
        script = (
            "import importlib.util, io, json, sys; "
            "from contextlib import redirect_stdout; "
            f"spec = importlib.util.spec_from_file_location('lw', {str(WORKSPACE_PY)!r}); "
            "mod = importlib.util.module_from_spec(spec); "
            "spec.loader.exec_module(mod); "
            "bad = [m for m in ('starlette', 'uvicorn', 'sse_starlette') if m in sys.modules]; "
            "assert not bad, f'unexpected heavy imports: {bad}'"
        )
        subprocess.run([sys.executable, "-c", script], check=True, text=True, capture_output=True)

        bad_manifest = self.tmp / "bad-manifest.json"
        bad_manifest.write_text("{not-json", encoding="utf-8")
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_MANIFEST", bad_manifest):
            err_push = io.StringIO()
            with redirect_stderr(err_push):
                rc_push = WORKSPACE_MOD.cmd_push(self.repo, None)
            self.assertEqual(rc_push, 1)
            self.assertIn("Error:", err_push.getvalue())

            err_serve = io.StringIO()
            with redirect_stderr(err_serve):
                rc_serve = WORKSPACE_MOD.cmd_serve(self.repo)
            self.assertEqual(rc_serve, 1)
            self.assertIn("Error:", err_serve.getvalue())

    def test_foreground_serve_sigterm_missing_vendor_and_validation(self) -> None:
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
        self.assertEqual(info["reused"], False)
        self._stop_server(proc)

        empty_vendor = self.tmp / "empty-vendor"
        empty_vendor.mkdir()
        err = io.StringIO()
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_DIR", empty_vendor), redirect_stderr(err):
            rc = WORKSPACE_MOD.cmd_serve(self.repo, port=0, open_browser=False, idle_timeout=10.0)
        self.assertEqual(rc, 1)
        self.assertIn("missing vendor asset", err.getvalue())

        for bad in ([], {"title": 123}, {"steps": ["nope"]}, {"focusedFiles": ["src/app.py"]}):
            with self.assertRaises(ValueError):
                WORKSPACE_MOD.validate_lesson(bad)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_frontend_pure_helpers_with_node(self) -> None:
        script = f"""
const assert = require("node:assert/strict");
const app = require({json.dumps(str(APP_JS))});
const d2h = require({json.dumps(str(D2H_JS))});
const hljs = new d2h.Diff2HtmlUI({{}}, "", {{}}).hljs;

assert.equal(app.normPath("././src/app.py"), "src/app.py");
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
