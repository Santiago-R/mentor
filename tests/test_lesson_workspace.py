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
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import quote
from urllib.request import urlopen

from localpane import pane_id_for_key, pane_path, stop_server
from starlette.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_PY = ROOT_DIR / "skills" / "lesson" / "scripts" / "lesson-workspace.py"
APP_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "app.js"
D2H_JS = ROOT_DIR / "skills" / "lesson" / "scripts" / "workspace" / "vendor" / "diff2html-ui.min.js"

_spec = importlib.util.spec_from_file_location("lesson_workspace_test", WORKSPACE_PY)
assert _spec and _spec.loader
WORKSPACE_MOD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(WORKSPACE_MOD)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=True).stdout.strip()


class LessonWorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cache_dir = self.tmp / "cache"
        env_patcher = mock.patch.dict(os.environ, {"LESSON_CACHE_DIR": str(self.cache_dir)})
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

        self.repo = self.tmp / "sample-repo"
        (self.repo / "src").mkdir(parents=True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "t@example.com")
        (self.repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "initial")
        (self.tmp / "outside.txt").write_text("secret\n", encoding="utf-8")
        self.lesson: dict[str, Any] = {
            "title": "Sample Walkthrough",
            "focusedFiles": [{"path": "src/app.py", "label": "app.py"}],
            "steps": [{"id": "step-1", "title": "Greeting", "file": "src/app.py", "lines": [1, 2]}],
        }

    def _pane_and_client(self, repo: Path):
        root = WORKSPACE_MOD.resolve_checkout(repo.resolve())
        pane = WORKSPACE_MOD.build_pane(idle_timeout=0, cache_dir=str(self.cache_dir))
        inst = pane.register(str(root), meta={"repo_root": str(root)})
        return pane, TestClient(pane, base_url="http://127.0.0.1"), pane_path(inst.pane_id)

    def _run_ws(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "LESSON_CACHE_DIR": str(self.cache_dir)}
        return subprocess.run([sys.executable, str(WORKSPACE_PY), *args], input=stdin, env=env, text=True, capture_output=True, check=True, timeout=10)

    def test_file_sandbox_and_assets(self) -> None:
        (self.repo / "src" / "日本語.py").write_text("# unicode\nprint('ok')\n", encoding="utf-8")
        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))

        _pane, ctx, pp = self._pane_and_client(self.repo)
        with ctx as client:
            self.assertEqual(client.post(f"{pp}api/state", json=self.lesson).status_code, 200)
            html = client.get(pp).text
            self.assertIn('src="vendor/diff2html-ui.min.js"', html)
            self.assertIn('media="(prefers-color-scheme: light)"', html)
            self.assertEqual(client.get(f"{pp}api/file?path={quote('src/日本語.py')}").text, "# unicode\nprint('ok')\n")
            for bad in ("../outside.txt", ".git/HEAD", "src", "", "foo\x00bar"):
                self.assertEqual(client.get(f"{pp}api/file?path={quote(bad)}").status_code, 403)
            self.assertEqual(client.get(f"{pp}api/file?path=missing.py").status_code, 404)
            self.assertEqual(client.get(f"{pp}api/file?path=src/bin.dat").status_code, 415)
            self.assertEqual(client.get(f"{pp}api/file?path=src/big.txt").status_code, 413)

    def test_diff_and_worktree_isolation(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test")
        git(git_repo, "config", "user.email", "t@example.com")

        _p0, ctx0, pp0 = self._pane_and_client(git_repo)
        with ctx0 as client:
            self.assertEqual(client.post(f"{pp0}api/state", json={**self.lesson, "title": "Before Commit 1"}).status_code, 200)
            (git_repo / "app.py").write_text("v0-staged\n", encoding="utf-8")
            (git_repo / "日本語.py").write_text("unicode\n", encoding="utf-8")
            git(git_repo, "add", "-A")
            (git_repo / "app.py").write_text("v0-working\n", encoding="utf-8")
            unborn_diff = client.get(f"{pp0}api/diff?spec=working").text
            self.assertIn("+v0-working", unborn_diff)
            self.assertIn("日本語.py", unborn_diff)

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

            self.assertIn("+v4-working", client.get(f"{pp0}api/diff?spec=working").text)
            self.assertIn("+v3-staged", client.get(f"{pp0}api/diff?spec=staged").text)
            self.assertIn("-gone soon", client.get(f"{pp0}api/diff?spec={quote('HEAD~1..HEAD')}&path=old.py").text)
            injected = self.tmp / "should-not-exist"
            self.assertEqual(client.get(f"{pp0}api/diff?spec={quote(f'--output={injected}')}").status_code, 400)
            self.assertFalse(injected.exists())
            self.assertEqual(client.get(f"{pp0}api/state").json()["state"]["title"], "Before Commit 1")

        wt = self.tmp / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/other", str(wt))
        (self.repo / "code.txt").write_text("main\n", encoding="utf-8")
        (wt / "code.txt").write_text("wt\n", encoding="utf-8")
        rm, rw = WORKSPACE_MOD.resolve_checkout(self.repo), WORKSPACE_MOD.resolve_checkout(wt)
        pane = WORKSPACE_MOD.build_pane(idle_timeout=0, cache_dir=str(self.cache_dir))
        pm = pane_path(pane.register(str(rm), meta={"repo_root": str(rm)}).pane_id)
        pw = pane_path(pane.register(str(rw), meta={"repo_root": str(rw)}).pane_id)
        self.assertNotEqual(pm, pw)
        with TestClient(pane, base_url="http://127.0.0.1") as client:
            self.assertEqual(client.post(f"{pm}api/state", json={**self.lesson, "title": "Main Only"}).status_code, 200)
            self.assertEqual(client.get(f"{pw}api/state").json()["state"], {})
            self.assertEqual(client.get(f"{pm}api/file?path=code.txt").text, "main\n")
            self.assertEqual(client.get(f"{pw}api/file?path=code.txt").text, "wt\n")

    def test_cli_push_serve_and_validation(self) -> None:
        self.assertEqual(WORKSPACE_MOD.DEFAULT_PORT, 26644)
        self.addCleanup(stop_server, "lesson", cache_dir=str(self.cache_dir))

        git_repo = self.tmp / "commit1-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test")
        git(git_repo, "config", "user.email", "t@example.com")

        p1 = json.loads(self._run_ws("push", "--repo", str(git_repo), "--port", "0", stdin=json.dumps({**self.lesson, "title": "Before"})).stdout)
        expected_path = pane_path(pane_id_for_key(str(git_repo.resolve())))
        self.assertEqual((p1["status"], p1["running"], p1["reused"], p1["path"]), ("pushed", True, False, expected_path))

        (git_repo / "README.md").write_text("# First\n", encoding="utf-8")
        git(git_repo, "add", "-A")
        git(git_repo, "commit", "-q", "-m", "first")
        p2 = json.loads(self._run_ws("push", "--repo", str(git_repo), "--port", "0", stdin=json.dumps({**self.lesson, "title": "After"})).stdout)
        self.assertEqual((p2["reused"], p2["port"], p2["url"]), (True, p1["port"], p1["url"]))
        with urlopen(f"{p1['url']}api/state", timeout=3) as resp:
            self.assertEqual([h["title"] for h in json.loads(resp.read().decode("utf-8"))["history"]], ["After", "Before"])

        self.assertTrue(stop_server("lesson", cache_dir=str(self.cache_dir)))
        s1 = json.loads(self._run_ws("serve", "--repo", str(self.repo), "--port", "0", "--daemon").stdout)
        self.assertFalse(s1["reused"])
        self.assertTrue(stop_server("lesson", cache_dir=str(self.cache_dir)))

        empty_vendor = self.tmp / "empty-vendor"
        empty_vendor.mkdir()
        err = io.StringIO()
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_DIR", empty_vendor), redirect_stderr(err):
            self.assertEqual(WORKSPACE_MOD.cmd_serve(self.repo, port=0), 1)
        self.assertIn("missing vendor asset", err.getvalue())

        bad_manifest = self.tmp / "bad-manifest.json"
        bad_manifest.write_text("{not-json", encoding="utf-8")
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_MANIFEST", bad_manifest), redirect_stderr(io.StringIO()):
            self.assertEqual(WORKSPACE_MOD.cmd_push(self.repo, None), 1)
            self.assertEqual(WORKSPACE_MOD.cmd_serve(self.repo), 1)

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
assert.deepEqual(app.resolveNodeTarget({{ diff: "working" }}, {{ file: "src/a.py" }}), {{ file: "src/a.py", lines: null, diff: "working", locText: "a.py" }});
"""
        subprocess.run(["node", "-e", script], check=True, text=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
