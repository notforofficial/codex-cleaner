"""Verify exact macOS Trash destinations and interrupted outcomes."""

import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
import disposal


class MacTrashReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = self.base / ("codex-cleaner-回执 " + uuid4().hex)
        self.source.mkdir()
        self.journal = self.base / "journal"
        self.marker = uuid4().bytes
        (self.source / "marker").write_bytes(self.marker)

    def apply(self, actions):
        return disposal.execute_actions(actions, permanent=False, trash_dir=None, journal_dir=self.journal)

    def test_receipt_decodes_unmodified_path_and_uses_argv(self):
        destination = str(self.base / "new name 中文") + "\n"
        output = base64.b64encode(destination.encode("utf-8")) + b"\n"
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output, b"")) as call:
            self.assertEqual(disposal._mac_trash(self.source), destination)
        self.assertEqual(call.call_args.args[0][-1], str(self.source))
        self.assertNotIn(str(self.source), disposal._MAC_TRASH)

    def test_receipt_loss_after_move_is_unknown_and_stops_batch(self):
        elsewhere = self.base / "simulated-renamed-entry"
        pending = self.base / "untouched"
        pending.write_bytes(b"next")
        def lose_reply(args, **kwargs):
            self.source.rename(elsewhere)
            return subprocess.CompletedProcess(args, -11, b"", b"")
        with patch.object(sys, "platform", "darwin"), patch.object(subprocess, "run", side_effect=lose_reply) as call:
            with self.assertRaisesRegex(RuntimeError, "already have completed"):
                self.apply([("project", self.source), ("archive", pending)])
        call.assert_called_once()
        record = json.loads(next(self.journal.glob("*.json")).read_text())
        first, second = record["actions"]
        self.assertEqual(record["state"], "interrupted")
        self.assertEqual(first["status"], "unknown")
        self.assertIsNone(first["destination"])
        self.assertEqual(first["trash_receipt"], {"exit_code": -11, "source_after": "absent", "reported_destination": None})
        self.assertEqual(first["source_identity"]["inode"], elsewhere.stat().st_ino)
        self.assertEqual(second["status"], "pending")
        self.assertTrue(pending.exists())

    def test_unconfirmed_report_without_move_records_source_presence(self):
        failure = subprocess.CompletedProcess([], 0, b"invalid-receipt", b"")
        with patch.object(sys, "platform", "darwin"), patch.object(subprocess, "run", return_value=failure):
            with self.assertRaisesRegex(RuntimeError, "confirmed destination"):
                self.apply([("project", self.source)])
        first = json.loads(next(self.journal.glob("*.json")).read_text())["actions"][0]
        self.assertEqual(first["trash_receipt"]["source_after"], "same_entry")
        self.assertEqual(first["status"], "unknown")

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("CODEX_CLEANER_TEST_MACOS_TRASH") == "1",
                         "requires opt-in native macOS Trash access")
    def test_native_move_and_restore_own_marked_directory(self):
        identity = self.source.stat()
        journal = self.apply([("project", self.source)])
        action = json.loads(journal.read_text())["actions"][0]
        self.assertEqual(action["status"], "done")
        dest = Path(action["destination"])
        self.assertTrue(dest.is_absolute())
        self.assertFalse(os.path.lexists(self.source))
        moved = dest.lstat()
        self.assertEqual((moved.st_dev, moved.st_ino), (identity.st_dev, identity.st_ino))
        self.assertEqual((dest / "marker").read_bytes(), self.marker)
        dest.rename(self.source)
        self.assertEqual((self.source / "marker").read_bytes(), self.marker)
        self.assertFalse(os.path.lexists(dest))
