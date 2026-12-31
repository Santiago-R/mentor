#!/usr/bin/env python3
"""Integration tests for catchup-state.py and install.py."""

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
from repopin import run_git  # noqa: E402

STATE_PY = ROOT_DIR / "skills" / "catchup" / "scripts" / "catchup-state.py"


def git(repo: Path, *args: str) -> str:
    return run_git(list(args), repo, check=True).stdout.strip()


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

    def test_init_save_uninitialized_stray_files_gpg_and_corrupt_state(self) -> None:
        repo, c1 = self.make_repo("CycleApp")
        init_res = self.state_json("init")
        self.assertEqual(init_res["status"], "committed")
        self.assertEqual(json.loads((self.mentor_home / "state.json").read_text(encoding="utf-8")), {})

        # Saving without creating repo_file must not record saved_head or commit stray files.
        comp = Path(init_res["competencies_file"])
        comp.write_text(comp.read_text(encoding="utf-8") + "- Python: solid\n", encoding="utf-8")
        (self.mentor_home / ".DS_Store").write_text("junk\n", encoding="utf-8")
        save_uninit = self.state_json("save", "--repo", str(repo), "update competencies only")
        self.assertEqual(save_uninit["saved_head"], "")
        self.assertNotIn(".DS_Store", git(self.mentor_home, "ls-files").splitlines())

        s0 = self.state_json("status", "--repo", str(repo))
        self.assertEqual((s0["initialized"], s0["saved_head"], s0["drift"]["status"]), (False, "", "none"))

        Path(s0["repo_file"]).write_text("# CycleApp Notes\n", encoding="utf-8")
        saved1 = self.state_json("save", "--repo", str(repo), "track repo")
        self.assertEqual((saved1["status"], saved1["saved_head"], git(repo, "status", "--porcelain")), ("committed", c1, ""))
        self.assertEqual(self.state_json("save", "--repo", str(repo), "noop")["status"], "noop")

        # Verify GPG override and commit drift detection.
        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second commit")
        s2 = self.state_json("status", "--repo", str(repo))
        self.assertEqual(s2["drift"]["status"], "changed")
        self.assertIn("src/storage/index.txt", s2["drift"]["diff_stat"])

        git(self.mentor_home, "config", "commit.gpgsign", "true")
        git(self.mentor_home, "config", "gpg.program", "/nonexistent-gpg-binary")
        self.assertEqual(self.state_json("save", "--repo", str(repo), "unsigned save")["status"], "committed")

        # Corrupt state.json fails loudly without modifying disk.
        state_file = Path(saved1["state_file"])
        state_file.write_text("{not valid json\n", encoding="utf-8")
        self.assertNotEqual(self.state("status", "--repo", str(repo), check=False).returncode, 0)
        self.assertNotEqual(self.state("save", "--repo", str(repo), "fail", check=False).returncode, 0)
        self.assertEqual(state_file.read_text(encoding="utf-8"), "{not valid json\n")

    def test_unborn_repo_migrates_via_cli(self) -> None:
        unborn = self.tmp / "FreshApp"
        unborn.mkdir()
        git(unborn, "init", "-q", "-b", "main")
        git(unborn, "config", "user.name", "Test User")
        git(unborn, "config", "user.email", "test@example.com")

        s0 = self.state_json("status", "--repo", str(unborn))
        init_file = Path(s0["repo_file"])
        init_file.parent.mkdir(parents=True, exist_ok=True)
        init_file.write_text("# FreshApp Notes\n", encoding="utf-8")
        self.state_json("save", "--repo", str(unborn), "unborn notes")

        (unborn / "README.md").write_text("# Fresh\n", encoding="utf-8")
        git(unborn, "add", "-A")
        git(unborn, "commit", "-q", "-m", "first commit")
        c1 = git(unborn, "rev-parse", "HEAD")

        saved = self.state_json("save", "--repo", str(unborn), "migrate")
        self.assertEqual(saved["repo_key"], f"FreshApp--{c1[:8]}")
        self.assertFalse(init_file.exists())
        self.assertTrue(Path(saved["repo_file"]).is_file())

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

    def test_installer_isolated_linking_warning_and_vendor_assets(self) -> None:
        fake_home = self.tmp / "fake-home"
        mentor_home = fake_home / ".mentor"
        target_dir = self.tmp / "skills-target"
        with (
            mock.patch.dict(os.environ, {"MENTOR_HOME": str(mentor_home)}),
            mock.patch.object(install, "ensure_venv") as mv,
            mock.patch.object(install, "ensure_vendor_assets") as ma,
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = install.main(["--target", str(target_dir), "--target", str(target_dir), "--skill", "catchup"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            ma.assert_not_called()
            self.assertTrue((target_dir / "catchup").is_symlink())
            self.assertTrue((mentor_home / "state.json").is_file())
            self.assertEqual(buf.getvalue().count("Linked:"), 1)

            mv.reset_mock()
            with redirect_stdout(io.StringIO()):
                rc = install.main(["--target", str(target_dir), "--skill", "mentor"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            ma.assert_called_once()
            for skill in ("mentor", "catchup", "lesson"):
                self.assertTrue((target_dir / skill).is_symlink())

            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = install.main(["--target", str(target_dir), "--skill", "catchup", "--uninstall"])
            self.assertEqual(rc, 0)
            self.assertIn("Warning: removed catchup", err.getvalue())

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
