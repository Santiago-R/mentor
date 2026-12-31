#!/usr/bin/env python3
"""Behavioral unittest suite for catchup-state.py, install.py, and mentor_common.py."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import install  # noqa: E402
import mentor_common as mc  # noqa: E402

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
    return mc.run_git(list(args), repo, check=True).stdout.strip()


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

    def install_cli(self, fake_home: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "HOME": str(fake_home), "USERPROFILE": str(fake_home), "MENTOR_HOME": str(fake_home / ".mentor")}
        return run_cmd([sys.executable, str(INSTALL_PY), *args], env=env, check=check)

    def make_repo(self, name: str = "MyLocalApp", parent: Path | None = None) -> tuple[Path, str]:
        repo = (parent or self.tmp) / name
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

        main_s = self.state_json("status", "--repo", str(repo))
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

        init_s = self.state_json("status", "--repo", str(repo))
        Path(init_s["repo_file"]).parent.mkdir(parents=True, exist_ok=True)
        Path(init_s["repo_file"]).write_text("# OriginalName Notes\n", encoding="utf-8")
        saved = self.state_json("save", "--repo", str(repo), "initial save")
        self.assertEqual(saved["status"], "committed")
        self.assertEqual(saved["saved_head"], c1)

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

    def test_init_key_migrates_only_same_repo_and_never_hijacks_sibling(self) -> None:
        dir_a = self.tmp / "workspace-a"
        dir_b = self.tmp / "workspace-b"
        dir_a.mkdir()
        dir_b.mkdir()

        unborn = dir_a / "app"
        unborn.mkdir()
        git(unborn, "init", "-q", "-b", "main")
        git(unborn, "config", "user.name", "Test User")
        git(unborn, "config", "user.email", "test@example.com")

        s0 = self.state_json("status", "--repo", str(unborn))
        path_id = hashlib.sha256(str(unborn.resolve()).encode("utf-8")).hexdigest()[:8]
        expected_init_key = f"app--init-{path_id}"
        self.assertEqual((s0["repo_key"], s0["initialized"], s0["drift"]["status"]), (expected_init_key, False, "none"))
        init_file = Path(s0["repo_file"])
        init_file.parent.mkdir(parents=True, exist_ok=True)
        init_file.write_text("# Unborn A Notes\n", encoding="utf-8")
        saved0 = self.state_json("save", "--repo", str(unborn), "save unborn notes")
        self.assertEqual(saved0["repo_key"], expected_init_key)

        sibling, sib_c1 = self.make_repo("app", parent=dir_b)
        sib_s = self.state_json("status", "--repo", str(sibling))
        self.assertEqual(sib_s["repo_key"], f"app--{sib_c1[:8]}")
        self.assertFalse(sib_s["initialized"])
        self.assertTrue(init_file.is_file())

        (unborn / "README.md").write_text("# App A\n", encoding="utf-8")
        git(unborn, "add", "-A")
        git(unborn, "commit", "-q", "-m", "first commit")
        c1 = git(unborn, "rev-parse", "HEAD")

        s1 = self.state_json("status", "--repo", str(unborn))
        self.assertEqual((s1["repo_key"], s1["initialized"], s1["drift"]["status"]), (expected_init_key, True, "changed"))
        self.assertTrue(any("first commit" in ln for ln in s1["drift"]["commits"]))

        saved1 = self.state_json("save", "--repo", str(unborn), "migrate init key")
        expected_key = f"app--{c1[:8]}"
        self.assertEqual(saved1["repo_key"], expected_key)
        self.assertFalse(init_file.exists())
        self.assertTrue(Path(saved1["repo_file"]).is_file())
        state_data = json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn(expected_init_key, state_data)
        self.assertEqual(state_data[expected_key], c1)

    def test_init_save_uninitialized_repo_and_stray_files_ignored(self) -> None:
        repo, c1 = self.make_repo("CycleApp")
        init_res = self.state_json("init")
        self.assertEqual(init_res["status"], "committed")
        self.assertTrue((self.mentor_home / "state.json").is_file())
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})
        self.assertFalse(Path(init_res["competencies_file"]).read_text(encoding="utf-8").startswith("---"))

        # Saving without creating repo_file must NOT record saved_head for that repo.
        comp = Path(init_res["competencies_file"])
        comp.write_text(comp.read_text(encoding="utf-8") + "- Python: solid\n", encoding="utf-8")
        (self.mentor_home / ".DS_Store").write_text("junk\n", encoding="utf-8")
        (self.mentor_home / "scratch.tmp").write_text("junk\n", encoding="utf-8")
        save_uninit = self.state_json("save", "--repo", str(repo), "update competencies only")
        self.assertEqual(save_uninit["saved_head"], "")
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})
        committed_files = git(self.mentor_home, "ls-files").splitlines()
        self.assertNotIn(".DS_Store", committed_files)
        self.assertNotIn("scratch.tmp", committed_files)

        s_uninit = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s_uninit["initialized"], s_uninit["saved_head"], s_uninit["drift"]["status"]), (False, "", "none"))

        Path(s_uninit["repo_file"]).write_text("# CycleApp Notes\n", encoding="utf-8")
        saved1 = self.state_json("save", "--repo", str(repo), "track repo")
        self.assertEqual((saved1["status"], saved1["saved_head"], git(repo, "status", "--porcelain")), ("committed", c1, ""))
        self.assertEqual(self.state_json("save", "--repo", str(repo), "noop")["status"], "noop")

        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second commit")
        c2 = git(repo, "rev-parse", "HEAD")

        s2 = self.state_json("status", "--repo", str(repo))
        self.assertEqual(s2["drift"]["status"], "changed")
        self.assertTrue(s2["drift"]["diff_stat"].startswith(" src/storage/index.txt"))

        self.state_json("save", "--repo", str(repo), "reconcile c2")
        s_clean = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s_clean["saved_head"], s_clean["drift"]["status"]), (c2, "none"))

    def test_diverged_branch_drift_corrupt_state_and_gpg_override(self) -> None:
        non_git = self.tmp / "not-a-repo"
        non_git.mkdir()
        self.assertEqual(self.state("status", "--repo", str(non_git), check=False).returncode, 1)

        repo, c1 = self.make_repo()
        (repo / "src" / "storage" / "index.txt").write_text("storage old\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "dropped commit")
        s0 = self.state_json("status", "--repo", str(repo))
        Path(s0["repo_file"]).parent.mkdir(parents=True, exist_ok=True)
        Path(s0["repo_file"]).write_text("# Notes\n", encoding="utf-8")
        saved = self.state_json("save", "--repo", str(repo), "save at c2")

        # Diverge: reset to c1 and create a new commit so both < dropped and > added exist.
        git(repo, "reset", "-q", "--hard", c1)
        (repo / "src" / "storage" / "index.txt").write_text("storage new\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "replacement commit")
        (repo / "src" / "storage" / "index.txt").write_text("uncommitted\n", encoding="utf-8")

        s = self.state_json("status", "--repo", str(repo / "src" / "auth"))
        self.assertTrue(s["dirty"])
        self.assertTrue(any("src/storage/index.txt" in ln for ln in s["dirty_files"]))
        self.assertFalse(any("../storage/index.txt" in ln for ln in s["dirty_files"]))
        commits = s["drift"]["commits"]
        self.assertEqual(s["drift"]["status"], "changed")
        self.assertTrue(any(ln.startswith("<") and "dropped commit" in ln for ln in commits), commits)
        self.assertTrue(any(ln.startswith(">") and "replacement commit" in ln for ln in commits), commits)

        git(self.mentor_home, "config", "commit.gpgsign", "true")
        git(self.mentor_home, "config", "gpg.program", "/nonexistent-gpg-binary")
        self.assertEqual(self.state_json("save", "--repo", str(repo), "unsigned save")["status"], "committed")

        # Corrupt or non-flat state.json must fail loudly without modifying state.json.
        state_file = Path(saved["state_file"])
        for bad_text in ("{not valid json\n", '{"repo": {"head": "abc"}}\n'):
            with self.subTest(bad_text=bad_text):
                state_file.write_text(bad_text, encoding="utf-8")
                bad_status = self.state("status", "--repo", str(repo), check=False)
                bad_save = self.state("save", "--repo", str(repo), "should fail", check=False)
                self.assertNotEqual(bad_status.returncode, 0)
                self.assertNotEqual(bad_save.returncode, 0)
                self.assertEqual(state_file.read_text(encoding="utf-8"), bad_text)

    def test_repo_identity_handles_missing_git_and_timeout(self) -> None:
        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired(["git"], 5)):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(mc, "run_git", side_effect=exc):
                    self.assertIsNone(mc.repo_identity(self.tmp))

    def test_install_points_to_src_windows_unc_normalization(self) -> None:
        seen: list[str] = []

        class FakePath:
            def __init__(self, value: str) -> None:
                seen.append(value)

            def is_absolute(self) -> bool:
                return True

            def resolve(self) -> str:
                return "resolved"

        src = mock.Mock()
        src.resolve.return_value = "resolved"
        with mock.patch.object(install.os, "name", "nt"), mock.patch.object(install, "Path", FakePath):
            self.assertTrue(install.points_to_src(Path("/dest/skill"), r"\\?\UNC\server\share\mentor", src))
            self.assertTrue(install.points_to_src(Path("/dest/skill"), r"\\?\C:\mentor\skills\mentor", src))
        self.assertEqual(seen, [r"\\server\share\mentor", r"C:\mentor\skills\mentor"])

    def test_installer_isolated_catchup_mentor_warning_and_vendor_assets(self) -> None:
        fake_home = self.tmp / "fake-home"
        for rel in (".agents", ".claude", ".codex", ".gemini", ".config/opencode", ".pi", ".cursor"):
            (fake_home / rel).mkdir(parents=True, exist_ok=True)

        # CLI test using --skill catchup (stdlib only; zero network or live .venv mutation).
        out1 = self.install_cli(fake_home, "--skill", "catchup").stdout
        catchup_links = [
            fake_home / p / "catchup"
            for p in (
                ".agents/skills", ".claude/skills", ".codex/skills", ".gemini/config/skills",
                ".config/opencode/skills", ".pi/agent/skills", ".cursor/skills",
            )
        ]
        for link in catchup_links:
            self.assertIn(str(link), out1)
            self.assertTrue(link.is_symlink(), f"expected symlink at {link}")
        self.assertTrue((fake_home / ".mentor" / ".git").exists())
        self.assertTrue((fake_home / ".mentor" / "competencies.md").is_file())
        self.assertTrue((fake_home / ".mentor" / "state.json").is_file())

        out2 = self.install_cli(fake_home, "--skill", "catchup").stdout
        for link in catchup_links:
            self.assertIn(f"Already linked: {link}", out2)

        out3 = self.install_cli(fake_home, "--skill", "catchup", "--uninstall").stdout
        self.assertIn("Removed:", out3)
        for link in catchup_links:
            self.assertFalse(link.is_symlink() or link.exists())

        # Duplicate --target entries are deduplicated, and relative symlinks are recognized.
        rel_target = self.tmp / "rel-skills"
        rel_target.mkdir()
        rel_link = rel_target / "catchup"
        os.symlink(os.path.relpath(ROOT_DIR / "skills" / "catchup", rel_target), rel_link)
        dup_out = self.install_cli(
            fake_home, "--skill", "catchup", "--target", str(rel_target), "--target", str(rel_target)
        ).stdout
        self.assertEqual(dup_out.count(f"Already linked: {rel_link}"), 1)
        self.assertIn(f"Removed: {rel_link}", self.install_cli(fake_home, "--skill", "catchup", "--target", str(rel_target), "--uninstall").stdout)

        # In-process test for --skill mentor expansion + --uninstall --skill catchup warning.
        mentor_target = self.tmp / "mentor-skills"
        with mock.patch.object(install, "ensure_venv") as mv, mock.patch.object(install, "ensure_vendor_assets") as ma, mock.patch.object(install, "init_mentor_home"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = install.main(["--target", str(mentor_target), "--skill", "mentor"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            ma.assert_called_once()
            self.assertIn("Including required sibling skill(s) for mentor: catchup, lesson", buf.getvalue())
            for skill in ("mentor", "catchup", "lesson"):
                self.assertTrue((mentor_target / skill).is_symlink())

            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = install.main(["--target", str(mentor_target), "--skill", "catchup", "--uninstall"])
            self.assertEqual(rc, 0)
            self.assertIn("Warning: removed catchup", err.getvalue())

        # Vendor asset download verification: valid checksum, stale cleanup, and checksum mismatch.
        vendor_dir = self.tmp / "vendor"
        vendor_dir.mkdir()
        (vendor_dir / "stale.js").write_text("old", encoding="utf-8")
        src_dir = self.tmp / "vendor-src"
        src_dir.mkdir()
        content = b"console.log('ok');\n"
        asset_file = src_dir / "ok.js"
        asset_file.write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()

        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(
            install, "VENDOR_ASSETS", (("ok.js", asset_file.as_uri(), sha),)
        ):
            with redirect_stdout(io.StringIO()):
                install.ensure_vendor_assets()
            self.assertEqual((vendor_dir / "ok.js").read_bytes(), content)
            self.assertFalse((vendor_dir / "stale.js").exists())

        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(
            install, "VENDOR_ASSETS", (("bad.js", asset_file.as_uri(), "0" * 64),)
        ):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    install.ensure_vendor_assets()
            self.assertEqual(ctx.exception.code, 1)
            self.assertFalse((vendor_dir / "bad.js").exists())


if __name__ == "__main__":
    unittest.main()
