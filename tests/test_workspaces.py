import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from link_fixtures import create_directory_link

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
from workspaces import inventory, state_path


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(self.sandbox.cleanup)
        override = patch.dict(os.environ, {"CODEX_SQLITE_HOME": ""})
        override.start()
        self.addCleanup(override.stop)
        self.base = Path(self.sandbox.name).resolve(strict=True)
        self.home = self.base / "state"
        self.home.mkdir()
        self.root = self.base / "Documents/Codex"
        self.task = self.root / "2026-11-01" / "task"
        self.task.mkdir(parents=True)
        self.store = self.home / "state_5.sqlite"
        self.execute("CREATE TABLE threads(id,cwd,archived,source,thread_source)")
        self.execute("CREATE TABLE project_roots(path)")
        self.map({"owner": str(self.task)})

    def execute(self, sql, values=()):
        with closing(sqlite3.connect(self.store)) as c, c:
            c.execute(sql, values)

    def map(self, mapping):
        (self.home / ".codex-global-state.json").write_text(json.dumps({
            "electron-owner-value:thread-projectless-output-directories:account": mapping
        }))

    def row(self, tid, path, archived=0, source="vscode", kind="user"):
        self.execute("INSERT INTO threads VALUES(?,?,?,?,?)", (tid, str(path), archived, source, kind))

    def inv(self, archives=None):
        return inventory(self.home, self.root, archives or {})

    def test_absent_recorded_owner_and_files(self):
        (self.task / "outputs").mkdir()
        (self.task / "outputs" / "a.png").write_bytes(b"abc")
        (self.task / ".DS_Store").write_bytes(b"Finder metadata")
        self.row("helper", self.task, source='{"subagent":{"other":"guardian"}}', kind="guardian_review")
        inv = self.inv()
        inv.check_workspace(self.task, set())
        self.assertEqual((inv.orphans()[0]["files"], inv.orphans()[0]["bytes"]), (1, 3))
        self.assertEqual(inv.orphans()[0]["status"], "orphan")

    def test_archive_allowed_only_when_selected(self):
        self.row("owner", self.task, 1)
        inv = self.inv({str(self.task): {"owner"}})
        inv.check_workspace(self.task, {"owner"})
        with self.assertRaises(ValueError):
            inv.check_workspace(self.task, {"another"})
        with self.assertRaises(ValueError):
            inv.check_workspace(self.task, set())
        self.assertFalse(inv.orphans())

    def test_active_owner_protected_even_selected(self):
        self.row("owner", self.task)
        inv = self.inv()
        with self.assertRaisesRegex(ValueError, "active"):
            inv.check_workspace(self.task, {"owner"})
        self.assertFalse(inv.orphans())

    def test_other_conversation_in_nested_dir_and_archive_overlap(self):
        child = self.task / "work"
        child.mkdir()
        self.row("other", child)
        with self.assertRaisesRegex(ValueError, "Another conversation"):
            self.inv().check_workspace(self.task, {"owner"})
        self.execute("DELETE FROM threads")
        with self.assertRaisesRegex(ValueError, "Another conversation"):
            self.inv({str(self.task): {"owner","other"}}).check_workspace(self.task, {"owner"})

    def test_real_workspace_without_dedicated_owner_proof_is_unknown(self):
        self.map({})
        self.row("owner", self.task, 1)
        with self.assertRaisesRegex(ValueError, "No recorded"):
            self.inv().check_workspace(self.task, {"owner"})
        self.execute("DELETE FROM threads")
        self.assertEqual(self.inv().orphans()[0]["status"], "unknown")

    def test_raw_and_registered_root_and_link_paths_protected(self):
        day = self.task.parent
        for p in [self.root, day, day / ".." / day.name / self.task.name]:
            with self.assertRaises(ValueError):
                self.inv().check_workspace(p, {"owner"})
        alias = day / "alias"
        kind = create_directory_link(self, self.base, alias, self.task)
        self.assertIn(kind, ("symlink", "junction"))
        with self.assertRaisesRegex(ValueError, "Linked"):
            self.inv().check_workspace(alias, {"owner"})
        for parent in (self.root, day, self.task, self.task / "project"):
            self.execute("DELETE FROM project_roots")
            self.execute("INSERT INTO project_roots VALUES(?)", (str(parent),))
            with self.assertRaisesRegex(ValueError, "registered"):
                self.inv().check_workspace(self.task, {"owner"})

    def test_moved_root_and_multiple_owners(self):
        self.row("owner", self.root / "other", 1)
        self.assertEqual(self.inv().output_for("owner"), self.task)
        self.map({"owner": str(self.task), "second": str(self.task)})
        with self.assertRaisesRegex(ValueError, "Multiple"):
            self.inv().check_workspace(self.task, {"owner","second"})

    def test_readonly_current_desktop_catalog_and_sqlite_settings(self):
        (self.home / ".codex-global-state.json").unlink()
        with closing(sqlite3.connect(self.home / ".codex-global-state.sqlite")) as db, db:
            db.execute("CREATE TABLE settings(scope,key,value)")
            db.execute("INSERT INTO settings VALUES(?,?,?)", ("global", "thread-projectless-output-directories",
                                                              json.dumps({"owner": str(self.task)})))
        self.assertEqual(self.inv().orphans()[0]["status"], "orphan")
        (self.home / "sqlite").mkdir()
        with closing(sqlite3.connect(self.home / "sqlite/codex.db")) as db, db:
            db.execute("CREATE TABLE local_thread_catalog(host_id,thread_id,cwd)")
            db.execute("INSERT INTO local_thread_catalog VALUES('local','other',?)", (str(self.task),))
        with self.assertRaisesRegex(ValueError, "Another conversation"):
            self.inv().check_workspace(self.task, {"owner"})
        self.assertFalse(self.inv().orphans())

    def test_missing_or_unknown_state_blocks_cleanup(self):
        self.store.unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.inv().check_workspace(self.task, set())
        self.assertEqual(self.inv().orphans()[0]["status"], "unknown")
        self.execute("CREATE TABLE unknown_table(x)")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.inv().check_workspace(self.task, set())

    def test_folded_name_alone_does_not_prove_physical_ownership(self):
        peer = self.task.with_name(self.task.name.upper())
        if peer.exists():
            # Ordinary macOS volumes are case-insensitive; create a second inode
            # and force exactly the same index collision as case-sensitive APFS.
            peer = self.task.with_name("physically-separate")
        peer.mkdir()
        import workspaces
        original_key = workspaces._key
        def folded(path):
            return original_key(self.task) if path == peer else original_key(path)
        with patch.object(workspaces, "_key", folded):
            inv = self.inv()
            inv.check_workspace(self.task, set())
            with self.assertRaisesRegex(ValueError, "physical directory"):
                inv.check_workspace(peer, set())
            peer.rmdir()
            (self.home / ".codex-global-state.json.bak").write_text(json.dumps({
                "thread-projectless-output-directories": {"owner": str(peer)}
            }))
            with self.assertRaisesRegex(ValueError, "physical directory"):
                self.inv().check_workspace(self.task, set())

    def test_thread_started_at_workspace_root_does_not_claim_each_task(self):
        self.row("root-user", self.root)
        self.inv().check_workspace(self.task, set())

    def test_unindexed_active_rollout_blocks_orphan(self):
        logs = self.home / "sessions/2026/11/01"
        logs.mkdir(parents=True)
        (logs / "rollout-late-index.jsonl").write_text(json.dumps(
            {"type":"session_meta", "payload":{"id":"owner", "cwd":str(self.task)}}
        ))
        inv = self.inv()
        self.assertFalse(inv.orphans())
        with self.assertRaisesRegex(ValueError, "active conversation"):
            inv.check_workspace(self.task, set())

    def test_unreadable_unindexed_rollout_makes_ownership_incomplete(self):
        logs = self.home / "sessions"
        logs.mkdir()
        (logs / "rollout-unknown.jsonl").write_text("truncated")
        inv = self.inv()
        self.assertEqual(inv.orphans()[0]["status"], "unknown")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            inv.check_workspace(self.task, set())

    def test_indexed_compressed_helper_does_not_require_a_decoder(self):
        logs = self.home / "sessions/2026/11/01"
        logs.mkdir(parents=True)
        tid = "00112233-aabb-ccdd-eeff-001122334455"
        self.row(tid, self.task, source='{"subagent":{"other":"guardian"}}', kind="guardian_review")
        (logs / f"rollout-2026-11-01-{tid}.jsonl.zst").write_bytes(b"handle-by-index")
        with patch("workspaces._read_metadata", side_effect=AssertionError("indexed file was decoded")):
            self.inv().check_workspace(self.task, set())

    def test_orphan_id_still_in_archive_with_missing_cwd(self):
        inv = self.inv({"": {"owner"}})
        self.assertEqual(inv.owner_ids(self.task), {"owner"})
        self.assertFalse(inv.orphans())
        with self.assertRaisesRegex(ValueError, "still present"):
            inv.check_workspace(self.task, set())

    def test_worker_of_live_parent_protects_a_different_workspace(self):
        self.row("other-user", self.root / "other")
        self.row("worker", self.task, source=json.dumps({
            "subagent": {"thread_spawn": {"parent_thread_id": "other-user"}}
        }), kind="subagent")
        with self.assertRaisesRegex(ValueError, "Another conversation"):
            self.inv().check_workspace(self.task, {"owner"})
        self.assertFalse(self.inv().orphans())

    def test_historical_only_settings_are_insufficient_for_writing(self):
        (self.home / ".codex-global-state.json").rename(self.home / ".codex-global-state.json.bak")
        inv = self.inv()
        self.assertEqual(inv.owner_ids(self.task), {"owner"})
        with self.assertRaisesRegex(ValueError, "Current desktop"):
            inv.check_workspace(self.task, set())

    def test_latest_numeric_db_and_sqlite_override(self):
        separate = self.home / "secondary"
        separate.mkdir()
        latest = separate / "state_10.sqlite"
        latest.touch()
        (separate / "state_9.sqlite").touch()
        with patch.dict(os.environ, {"CODEX_SQLITE_HOME": str(separate)}):
            self.assertEqual(state_path(self.home), latest)


if __name__ == "__main__":
    unittest.main()
