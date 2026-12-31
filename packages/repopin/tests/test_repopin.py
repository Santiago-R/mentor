"""Unit and CLI tests for repopin."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from repopin import (
    CheckpointStore,
    NotAGitRepoError,
    StateFileError,
    identify,
    run_git,
)


def git(repo: Path, *args: str) -> str:
    return run_git(list(args), repo, check=True).stdout.strip()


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

    def test_worktree_rename_and_remote_changes_preserve_identity(self) -> None:
        repo, c1 = self.make_repo("Alpha")
        expected_key = f"Alpha--{c1[:8]}"
        expected_id = f"git:{c1[:8]}"

        ident = identify(repo / "src")
        assert ident is not None
        self.assertEqual((ident.key, ident.stable_id, ident.is_git), (expected_key, expected_id, True))

        wt = self.tmp / "some-worktree"
        git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
        wt_ident = identify(wt)
        assert wt_ident is not None
        self.assertEqual((wt_ident.key, wt_ident.name), (expected_key, "Alpha"))

        state_file = self.tmp / "state.json"
        store = CheckpointStore(state_file)
        store.record(repo)

        git(repo, "remote", "add", "origin", "https://example.com/org/repo.git")
        git(repo, "remote", "set-url", "origin", "git@example.com:org/repo.git")
        renamed = self.tmp / "Beta"
        repo.rename(renamed)

        st = store.status(renamed)
        self.assertEqual((st.repo_key, st.saved_head, st.drift.status), (expected_key, c1, "none"))

    def test_plain_dir_to_git_init_to_commit_graduation_and_no_hijack(self) -> None:
        dir_a = self.tmp / "a"
        dir_b = self.tmp / "b"
        project = dir_a / "app"
        project.mkdir(parents=True)

        state_file = self.tmp / "state.json"
        art_dir = self.tmp / "notes"
        store = CheckpointStore(state_file, artifacts_dir=art_dir, allow_non_git=True)

        # Pre-git directory identity matches unborn git init identity for the same path.
        pre = identify(project, allow_non_git=True)
        assert pre is not None
        self.assertFalse(pre.is_git)
        self.assertIsNone(identify(project, allow_non_git=False))

        st_pre = store.status(project)
        assert st_pre.artifact_path is not None
        st_pre.artifact_path.parent.mkdir(parents=True, exist_ok=True)
        st_pre.artifact_path.write_text("# App A notes\n", encoding="utf-8")
        store.record(project, require_artifact=True)

        git(project, "init", "-q", "-b", "main")
        git(project, "config", "user.name", "Test User")
        git(project, "config", "user.email", "test@example.com")
        unborn = identify(project)
        assert unborn is not None
        self.assertEqual(unborn.stable_id, pre.stable_id)
        self.assertEqual(unborn.key, pre.key)

        # Unrelated committed repo with same folder name must NOT hijack init notes.
        sibling, sib_c1 = self.make_repo("app", parent=dir_b)
        sib_st = store.status(sibling)
        self.assertEqual(sib_st.repo_key, f"app--{sib_c1[:8]}")
        self.assertFalse(sib_st.has_artifact)
        self.assertTrue(st_pre.artifact_path.is_file())

        # First commit graduates notes and state entry.
        (project / "README.md").write_text("# App A\n", encoding="utf-8")
        git(project, "add", "-A")
        git(project, "commit", "-q", "-m", "first commit")
        c1 = git(project, "rev-parse", "HEAD")

        st1 = store.status(project)
        self.assertEqual((st1.repo_key, st1.has_artifact, st1.drift.status), (pre.key, True, "changed"))
        rec = store.record(project, require_artifact=True)
        expected = f"app--{c1[:8]}"
        self.assertEqual((rec.repo_key, rec.migrated_from, rec.saved_head), (expected, pre.key, c1))
        self.assertFalse(st_pre.artifact_path.exists())
        assert rec.artifact_path is not None
        self.assertTrue(rec.artifact_path.is_file())
        self.assertEqual(store.read_state(), {expected: c1})

    def test_diverged_drift_and_ledger_only_store(self) -> None:
        repo, c1 = self.make_repo()
        (repo / "src" / "a.txt").write_text("old branch\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "dropped commit")

        store = CheckpointStore(self.tmp / "ledger.json")
        store.record(repo)

        git(repo, "reset", "-q", "--hard", c1)
        (repo / "src" / "a.txt").write_text("new branch\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "replacement commit")

        st = store.status(repo)
        self.assertEqual(st.drift.status, "changed")
        self.assertTrue(any(ln.startswith("<") and "dropped commit" in ln for ln in st.drift.commits))
        self.assertTrue(any(ln.startswith(">") and "replacement commit" in ln for ln in st.drift.commits))
        self.assertTrue(st.drift.diff_stat.startswith(" src/a.txt"))

    def test_corrupt_state_non_git_and_missing_git_binary(self) -> None:
        repo, _ = self.make_repo()
        non_git = self.tmp / "plain"
        non_git.mkdir()
        store = CheckpointStore(self.tmp / "state.json")
        with self.assertRaises(NotAGitRepoError):
            store.status(non_git)

        store.state_file.write_text('{"bad": {"head": "abc"}}\n', encoding="utf-8")
        with self.assertRaises(StateFileError):
            store.read_state()
        with self.assertRaises(StateFileError):
            store.record(repo)

        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired(["git"], 5)):
            with mock.patch("repopin.core.run_git", side_effect=exc):
                self.assertIsNone(identify(repo))
                fallback = identify(repo, allow_non_git=True)
                assert fallback is not None
                self.assertFalse(fallback.is_git)

    def test_cli_json_commands(self) -> None:
        repo, c1 = self.make_repo("CliRepo")
        state_file = self.tmp / "cli-state.json"

        id_out = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "id", "--repo", str(repo)],
                text=True,
            )
        )
        self.assertEqual(id_out["key"], f"CliRepo--{c1[:8]}")

        rec_out = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "record", "--state", str(state_file), "--repo", str(repo)],
                text=True,
            )
        )
        self.assertEqual(rec_out["saved_head"], c1)

        st_out = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "status", "--state", str(state_file), "--repo", str(repo)],
                text=True,
            )
        )
        self.assertEqual(st_out["drift"]["status"], "none")


if __name__ == "__main__":
    unittest.main()
