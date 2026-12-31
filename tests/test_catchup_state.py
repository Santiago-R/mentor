#!/usr/bin/env python3
"""Integration tests for catchup-state.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_PY = ROOT_DIR / "skills" / "catchup" / "scripts" / "catchup-state.py"


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return res.stdout.strip()


class MentorCatchupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.mentor_home = self.tmp / "mentor-home"

    def state(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "MENTOR_HOME": str(self.mentor_home)}
        return subprocess.run(
            [sys.executable, str(STATE_PY), *args],
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=check,
        )

    def state_json(self, *args: str) -> dict[str, Any]:
        return json.loads(self.state(*args).stdout)

    def make_repo(self, name: str = "MyLocalApp") -> tuple[Path, str]:
        repo = self.tmp / name
        (repo / "src" / "storage").mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")
        (repo / "src" / "storage" / "index.txt").write_text("storage v1\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial commit")
        return repo, git(repo, "rev-parse", "HEAD")

    def test_init_save_uninitialized_note_rename_and_corrupt_state(self) -> None:
        repo, c1 = self.make_repo("CycleApp")
        init_res = self.state_json("init")
        self.assertEqual(init_res["status"], "initialized")
        self.assertFalse((self.mentor_home / ".git").exists())
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})

        # Saving without creating repo_file must not record saved_head in state.json.
        save_uninit = self.state_json("save", "--repo", str(repo))
        self.assertEqual((save_uninit["initialized"], save_uninit["saved_head"]), (False, ""))
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})

        s0 = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s0["initialized"], s0["saved_head"], s0["drift"]["status"]), (False, "", "none"))

        note_path = Path(s0["repo_file"])
        note_path.write_text("# CycleApp Notes\n", encoding="utf-8")
        saved1 = self.state_json("save", "--repo", str(repo))
        expected_id = f"git:{c1[:12]}"
        self.assertEqual((saved1["stable_id"], saved1["initialized"], saved1["saved_head"]), (expected_id, True, c1))
        self.assertEqual(git(repo, "status", "--porcelain"), "")

        # Renaming the repo note file preserves saved_head without duplicating state.json keys.
        renamed_note = note_path.with_name(f"Renamed--{c1[:12]}.md")
        note_path.rename(renamed_note)
        sr = self.state_json("status", "--repo", str(repo))
        self.assertEqual((sr["repo_file"], sr["initialized"], sr["saved_head"], sr["drift"]["status"]), (str(renamed_note), True, c1, "none"))
        self.state_json("save", "--repo", str(repo))
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {expected_id: c1})

        # Commit drift detection.
        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second commit")
        s2 = self.state_json("status", "--repo", str(repo))
        self.assertEqual(s2["drift"]["status"], "changed")
        self.assertIn("src/storage/index.txt", s2["drift"]["diff_stat"])
        for internal_key in ("recorded", "path_key", "pending_migration", "migrated_from"):
            self.assertNotIn(internal_key, s2)

        # Deleting repo_file suppresses stale drift on status and clears state.json on save.
        renamed_note.unlink()
        s_deleted = self.state_json("status", "--repo", str(repo))
        self.assertEqual(
            (s_deleted["initialized"], s_deleted["saved_head"], s_deleted["drift"]),
            (False, "", {"status": "none"}),
        )
        self.state_json("save", "--repo", str(repo))
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})

        # Corrupt state.json fails loudly without modifying disk.
        state_file = Path(saved1["state_file"])
        state_file.write_text("{not valid json\n", encoding="utf-8")
        self.assertNotEqual(self.state("status", "--repo", str(repo), check=False).returncode, 0)
        self.assertNotEqual(self.state("save", "--repo", str(repo), check=False).returncode, 0)
        self.assertEqual(state_file.read_text(encoding="utf-8"), "{not valid json\n")

    def test_pre_git_dir_to_git_init_to_commit_graduation(self) -> None:
        project = self.tmp / "FreshApp"
        project.mkdir()

        s_plain = self.state_json("status", "--repo", str(project))
        self.assertFalse(s_plain["is_git"])
        init_file = Path(s_plain["repo_file"])
        init_file.parent.mkdir(parents=True, exist_ok=True)
        init_file.write_text("# FreshApp Notes\n", encoding="utf-8")
        save_plain = self.state_json("save", "--repo", str(project))
        self.assertTrue(save_plain["stable_id"].startswith("path:"))
        self.assertEqual(save_plain["saved_head"], "")

        git(project, "init", "-q", "-b", "main")
        git(project, "config", "user.name", "Test User")
        git(project, "config", "user.email", "test@example.com")
        s_unborn = self.state_json("status", "--repo", str(project))
        self.assertEqual(s_unborn["stable_id"], save_plain["stable_id"])
        self.assertTrue(s_unborn["initialized"])

        (project / "README.md").write_text("# Fresh\n", encoding="utf-8")
        git(project, "add", "-A")
        git(project, "commit", "-q", "-m", "first commit")
        c1 = git(project, "rev-parse", "HEAD")

        saved = self.state_json("save", "--repo", str(project))
        expected_id = f"git:{c1[:12]}"
        self.assertEqual((saved["stable_id"], saved["migrated_from"], saved["saved_head"]), (expected_id, save_plain["stable_id"], c1))
        self.assertFalse(init_file.exists())
        self.assertTrue(Path(saved["repo_file"]).is_file())
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {expected_id: c1})


if __name__ == "__main__":
    unittest.main()
