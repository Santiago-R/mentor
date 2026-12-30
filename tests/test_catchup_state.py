#!/usr/bin/env python3
"""Behavioral unittest suite for catchup-state.py and install.py."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_PY = ROOT_DIR / "skills" / "catchup" / "scripts" / "catchup-state.py"
INSTALL_PY = ROOT_DIR / "install.py"


def run_cmd(cmd: list[str], env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, text=True, encoding="utf-8", capture_output=True, check=check)


def git(repo: Path, *args: str) -> str:
    return run_cmd(["git", "-C", str(repo), *args]).stdout.strip()


def parse_fields(output: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            fields.setdefault(k, v)
    return fields


class MentorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.mentor_home = self.tmp / "mentor-home"

    def state(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "MENTOR_HOME": str(self.mentor_home)}
        return run_cmd([sys.executable, str(STATE_PY), *args], env=env, check=check)

    def install(self, fake_home: Path, *args: str) -> str:
        env = {**os.environ, "HOME": str(fake_home), "USERPROFILE": str(fake_home), "MENTOR_HOME": str(fake_home / ".mentor")}
        return run_cmd([sys.executable, str(INSTALL_PY), *args], env=env).stdout

    def make_repo(self, name: str = "MyLocalApp") -> tuple[Path, str, str]:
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
        return repo, git(repo, "rev-parse", "HEAD"), git(repo, "rev-parse", "--short", "HEAD")

    def seed_graph(self, repo: Path, reconciled_head: str) -> tuple[dict[str, str], Path]:
        fields = parse_fields(self.state("--repo", str(repo), "init").stdout)
        graph = Path(fields["GRAPH_FILE"])
        graph.write_text(
            f"---\nrepo_key: {fields['REPO_KEY']}\nrepo_name: {repo.name}\nremote: none\n"
            f"reconciled_head: {reconciled_head}\nbranch: main\nupdated_at: 2026-12-02\n---\n",
            encoding="utf-8",
        )
        return fields, graph

    def test_local_repo_subdirectory_and_worktree_parity(self) -> None:
        repo, c1, _ = self.make_repo()
        expected = f"mylocalapp--{c1[:8]}"

        main_f = parse_fields(self.state("--repo", str(repo), "status").stdout)
        self.assertEqual((main_f["REPO_KEY"], main_f["INITIALIZED"]), (expected, "false"))
        self.assertEqual(parse_fields(self.state("--repo", str(repo / "src" / "auth"), "status").stdout)["REPO_KEY"], expected)

        wt = self.tmp / "completely-different-worktree-name"
        git(repo, "worktree", "add", "-q", "-b", "feat/wt", str(wt))
        wt_f = parse_fields(self.state("--repo", str(wt), "status").stdout)
        self.assertEqual((wt_f["REPO_KEY"], wt_f["REPO_NAME"]), (expected, "MyLocalApp"))

    def test_remote_url_normalization_parity(self) -> None:
        repo, _, _ = self.make_repo("remote-test")
        for i, url in enumerate((
            "https://github.com/AcmeOrg/Cool-Repo.git",
            "git@github.com:AcmeOrg/Cool-Repo.git",
            "ssh://git@github.com:22/AcmeOrg/Cool-Repo.GIT/",
        )):
            git(repo, "remote", "add" if i == 0 else "set-url", "origin", url)
            self.assertEqual(parse_fields(self.state("--repo", str(repo), "status").stdout)["REPO_KEY"], "github.com--acmeorg--cool-repo")

    def test_init_commit_isolation_and_clean_reconciliation(self) -> None:
        repo, c1, c1_short = self.make_repo()
        init_f, _ = self.seed_graph(repo, c1)
        self.assertTrue((self.mentor_home / ".git").is_dir())
        self.assertTrue(Path(init_f["COMPETENCIES_FILE"]).is_file())

        c_out = parse_fields(self.state("--repo", str(repo), "commit", "mentor(MyLocalApp): bootstrap graph").stdout)
        self.assertEqual((c_out["MENTOR_COMMIT"], git(repo, "status", "--porcelain")), ("committed", ""))
        self.assertEqual(parse_fields(self.state("--repo", str(repo), "commit", "noop").stdout)["MENTOR_COMMIT"], "noop")

        clean = parse_fields(self.state("--repo", str(repo), "status", c1_short).stdout)
        self.assertEqual((clean["INITIALIZED"], clean["REPO_DRIFT"], clean["THREAD_DRIFT"], clean["DIRTY"]), ("true", "none", "none", "false"))

    def test_concurrent_multi_thread_drift(self) -> None:
        repo, c1, c1_short = self.make_repo()
        _, graph = self.seed_graph(repo, c1)
        (repo / "src" / "auth" / "index.txt").write_text("auth v2\n", encoding="utf-8")
        (repo / "src" / "storage" / "index.txt").write_text("storage v2\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "update auth and storage")
        c2 = git(repo, "rev-parse", "HEAD")

        out_a = self.state("--repo", str(repo), "status", c1_short).stdout
        fa = parse_fields(out_a)
        self.assertEqual((fa["REPO_DRIFT"], fa["THREAD_DRIFT"]), ("changed", "changed"))
        self.assertIn("src/auth/index.txt", out_a)

        graph.write_text(graph.read_text(encoding="utf-8").replace(c1, c2), encoding="utf-8")
        out_b = self.state("--repo", str(repo), "status", c1_short).stdout
        fb = parse_fields(out_b)
        self.assertEqual((fb["REPO_DRIFT"], fb["THREAD_DRIFT"]), ("none", "changed"))
        self.assertIn("src/storage/index.txt", out_b)

    def test_dirty_tree_and_unreachable_reconciled_head(self) -> None:
        repo, c1, _ = self.make_repo()
        _, graph = self.seed_graph(repo, c1)
        (repo / "src" / "auth" / "index.txt").write_text("uncommitted\n", encoding="utf-8")

        out = self.state("--repo", str(repo), "status").stdout
        self.assertEqual(parse_fields(out)["DIRTY"], "true")
        for needle in ("DIRTY_FILES_BEGIN", "src/auth/index.txt", "DIRTY_FILES_END"):
            self.assertIn(needle, out)

        graph.write_text(graph.read_text(encoding="utf-8").replace(c1, "deadbeef" * 5), encoding="utf-8")
        self.assertEqual(parse_fields(self.state("--repo", str(repo), "status").stdout)["REPO_DRIFT"], "changed")

    def test_crlf_frontmatter_and_non_git_error(self) -> None:
        non_git = self.tmp / "not-a-repo"
        non_git.mkdir()
        self.assertEqual(self.state("--repo", str(non_git), "status", check=False).returncode, 1)

        repo, c1, _ = self.make_repo()
        _, graph = self.seed_graph(repo, c1)
        graph.write_bytes(f'---\r\nreconciled_head: "{c1}"\r\n---\r\n'.encode("utf-8"))
        fields = parse_fields(self.state("--repo", str(repo), "status").stdout)
        self.assertEqual((fields["RECONCILED_HEAD"], fields["REPO_DRIFT"]), (c1, "none"))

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
        self.assertTrue((fake_home / ".mentor" / ".git").is_dir())
        self.assertTrue((fake_home / ".mentor" / "competencies.md").is_file())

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


if __name__ == "__main__":
    unittest.main()
