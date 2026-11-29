import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from link_fixtures import create_directory_link

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "codex-cleaner" / "scripts"))
import disposal


class DisposalTests(unittest.TestCase):
    def setUp(self):
        raw = tempfile.TemporaryDirectory()
        self.addCleanup(raw.cleanup)
        self.root = Path(raw.name).resolve()
        self.trash = self.root / "trash"
        self.journal = self.root / "journal"
        self.project = self.root / "test-project"
        self.project.mkdir()
        (self.project / "result.txt").write_text("example")
        self.archive = self.root / "test.jsonl"
        self.archive.write_text("example transcript")
        self.actions = [("project", self.project), ("archive", self.archive)]

    def run_actions(self, actions, **options):
        return disposal.execute_actions(actions, **{
            "permanent": False, "trash_dir": self.trash, "journal_dir": self.journal, **options,
        })

    def read_journal(self):
        files = list(self.journal.glob("*.json"))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text())

    def test_records_each_source_and_recoverable_destination(self):
        manifest = self.run_actions(self.actions)
        record = json.loads(manifest.read_text())
        self.assertEqual(record["state"], "done")
        first, second = record["actions"]
        self.assertEqual([first["status"], second["status"]], ["done", "done"])
        self.assertEqual(first["source"], str(self.project))
        self.assertEqual((Path(first["destination"]) / "result.txt").read_text(), "example")
        self.assertEqual(Path(second["destination"]).read_text(), "example transcript")

    def test_native_trash_records_actual_destination(self):
        moved = self.root / "native-trash-example"
        def native(source):
            source.rename(moved)
            return str(moved)
        with patch.object(disposal.sys, "platform", "darwin"), patch.object(disposal, "_mac_trash", native):
            self.run_actions([self.actions[0]], trash_dir=None)
        self.assertEqual(self.read_journal()["actions"][0]["destination"], str(moved))

    def test_portable_trash_defaults_to_private_folder(self):
        with patch.object(disposal.sys, "platform", "linux"), patch.object(Path, "home", return_value=self.root):
            self.run_actions([self.actions[1]], trash_dir=None)
        dest = Path(self.read_journal()["actions"][0]["destination"])
        self.assertEqual(dest.parent, self.root / "Documents" / "Codex_Trash")
        self.assertTrue(dest.is_file())

    def test_windows_default_uses_shell_for_whole_directory_and_records_evidence(self):
        recycled = self.root / "fake-shell-recycle-item"
        evidence = {"destination": str(recycled), "original_path": str(self.project),
                    "pre_flags": 0x80, "aborted": False, "verified": True}
        def shell(source):
            self.assertEqual(source, self.project)
            source.rename(recycled)
            return evidence
        with patch.object(disposal.sys, "platform", "win32"), patch.object(disposal, "_windows_trash", side_effect=shell) as native:
            self.run_actions([self.actions[0]], trash_dir=None)
        native.assert_called_once_with(self.project)
        record = self.read_journal()
        self.assertEqual(record["mode"], "windows-recycle-bin")
        self.assertEqual(record["actions"][0]["recycle"], evidence)
        self.assertEqual(record["actions"][0]["destination"], str(recycled))
        self.assertEqual((recycled / "result.txt").read_text(), "example")

    def test_windows_cancel_stops_batch_without_private_or_permanent_fallback(self):
        error = OSError("Shell cancelled instead of permanently deleting")
        error.evidence = {"aborted": True, "pre_flags": 0}
        with patch.object(disposal.sys, "platform", "win32"), patch.object(disposal, "_windows_trash", side_effect=error), patch.object(disposal.shutil, "rmtree", side_effect=AssertionError("permanent fallback")), patch.object(disposal.shutil, "move", side_effect=AssertionError("private fallback")):
            with self.assertRaisesRegex(RuntimeError, "0/2"):
                self.run_actions(self.actions, trash_dir=None)
        record = self.read_journal()
        self.assertEqual(record["state"], "interrupted")
        self.assertEqual([a["status"] for a in record["actions"]], ["failed", "pending"])
        self.assertEqual(record["actions"][0]["recycle"], error.evidence)
        self.assertTrue((self.project / "result.txt").is_file())
        self.assertTrue(self.archive.is_file())
        self.assertFalse(self.trash.exists())

    def test_windows_explicit_private_destination_bypasses_shell(self):
        with patch.object(disposal.sys, "platform", "win32"), patch.object(disposal, "_windows_trash", side_effect=AssertionError("unexpected Shell call")):
            self.run_actions([self.actions[0]])
        record = self.read_journal()
        self.assertEqual(record["mode"], "private-trash")
        self.assertEqual(Path(record["actions"][0]["destination"]).parent, self.trash)

    def test_windows_explicit_permanent_bypasses_shell(self):
        with patch.object(disposal.sys, "platform", "win32"), patch.object(disposal, "_windows_trash", side_effect=AssertionError("unexpected Shell call")):
            self.run_actions([self.actions[1]], permanent=True, trash_dir=None)
        self.assertFalse(self.archive.exists())
        self.assertTrue(self.project.is_dir())
        self.assertEqual(self.read_journal()["mode"], "permanent")

    def test_second_move_failure_preserves_recovery_state(self):
        import shutil
        move = shutil.move
        def fail_second(src, dst):
            if src == str(self.archive):
                journal = self.read_journal()
                self.assertEqual([i["status"] for i in journal["actions"]], ["done", "started", "pending"])
                raise PermissionError("simulated locked file")
            return move(src, dst)
        with patch.object(disposal.shutil, "move", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "1/3.*journal"):
                self.run_actions(self.actions, thread_ids=["thread-a"], delete_thread=lambda t: self.fail(t))
        first, failed, pending = self.read_journal()["actions"]
        self.assertEqual([first["status"], failed["status"], pending["status"]], ["done", "failed", "pending"])
        self.assertTrue(Path(first["destination"]).is_dir())
        self.assertTrue(self.archive.exists())

    def test_native_deletion_preserves_file_scope_and_partial_failure(self):
        calls = []
        def native(thread_id):
            calls.append(thread_id)
            if thread_id == "thread-b":
                raise OSError("simulated offline service")
        with self.assertRaisesRegex(RuntimeError, "2/3.*journal"):
            self.run_actions([self.actions[0]], thread_ids=["thread-a", "thread-b"], delete_thread=native)
        self.assertEqual(calls, ["thread-a", "thread-b"])
        file_action, first, second = self.read_journal()["actions"]
        self.assertTrue(Path(file_action["destination"]).is_dir())
        self.assertEqual(first["disposition"], "native-permanent-delete")
        self.assertEqual(first["status"], "done")
        self.assertEqual(second["status"], "failed")
        self.assertTrue(self.archive.exists())

    def test_thread_only_requires_native_handler(self):
        with self.assertRaises(ValueError):
            self.run_actions([], thread_ids=["only"])
        ids = []
        self.run_actions([], thread_ids=["only"], delete_thread=ids.append)
        self.assertEqual(ids, ["only"])
        self.assertTrue(self.project.is_dir())

    def test_sensitive_directories_and_invalid_types_rejected_before_first_action(self):
        for settings in [{"journal_dir": self.project / "journal"}, {"trash_dir": self.project / "trash"}]:
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.run_actions(self.actions, **settings)
        with self.assertRaises(ValueError):
            self.run_actions([self.actions[0], ("project", self.archive)])
        with self.assertRaises(ValueError):
            self.run_actions([self.actions[0], ("archive", self.project / "result.txt")])
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.trash.exists())
        self.assertFalse(self.journal.exists())

    def test_symbolic_link_paths_are_refused(self):
        link = self.root / "linked-project"
        kind = create_directory_link(self, self.root, link, self.project)
        self.assertIn(kind, ("symlink", "junction"))
        with self.assertRaises(ValueError):
            self.run_actions([("project", link)])
        with self.assertRaises(ValueError):
            self.run_actions([("archive", link / "result.txt")])
        self.assertTrue((self.project / "result.txt").is_file())
        self.assertFalse(self.journal.exists())

    def test_replacement_after_checkpoint_is_refused(self):
        old_checkpoint = disposal._checkpoint
        def change_path(manifest, record):
            old_checkpoint(manifest, record)
            if record["state"] == "prepared":
                self.project.rename(self.root / "original")
                self.project.mkdir()
        with patch.object(disposal, "_checkpoint", change_path):
            with self.assertRaisesRegex(RuntimeError, "changed since preflight"):
                self.run_actions([self.actions[0]])
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.trash.exists())

    def test_approval_fingerprints_preflight_entire_batch(self):
        preview = {p: disposal._identity(p, label) for label, p in self.actions}
        self.archive.write_text("updated since the preview")
        with self.assertRaisesRegex(ValueError, "changed since preview"):
            self.run_actions(self.actions, expected_fingerprints=preview)
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.journal.exists())
        with self.assertRaisesRegex(ValueError, "not confirmed"):
            self.run_actions([self.actions[0]], expected_fingerprints={})

    def test_rechecks_approved_identity_after_final_ownership_callback(self):
        preview = {p: disposal._identity(p, label) for label, p in self.actions}
        checked = []
        def refresh(label, source):
            checked.append((label, source))
            if label == "archive":
                source.write_text("updated after the batch began")
        with self.assertRaisesRegex(RuntimeError, "changed since preflight"):
            self.run_actions(self.actions, expected_fingerprints=preview, before_file=refresh)
        self.assertEqual(checked, self.actions)
        self.assertTrue(self.archive.is_file())
        self.assertEqual([i["status"] for i in self.read_journal()["actions"]], ["done", "failed"])

    def test_permanent_file_action_does_not_move_or_delete_other_files(self):
        self.run_actions([self.actions[1]], permanent=True)
        self.assertFalse(self.archive.exists())
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.trash.exists())
        self.assertEqual(self.read_journal()["actions"][0]["disposition"], "permanent")
