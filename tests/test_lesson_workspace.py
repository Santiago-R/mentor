#!/usr/bin/env python3
"""Integration tests for lesson-workspace.py and frontend helpers."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import quote
from urllib.request import urlopen

from localpane import pane_id_for_key, pane_path
from localpane.store import read_server_state, server_state_path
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
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    ).stdout.strip()


class MentorWorkspaceTestCase(unittest.TestCase):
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
        checkout_root, store_key, migrate_from = WORKSPACE_MOD.resolve_checkout(repo.resolve())
        pane = WORKSPACE_MOD.build_pane(idle_timeout=0, cache_dir=str(self.cache_dir))
        inst = pane.register(
            str(checkout_root),
            store_key=store_key,
            meta={"repo_root": str(checkout_root)},
            migrate_from=migrate_from,
        )
        return pane, TestClient(pane, base_url="http://127.0.0.1"), pane_path(inst.pane_id)

    def _run_ws(
        self,
        *args: str,
        env: dict[str, str],
        stdin: str | None = None,
        check: bool = True,
        timeout: float = 10.0,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(WORKSPACE_PY), *args],
            input=stdin,
            env=env,
            text=True,
            capture_output=True,
            check=check,
            timeout=timeout,
        )

    def _open_sse(self, url: str) -> tuple[threading.Event, threading.Event, list[dict[str, str]]]:
        connected = threading.Event()
        got = threading.Event()
        events: list[dict[str, str]] = []

        def reader() -> None:
            cur_event = ""
            try:
                with urlopen(url, timeout=5) as resp:
                    for raw in resp:
                        ln = raw.decode("utf-8").rstrip("\r\n")
                        if ln == ": connected":
                            connected.set()
                        elif ln.startswith("event: "):
                            cur_event = ln[7:]
                        elif ln.startswith("data: "):
                            events.append({"event": cur_event, "data": ln[6:]})
                            got.set()
            except OSError:
                return

        threading.Thread(target=reader, daemon=True).start()
        return connected, got, events

    def _kill_pid(self, pid: int | None) -> None:
        if pid is None or pid <= 0:
            return
        try:
            os.kill(pid, 15)
        except OSError:
            pass

    def test_file_sandbox_and_assets(self) -> None:
        (self.repo / "src" / "日本語.py").write_text("# unicode\nprint('ok')\n", encoding="utf-8")
        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))

        _pane, client_ctx, pp = self._pane_and_client(self.repo)
        with client_ctx as client:
            for missing in ("/", "/index.html", "/p/unknown/", "/p/unknown/api/file?path=README.md"):
                self.assertEqual(client.get(missing).status_code, 404)
            self.assertEqual(client.post(f"{pp}api/state", json=self.initial_lesson).status_code, 200)
            html = client.get(pp).text
            self.assertIn('src="vendor/diff2html-ui.min.js"', html)
            self.assertIn('media="(prefers-color-scheme: light)"', html)
            self.assertIn('class="live-dot disconnected"', html)
            self.assertEqual(client.get(pp.rstrip("/"), follow_redirects=False).status_code, 307)
            self.assertEqual(client.get(f"{pp}api/state").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get(f"{pp}vendor/diff2html.min.css").headers.get("Cache-Control"), "no-store")
            self.assertEqual(client.get(f"{pp}api/state").json()["state"]["title"], "Sample Walkthrough")

            self.assertEqual(client.get(f"{pp}api/file?path={quote('src/日本語.py')}").text, "# unicode\nprint('ok')\n")
            for bad_path in ("../outside.txt", ".git/HEAD", "src", "", "foo\x00bar"):
                self.assertEqual(client.get(f"{pp}api/file?path={quote(bad_path)}").status_code, 403)
            self.assertEqual(client.get(f"{pp}api/file?path={quote('does-not-exist.py')}").status_code, 404)
            self.assertEqual(client.get(f"{pp}api/file?path={quote('src/bin.dat')}").status_code, 415)
            self.assertEqual(client.get(f"{pp}api/file?path={quote('src/big.txt')}").status_code, 413)

    def test_diff_and_worktree_isolation(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")

        _p0, ctx0, pp0 = self._pane_and_client(git_repo)
        with ctx0 as c0:
            self.assertEqual(c0.post(f"{pp0}api/state", json={**self.initial_lesson, "title": "Before Commit 1"}).status_code, 200)

        (git_repo / "app.py").write_text("v0-staged\n", encoding="utf-8")
        (git_repo / "日本語.py").write_text("unicode\n", encoding="utf-8")
        git(git_repo, "add", "-A")
        (git_repo / "app.py").write_text("v0-working\n", encoding="utf-8")

        _pu, ctx_u, pp_u = self._pane_and_client(git_repo)
        with ctx_u as client:
            working_diff = client.get(f"{pp_u}api/diff?spec=working").text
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

            self.assertIn("+v4-working", client.get(f"{pp_u}api/diff?spec=working").text)
            self.assertIn("+v3-staged", client.get(f"{pp_u}api/diff?spec=staged").text)
            self.assertIn("-gone soon", client.get(f"{pp_u}api/diff?spec={quote('HEAD~1..HEAD')}&path={quote('old.py')}").text)

            injected = self.tmp / "should-not-exist"
            self.assertEqual(client.get(f"{pp_u}api/diff?spec={quote(f'--output={injected}')}").status_code, 400)
            self.assertFalse(injected.exists())

        _pa, ctx_after, pp_after = self._pane_and_client(git_repo)
        self.assertEqual(pp_after, pp0)
        with ctx_after as client_after:
            self.assertEqual(client_after.get(f"{pp_after}api/state").json()["state"]["title"], "Before Commit 1")

        wt = self.tmp / "other-worktree"
        git(self.repo, "worktree", "add", "-q", "-b", "feat/other", str(wt))
        (self.repo / "code.txt").write_text("main version\n", encoding="utf-8")
        (wt / "code.txt").write_text("worktree version\n", encoding="utf-8")

        root_main, store_main, _ = WORKSPACE_MOD.resolve_checkout(self.repo.resolve())
        root_wt, store_wt, _ = WORKSPACE_MOD.resolve_checkout(wt.resolve())
        pane = WORKSPACE_MOD.build_pane(idle_timeout=0, cache_dir=str(self.cache_dir))
        inst_main = pane.register(str(root_main), store_key=store_main, meta={"repo_root": str(root_main)})
        inst_wt = pane.register(str(root_wt), store_key=store_wt, meta={"repo_root": str(root_wt)})
        self.assertNotEqual(inst_main.pane_id, inst_wt.pane_id)

        pm, pw = pane_path(inst_main.pane_id), pane_path(inst_wt.pane_id)
        with TestClient(pane, base_url="http://127.0.0.1") as client:
            self.assertEqual(client.post(f"{pm}api/state", json={**self.initial_lesson, "title": "Shared"}).status_code, 200)
            self.assertEqual(client.get(f"{pw}api/state").json()["state"]["title"], "Shared")
            self.assertEqual(client.get(f"{pm}api/file?path=code.txt").text, "main version\n")
            self.assertEqual(client.get(f"{pw}api/file?path=code.txt").text, "worktree version\n")

    def test_live_hub_multirepo_and_commit_one_migration(self) -> None:
        git_repo = self.tmp / "commit1-repo"
        git_repo.mkdir()
        git(git_repo, "init", "-q", "-b", "main")
        git(git_repo, "config", "user.name", "Test User")
        git(git_repo, "config", "user.email", "test@example.com")
        env = {**os.environ, "LESSON_CACHE_DIR": str(self.cache_dir)}

        pre_push = json.loads(
            self._run_ws(
                "push",
                "--repo",
                str(git_repo),
                "--port",
                "0",
                env=env,
                stdin=json.dumps({**self.initial_lesson, "title": "Before Commit"}),
            ).stdout
        )
        expected_path = pane_path(pane_id_for_key(str(git_repo.resolve())))
        port, url = pre_push["port"], pre_push["url"]
        self.assertEqual(
            (pre_push["status"], pre_push["running"], pre_push["reused"], pre_push["path"], url),
            ("pushed", True, False, expected_path, f"http://127.0.0.1:{port}{expected_path}"),
        )
        hub_info = read_server_state(server_state_path(self.cache_dir))
        assert hub_info is not None
        self.addCleanup(lambda: self._kill_pid(hub_info.pid))

        with urlopen(f"{url}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"]["title"], "Before Commit")

        connected, got, events = self._open_sse(f"{url}events")
        self.assertTrue(connected.wait(timeout=3))

        # Pushing to a second repo reuses the shared hub without leaking onto the first repo's SSE stream.
        repo_b = self.tmp / "repo-b"
        repo_b.mkdir()
        push_b = json.loads(
            self._run_ws(
                "push",
                "--repo",
                str(repo_b),
                "--port",
                "0",
                env=env,
                stdin=json.dumps({**self.initial_lesson, "title": "Other Repo"}),
            ).stdout
        )
        self.assertEqual((push_b["reused"], push_b["port"]), (True, port))
        self.assertNotEqual(push_b["path"], expected_path)
        self.assertFalse(got.wait(timeout=0.25))

        # Commit 1 migrates history from path:<id> to git:<root12> while the hub and SSE stream stay open.
        (git_repo / "README.md").write_text("# First\n", encoding="utf-8")
        git(git_repo, "add", "-A")
        git(git_repo, "commit", "-q", "-m", "first commit")
        post_push = json.loads(
            self._run_ws(
                "push",
                "--repo",
                str(git_repo),
                "--port",
                "0",
                env=env,
                stdin=json.dumps({**self.initial_lesson, "title": "After Commit"}),
            ).stdout
        )
        self.assertEqual(
            (post_push["reused"], post_push["port"], post_push["path"], post_push["url"]),
            (True, port, expected_path, url),
        )
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(events[0]["event"], "state")
        self.assertEqual([h["title"] for h in json.loads(events[0]["data"])["history"]], ["After Commit", "Before Commit"])
        with urlopen(f"{url}api/state", timeout=3) as resp:
            self.assertEqual([h["title"] for h in json.loads(resp.read().decode("utf-8"))["history"]], ["After Commit", "Before Commit"])

    def test_fixed_port_stable_url_and_collision(self) -> None:
        self.assertEqual(WORKSPACE_MOD.DEFAULT_PORT, 26644)
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        fixed_port = probe.getsockname()[1]
        probe.close()

        env = {**os.environ, "LESSON_CACHE_DIR": str(self.cache_dir)}
        expected_url = f"http://127.0.0.1:{fixed_port}{pane_path(pane_id_for_key(str(self.repo.resolve())))}"
        sf = server_state_path(self.cache_dir)

        started1 = json.loads(self._run_ws("serve", "--repo", str(self.repo), "--port", str(fixed_port), "--daemon", env=env).stdout)
        info1 = read_server_state(sf)
        assert info1 is not None
        self.addCleanup(lambda: self._kill_pid(info1.pid))
        self.assertEqual((started1["port"], started1["url"], started1["reused"]), (fixed_port, expected_url, False))

        self._kill_pid(info1.pid)
        deadline = time.monotonic() + 3.0
        while sf.exists() and time.monotonic() < deadline:
            time.sleep(0.05)

        started2 = json.loads(self._run_ws("serve", "--repo", str(self.repo), "--port", str(fixed_port), "--daemon", env=env).stdout)
        info2 = read_server_state(sf)
        assert info2 is not None
        self.addCleanup(lambda: self._kill_pid(info2.pid))
        self.assertEqual((started2["port"], started2["url"], started2["reused"]), (fixed_port, expected_url, False))

        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        self.addCleanup(blocker.close)
        busy = self._run_ws(
            "serve",
            "--repo",
            str(self.repo),
            "--port",
            str(blocker.getsockname()[1]),
            "--daemon",
            env={**os.environ, "LESSON_CACHE_DIR": str(self.tmp / "busy-cache")},
            check=False,
        )
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn("Error:", busy.stderr)

    def test_cli_guards_stdlib_and_validation(self) -> None:
        script = (
            "import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('lw', {str(WORKSPACE_PY)!r}); "
            "mod = importlib.util.module_from_spec(spec); "
            "spec.loader.exec_module(mod); "
            "bad = [m for m in ('starlette', 'uvicorn', 'sse_starlette') if m in sys.modules]; "
            "assert not bad, f'unexpected heavy imports: {bad}'"
        )
        subprocess.run([sys.executable, "-c", script], check=True, text=True, capture_output=True)

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
            WORKSPACE_MOD.main(["serve", "--daemon"])
        self.assertEqual(ctx.exception.code, 2)

        empty_vendor = self.tmp / "empty-vendor"
        empty_vendor.mkdir()
        err = io.StringIO()
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_DIR", empty_vendor), redirect_stderr(err):
            self.assertEqual(WORKSPACE_MOD.cmd_serve(self.repo, port=0, open_browser=False, idle_timeout=10.0), 1)
        self.assertIn("missing vendor asset", err.getvalue())

        bad_manifest = self.tmp / "bad-manifest.json"
        bad_manifest.write_text("{not-json", encoding="utf-8")
        with mock.patch.object(WORKSPACE_MOD, "VENDOR_MANIFEST", bad_manifest):
            for fn in (lambda: WORKSPACE_MOD.cmd_push(self.repo, None), lambda: WORKSPACE_MOD.cmd_serve(self.repo)):
                err_buf = io.StringIO()
                with redirect_stderr(err_buf):
                    self.assertEqual(fn(), 1)
                self.assertIn("Error:", err_buf.getvalue())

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
