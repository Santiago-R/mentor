#!/usr/bin/env python3
"""Behavioral unittest suite for catchup-state.py and install.py."""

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
INSTALL_PY = ROOT_DIR / "install.py"


def run_cmd(
    cmd: list[str],
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, cwd=cwd, text=True, encoding="utf-8", capture_output=True, check=check)


def git(repo: Path, *args: str) -> str:
    return run_cmd(["git", "-C", str(repo), *args]).stdout.strip()


class MentorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.mentor_home = self.tmp / "mentor-home"

    def state(self, *args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "MENTOR_HOME": str(self.mentor_home)}
        return run_cmd([sys.executable, str(STATE_PY), *args], env=env, cwd=cwd, check=check)

    def state_json(self, *args: str, cwd: Path | None = None) -> dict[str, Any]:
        return json.loads(self.state(*args, cwd=cwd).stdout)

    def install(self, fake_home: Path, *args: str) -> str:
        env = {**os.environ, "HOME": str(fake_home), "USERPROFILE": str(fake_home), "MENTOR_HOME": str(fake_home / ".mentor")}
        return run_cmd([sys.executable, str(INSTALL_PY), *args], env=env).stdout

    def make_repo(self, name: str = "MyLocalApp") -> tuple[Path, str]:
        repo = self.tmp / name
        (repo / "src" / "auth").mkdir(parents=True)
        (repo / "src" / "storage").mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")
        (repo / "src" / "auth" / "index.txt").write_text("auth v1\n", encoding="utf-8")
        (repo / "src" / "storage" / "index.txt").write_text("storage v1\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "initial commit")
        return repo, git(repo, "rev-parse", "HEAD")

    def test_real_repo_name_subdirectory_and_worktree_parity(self) -> None:
        repo, c1 = self.make_repo("MyLocalApp")
        expected = f"MyLocalApp--{c1[:8]}"

        main_s = self.state_json("--repo", str(repo), "status")
        self.assertEqual((main_s["repo_key"], main_s["initialized"]), (expected, False))
        self.assertEqual(Path(main_s["repo_file"]), self.mentor_home / "repos" / f"{expected}.md")
        self.assertEqual(self.state_json("status", "--repo", str(repo / "src" / "auth"))["repo_key"], expected)

        wt = self.tmp / "completely-different-worktree-name"
        git(repo, "worktree", "add", "-q", "-b", "feat/wt", str(wt))
        wt_s = self.state_json("status", "--repo", str(wt))
        self.assertEqual((wt_s["repo_key"], wt_s["repo_name"]), (expected, "MyLocalApp"))

    def test_folder_rename_and_remote_changes_preserve_notes(self) -> None:
        repo, c1 = self.make_repo("OriginalName")
        expected = f"OriginalName--{c1[:8]}"

        saved = self.state_json("save", "--repo", str(repo), "initial save")
        self.assertEqual(saved["status"], "committed")
        self.assertEqual(saved["saved_head"], c1)
        Path(saved["repo_file"]).write_text("# OriginalName Notes\n", encoding="utf-8")
        self.state_json("save", "--repo", str(repo), "add notes")

        for i, url in enumerate((
            "https://github.com/AcmeOrg/Cool-Repo.git",
            "git@github.com:AcmeOrg/Cool-Repo.git",
            "ssh://git@github.com:22/AcmeOrg/Cool-Repo.GIT/",
            "git@gitlab.com:12345/myrepo.git",
            "..",
            ".",
        )):
            git(repo, "remote", "add" if i == 0 else "set-url", "origin", url)
            s = self.state_json("status", "--repo", str(repo))
            self.assertEqual(s["repo_key"], expected)
            self.assertTrue(s["initialized"])

        git(repo, "remote", "remove", "origin")
        renamed = self.tmp / "RenamedApp"
        repo.rename(renamed)
        s_renamed = self.state_json("status", "--repo", str(renamed))
        self.assertEqual(s_renamed["repo_key"], expected)
        self.assertEqual(s_renamed["saved_head"], c1)
        self.assertTrue(s_renamed["initialized"])
        self.assertEqual(Path(s_renamed["repo_file"]).read_text(encoding="utf-8"), "# OriginalName Notes\n")

    def test_unborn_repo_migrates_to_root_sha_on_first_commit(self) -> None:
        repo = self.tmp / "FreshApp"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.com")

        s0 = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s0["repo_key"], s0["initialized"], s0["drift"]["status"]), ("FreshApp--unborn", False, "none"))
        unborn_file = Path(s0["repo_file"])
        unborn_file.parent.mkdir(parents=True, exist_ok=True)
        unborn_file.write_text("# FreshApp Notes\n", encoding="utf-8")
        saved0 = self.state_json("save", "--repo", str(repo), "save unborn notes")
        self.assertEqual(saved0["repo_key"], "FreshApp--unborn")

        (repo / "README.md").write_text("# Fresh\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "first commit")
        c1 = git(repo, "rev-parse", "HEAD")

        s1 = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s1["repo_key"], s1["initialized"], s1["drift"]["status"]), ("FreshApp--unborn", True, "changed"))
        self.assertTrue(any("first commit" in ln for ln in s1["drift"]["commits"]))

        saved1 = self.state_json("save", "--repo", str(repo), "migrate unborn")
        expected_key = f"FreshApp--{c1[:8]}"
        self.assertEqual(saved1["repo_key"], expected_key)
        self.assertFalse(unborn_file.exists())
        self.assertTrue(Path(saved1["repo_file"]).is_file())
        state_data = json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("FreshApp--unborn", state_data)
        self.assertEqual(state_data[expected_key]["head"], c1)

    def test_save_home_only_and_drift_lifecycle(self) -> None:
        repo, c1 = self.make_repo("CycleApp")
        home_save = self.state_json("save", "--home-only", "init home", cwd=repo)
        self.assertEqual(home_save["status"], "committed")
        self.assertNotIn("repo_key", home_save)
        self.assertFalse((self.mentor_home / "state.json").exists())
        self.assertFalse(Path(home_save["competencies_file"]).read_text(encoding="utf-8").startswith("---"))

        saved1 = self.state_json("save", "--repo", str(repo), "track repo")
        self.assertEqual((saved1["status"], saved1["saved_head"], git(repo, "status", "--porcelain")), ("committed", c1, ""))
        self.assertEqual(self.state_json("save", "--repo", str(repo), "noop")["status"], "noop")

        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second commit")
        c2 = git(repo, "rev-parse", "HEAD")

        s2 = self.state_json("status", "--repo", str(repo))
        self.assertEqual(s2["drift"]["status"], "changed")
        self.assertIn("src/storage/index.txt", s2["drift"]["diff_stat"])

        self.state_json("save", "--repo", str(repo), "reconcile c2")
        s_clean = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s_clean["saved_head"], s_clean["drift"]["status"]), (c2, "none"))

    def test_dirty_porcelain_rewound_head_unreachable_state_and_gpg_override(self) -> None:
        non_git = self.tmp / "not-a-repo"
        non_git.mkdir()
        self.assertEqual(self.state("status", "--repo", str(non_git), check=False).returncode, 1)

        repo, c1 = self.make_repo()
        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second commit")
        saved = self.state_json("save", "--repo", str(repo), "save at c2")

        git(repo, "reset", "-q", "--hard", c1)
        (repo / "src" / "storage" / "index.txt").write_text("uncommitted\n", encoding="utf-8")
        s = self.state_json("status", "--repo", str(repo / "src" / "auth"))
        self.assertTrue(s["dirty"])
        self.assertTrue(any("src/storage/index.txt" in ln for ln in s["dirty_files"]))
        self.assertFalse(any("../storage/index.txt" in ln for ln in s["dirty_files"]))
        self.assertEqual(s["drift"]["status"], "changed")
        self.assertTrue(any("second commit" in ln for ln in s["drift"]["commits"]))

        state_file = Path(saved["state_file"])
        state_data = json.loads(state_file.read_text(encoding="utf-8"))
        state_data[saved["repo_key"]]["head"] = "deadbeef" * 5
        state_file.write_text(json.dumps(state_data) + "\n", encoding="utf-8")
        s_bad = self.state_json("status", "--repo", str(repo))
        self.assertEqual(s_bad["drift"]["status"], "changed")
        self.assertTrue(s_bad["drift"]["commits"])

        git(self.mentor_home, "config", "commit.gpgsign", "true")
        git(self.mentor_home, "config", "gpg.program", "/nonexistent-gpg-binary")
        self.assertEqual(self.state_json("save", "--repo", str(repo), "unsigned save")["status"], "committed")

    def test_installer_harnesses_init_home_idempotent_and_uninstall(self) -> None:
        fake_home = self.tmp / "fake-home"
        for rel in (".agents", ".claude", ".codex", ".gemini", ".config/opencode", ".pi", ".cursor"):
            (fake_home / rel).mkdir(parents=True, exist_ok=True)
        links = [
            fake_home / p / skill
            for p in (
                ".agents/skills", ".claude/skills", ".codex/skills", ".gemini/config/skills",
                ".config/opencode/skills", ".pi/agent/skills", ".cursor/skills",
            )
            for skill in ("catchup", "lesson", "mentor")
        ]

        out = self.install(fake_home, "--init-home")
        for link in links:
            self.assertIn(str(link), out)
            self.assertTrue(link.is_symlink(), f"expected symlink at {link}")
        self.assertTrue((fake_home / ".mentor" / ".git").exists())
        self.assertTrue((fake_home / ".mentor" / "competencies.md").is_file())
        self.assertFalse((fake_home / ".mentor" / "state.json").exists())

        out2 = self.install(fake_home)
        for link in links:
            self.assertIn(f"Already linked: {link}", out2)

        out3 = self.install(fake_home, "--uninstall")
        self.assertIn("Removed:", out3)
        for link in links:
            self.assertFalse(link.is_symlink() or link.exists(), f"expected removed at {link}")

        custom_target = self.tmp / "custom-skills"
        self.install(fake_home, "--target", str(custom_target), "--skill", "lesson")
        self.assertTrue((custom_target / "lesson").is_symlink())
        self.assertFalse((custom_target / "mentor").exists())
        self.assertFalse((custom_target / "catchup").exists())

        mentor_target = self.tmp / "mentor-skills"
        out_mentor = self.install(fake_home, "--target", str(mentor_target), "--skill", "mentor")
        self.assertIn("Including required sibling skill(s) for mentor: catchup, lesson", out_mentor)
        for skill in ("mentor", "catchup", "lesson"):
            self.assertTrue((mentor_target / skill).is_symlink(), f"expected symlink for {skill}")

        rel_target = self.tmp / "rel-skills"
        rel_target.mkdir()
        rel_link = rel_target / "lesson"
        os.symlink(os.path.relpath(ROOT_DIR / "skills" / "lesson", rel_target), rel_link)
        self.assertIn(f"Already linked: {rel_link}", self.install(fake_home, "--target", str(rel_target), "--skill", "lesson"))
        self.assertIn(f"Removed: {rel_link}", self.install(fake_home, "--target", str(rel_target), "--skill", "lesson", "--uninstall"))
        self.assertFalse(rel_link.is_symlink() or rel_link.exists())


if __name__ == "__main__":
    unittest.main()
