"""Unit and CLI tests for repopin."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from repopin import (
    GitError,
    RepoPinError,
    identify,
)


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


class RepoPinTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def make_repo(self, name: str = "demo", parent: Path | None = None) -> tuple[Path, str]:
        repo = (parent or self.tmp) / name
        (repo / "src").mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")
        (repo / "src" / "a.txt").write_text("v1\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial commit")
        return repo, git(repo, "rev-parse", "HEAD")

    def test_worktree_subdir_rename_and_remote_changes_preserve_identity(self) -> None:
        repo, c1 = self.make_repo("Alpha")
        expected_id = f"git:{c1[:12]}"

        ident = identify(repo / "src")
        assert ident is not None
        self.assertEqual((ident.stable_id, ident.is_git, ident.root_short, ident.name), (expected_id, True, c1[:12], "Alpha"))

        wt = self.tmp / "some-worktree"
        git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
        wt_ident = identify(wt)
        assert wt_ident is not None
        self.assertEqual((wt_ident.stable_id, wt_ident.name, wt_ident.toplevel), (expected_id, "Alpha", wt.resolve()))

        git(repo, "remote", "add", "origin", "https://example.com/org/repo.git")
        git(repo, "remote", "set-url", "origin", "git@example.com:org/repo.git")
        renamed = self.tmp / "Beta"
        repo.rename(renamed)

        after = identify(renamed)
        assert after is not None
        self.assertEqual((after.stable_id, after.root_short, after.name), (expected_id, c1[:12], "Beta"))

    def test_multi_root_unrelated_history_merge_preserves_stable_id(self) -> None:
        repo, c1 = self.make_repo("MultiRoot")
        expected_id = f"git:{c1[:12]}"
        attempt = 0
        while True:
            branch = f"orphan-{attempt}"
            attempt += 1
            git(repo, "checkout", "-q", "--orphan", branch)
            git(repo, "rm", "-rfq", ".")
            (repo / "o.txt").write_text(f"orphan {attempt}\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", f"orphan {attempt}")
            orphan_sha = git(repo, "rev-parse", "HEAD")
            git(repo, "checkout", "-q", "main")
            if orphan_sha < c1:
                git(repo, "merge", "-q", "--allow-unrelated-histories", "--no-edit", branch)
                break

        after = identify(repo)
        assert after is not None
        self.assertEqual(after.stable_id, expected_id)

    def test_plain_dir_to_git_init_to_commit_and_sibling_isolation(self) -> None:
        dir_a = self.tmp / "a"
        dir_b = self.tmp / "b"
        project = dir_a / "app"
        project.mkdir(parents=True)

        pre = identify(project, allow_non_git=True)
        assert pre is not None
        self.assertFalse(pre.is_git)
        self.assertEqual(pre.root_short, "")
        self.assertEqual(pre.stable_id, f"path:{pre.path_id}")
        self.assertIsNone(identify(project, allow_non_git=False))

        git(project, "init", "-q", "-b", "main")
        git(project, "config", "user.name", "Test User")
        git(project, "config", "user.email", "test@example.com")
        unborn = identify(project)
        assert unborn is not None
        self.assertTrue(unborn.is_git)
        self.assertEqual((unborn.stable_id, unborn.path_id, unborn.root_short), (pre.stable_id, pre.path_id, ""))

        sibling, sib_c1 = self.make_repo("app", parent=dir_b)
        sib = identify(sibling)
        assert sib is not None
        self.assertNotEqual(sib.path_id, pre.path_id)
        self.assertEqual(sib.stable_id, f"git:{sib_c1[:12]}")

        (project / "README.md").write_text("# App A\n", encoding="utf-8")
        git(project, "add", "-A")
        git(project, "commit", "-q", "-m", "first commit")
        c1 = git(project, "rev-parse", "HEAD")

        committed = identify(project)
        assert committed is not None
        self.assertEqual((committed.stable_id, committed.root_short, committed.root_sha), (f"git:{c1[:12]}", c1[:12], c1))

    def test_errors_missing_paths_and_missing_git(self) -> None:
        repo, _ = self.make_repo()
        file_in_repo = repo / "src" / "a.txt"
        missing_path = self.tmp / "does-not-exist"

        with self.assertRaises(RepoPinError):
            identify(missing_path, allow_non_git=True)
        with self.assertRaises(RepoPinError):
            identify(file_in_repo, allow_non_git=True)

        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired(["git"], 5)):
            with mock.patch("repopin.core.subprocess.run", side_effect=exc):
                with self.assertRaises(GitError):
                    identify(repo)
                with self.assertRaises(GitError):
                    identify(repo, allow_non_git=True)

    def test_tilde_paths(self) -> None:
        _repo, c1 = self.make_repo("TildeRepo")
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp)}):
            ident = identify("~/TildeRepo")
            assert ident is not None
            self.assertEqual(ident.stable_id, f"git:{c1[:12]}")

    def test_cli_json_output(self) -> None:
        repo, c1 = self.make_repo("CliRepo")
        out = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "--repo", str(repo)],
                text=True,
            )
        )
        self.assertEqual(
            (out["stable_id"], out["root_short"], out["name"], out["toplevel"], out["is_git"]),
            (f"git:{c1[:12]}", c1[:12], "CliRepo", str(repo.resolve()), True),
        )
        self.assertNotIn("path_key", out)

        plain = self.tmp / "plain"
        plain.mkdir()
        err = subprocess.run(
            [sys.executable, "-m", "repopin.cli", "--repo", str(plain)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(err.returncode, 1)
        self.assertIn("not inside a Git repository", err.stderr)

        non_git = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "--repo", str(plain), "--allow-non-git"],
                text=True,
            )
        )
        self.assertEqual((non_git["is_git"], non_git["root_short"], non_git["toplevel"]), (False, "", None))
        self.assertTrue(non_git["stable_id"].startswith("path:"))
        self.assertNotIn("path_key", non_git)


if __name__ == "__main__":
    unittest.main()
