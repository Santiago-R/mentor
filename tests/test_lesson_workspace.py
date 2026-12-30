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
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(WORKSPACE_PY),
                "--repo",
                str(self.repo),
                "--lesson-file",
                str(self.lesson_file),
                "--port",
                "0",
            ],
            env={**os.environ, "MENTOR_HOME": str(self.mentor_home)},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(self._stop_server)

        assert self.proc.stdout is not None
        port_line = self.proc.stdout.readline().strip()
        url_line = self.proc.stdout.readline().strip()
        self.assertTrue(port_line.startswith("LESSON_WORKSPACE_PORT="), f"unexpected stdout: {port_line!r}")
        self.port = int(port_line.split("=", 1)[1])
        self.assertEqual(url_line, f"LESSON_WORKSPACE_URL=http://127.0.0.1:{self.port}/")
        self.base_url = f"http://127.0.0.1:{self.port}"

    def _stop_server(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        if self.proc.stderr is not None:
            self.proc.stderr.close()

    def get_json(self, path: str) -> dict:
        with urlopen(f"{self.base_url}{path}", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_index_lesson_and_file_endpoints(self) -> None:
        with urlopen(f"{self.base_url}/", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("<title>Lesson</title>", html)
            self.assertIn("/style.css", html)
            self.assertIn("/user.css", html)
            self.assertIn("highlight.min.js", html)
            self.assertIn("/app.js", html)

        with urlopen(f"{self.base_url}/style.css", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/css", resp.headers.get("Content-Type", ""))
            self.assertIn("--accent", resp.read().decode("utf-8"))

        with urlopen(f"{self.base_url}/user.css", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/css", resp.headers.get("Content-Type", ""))
            self.assertEqual(resp.read().decode("utf-8"), "")

        (self.mentor_home / "lesson.css").write_text(":root { --radius: 2px; }\n", encoding="utf-8")
        with urlopen(f"{self.base_url}/user.css", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("--radius: 2px;", resp.read().decode("utf-8"))

        with urlopen(f"{self.base_url}/app.js", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("javascript", resp.headers.get("Content-Type", ""))
            self.assertIn("/api/lesson", resp.read().decode("utf-8"))

        lesson_payload = self.get_json("/api/lesson")
        self.assertEqual(lesson_payload["repoName"], "sample-repo")
        self.assertEqual(lesson_payload["lesson"]["title"], "Sample Walkthrough")
        self.assertEqual(lesson_payload["allFiles"], ["README.md", "src/app.py"])

        file_payload = self.get_json(f"/api/file?path={quote('src/app.py')}")
        self.assertEqual(file_payload["path"], "src/app.py")
        self.assertEqual(file_payload["lines"], ["def greet(name):", "    return f'hi {name}'"])

    def test_read_only_sandbox_rejects_traversal_git_and_non_files(self) -> None:
        for bad_path in ("../outside.txt", ".git/HEAD", "src", "does-not-exist.py", ""):
            with self.subTest(bad_path=bad_path):
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"{self.base_url}/api/file?path={quote(bad_path)}", timeout=3)
                self.assertEqual(ctx.exception.code, 403)

    def test_lesson_file_update_refreshes_api_and_emits_sse(self) -> None:
        received: dict[str, str] = {}
        connected = threading.Event()
        done = threading.Event()

        def consume_sse() -> None:
            event_name = ""
            with urlopen(f"{self.base_url}/events", timeout=5) as resp:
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

        updated_lesson = {**self.initial_lesson, "title": "Updated Walkthrough"}
        time.sleep(0.05)
        self.lesson_file.write_text(json.dumps(updated_lesson), encoding="utf-8")

        self.assertTrue(done.wait(timeout=3), "SSE lesson event was not received")
        self.assertEqual(received.get("event"), "lesson")
        self.assertEqual(json.loads(received["data"])["title"], "Updated Walkthrough")

        lesson_payload = self.get_json("/api/lesson")
        self.assertEqual(lesson_payload["lesson"]["title"], "Updated Walkthrough")

    def test_git_ls_files_respects_gitignore(self) -> None:
        git_repo = self.tmp / "git-repo"
        git_repo.mkdir()
        subprocess.run(["git", "-C", str(git_repo), "init", "-q"], check=True)
        (git_repo / ".gitignore").write_text("dist/\n*.log\n", encoding="utf-8")
        (git_repo / "dist").mkdir()
        (git_repo / "dist" / "bundle.js").write_text("ignored\n", encoding="utf-8")
        (git_repo / "debug.log").write_text("ignored\n", encoding="utf-8")
        (git_repo / "main.py").write_text("print('ok')\n", encoding="utf-8")

        import runpy
        list_repo_files = runpy.run_path(str(WORKSPACE_PY))["list_repo_files"]
        self.assertEqual(list_repo_files(git_repo), [".gitignore", "main.py"])


if __name__ == "__main__":
    unittest.main()
