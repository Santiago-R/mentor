#!/usr/bin/env python3
"""Unit and CLI tests for skills/mentor/scripts/repo-id.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ID_PY = Path(__file__).resolve().parent.parent / "skills" / "mentor" / "scripts" / "repo-id.py"
_spec = importlib.util.spec_from_file_location("repo_id_test", REPO_ID_PY)
assert _spec and _spec.loader
REPO_ID_MOD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(REPO_ID_MOD)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=True).stdout.strip()


class RepoIdTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _init_repo(self, name: str) -> Path:
        repo = self.tmp / name
        (repo / "src").mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "t@example.com")
        return repo

    def _commit(self, repo: Path, rel: str, content: str, msg: str) -> str:
        (repo / rel).write_text(content, encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", msg)
        return git(repo, "rev-parse", "HEAD")

    def test_identity_stability_across_worktree_rename_remote_and_merge(self) -> None:
        repo = self._init_repo("Alpha")
        c1 = self._commit(repo, "src/a.txt", "v1\n", "c1")
        expected = c1[:12]

        self.assertEqual(REPO_ID_MOD.repo_id(repo / "src"), {"id": expected, "name": "Alpha"})
        wt = self.tmp / "wt"
        git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
        self.assertEqual(REPO_ID_MOD.repo_id(wt), {"id": expected, "name": "Alpha"})

        git(repo, "remote", "add", "origin", "https://example.com/a/b.git")
        git(repo, "remote", "set-url", "origin", "git@example.com:a/b.git")
        renamed = self.tmp / "Beta"
        repo.rename(renamed)
        self.assertEqual(REPO_ID_MOD.repo_id(renamed), {"id": expected, "name": "Beta"})
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.assertEqual(REPO_ID_MOD.repo_id("~/Beta"), {"id": expected, "name": "Beta"})

        attempt = 0
        while True:
            branch = f"orphan-{attempt}"
            attempt += 1
            git(renamed, "checkout", "-q", "--orphan", branch)
            git(renamed, "rm", "-rfq", ".")
            orphan = self._commit(renamed, "o.txt", f"{attempt}\n", branch)
            git(renamed, "checkout", "-q", "main")
            if orphan < c1:
                git(renamed, "merge", "-q", "--allow-unrelated-histories", "--no-edit", branch)
                break
        self.assertEqual(REPO_ID_MOD.repo_id(renamed)["id"], expected)

    def test_plain_unborn_first_commit_and_cli_errors(self) -> None:
        project = self.tmp / "Fresh"
        project.mkdir()
        self.assertEqual(REPO_ID_MOD.repo_id(project), {"id": "", "name": "Fresh"})
        git(project, "init", "-q", "-b", "main")
        git(project, "config", "user.name", "Test")
        git(project, "config", "user.email", "t@example.com")
        self.assertEqual(REPO_ID_MOD.repo_id(project), {"id": "", "name": "Fresh"})

        c1 = self._commit(project, "README.md", "# Hi\n", "c1")
        cli_ok = subprocess.run([sys.executable, str(REPO_ID_PY), str(project)], text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(cli_ok.stdout), {"id": c1[:12], "name": "Fresh"})

        for bad in (self.tmp / "missing", project / "README.md"):
            res = subprocess.run([sys.executable, str(REPO_ID_PY), str(bad)], text=True, capture_output=True, check=False)
            self.assertEqual(res.returncode, 1)
            self.assertIn("Error:", res.stderr)


if __name__ == "__main__":
    unittest.main()
