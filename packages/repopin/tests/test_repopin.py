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
    CheckpointStore,
    GitError,
    NotAGitRepoError,
    RepoPinError,
    StateFileError,
    identify,
    worktree_status,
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

    def test_worktree_rename_and_remote_changes_preserve_identity(self) -> None:
        repo, c1 = self.make_repo("Alpha")
        expected_id = f"git:{c1[:12]}"

        ident = identify(repo / "src")
        assert ident is not None
        self.assertEqual((ident.stable_id, ident.is_git, ident.root_short), (expected_id, True, c1[:12]))

        wt = self.tmp / "some-worktree"
        git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
        wt_ident = identify(wt)
        assert wt_ident is not None
        self.assertEqual((wt_ident.stable_id, wt_ident.name), (expected_id, "Alpha"))

        state_file = self.tmp / "state.json"
        store = CheckpointStore(state_file)
        rec = store.record(repo)
        self.assertEqual((rec.stable_id, rec.saved_head, rec.migrated_from), (expected_id, c1, ""))

        git(repo, "remote", "add", "origin", "https://example.com/org/repo.git")
        git(repo, "remote", "set-url", "origin", "git@example.com:org/repo.git")
        renamed = self.tmp / "Beta"
        repo.rename(renamed)

        st = store.status(renamed)
        self.assertEqual((st.identity.stable_id, st.recorded, st.saved_head, st.drift.status), (expected_id, True, c1, "none"))

    def test_multi_root_unrelated_history_merge_preserves_stable_id(self) -> None:
        repo, c1 = self.make_repo("MultiRoot")
        expected_id = f"git:{c1[:12]}"
        # Loop until we generate an orphan commit with a smaller SHA prefix than c1 (usually 1-2 tries).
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

    def test_plain_dir_to_git_init_to_commit_graduation_and_isolation(self) -> None:
        dir_a = self.tmp / "a"
        dir_b = self.tmp / "b"
        project = dir_a / "app"
        project.mkdir(parents=True)

        state_file = self.tmp / "state.json"
        store = CheckpointStore(state_file, allow_non_git=True)

        pre = identify(project, allow_non_git=True)
        assert pre is not None
        self.assertFalse(pre.is_git)
        self.assertIsNone(identify(project, allow_non_git=False))

        rec_pre = store.record(project)
        self.assertEqual((rec_pre.stable_id, rec_pre.saved_head), (pre.path_key, ""))

        git(project, "init", "-q", "-b", "main")
        git(project, "config", "user.name", "Test User")
        git(project, "config", "user.email", "test@example.com")
        unborn = identify(project)
        assert unborn is not None
        self.assertEqual((unborn.stable_id, unborn.path_key), (pre.stable_id, pre.path_key))

        # Unrelated committed repo with the same folder name does not inherit pre-git checkpoint.
        sibling, sib_c1 = self.make_repo("app", parent=dir_b)
        sib_st = store.status(sibling)
        self.assertEqual((sib_st.identity.stable_id, sib_st.recorded, sib_st.pending_migration), (f"git:{sib_c1[:12]}", False, ""))

        # First commit reports pending migration on status() and migrates on record().
        (project / "README.md").write_text("# App A\n", encoding="utf-8")
        git(project, "add", "-A")
        git(project, "commit", "-q", "-m", "first commit")
        c1 = git(project, "rev-parse", "HEAD")

        st1 = store.status(project)
        self.assertEqual((st1.recorded, st1.pending_migration, st1.drift.status), (True, pre.path_key, "changed"))

        rec = store.record(project)
        expected = f"git:{c1[:12]}"
        self.assertEqual((rec.stable_id, rec.migrated_from, rec.saved_head), (expected, pre.path_key, c1))
        self.assertEqual(store.read_state(), {expected: c1})

    def test_diverged_drift_unicode_and_color_config_isolation(self) -> None:
        repo, c1 = self.make_repo()
        git(repo, "config", "color.ui", "always")
        (repo / "src" / "a.txt").write_text("old branch\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "dropped commit")

        store = CheckpointStore(self.tmp / "ledger.json")
        store.record(repo)

        git(repo, "reset", "-q", "--hard", c1)
        (repo / "src" / "a.txt").write_text("new branch\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "replacement commit")
        (repo / "src" / "日本語.txt").write_text("hello\n", encoding="utf-8")

        st = store.status(repo)
        self.assertEqual(st.drift.status, "changed")
        self.assertTrue(any(ln.startswith("<") and "dropped commit" in ln for ln in st.drift.commits))
        self.assertTrue(any(ln.startswith(">") and "replacement commit" in ln for ln in st.drift.commits))
        self.assertNotIn("\x1b[", st.drift.diff_stat)
        self.assertTrue(st.drift.diff_stat.startswith(" src/a.txt"))
        self.assertTrue(any("src/日本語.txt" in f for f in st.worktree.dirty_files))

    def test_errors_missing_paths_corrupt_state_and_missing_git(self) -> None:
        repo, _ = self.make_repo()
        file_in_repo = repo / "src" / "a.txt"
        missing_path = self.tmp / "does-not-exist"
        non_git = self.tmp / "plain"
        non_git.mkdir()

        with self.assertRaises(RepoPinError):
            identify(missing_path, allow_non_git=True)
        with self.assertRaises(RepoPinError):
            identify(file_in_repo, allow_non_git=True)

        store = CheckpointStore(self.tmp / "state.json")
        with self.assertRaises(NotAGitRepoError):
            store.status(non_git)

        store.state_file.write_text('{"bad": {"head": "abc"}}\n', encoding="utf-8")
        with self.assertRaises(StateFileError):
            store.read_state()
        with self.assertRaises(StateFileError):
            store.record(repo)

        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired(["git"], 5)):
            with mock.patch("repopin.core.subprocess.run", side_effect=exc):
                with self.assertRaises(GitError):
                    identify(repo)
                with self.assertRaises(GitError):
                    identify(repo, allow_non_git=True)

    def test_tilde_paths_and_clear(self) -> None:
        repo, c1 = self.make_repo("TildeRepo")
        state_file = self.tmp / "tilde-state.json"
        store = CheckpointStore(state_file)

        self.assertFalse(store.clear(repo))
        self.assertFalse(state_file.exists())

        with mock.patch.dict(os.environ, {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp)}):
            tilde_path = "~/TildeRepo"
            ident = identify(tilde_path)
            assert ident is not None
            self.assertEqual(ident.stable_id, f"git:{c1[:12]}")
            wt = worktree_status(tilde_path)
            self.assertEqual(wt.head, c1)
            rec = store.record(tilde_path)
            self.assertEqual(rec.saved_head, c1)
            st = store.status(tilde_path)
            self.assertEqual((st.worktree.head, st.saved_head, st.recorded), (c1, c1, True))
            self.assertTrue(store.clear(tilde_path))
            self.assertEqual(store.read_state(), {})
            self.assertFalse(store.clear(tilde_path))

    def test_cli_json_commands(self) -> None:
        repo, c1 = self.make_repo("CliRepo")
        state_file = self.tmp / "cli-state.json"

        id_out = json.loads(
            subprocess.check_output(
                [sys.executable, "-m", "repopin.cli", "id", "--repo", str(repo)],
                text=True,
            )
        )
        self.assertEqual(id_out["stable_id"], f"git:{c1[:12]}")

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
        self.assertEqual((st_out["recorded"], st_out["drift"]["status"], st_out["toplevel"]), (True, "none", str(repo.resolve())))


if __name__ == "__main__":
    unittest.main()
