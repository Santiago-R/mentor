#!/usr/bin/env python3
"""Unit and integration tests for install.py."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import install  # noqa: E402


class InstallerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_points_to_src_relative_and_absolute_symlinks(self) -> None:
        src = self.tmp / "skills" / "demo"
        src.mkdir(parents=True)
        dest_dir = self.tmp / "targets" / "agent"
        dest_dir.mkdir(parents=True)

        abs_link = dest_dir / "abs"
        os.symlink(src, abs_link, target_is_directory=True)
        self.assertTrue(install.points_to_src(abs_link, src))

        rel_link = dest_dir / "rel"
        os.symlink(os.path.relpath(src, dest_dir), rel_link, target_is_directory=True)
        self.assertTrue(install.points_to_src(rel_link, src))

        other = self.tmp / "other"
        other.mkdir()
        other_link = dest_dir / "other"
        os.symlink(other, other_link, target_is_directory=True)
        self.assertFalse(install.points_to_src(other_link, src))

        regular = dest_dir / "regular"
        regular.mkdir()
        self.assertFalse(install.points_to_src(regular, src))

    def test_discover_targets_canonical_and_env_override(self) -> None:
        fake_home = self.tmp / "home"
        fake_home.mkdir()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            self.assertEqual(install.discover_targets([], fake_home), [fake_home / ".agents" / "skills"])

            # ~/.gemini without config/ must not add ~/.gemini/config/skills.
            (fake_home / ".gemini").mkdir()
            self.assertEqual(install.discover_targets([], fake_home), [fake_home / ".agents" / "skills"])

            (fake_home / ".gemini" / "config").mkdir()
            (fake_home / ".claude").mkdir()
            self.assertEqual(
                install.discover_targets([], fake_home),
                [
                    fake_home / ".agents" / "skills",
                    fake_home / ".claude" / "skills",
                    fake_home / ".gemini" / "config" / "skills",
                ],
            )

        custom_claude = self.tmp / "custom-claude"
        custom_claude.mkdir()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(custom_claude)}):
            self.assertEqual(
                install.discover_targets([], fake_home),
                [
                    fake_home / ".agents" / "skills",
                    custom_claude / "skills",
                    fake_home / ".gemini" / "config" / "skills",
                ],
            )

        custom_target = self.tmp / "custom-target"
        self.assertEqual(install.discover_targets([str(custom_target), str(custom_target)], fake_home), [custom_target])

    def test_prune_stale_links_on_install_and_full_uninstall(self) -> None:
        target_dir = self.tmp / "skills-target"
        target_dir.mkdir()
        deleted_src = install.SKILLS_ROOT / "deleted-skill"
        stale_abs = target_dir / "stale-abs"
        os.symlink(deleted_src, stale_abs, target_is_directory=True)
        stale_rel = target_dir / "stale-rel"
        os.symlink(os.path.relpath(deleted_src, target_dir), stale_rel, target_is_directory=True)
        other_dangling = target_dir / "other-dangling"
        os.symlink(self.tmp / "elsewhere-missing", other_dangling, target_is_directory=True)
        regular_file = target_dir / "keep.txt"
        regular_file.write_text("keep\n", encoding="utf-8")

        with (
            mock.patch.object(install, "ensure_venv"),
            mock.patch.object(install, "ensure_repopin_tool"),
            mock.patch.object(install, "ensure_vendor_assets"),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = install.main(["--target", str(target_dir)])
            self.assertEqual(rc, 0)
            self.assertFalse(stale_abs.is_symlink())
            self.assertFalse(stale_rel.is_symlink())
            self.assertTrue(other_dangling.is_symlink())
            self.assertTrue(regular_file.is_file())
            self.assertTrue((target_dir / "lesson").is_symlink())
            self.assertTrue((target_dir / "mentor").is_symlink())
            self.assertEqual(buf.getvalue().count("Pruned stale link:"), 2)

        # Full uninstall also prunes dangling links pointing into SKILLS_ROOT.
        os.symlink(deleted_src, stale_abs, target_is_directory=True)
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc = install.main(["--target", str(target_dir), "--uninstall"])
        self.assertEqual(rc, 0)
        self.assertFalse(stale_abs.is_symlink())
        self.assertFalse((target_dir / "lesson").is_symlink())
        self.assertFalse((target_dir / "mentor").is_symlink())
        self.assertTrue(other_dangling.is_symlink())
        self.assertTrue(regular_file.is_file())
        self.assertEqual(buf2.getvalue().count("Pruned stale link:"), 1)

    def test_isolated_linking_warning_and_no_short_circuit(self) -> None:
        target_dir = self.tmp / "skills-target"
        with (
            mock.patch.object(install, "ensure_venv") as mv,
            mock.patch.object(install, "ensure_repopin_tool") as mr,
            mock.patch.object(install, "ensure_vendor_assets") as ma,
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = install.main(["--target", str(target_dir), "--target", str(target_dir), "--skill", "lesson"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            mr.assert_called_once()
            ma.assert_called_once()
            self.assertTrue((target_dir / "lesson").is_symlink())
            self.assertEqual(buf.getvalue().count("Linked:"), 1)

            mv.reset_mock()
            mr.reset_mock()
            ma.reset_mock()
            with redirect_stdout(io.StringIO()):
                rc = install.main(["--target", str(target_dir), "--skill", "mentor"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            mr.assert_called_once()
            ma.assert_called_once()
            for skill in ("mentor", "lesson"):
                self.assertTrue((target_dir / skill).is_symlink())

            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                rc = install.main(["--target", str(target_dir), "--skill", "lesson", "--uninstall"])
            self.assertEqual(rc, 0)
            self.assertIn("Warning: removed lesson", err.getvalue())

            # Conflict on the first skill (lesson) must not short-circuit installing mentor.
            conflict_target = self.tmp / "conflict-target"
            (conflict_target / "lesson").mkdir(parents=True)
            err2 = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err2):
                rc = install.main(["--target", str(conflict_target)])
            self.assertEqual(rc, 1)
            self.assertTrue((conflict_target / "mentor").is_symlink())

    def test_mutually_exclusive_and_invalid_flag_combos(self) -> None:
        for bad_args in (
            ["--setup-only", "--uninstall"],
            ["--setup-only", "--skill", "lesson"],
            ["--setup-only", "--target", str(self.tmp / "t")],
        ):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                install.main(bad_args)
            self.assertEqual(ctx.exception.code, 2)

    def test_vendor_assets_manifest_verification_and_cleanup(self) -> None:
        vendor_dir = self.tmp / "vendor"
        vendor_dir.mkdir()
        (vendor_dir / "stale.js").write_text("old", encoding="utf-8")
        src_dir = self.tmp / "vendor-src"
        src_dir.mkdir()
        content = b"console.log('ok');\n"
        asset_file = src_dir / "ok.js"
        asset_file.write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()
        manifest = self.tmp / "manifest.json"
        manifest.write_text(
            json.dumps([{"file": "ok.js", "url": asset_file.as_uri(), "sha256": sha}]),
            encoding="utf-8",
        )

        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(install, "VENDOR_MANIFEST", manifest):
            with redirect_stdout(io.StringIO()):
                install.ensure_vendor_assets()
            self.assertEqual((vendor_dir / "ok.js").read_bytes(), content)
            self.assertFalse((vendor_dir / "stale.js").exists())

        manifest.write_text(
            json.dumps([{"file": "bad.js", "url": asset_file.as_uri(), "sha256": "0" * 64}]),
            encoding="utf-8",
        )
        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(install, "VENDOR_MANIFEST", manifest):
            with redirect_stdout(io.StringIO()), self.assertRaises(install.InstallError):
                install.ensure_vendor_assets()
            self.assertFalse((vendor_dir / "bad.js").exists())

        manifest.write_text(
            json.dumps([{"file": "../escape.js", "url": asset_file.as_uri(), "sha256": sha}]),
            encoding="utf-8",
        )
        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(install, "VENDOR_MANIFEST", manifest):
            with self.assertRaises(install.InstallError):
                install.ensure_vendor_assets()


if __name__ == "__main__":
    unittest.main()
