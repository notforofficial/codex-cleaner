import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
from codex_cleaner import main, scan_sessions


def write_session(
    path: Path,
    session_id: str,
    cwd: Path,
    user_text: str = "Clean old Codex project",
    include_environment_context: bool = False,
) -> None:
    meta = {
        "timestamp": "2026-05-15T00:00:00Z",
        "type": "session_meta",
        "payload": {
            "id": session_id,
            "timestamp": "2026-05-15T00:00:00Z",
            "cwd": str(cwd),
        },
    }
    user_message = {
        "timestamp": "2026-05-15T00:00:01Z",
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": user_text}],
        },
    }
    lines = [json.dumps(meta)]
    if include_environment_context:
        environment_message = {
            "timestamp": "2026-05-15T00:00:00Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "<environment_context>\n  <cwd>C:\\demo</cwd>\n</environment_context>"}],
            },
        }
        lines.append(json.dumps(environment_message))
    lines.append(json.dumps(user_message))
    path.write_text("\n".join(lines), encoding="utf-8")


class ScanSessionsTest(unittest.TestCase):
    def test_scan_sessions_reads_cwd_and_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "2026-05-15" / "demo"
            project.mkdir(parents=True)
            (project / "hello.txt").write_text("hello", encoding="utf-8")

            write_session(archive_dir / "rollout-demo.jsonl", "abc123", project)

            records = scan_sessions(archive_dir)

            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].session_id, "abc123")
            self.assertEqual(records[0].title, "Clean old Codex project")
            self.assertEqual(records[0].cwd, str(project))
            self.assertTrue(records[0].project_exists)
            self.assertEqual(records[0].project_file_count, 1)
            self.assertEqual(records[0].project_size_bytes, 5)

    def test_scan_sessions_marks_shared_projects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "shared"
            project.mkdir(parents=True)

            write_session(archive_dir / "one.jsonl", "one", project)
            write_session(archive_dir / "two.jsonl", "two", project)

            records = scan_sessions(archive_dir)

            self.assertEqual({record.shared_project_count for record in records}, {2})

    def test_scan_sessions_falls_back_to_project_name_for_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "fallback-name"
            project.mkdir(parents=True)

            payload = {
                "timestamp": "2026-05-15T00:00:00Z",
                "type": "session_meta",
                "payload": {"id": "fallback", "timestamp": "2026-05-15T00:00:00Z", "cwd": str(project)},
            }
            (archive_dir / "fallback.jsonl").write_text(json.dumps(payload), encoding="utf-8")

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "fallback-name")

    def test_scan_sessions_skips_environment_context_for_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text="Build a cleanup tool for Codex",
                include_environment_context=True,
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "Build a cleanup tool for Codex")

    def test_scan_sessions_uses_request_after_files_preamble_for_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text="# Files mentioned by the user:\n\n## Report: C:/demo/report.xlsx\n\n## My request for Codex:\nSummarize this report",
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "Summarize this report")

    def test_scan_sessions_supports_english_title_keyword(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text="Create a Windows app for image-based product analysis",
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "Create a Windows app for image-based product analysis")

    def test_scan_sessions_supports_chinese_request_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text="# 用户提到的文件：\n\n## 表格: C:/demo/report.xlsx\n\n## 我的请求：\n汇总这个表格",
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "汇总这个表格")

    def test_scan_sessions_repairs_gbk_mojibake_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)
            expected_title = "\u4f7f\u7528 codex-cleaner \u5e2e\u6211\u626b\u63cf\u5f52\u6863\u5bf9\u8bdd"

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text=expected_title.encode("utf-8").decode("gb18030"),
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, expected_title)

    def test_scan_sessions_repairs_latin1_mojibake_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)
            expected_title = "\u4f7f\u7528 codex-cleaner \u5e2e\u6211\u626b\u63cf\u5f52\u6863\u5bf9\u8bdd"

            write_session(
                archive_dir / "rollout-demo.jsonl",
                "abc123",
                project,
                user_text=expected_title.encode("utf-8").decode("latin1"),
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, expected_title)

    def test_scan_sessions_skips_agents_instructions_for_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive_dir = tmp_path / "archived_sessions"
            archive_dir.mkdir()
            project = tmp_path / "Documents" / "Codex" / "demo"
            project.mkdir(parents=True)

            meta = {
                "timestamp": "2026-05-15T00:00:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "abc123",
                    "timestamp": "2026-05-15T00:00:00Z",
                    "cwd": str(project),
                    "title": "# AGENTS.md instructions for C:\\demo",
                },
            }
            agents_message = {
                "timestamp": "2026-05-15T00:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "# AGENTS.md instructions for C:\\demo\n\n<INSTRUCTIONS>\n# Codex 全局规则\n</INSTRUCTIONS>",
                        }
                    ],
                },
            }
            real_message = {
                "timestamp": "2026-05-15T00:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Fix archived session title scanning"}],
                },
            }
            (archive_dir / "rollout-demo.jsonl").write_text(
                "\n".join(json.dumps(item) for item in (meta, agents_message, real_message)),
                encoding="utf-8",
            )

            records = scan_sessions(archive_dir)

            self.assertEqual(records[0].title, "Fix archived session title scanning")


class CleanSessionsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.home = base / ".codex"
        self.archives = self.home / "archived_sessions"
        self.archives.mkdir(parents=True)
        self.root = base / "Documents" / "Codex"
        self.trash = base / "recovery"
        self.owners = {}
        self.db_path = self.home / "state_5.sqlite"
        sqlite_home = patch.dict(os.environ, {"CODEX_SQLITE_HOME": str(self.home)})
        sqlite_home.start()
        self.addCleanup(sqlite_home.stop)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("CREATE TABLE threads(id, cwd, archived, source, thread_source)")
            db.execute("CREATE TABLE project_roots(path)")

    def create_session(self, tid, folder):
        project = self.root / "2026-05-15" / folder
        project.mkdir(parents=True, exist_ok=True)
        (project / "result.txt").write_text(folder, encoding="utf-8")
        archive = self.archives / (tid + ".jsonl")
        write_session(archive, tid, project)
        self.owners[tid] = str(project)
        (self.home / ".codex-global-state.json").write_text(json.dumps({
            "thread-projectless-output-directories": self.owners,
        }), encoding="utf-8")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("INSERT INTO threads VALUES (?, ?, 1, 'vscode', 'user')", (tid, str(project)))
        return project, archive

    def clean(self, *args, ok=True):
        output = io.StringIO()
        error = io.StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            code = main(["--codex-home", str(self.home), "--codex-root", str(self.root),
                         "--trash-dir", str(self.trash), "clean", *args, "--json"])
        if not ok:
            self.assertNotEqual(code, 0)
            return error.getvalue()
        self.assertEqual(code, 0, error.getvalue())
        return json.loads(output.getvalue())

    def apply(self, *args):
        preview = self.clean(*args)
        result = self.clean(*args, "--yes", "--expect", preview["expect"])
        journal = json.loads(Path(result["journal"]).read_text(encoding="utf-8"))
        self.assertEqual(journal["state"], "done")
        return journal["actions"]

    def test_permanent_files_only_keeps_archive_and_creates_no_recovery_copy(self):
        project, archive = self.create_session("one", "demo")
        original = archive.read_bytes()
        actions = self.apply("--index", "1", "--files-only", "--permanent")
        self.assertEqual([a["disposition"] for a in actions], ["permanent"])
        self.assertFalse(project.exists())
        self.assertEqual(archive.read_bytes(), original)
        self.assertFalse(self.trash.exists())

    def test_permanent_preview_does_not_change_sources_or_create_journal(self):
        project, archive = self.create_session("one", "demo")
        args = ["--index", "1", "--files-only", "--permanent"]
        preview = self.clean(*args)
        self.assertTrue(preview["plan"]["permanent_files"])
        self.assertEqual([i["path"] for i in preview["plan"]["items"]], [str(project)])
        self.clean(*args, "--yes", ok=False)
        self.assertTrue(archive.is_file())
        self.assertEqual((project / "result.txt").read_text(encoding="utf-8"), "demo")
        self.assertFalse(self.trash.exists())
        self.assertFalse((self.home / "codex-cleaner" / "journals").exists())

    def test_multiple_indexes_move_each_archive_and_workspace_once(self):
        project_one, archive_one = self.create_session("one", "first")
        project_two, archive_two = self.create_session("two", "second")
        actions = self.apply("--indexes", "1,2,1")
        sources = [a["source"] for a in actions]
        self.assertCountEqual(sources, list(map(str, [project_one, project_two, archive_one, archive_two])))
        for item in actions:
            self.assertFalse(Path(item["source"]).exists())
            recovered = Path(item["destination"])
            self.assertEqual(recovered.parent, self.trash)
            self.assertTrue(recovered.exists())

    def test_selecting_both_owners_of_shared_workspace_still_blocks_folder_removal(self):
        project, archive_one = self.create_session("one", "shared")
        _, archive_two = self.create_session("two", "shared")
        self.assertIn("Multiple", self.clean("--indexes", "1,2", ok=False))
        self.assertTrue(project.is_dir())
        self.assertTrue(archive_one.is_file())
        self.assertTrue(archive_two.is_file())
        self.assertFalse(self.trash.exists())

    def test_conversation_only_moves_original_transcript_to_recovery(self):
        project, archive = self.create_session("one", "demo")
        original = archive.read_bytes()
        actions = self.apply("--index", "1", "--conversation-only")
        self.assertEqual([a["source"] for a in actions], [str(archive)])
        self.assertFalse(archive.exists())
        self.assertEqual(Path(actions[0]["destination"]).read_bytes(), original)
        self.assertEqual((project / "result.txt").read_text(encoding="utf-8"), "demo")

    def test_files_only_moves_workspace_and_preserves_original_transcript(self):
        project, archive = self.create_session("one", "demo")
        original = archive.read_bytes()
        actions = self.apply("--index", "1", "--files-only")
        self.assertEqual([a["source"] for a in actions], [str(project)])
        self.assertFalse(project.exists())
        self.assertEqual((Path(actions[0]["destination"]) / "result.txt").read_text(encoding="utf-8"), "demo")
        self.assertEqual(archive.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
