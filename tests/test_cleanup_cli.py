import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "codex-cleaner" / "scripts" / "codex_cleaner.py"
OWNER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"


class CleanupCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "codex-home"
        self.archives = self.home / "archived_sessions"
        self.archives.mkdir(parents=True)
        self.root = self.base / "Documents" / "Codex"
        self.task = self.root / "2026-11-01" / "image-task"
        for directory, name, content in [
            ("outputs", "result.txt", "finished result"),
            ("work", "notes.txt", "working notes"),
        ]:
            part = self.task / directory
            part.mkdir(parents=True)
            (part / name).write_text(content, encoding="utf-8")
        self.trash = self.base / "recovery"
        self.journals = self.home / "codex-cleaner" / "journals"
        self.store = self.home / "state_5.sqlite"
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("CREATE TABLE threads(id, cwd, archived, source, thread_source)")
            db.execute("CREATE TABLE project_roots(path)")
        self.map_owners({OWNER: str(self.task)})

    def map_owners(self, owners):
        (self.home / ".codex-global-state.json").write_text(json.dumps({
            "thread-projectless-output-directories": owners,
        }), encoding="utf-8")

    def archive(self, tid, path, sequence=1):
        transcript = self.archives / (tid + ".jsonl")
        transcript.write_text(json.dumps({
            "type": "session_meta", "payload": {"id": tid, "cwd": str(path)},
        }) + "\n", encoding="utf-8")
        mtime = 1700000000 + sequence
        os.utime(transcript, (mtime, mtime))
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("INSERT INTO threads VALUES (?, ?, 1, 'vscode', 'user')", (tid, str(path)))
        return transcript

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--codex-home", str(self.home),
             "--codex-root", str(self.root), "--trash-dir", str(self.trash), *args, "--json"],
            cwd=self.base, capture_output=True, text=True, timeout=30,
            env={**os.environ, "CODEX_HOME": str(self.home), "CODEX_SQLITE_HOME": str(self.home)},
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stderr

    def apply(self, args, token):
        result = self.cli("clean", *args, "--yes", "--expect", token)
        self.assertTrue(result["applied"])
        journal = Path(result["journal"])
        self.assertEqual(journal.parent, self.journals)
        return json.loads(journal.read_text(encoding="utf-8"))["actions"]

    def assert_task_moved(self, actions):
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["source"], str(self.task))
        destination = Path(actions[0]["destination"])
        self.assertEqual(destination.parent, self.trash)
        self.assertFalse(self.task.exists())
        self.assertEqual((destination / "outputs/result.txt").read_text(encoding="utf-8"), "finished result")
        self.assertEqual((destination / "work/notes.txt").read_text(encoding="utf-8"), "working notes")

    def test_numeric_selection_cannot_apply_after_archive_order_changes(self):
        first = self.archive(OWNER, self.task)
        args = ["--index", "1", "--conversation-only"]
        preview = self.cli("clean", *args)
        self.assertEqual(preview["plan"]["selected_ids"], [OWNER])
        second = self.archive(OTHER, self.base / "other", sequence=2)
        self.assertEqual(self.cli("scan")[0]["session_id"], OTHER)
        self.cli("clean", *args, "--expect", preview["expect"], "--yes", ok=False)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertFalse(self.journals.exists())

    def test_platform_default_preview_does_not_apply_or_create_recovery_directory(self):
        transcript = self.archive(OWNER, self.task)
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--codex-home", str(self.home),
             "--codex-root", str(self.root), "clean", "--session-ids", OWNER,
             "--files-only", "--json"], cwd=self.base, capture_output=True,
            text=True, timeout=30,
            env={**os.environ, "CODEX_HOME": str(self.home), "CODEX_SQLITE_HOME": str(self.home)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads(result.stdout)["plan"]
        expected = ("Windows Recycle Bin" if sys.platform == "win32" else
                    "macOS Trash" if sys.platform == "darwin" else str(Path.home() / "Documents/Codex_Trash"))
        self.assertEqual(plan["trash"], expected)
        self.assertEqual([i["path"] for i in plan["items"]], [str(self.task)])
        self.assertFalse(plan["permanent_files"])
        self.assertTrue(transcript.exists())
        self.assertTrue(self.task.is_dir())
        self.assertFalse(self.journals.exists())

    def test_full_id_can_apply_original_preview_after_unrelated_new_archive(self):
        first = self.archive(OWNER, self.task)
        args = ["--session-ids", OWNER, "--conversation-only"]
        token = self.cli("clean", *args)["expect"]
        second = self.archive(OTHER, self.base / "other", sequence=2)
        actions = self.apply(args, token)
        self.assertEqual([a["source"] for a in actions], [str(first)])
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertTrue(self.task.is_dir())

    def test_changing_scope_invalidates_preview_before_any_side_effect(self):
        transcript = self.archive(OWNER, self.task)
        selector = ["--session-ids", OWNER]
        preview = self.cli("clean", *selector, "--files-only")
        self.assertFalse(self.journals.exists())
        self.assertFalse(self.trash.exists())
        self.cli("clean", *selector, "--target", "both", "--yes", "--expect", preview["expect"], ok=False)
        self.assertTrue(transcript.is_file())
        self.assertTrue(self.task.is_dir())
        self.assertFalse(self.journals.exists())
        self.assertFalse(self.trash.exists())

    def test_files_only_moves_whole_task_and_keeps_archive(self):
        transcript = self.archive(OWNER, self.task)
        original = transcript.read_bytes()
        args = ["--session-ids", OWNER, "--files-only"]
        preview = self.cli("clean", *args)
        self.assert_task_moved(self.apply(args, preview["expect"]))
        self.assertEqual(transcript.read_bytes(), original)

    def test_conversation_only_does_not_touch_outside_project(self):
        external = self.base / "unrelated-project"
        external.mkdir()
        source = external / "source.txt"
        source.write_text("project file", encoding="utf-8")
        transcript = self.archive(OWNER, external)
        args = ["--session-ids", OWNER, "--conversation-only"]
        preview = self.cli("clean", *args)
        actions = self.apply(args, preview["expect"])
        self.assertEqual([a["source"] for a in actions], [str(transcript)])
        self.assertTrue(Path(actions[0]["destination"]).is_file())
        self.assertFalse(transcript.exists())
        self.assertEqual(source.read_text(encoding="utf-8"), "project file")
        self.assertTrue(self.task.is_dir())

    def test_orphan_cleanup_moves_whole_task_and_protects_unknown_directory(self):
        unknown = self.task.parent / "unmapped"
        unknown.mkdir()
        listing = self.cli("orphans")["workspaces"]
        self.assertEqual({r["path"]: r["status"] for r in listing},
                         {str(self.task): "orphan", str(unknown): "unknown"})
        self.cli("clean", "--project", str(unknown), ok=False)
        args = ["--project", str(self.task)]
        preview = self.cli("clean", *args)
        self.assertFalse(self.journals.exists())
        self.assert_task_moved(self.apply(args, preview["expect"]))
        self.assertTrue(unknown.is_dir())

    def test_changed_orphan_owner_invalidates_preview(self):
        args = ["--project", str(self.task)]
        preview = self.cli("clean", *args)
        self.map_owners({OTHER: str(self.task)})
        self.cli("clean", *args, "--yes", "--expect", preview["expect"], ok=False)
        self.assertTrue(self.task.is_dir())
        self.assertFalse(self.journals.exists())

    def test_history_cannot_authorize_a_recreated_directory(self):
        self.task.rename(self.base / "original-directory")
        self.task.mkdir()
        fresh = self.task / "new-result.txt"
        fresh.write_text("new contents", encoding="utf-8")
        other = self.task.with_name("current-orphan")
        other.mkdir()
        self.map_owners({OTHER: str(other)})
        for name in (".codex-global-state.json.bak", "..codex-global-state.json.tmp-1"):
            with self.subTest(snapshot=name):
                snapshot = self.home / name
                snapshot.write_text(json.dumps({"thread-projectless-output-directories": {OWNER: str(self.task)}}))
                rows = {row["path"]: row for row in self.cli("orphans")["workspaces"]}
                self.assertEqual(rows[str(self.task)]["status"], "unknown")
                self.assertEqual(rows[str(self.task)]["ids"], [OWNER])
                self.assertIn("historical", rows[str(self.task)]["reason"])
                self.assertEqual(rows[str(other)]["status"], "orphan")
                self.assertIn("historical", self.cli("clean", "--project", str(self.task), ok=False))
                self.assertTrue(self.cli("clean", "--project", str(other))["expect"])
                snapshot.unlink()
        self.assertEqual(fresh.read_text(encoding="utf-8"), "new contents")
        self.assertFalse(self.journals.exists())

    def test_confirmed_directory_loses_current_ownership_before_apply(self):
        args = ["--project", str(self.task)]
        token = self.cli("clean", *args)["expect"]
        (self.home / ".codex-global-state.json").replace(self.home / ".codex-global-state.json.bak")
        self.map_owners({})
        self.assertIn("historical", self.cli("clean", *args, "--yes", "--expect", token, ok=False))
        self.assertTrue((self.task / "outputs/result.txt").is_file())
        self.assertFalse(self.journals.exists())
        self.assertFalse(self.trash.exists())

    def test_archived_selection_still_needs_current_directory_ownership(self):
        transcript = self.archive(OWNER, self.task)
        backup = self.home / ".codex-global-state.json.bak"
        (self.home / ".codex-global-state.json").replace(backup)
        self.map_owners({})
        args = ["--session-ids", OWNER]
        for flags in (["--files-only"], ["--target", "both"]):
            self.assertIn("historical", self.cli("clean", *args, *flags, ok=False))
        preview = self.cli("clean", *args, "--conversation-only")["plan"]
        self.assertEqual([item["path"] for item in preview["items"]], [str(transcript)])
        # A conflicting current owner must still block, but a matching current
        # and historical mapping restores ordinary archived-folder selection.
        self.map_owners({OTHER: str(self.task)})
        self.assertIn("Multiple", self.cli("clean", *args, "--files-only", ok=False))
        self.map_owners({OWNER: str(self.task)})
        preview = self.cli("clean", *args, "--files-only")["plan"]
        self.assertEqual([item["path"] for item in preview["items"]], [str(self.task)])
        self.assertTrue(transcript.exists())
        self.assertFalse(self.journals.exists())

    def test_absent_default_archive_allows_proven_orphan_but_bad_override_blocks(self):
        self.archives.rmdir()
        missing = self.base / "mistyped-archive-directory"
        listing = self.cli("--archive-dir", str(missing), "orphans")
        self.assertEqual([w["status"] for w in listing["workspaces"]], ["unknown"])
        self.cli("--archive-dir", str(missing), "clean", "--project", str(self.task), ok=False)
        self.assertTrue(self.task.is_dir())
        self.assertFalse(self.journals.exists())
        listing = self.cli("orphans")
        self.assertEqual([w["status"] for w in listing["workspaces"]], ["orphan"])
        args = ["--project", str(self.task)]
        self.assert_task_moved(self.apply(args, self.cli("clean", *args)["expect"]))
        self.assertFalse(self.archives.exists())

    def test_archive_cannot_dispose_of_workspace_referenced_by_live_chat(self):
        transcript = self.archive(OWNER, self.task)
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("INSERT INTO threads VALUES (?, ?, 0, 'vscode', 'user')", (OTHER, str(self.task)))
        self.cli("clean", "--session-ids", OWNER, "--files-only", ok=False)
        self.assertTrue(transcript.is_file())
        self.assertTrue(self.task.is_dir())
        self.assertFalse(self.journals.exists())


if __name__ == "__main__":
    unittest.main()
