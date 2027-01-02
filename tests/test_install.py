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

    def test_discover_targets(self) -> None:
        home = self.tmp / "home"
        home.mkdir()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            self.assertEqual(install.discover_targets([], home), [home / ".agents" / "skills"])
            (home / ".gemini").mkdir()
            self.assertEqual(install.discover_targets([], home), [home / ".agents" / "skills"])
            (home / ".gemini" / "config").mkdir()
            (home / ".claude").mkdir()
            self.assertEqual(
                install.discover_targets([], home),
                [home / ".agents" / "skills", home / ".claude" / "skills", home / ".gemini" / "config" / "skills"],
            )

        custom_claude = self.tmp / "custom-claude"
        custom_claude.mkdir()
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(custom_claude)}):
            self.assertEqual(
                install.discover_targets([], home),
                [home / ".agents" / "skills", custom_claude / "skills", home / ".gemini" / "config" / "skills"],
            )
        custom = self.tmp / "custom-target"
        self.assertEqual(install.discover_targets([str(custom), str(custom)], home), [custom])

    def test_install_uninstall_pruning_and_conflicts(self) -> None:
        target = self.tmp / "skills-target"
        target.mkdir()
        deleted = install.SKILLS_ROOT / "deleted-skill"
        stale_abs = target / "stale-abs"
        stale_rel = target / "stale-rel"
        other_dangling = target / "other-dangling"
        os.symlink(deleted, stale_abs, target_is_directory=True)
        os.symlink(os.path.relpath(deleted, target), stale_rel, target_is_directory=True)
        os.symlink(self.tmp / "elsewhere-missing", other_dangling, target_is_directory=True)
        (target / "keep.txt").write_text("keep\n", encoding="utf-8")

        with mock.patch.object(install, "ensure_venv") as mv, mock.patch.object(install, "ensure_vendor_assets") as ma:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = install.main(["--target", str(target), "--target", str(target), "--skill", "mentor"])
            self.assertEqual(rc, 0)
            mv.assert_called_once()
            ma.assert_called_once()
            self.assertEqual(buf.getvalue().count("Linked: "), 2)
            self.assertEqual(buf.getvalue().count("Pruned stale link:"), 2)
            self.assertTrue((target / "mentor").is_symlink() and (target / "lesson").is_symlink())
            self.assertTrue(install.points_to_src(target / "lesson", install.SKILLS_ROOT / "lesson"))
            self.assertTrue(other_dangling.is_symlink() and (target / "keep.txt").is_file())

            # Selective uninstall warns about broken dependent; relative symlink matches src.
            rel_lesson = target / "rel-lesson"
            os.symlink(os.path.relpath(install.SKILLS_ROOT / "lesson", target), rel_lesson, target_is_directory=True)
            self.assertTrue(install.points_to_src(rel_lesson, install.SKILLS_ROOT / "lesson"))
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                self.assertEqual(install.main(["--target", str(target), "--skill", "lesson", "--uninstall"]), 0)
            self.assertIn("Warning: removed lesson", err.getvalue())

            # Full uninstall prunes dangling repo links and leaves unrelated entries untouched.
            os.symlink(deleted, stale_abs, target_is_directory=True)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(install.main(["--target", str(target), "--uninstall"]), 0)
            self.assertFalse(stale_abs.is_symlink() or (target / "mentor").is_symlink())
            self.assertTrue(other_dangling.is_symlink() and (target / "keep.txt").is_file())

            # Conflict on lesson must not short-circuit installing mentor.
            conflict = self.tmp / "conflict"
            (conflict / "lesson").mkdir(parents=True)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(install.main(["--target", str(conflict)]), 1)
            self.assertTrue((conflict / "mentor").is_symlink())

    def test_vendor_assets_manifest(self) -> None:
        vendor_dir = self.tmp / "vendor"
        vendor_dir.mkdir()
        (vendor_dir / "stale.js").write_text("old", encoding="utf-8")
        asset = self.tmp / "ok.js"
        content = b"console.log('ok');\n"
        asset.write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()
        manifest = self.tmp / "manifest.json"

        with mock.patch.object(install, "VENDOR_DIR", vendor_dir), mock.patch.object(install, "VENDOR_MANIFEST", manifest):
            manifest.write_text(json.dumps([{"file": "ok.js", "url": asset.as_uri(), "sha256": sha}]), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                install.ensure_vendor_assets()
            self.assertEqual((vendor_dir / "ok.js").read_bytes(), content)
            self.assertFalse((vendor_dir / "stale.js").exists())

            for entry in (
                {"file": "bad.js", "url": asset.as_uri(), "sha256": "0" * 64},
                {"file": "../escape.js", "url": asset.as_uri(), "sha256": sha},
            ):
                manifest.write_text(json.dumps([entry]), encoding="utf-8")
                with redirect_stdout(io.StringIO()), self.assertRaises(install.InstallError):
                    install.ensure_vendor_assets()
            self.assertFalse((vendor_dir / "bad.js").exists())


if __name__ == "__main__":
    unittest.main()
