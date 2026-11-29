"""Read-only inventory assertions using isolated, synthetic Codex directories."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
import codex_cleaner
import workspaces


class ScanStatisticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "codex-home"
        self.archives = self.home / "archived_sessions"
        self.archives.mkdir(parents=True)
        self.root = self.base / "tasks"
        self.task = self.root / "2026-11-01" / "example"
        self.task.mkdir(parents=True)
        self.store = self.home / "state_5.sqlite"
        with closing(sqlite3.connect(self.store)) as db, db:
            db.executescript("CREATE TABLE threads(id,cwd,archived,source,thread_source); CREATE TABLE project_roots(path);")
        self.map({"first": str(self.task)})
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home), "CODEX_SQLITE_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def map(self, owners):
        (self.home / ".codex-global-state.json").write_text(json.dumps({"thread-projectless-output-directories": owners}))

    def archive(self, tid, cwd):
        (self.archives / (tid + ".jsonl")).write_text(json.dumps({
            "type": "session_meta", "payload": {"id": tid, "cwd": str(cwd), "title": "Inventory example"},
        }) + "\n")
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("INSERT INTO threads VALUES(?,?,1,'vscode','user')", (tid, str(cwd)))

    def scan(self, command, json_output=True):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as err:
            opts = ["--codex-home", str(self.home), "--codex-root", str(self.root), command]
            self.assertEqual(codex_cleaner.main(opts + (["--json"] if json_output else [])), 0, err.getvalue())
        return json.loads(output.getvalue()) if json_output else output.getvalue()

    def test_original_cwd_and_verified_measurement_are_distinct(self):
        outside = self.base / "separate-project"
        outside.mkdir()
        self.archive("first", outside)
        (self.task / "example.txt").write_bytes(b"hello")
        row = self.scan("scan")[0]
        self.assertEqual(row["cwd"], str(outside))
        self.assertEqual(row["cwd_stats_status"], "not_measured")
        self.assertEqual(row["project_size_bytes"], 0)  # Legacy cwd-only counter.
        self.assertEqual(row["verified_task_dir"], str(self.task))
        self.assertEqual(row["statistics"], {
            "source": "verified_task_dir", "path": str(self.task), "status": "measured",
            "bytes": 5, "files": 1, "dirs": 0, "reason": None,
        })
        self.assertFalse((self.home / "codex-cleaner/journals").exists())

    def test_unknown_and_empty_are_distinct_and_shared_cwd_is_walked_once(self):
        self.map({})
        self.archive("a", self.task)
        self.archive("b", self.task)
        self.archive("c", self.root / "missing")
        with patch.object(codex_cleaner, "directory_statistics", wraps=workspaces.directory_statistics) as count:
            rows = {row["session_id"]: row for row in self.scan("scan")}
        self.assertEqual(count.call_count, 2)
        self.assertEqual(rows["a"]["shared_project_count"], 2)
        self.assertIsNone(rows["a"]["verified_task_dir"])
        self.assertEqual(rows["a"]["statistics"]["source"], "cwd")
        self.assertEqual(rows["a"]["statistics"]["bytes"], 0)
        self.assertEqual(rows["c"]["statistics"]["status"], "not_measured")
        self.assertIsNone(rows["c"]["statistics"]["bytes"])
        table = self.scan("scan", json_output=False)
        self.assertIn("unknown", table)
        self.assertIn("0 B", table)

    def test_partial_measurement_is_disclosed_in_both_scans(self):
        (self.task / "public.txt").write_bytes(b"pass")
        private = self.task / "blocked"
        private.mkdir()
        real_scandir = os.scandir
        def controlled(path):
            if Path(path) == private:
                raise PermissionError("Unreadable fixture")
            return real_scandir(path)
        with patch.object(os, "scandir", side_effect=controlled):
            orphan = self.scan("orphans")["workspaces"][0]
            self.archive("first", self.task)
            scan = self.scan("scan")[0]
        for result in (orphan["statistics"], scan["statistics"]):
            self.assertEqual((result["status"], result["bytes"], result["files"]), ("partial", 4, 1))
            self.assertIn("Unreadable", result["reason"])
        self.assertEqual(orphan["status"], "unknown")
        self.assertIsNone(orphan["bytes"])

    def test_file_links_count_the_link_size_and_hidden_metadata_is_excluded(self):
        outside = self.base / "outside.bin"
        outside.write_bytes(b"x" * 10000)
        (self.task / ".DS_Store").write_bytes(b"Finder metadata")
        alias = self.task / "link"
        try:
            alias.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"file symlinks unavailable: {exc}")
        orphan = self.scan("orphans")["workspaces"][0]
        self.archive("first", self.task)
        scan = self.scan("scan")[0]
        for obj in (orphan, scan):
            self.assertEqual(obj["statistics"]["files"], 1)
            self.assertEqual(obj["statistics"]["bytes"], alias.lstat().st_size)
