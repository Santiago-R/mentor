#!/usr/bin/env python3
"""Behavioral unittest suite for lesson-workspace.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_PY = ROOT_DIR / "skills" / "lesson" / "scripts" / "lesson-workspace.py"


class MentorWorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

        self.repo = self.tmp / "sample-repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "__pycache__").mkdir(parents=True)
        (self.repo / "node_modules" / "pkg").mkdir(parents=True)
        (self.repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
        (self.repo / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
        (self.repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.repo / "__pycache__" / "app.pyc").write_bytes(b"bytecode")
        (self.repo / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
        (self.tmp / "outside.txt").write_text("secret outside repo\n", encoding="utf-8")

        self.lesson_file = self.tmp / "lesson.json"
        self.initial_lesson = {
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
        self.lesson_file.write_text(json.dumps(self.initial_lesson), encoding="utf-8")

        self.mentor_home = self.tmp / "mentor-home"
        self.mentor_home.mkdir()
        self.proc, self.port, self.base_url = self._start_server(self.repo)
        self.addCleanup(lambda: self._stop_server(self.proc))

    def _start_server(self, repo: Path) -> tuple[subprocess.Popen[str], int, str]:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(WORKSPACE_PY),
                "--repo",
                str(repo),
                "--lesson-file",
                str(self.lesson_file),
                "--port",
                "0",
            ],
            env={**os.environ, "MENTOR_HOME": str(self.mentor_home), "MENTOR_CACHE_DIR": str(self.tmp / "cache")},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        assert proc.stdout is not None
        port_line = proc.stdout.readline().strip()
        url_line = proc.stdout.readline().strip()
        self.assertTrue(port_line.startswith("LESSON_WORKSPACE_PORT="), f"unexpected stdout: {port_line!r}")
        port = int(port_line.split("=", 1)[1])
        self.assertEqual(url_line, f"LESSON_WORKSPACE_URL=http://127.0.0.1:{port}/")
        return proc, port, f"http://127.0.0.1:{port}"

    def _stop_server(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()

    def get_json(self, path: str, base_url: str | None = None) -> dict:
        with urlopen(f"{base_url or self.base_url}{path}", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_index_assets_lesson_and_pygments_file_endpoints(self) -> None:
        with urlopen(f"{self.base_url}/", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("/pygments.css", html)
            self.assertIn("/vendor/hljs-dark.min.css", html)
            self.assertIn("/vendor/hljs-light.min.css", html)
            self.assertIn("/vendor/diff2html.min.css", html)
            self.assertIn("/vendor/diff2html-ui.min.js", html)
            self.assertIn("/style.css", html)
            self.assertIn("/user.css", html)
            self.assertIn("/app.js", html)
            self.assertNotIn("cdnjs.cloudflare.com", html)

        for asset, content_type in (
            ("/pygments.css", "text/css"),
            ("/style.css", "text/css"),
            ("/vendor/hljs-dark.min.css", "text/css"),
            ("/vendor/hljs-light.min.css", "text/css"),
            ("/vendor/diff2html.min.css", "text/css"),
            ("/vendor/diff2html-ui.min.js", "javascript"),
            ("/app.js", "javascript"),
        ):
            with self.subTest(asset=asset):
                with urlopen(f"{self.base_url}{asset}", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(content_type, resp.headers.get("Content-Type", ""))

        with urlopen(f"{self.base_url}/user.css", timeout=3) as resp:
            self.assertEqual(resp.read().decode("utf-8"), "")
        (self.mentor_home / "lesson.css").write_text(":root { --radius: 2px; }\n", encoding="utf-8")
        with urlopen(f"{self.base_url}/user.css", timeout=3) as resp:
            self.assertIn("--radius: 2px;", resp.read().decode("utf-8"))

        lesson_payload = self.get_json("/api/lesson")
        self.assertEqual(lesson_payload["repoName"], "sample-repo")
        self.assertEqual(lesson_payload["lesson"]["title"], "Sample Walkthrough")
        self.assertEqual(lesson_payload["allFiles"], ["README.md", "src/app.py"])

        file_payload = self.get_json(f"/api/file?path={quote('src/app.py')}")
        self.assertEqual(file_payload["path"], "src/app.py")
        self.assertEqual(len(file_payload["htmlLines"]), 2)
        self.assertIn('<span class="k">def</span>', file_payload["htmlLines"][0])

    def test_read_only_sandbox_and_file_guards(self) -> None:
        for bad_path in ("../outside.txt", ".git/HEAD", "src", ""):
            with self.subTest(bad_path=bad_path):
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"{self.base_url}/api/file?path={quote(bad_path)}", timeout=3)
                self.assertEqual(ctx.exception.code, 403)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/file?path={quote('does-not-exist.py')}", timeout=3)
        self.assertEqual(ctx.exception.code, 404)

        (self.repo / "src" / "bin.dat").write_bytes(b"hello\x00world")
        (self.repo / "src" / "big.txt").write_bytes(b"a" * (512 * 1024 + 1))
        (self.repo / "src" / "ff.txt").write_text("line1\fstill1\nline2\n", encoding="utf-8")

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/file?path={quote('src/bin.dat')}", timeout=3)
        self.assertEqual(ctx.exception.code, 415)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/file?path={quote('src/big.txt')}", timeout=3)
        self.assertEqual(ctx.exception.code, 413)

        ff_payload = self.get_json(f"/api/file?path={quote('src/ff.txt')}")
        self.assertEqual(ff_payload["htmlLines"], ["line1\fstill1", "line2"])

    def test_diff_endpoint_gitignore_and_end_of_options_defense(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        subprocess.run(["git", "-C", str(git_repo), "init", "-q", "-b", "main"], check=True)
        subprocess.run(["git", "-C", str(git_repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(git_repo), "config", "user.email", "test@example.com"], check=True)
        (git_repo / ".gitignore").write_text("dist/\n*.log\n", encoding="utf-8")
        (git_repo / "dist").mkdir()
        (git_repo / "dist" / "bundle.js").write_text("ignored\n", encoding="utf-8")
        (git_repo / "debug.log").write_text("ignored\n", encoding="utf-8")
        (git_repo / "app.py").write_text("v1\n", encoding="utf-8")
        (git_repo / "old.py").write_text("gone soon\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(git_repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(git_repo), "commit", "-q", "-m", "c1"], check=True)

        (git_repo / "app.py").write_text("v2\n", encoding="utf-8")
        (git_repo / "old.py").unlink()
        subprocess.run(["git", "-C", str(git_repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(git_repo), "commit", "-q", "-m", "c2"], check=True)

        (git_repo / "app.py").write_text("v3-staged\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(git_repo), "add", "app.py"], check=True)
        (git_repo / "app.py").write_text("v4-working\n", encoding="utf-8")

        injected_file = self.tmp / "should-not-exist"
        diff_proc, _, base = self._start_server(git_repo)
        self.addCleanup(lambda: self._stop_server(diff_proc))

        self.assertEqual(self.get_json("/api/lesson", base)["allFiles"], [".gitignore", "app.py"])
        self.assertIn("+v4-working", self.get_json("/api/diff?spec=working", base)["raw"])
        self.assertIn("+v3-staged", self.get_json("/api/diff?spec=staged", base)["raw"])
        self.assertIn("-gone soon", self.get_json(f"/api/diff?spec={quote('HEAD~1..HEAD')}&path={quote('old.py')}", base)["raw"])

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{base}/api/diff?spec={quote(f'--output={injected_file}')}", timeout=3)
        self.assertEqual(ctx.exception.code, 400)
        self.assertFalse(injected_file.exists())

    def test_sse_watchfiles_invalid_json_and_atomic_replace(self) -> None:
        received: dict[str, str] = {}
        connected = threading.Event()
        done = threading.Event()

        def consume_sse() -> None:
            event_name = ""
            with urlopen(f"{self.base_url}/events", timeout=6) as resp:
                for raw in resp:
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if line == ": connected":
                        connected.set()
                    elif line.startswith("event: "):
                        event_name = line[len("event: "):]
                    elif line.startswith("data: "):
                        received["event"] = event_name
                        received["data"] = line[len("data: "):]
                        done.set()
                        return

        reader = threading.Thread(target=consume_sse, daemon=True)
        reader.start()
        self.assertTrue(connected.wait(timeout=3), "SSE stream did not connect in time")

        self.lesson_file.write_text("{not valid json", encoding="utf-8")
        time.sleep(0.45)
        self.assertIn("error", self.get_json("/api/lesson"))
        self.assertFalse(done.is_set(), "SSE must not emit on invalid lesson JSON")

        updated_lesson = {**self.initial_lesson, "title": "Atomic Updated Walkthrough"}
        tmp_file = self.tmp / "lesson.json.tmp"
        tmp_file.write_text(json.dumps(updated_lesson), encoding="utf-8")
        os.replace(tmp_file, self.lesson_file)

        self.assertTrue(done.wait(timeout=4), "SSE lesson event was not received")
        self.assertEqual(received.get("event"), "lesson")
        self.assertEqual(json.loads(received["data"])["title"], "Atomic Updated Walkthrough")
        self.assertEqual(self.get_json("/api/lesson")["lesson"]["title"], "Atomic Updated Walkthrough")

    def test_idle_auto_exit(self) -> None:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(WORKSPACE_PY),
                "--repo",
                str(self.repo),
                "--lesson-file",
                str(self.lesson_file),
                "--port",
                "0",
                "--idle-timeout",
                "0.4",
            ],
            env={**os.environ, "MENTOR_HOME": str(self.mentor_home), "MENTOR_CACHE_DIR": str(self.tmp / "cache")},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(lambda: self._stop_server(proc))
        assert proc.stdout is not None
        port_line = proc.stdout.readline().strip()
        self.assertTrue(port_line.startswith("LESSON_WORKSPACE_PORT="), f"unexpected stdout: {port_line!r}")
        self.assertEqual(proc.wait(timeout=4), 0)

    def test_lesson_history_persists_deduplicates_and_recovers(self) -> None:
        first = self.get_json("/api/lesson")
        self.assertEqual(len(first["history"]), 1)
        first_id = first["activeHistoryId"]
        self.assertEqual(first["history"][0]["title"], "Sample Walkthrough")

        second = {**self.initial_lesson, "title": "Second Walkthrough", "subtitle": "v1"}
        self.lesson_file.write_text(json.dumps(second), encoding="utf-8")
        second_payload = self.get_json("/api/lesson")
        self.assertEqual([h["title"] for h in second_payload["history"]], ["Second Walkthrough", "Sample Walkthrough"])

        refined = {**second, "subtitle": "v2"}
        self.lesson_file.write_text(json.dumps(refined), encoding="utf-8")
        refined_payload = self.get_json("/api/lesson")
        self.assertEqual(len(refined_payload["history"]), 2)
        self.assertEqual(refined_payload["lesson"]["subtitle"], "v2")

        recovered = self.get_json(f"/api/lesson?id={quote(first_id)}")
        self.assertEqual(recovered["lesson"]["title"], "Sample Walkthrough")
        self.assertEqual(recovered["activeHistoryId"], first_id)

        restarted_proc, _, restarted_base = self._start_server(self.repo)
        self.addCleanup(lambda: self._stop_server(restarted_proc))
        hist = self.get_json("/api/history", restarted_base)
        self.assertEqual([h["title"] for h in hist["history"]], ["Second Walkthrough", "Sample Walkthrough"])

    def test_optional_lesson_file_serves_latest_cached_lesson(self) -> None:
        self.get_json("/api/lesson")
        proc = subprocess.Popen(
            [sys.executable, str(WORKSPACE_PY), "--repo", str(self.repo), "--port", "0"],
            env={**os.environ, "MENTOR_HOME": str(self.mentor_home), "MENTOR_CACHE_DIR": str(self.tmp / "cache")},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(lambda: self._stop_server(proc))
        assert proc.stdout is not None
        port = int(proc.stdout.readline().strip().split("=", 1)[1])
        proc.stdout.readline()
        base = f"http://127.0.0.1:{port}"

        payload = self.get_json("/api/lesson", base)
        self.assertEqual(payload["lesson"]["title"], "Sample Walkthrough")
        self.assertEqual(len(payload["history"]), 1)
        with urlopen(f"{base}/events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")


if __name__ == "__main__":
    unittest.main()
