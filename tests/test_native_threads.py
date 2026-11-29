import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

scripts = Path(__file__).resolve().parents[1] / 'skills/codex-cleaner/scripts'
sys.path.insert(0, str(scripts))
import codex_cleaner
from native_threads import native_plan, delete_native, verify_native_absence


class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.root, self.trash = base/'store', base/'Documents/Codex', base/'trash'
        self.arch = self.home/'archived_sessions'
        self.arch.mkdir(parents=True)
        self.task = self.root/'2026-10-05/sample'
        self.task.mkdir(parents=True)
        self.db = self.home/'state_5.sqlite'
        self.parent, self.child, self.side, self.nested = (str(uuid4()) for _ in range(4))
        self.log = self.arch/'root.jsonl'
        self.log.write_text(json.dumps({'type':'session_meta','payload':{'id':self.parent,'cwd':str(self.task)}}))
        (self.home/'.codex-global-state.json').write_text(json.dumps({'thread-projectless-output-directories':{self.parent:str(self.task)}}))
        self.env = patch.dict(os.environ, {'CODEX_SQLITE_HOME':str(self.home)})
        self.env.start()
        self.addCleanup(self.env.stop)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.executescript('CREATE TABLE threads(id TEXT, archived INTEGER, source TEXT, thread_source TEXT, cwd TEXT, attached_thread_parent_id TEXT, rollout_path TEXT); CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT); CREATE TABLE project_roots(path TEXT);')
            for tid,origin,kind,sideparent in [(self.parent,'vscode','user',None),(self.child,'subagent','subagent',None),(self.side,'vscode','user',self.parent),(self.nested,'subagent','subagent',None)]:
                cwd = str(self.task) if tid == self.parent else str(base/'elsewhere')
                c.execute('INSERT INTO threads VALUES(?,1,?,?,?,?,?)',(tid,origin,kind,cwd,sideparent,str(self.log) if tid==self.parent else None))
            c.executemany('INSERT INTO thread_spawn_edges VALUES(?,?)',[(self.parent,self.child),(self.side,self.nested)])
        self.cli = patch.object(codex_cleaner,'native_command',return_value='/test/codex')
        self.cli.start()
        self.addCleanup(self.cli.stop)

    def command(self, *args):
        out,err=io.StringIO(),io.StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            code=codex_cleaner.main(['--codex-home',str(self.home),'--codex-root',str(self.root),
                                     '--trash-dir',str(self.trash),'clean','--session-ids',self.parent,'--json',*args])
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def erase_scope(self, command, **kwargs):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM threads")
        return subprocess.CompletedProcess(command, 0, "", "")

    def journal(self):
        files = list((self.home / "codex-cleaner" / "journals").glob("*.json"))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text())

    def test_native_scope_lists_nested_and_side_chats_once(self):
        plans=native_plan(self.home,[self.parent,self.child])
        self.assertEqual(plans,{self.parent:sorted([self.child,self.side,self.nested])})

    def test_incompatible_scope_refused(self):
        code,_,_=self.command('--files-only','--delete-thread')
        self.assertNotEqual(code,0)
        self.assertTrue(self.log.exists())

    def test_only_native_has_no_file_actions(self):
        code,preview,_=self.command('--conversation-only','--permanent')
        self.assertEqual(code,0)
        self.assertEqual(preview['plan']['items'],[])
        with patch('native_threads.subprocess.run', side_effect=self.erase_scope) as native:
            code,done,err=self.command('--conversation-only','--permanent','--yes','--expect',preview['expect'])
        self.assertEqual(code,0,err)
        self.assertEqual(native.call_count, 1)
        self.assertEqual(native.call_args.args[0], ['/test/codex', 'delete', self.parent, '--force'])
        self.assertTrue(self.task.is_dir())
        self.assertTrue(self.log.exists())
        manifest=json.loads(Path(done['journal']).read_text())
        self.assertEqual([x['label'] for x in manifest['actions']],['thread'])
        item = manifest["actions"][0]
        self.assertEqual(item["descendant_ids"], sorted([self.child, self.side, self.nested]))
        self.assertEqual(item["cli"], {"status": "exited", "returncode": 0})
        self.assertEqual(item["postcondition"], {"status": "verified_absent", "remaining_ids": []})

    def test_native_plus_recoverable_directory(self):
        code,preview,err=self.command('--target','both','--delete-thread')
        self.assertEqual(code,0,err)
        self.assertFalse(preview['plan']['permanent_files'])
        with patch('native_threads.subprocess.run', side_effect=self.erase_scope) as native:
            code,done,err=self.command('--target','both','--delete-thread','--yes','--expect',preview['expect'])
        self.assertEqual(code,0,err)
        self.assertEqual(native.call_count,1)
        log=json.loads(Path(done['journal']).read_text())
        self.assertEqual([x['label'] for x in log['actions']],['project','thread'])
        self.assertTrue(Path(log['actions'][0]['destination']).is_dir())

    def test_link_change_invalidates_token(self):
        code,preview,err=self.command('--conversation-only','--delete-thread')
        self.assertEqual(code,0,err)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute('DELETE FROM thread_spawn_edges WHERE child_thread_id=?',(self.child,))
        with patch.object(codex_cleaner,'delete_native') as native:
            code,_,_=self.command('--conversation-only','--delete-thread','--yes','--expect',preview['expect'])
        self.assertNotEqual(code,0)
        native.assert_not_called()

    def test_native_rechecks_archived_state_before_invocation(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute('UPDATE threads SET archived=0 WHERE id=?',(self.parent,))
        with patch('native_threads.subprocess.run') as runner, self.assertRaises(ValueError):
            delete_native('/test/codex',self.home,self.parent,[],self.log)
        runner.assert_not_called()

    def test_successful_exit_with_remaining_descendant_is_interrupted(self):
        code, preview, err = self.command("--conversation-only", "--delete-thread")
        self.assertEqual(code, 0, err)
        def partial(command, **kwargs):
            pending = self.journal()["actions"][0]
            self.assertEqual(pending["thread_id"], self.parent)
            self.assertEqual(pending["descendant_ids"], sorted([self.side, self.child, self.nested]))
            self.assertEqual(pending["status"], "started")
            self.assertEqual(pending["postcondition"]["status"], "not_checked")
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("DELETE FROM threads WHERE id != ?", (self.nested,))
            return subprocess.CompletedProcess(command, 0, "", "")
        with patch("native_threads.subprocess.run", side_effect=partial) as runner:
            code, _, _ = self.command("--conversation-only", "--delete-thread", "--yes", "--expect", preview["expect"])
            self.assertNotEqual(code, 0)
            record = self.journal()
            self.assertEqual(record["state"], "interrupted")
            item = record["actions"][0]
            self.assertEqual(item["status"], "failed")
            self.assertEqual(item["cli"]["returncode"], 0)
            evidence = {"status": "still_present", "remaining_ids": [self.nested]}
            self.assertEqual(item["postcondition"], evidence)
            self.assertEqual(verify_native_absence(self.home, item["thread_id"], item["descendant_ids"],
                                                  expected_index=item["index"]), evidence)
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("DELETE FROM threads WHERE id = ?", (self.nested,))
            observed = verify_native_absence(self.home, item["thread_id"], item["descendant_ids"])
            self.assertEqual(observed, {"status": "verified_absent", "remaining_ids": []})
            self.assertEqual(runner.call_count, 1)

    def test_unavailable_index_after_cli_success_is_unverifiable(self):
        _, preview, _ = self.command("--conversation-only", "--delete-thread")
        def unqueryable(command, **kwargs):
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("ALTER TABLE threads RENAME TO incompatible_threads")
            return subprocess.CompletedProcess(command, 0, "", "")
        with patch("native_threads.subprocess.run", side_effect=unqueryable) as runner:
            code, _, _ = self.command("--conversation-only", "--delete-thread", "--yes", "--expect", preview["expect"])
            self.assertEqual(runner.call_count, 1)
        self.assertNotEqual(code, 0)
        record = self.journal()
        self.assertEqual(record["state"], "interrupted")
        receipt = record["actions"][0]
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["postcondition"]["status"], "unverifiable")
        self.assertNotIn("remaining_ids", receipt["postcondition"])

    def test_replaced_current_index_cannot_prove_deletion(self):
        _, preview, _ = self.command("--conversation-only", "--delete-thread")
        def switch_index(command, **kwargs):
            with closing(sqlite3.connect(self.home / "state_6.sqlite")) as db, db:
                db.execute("CREATE TABLE threads(id TEXT)")
            return subprocess.CompletedProcess(command, 0, "", "")
        with patch("native_threads.subprocess.run", side_effect=switch_index) as runner:
            code, _, _ = self.command("--conversation-only", "--delete-thread", "--yes", "--expect", preview["expect"])
            self.assertNotEqual(code, 0)
            item = self.journal()["actions"][0]
            self.assertEqual(item["postcondition"]["status"], "unverifiable")
            self.assertEqual(item["index"]["name"], "state_5.sqlite")
            recheck = verify_native_absence(self.home, item["thread_id"], item["descendant_ids"],
                                            expected_index=item["index"])
            self.assertEqual(recheck["status"], "unverifiable")
            self.assertEqual(runner.call_count, 1)

    def test_failed_cli_can_leave_verified_absence(self):
        _, preview, _ = self.command("--conversation-only", "--delete-thread")
        def errored(command, **kwargs):
            self.erase_scope(command)
            return subprocess.CompletedProcess(command, 1, "", "error after deletion")
        with patch("native_threads.subprocess.run", side_effect=errored) as runner:
            code, _, _ = self.command("--conversation-only", "--delete-thread", "--yes", "--expect", preview["expect"])
            self.assertEqual(runner.call_count, 1)
        self.assertNotEqual(code, 0)
        receipt = self.journal()["actions"][0]
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["cli"]["returncode"], 1)
        self.assertEqual(receipt["postcondition"]["status"], "verified_absent")

    def test_copied_transcript_does_not_authorize_native_deletion(self):
        copy = self.home/'copied-archive.jsonl'
        copy.write_bytes(self.log.read_bytes())
        with self.assertRaisesRegex(ValueError, 'different copy'):
            native_plan(self.home,[self.parent],{self.parent:copy})
