"""Real redirected-directory regressions: NTFS junctions on Windows."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
import archives
import codex_cleaner
import disposal
import path_safety
import workspaces
from link_fixtures import create_directory_link


class PathSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "tasks"
        self.task = self.root / "2026-11-29" / "task"
        self.task.mkdir(parents=True)
        (self.task / "local.txt").write_bytes(b"local")
        self.external = self.base / "external"
        self.external.mkdir()
        self.sentinel = self.external / "sentinel.txt"
        self.sentinel.write_bytes(b"external sentinel must remain unchanged")
        self.trash = self.base / "recovery"
        self.journal = self.home / "codex-cleaner/journals"
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db, db:
            db.executescript("CREATE TABLE threads(id,cwd,archived,source,thread_source); CREATE TABLE project_roots(path);")
        (self.home / ".codex-global-state.json").write_text(json.dumps({
            "thread-projectless-output-directories": {"owner": str(self.task)}
        }))
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home), "CODEX_SQLITE_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.assertEqual(self.sentinel.read_bytes(), b"external sentinel must remain unchanged")
        self.assertEqual((self.task / "local.txt").read_bytes(), b"local")

    def link(self, link, target):
        kind = create_directory_link(self, self.base, link, target, force_junction=os.name == "nt")
        self.assertEqual(kind, "junction" if os.name == "nt" else "symlink")
        self.assertTrue(path_safety.is_redirected(link))
        return link

    def test_name_surrogate_tags_distinguished_from_cloud_placeholders(self):
        for tag in (0xA0000003, 0xA000000C):
            self.assertTrue(path_safety.redirected_stat(SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=tag)))
        for tag in (0, 0x9000001A, 0x9000101A, 0x80000015):
            self.assertFalse(path_safety.redirected_stat(SimpleNamespace(
                st_mode=stat.S_IFREG, st_file_attributes=0x400, st_reparse_tag=tag)))
        self.assertTrue(path_safety.redirected_stat(SimpleNamespace(st_mode=stat.S_IFLNK)))

    def test_cloud_placeholder_attribute_does_not_block_regular_file(self):
        target = self.task / "local.txt"
        original = Path.lstat
        def placeholder(path):
            info = original(path)
            if path == target:
                return SimpleNamespace(**{k: getattr(info, k) for k in
                    ("st_mode", "st_dev", "st_ino", "st_mtime_ns", "st_size")},
                    st_file_attributes=0x400, st_reparse_tag=0x9000001A)
            return info
        with patch.object(Path, "lstat", placeholder):
            self.assertEqual(disposal._identity(target, "archive")[4], 5)

    def test_link_body_and_parent_paths_rejected_before_side_effects(self):
        alias = self.link(self.base / "alias", self.external)
        for label, target in [("project", alias), ("archive", alias / "sentinel.txt")]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                disposal.execute_actions([(label, target)], permanent=False,
                    trash_dir=self.trash, journal_dir=self.journal)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.trash.exists())

    def test_workspace_task_date_and_root_links_are_protected(self):
        inv = workspaces.inventory(self.home, self.root, {})
        task_alias = self.link(self.task.parent / "alias", self.task)
        day_alias = self.link(self.root / "2026-11-28", self.task.parent)
        root_alias = self.link(self.base / "root-alias", self.root)
        for candidate in (task_alias, day_alias / "task", root_alias / "2026-11-29/task"):
            with self.subTest(path=candidate), self.assertRaisesRegex(ValueError, "Linked"):
                inv.check_workspace(candidate, {"owner"})
        with self.assertRaisesRegex(ValueError, "Linked"):
            workspaces.inventory(self.home, root_alias, {}).orphans()
        self.assertEqual([row["path"] for row in inv.orphans()], [str(self.task)])

    def test_recursive_statistics_do_not_follow_directory_links(self):
        alias = self.link(self.task / "redirect", self.external)
        self.assertEqual(codex_cleaner.dir_stats(self.task), (5 + alias.lstat().st_size, 2, 0))
        self.assertEqual(workspaces._stat_files(self.task), (2, 5 + alias.lstat().st_size))
        self.assertEqual(codex_cleaner.dir_stats(alias), (0, 0, 0))
        with self.assertRaises(OSError):
            workspaces._stat_files(alias)

    def test_archive_root_parent_and_recursive_links_mark_incomplete(self):
        archive = self.home / "archived_sessions"
        archive.mkdir()
        meta = {"type": "session_meta", "payload": {"id": "outside", "cwd": str(self.external)}}
        (self.external / "outside.jsonl").write_text(json.dumps(meta))
        self.link(archive / "redirect", self.external)
        self.link(self.base / "archive-alias", self.home)
        for root in (archive, archive / "redirect", self.base / "archive-alias/archived_sessions"):
            with self.subTest(root=root):
                rows, warnings = archives.scan_archive_metadata(root, lambda _: "")
                self.assertEqual(rows, [])
                self.assertTrue(archives.archive_inventory_incomplete(warnings))

    def test_active_rollout_links_block_ownership_without_following(self):
        logs = self.home / "sessions"
        logs.mkdir()
        self.link(logs / "redirect", self.external)
        with patch.object(workspaces, "_read_metadata", side_effect=AssertionError("followed a link")):
            inv = workspaces.inventory(self.home, self.root, {})
        self.assertTrue(any("Linked directory" in message for message in inv.errors))
        self.assertEqual(inv.orphans()[0]["status"], "unknown")

    def test_active_rollout_root_link_blocks_ownership(self):
        self.link(self.home / "sessions", self.external)
        inv = workspaces.inventory(self.home, self.root, {})
        self.assertTrue(any("directory is linked" in message for message in inv.errors))
        self.assertEqual(inv.orphans()[0]["status"], "unknown")

    def test_nested_link_blocks_preview_and_move_including_copy_fallback(self):
        self.link(self.task / "redirect", self.external)
        with self.assertRaisesRegex(ValueError, "Linked cleanup descendant"):
            codex_cleaner.fingerprint(self.task, "project")
        with patch.object(disposal.shutil, "move", side_effect=AssertionError("move must not start")):
            with self.assertRaisesRegex(ValueError, "Linked cleanup descendant"):
                disposal.execute_actions([("project", self.task)], permanent=False,
                    trash_dir=self.trash, journal_dir=self.journal)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.trash.exists())

    def test_link_added_after_preview_is_rejected_before_move(self):
        approved = {self.task: codex_cleaner.fingerprint(self.task, "project")}
        self.link(self.task / "redirect", self.external)
        with self.assertRaisesRegex(ValueError, "Linked cleanup descendant"):
            disposal.execute_actions([("project", self.task)], permanent=False,
                trash_dir=self.trash, journal_dir=self.journal, expected_fingerprints=approved)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.trash.exists())


if __name__ == "__main__":
    unittest.main()
