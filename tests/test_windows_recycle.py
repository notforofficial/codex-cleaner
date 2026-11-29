"""Recycle-only failure paths; no test here disposes of real user files."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/codex-cleaner/scripts"))
import windows_recycle


PROBE = r'''
using System;
using System.Runtime.InteropServices;
using CodexCleaner;
public class ProbeItem : IShellItem {
    string name;
    public ProbeItem(string name) { this.name=name; }
    public int BindToHandler(IntPtr c,ref Guid h,ref Guid i,out IntPtr r){r=IntPtr.Zero;return -1;}
    public int GetParent(out IShellItem p){p=null;return -1;}
    public int GetDisplayName(uint k,out IntPtr n){n=Marshal.StringToCoTaskMemUni(name);return 0;}
    public int GetAttributes(uint m,out uint a){a=0;return 0;}
    public int Compare(IShellItem o,uint h,out int r){r=0;return 0;}
}
public static class RecyclePolicyProbe {
    public static string Run() {
        string path=@"C:\synthetic-recycle-test\selected";
        var item=new ProbeItem(path);
        var e=new RecycleEvidence{original_path=path};
        var sink=new RecycleSink(e);
        if(sink.PreDeleteItem(0,item)>=0) throw new Exception("Permanent delete not canceled");
        e=new RecycleEvidence{original_path=path};sink=new RecycleSink(e);
        if(sink.PreDeleteItem(0x80,new ProbeItem(path+"-other"))>=0) throw new Exception("Wrong target not canceled");
        e=new RecycleEvidence{original_path=path};sink=new RecycleSink(e);
        if(sink.PreDeleteItem(0x80,item)!=0) throw new Exception("Valid recycle rejected");
        if(sink.PreDeleteItem(0x80,item)>=0) throw new Exception("Duplicate delete not canceled");
        e=new RecycleEvidence{original_path=path};sink=new RecycleSink(e);
        if(sink.PostDeleteItem(0x80,item,0,null)>=0) throw new Exception("Missing recycled item accepted");
        e=new RecycleEvidence{original_path=path};sink=new RecycleSink(e);
        if(sink.PostDeleteItem(0x80,item,unchecked((int)0x80004004),null)>=0) throw new Exception("Cancellation accepted");
        e=new RecycleEvidence{original_path=path};sink=new RecycleSink(e);
        if(sink.PreMoveItem(0,item,item,null)>=0) throw new Exception("Unexpected move accepted");
        uint flags=WindowsRecycle.OperationFlags;
        if((flags & 0x00080000)==0 || (flags & 0x00100000)==0 || (flags & 0x0400)==0) throw new Exception("Required recycle flags missing");
        if((flags & 0x10040000)!=0) throw new Exception("Unexpected elevation flags");
        return "8 callback and flag checks passed";
    }
}
'''


class WindowsRecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "keep.txt").write_text("untouched")
        self.destination = Path(self.source.anchor) / "$Recycle.Bin" / "test-only" / "$Rfixture"

    def evidence(self, **changes):
        value = dict(success=True, original_path=str(self.source), destination=str(self.destination),
                     pre_count=1, post_count=1, delete_item_calls=1, pre_flags=0x80,
                     post_flags=0x80, aborted=False, operation_hresult=0, delete_hresult=0,
                     finish_hresult=0)
        value.update(changes)
        return value

    def test_rejects_cancelled_or_unavailable_operation(self):
        for value in [self.evidence(success=False, error="not recyclable"), self.evidence(aborted=True)]:
            with self.subTest(value=value), self.assertRaises(windows_recycle.RecycleError):
                windows_recycle._validate_result(value, self.source)
        self.assertEqual((self.source / "keep.txt").read_text(), "untouched")

    def test_rejects_missing_or_permanent_delete_callbacks(self):
        for changes in [dict(pre_flags=0), dict(post_flags=0), dict(pre_count=0),
                        dict(post_count=0), dict(delete_item_calls=2), dict(destination=None)]:
            with self.subTest(changes=changes), self.assertRaises(windows_recycle.RecycleError):
                windows_recycle._validate_result(self.evidence(**changes), self.source)

    def test_rejects_failed_operation_delete_or_finish_hresult(self):
        for key in ("operation_hresult", "delete_hresult", "finish_hresult"):
            with self.subTest(key=key), self.assertRaises(windows_recycle.RecycleError):
                windows_recycle._validate_result(self.evidence(**{key: -2147467260}), self.source)

    def test_rejects_wrong_source_and_destination(self):
        for changes in [dict(original_path=str(self.root / "other")), dict(destination=str(self.root / "private"))]:
            with self.subTest(changes=changes), self.assertRaises(windows_recycle.RecycleError):
                windows_recycle._validate_result(self.evidence(**changes), self.source)

    def test_requires_source_absent_and_recycle_destination_present(self):
        with patch.object(Path, "exists", return_value=True), self.assertRaises(windows_recycle.RecycleError):
            windows_recycle._validate_result(self.evidence(), self.source)
        with patch.object(Path, "exists", return_value=False), self.assertRaises(windows_recycle.RecycleError):
            windows_recycle._validate_result(self.evidence(), self.source)

    def test_accepts_complete_verified_evidence(self):
        value = self.evidence()
        with patch.object(Path, "exists", lambda p: p == self.destination):
            self.assertIs(windows_recycle._validate_result(value, self.source), value)

    def test_missing_helper_fails_before_startup(self):
        with patch.object(windows_recycle.sys, "platform", "win32"), patch.object(Path, "is_file", return_value=False), patch.object(windows_recycle.subprocess, "run") as run:
            with self.assertRaises(windows_recycle.RecycleError):
                windows_recycle.recycle(self.source)
            run.assert_not_called()

    def test_timeout_marks_outcome_unknown_without_retry(self):
        with patch.object(windows_recycle.sys, "platform", "win32"), patch.object(Path, "is_file", return_value=True), patch.object(windows_recycle.subprocess, "run", side_effect=subprocess.TimeoutExpired("helper", 120)) as run:
            with self.assertRaisesRegex(windows_recycle.RecycleError, "unknown") as caught:
                windows_recycle.recycle(self.source)
            self.assertEqual(caught.exception.evidence["stage"], "timeout")
            self.assertEqual(run.call_count, 1)

    def test_invalid_protocol_preserves_source_without_retry(self):
        result = subprocess.CompletedProcess([], 0, "not json", "")
        with patch.object(windows_recycle.sys, "platform", "win32"), patch.object(Path, "is_file", return_value=True), patch.object(windows_recycle.subprocess, "run", return_value=result) as run:
            with self.assertRaises(windows_recycle.RecycleError) as caught:
                windows_recycle.recycle(self.source)
            self.assertEqual(caught.exception.evidence["stage"], "protocol")
            self.assertEqual(run.call_count, 1)
        self.assertEqual((self.source / "keep.txt").read_text(), "untouched")

    @unittest.skipUnless(sys.platform == "win32", "Windows COM callback compilation requires Windows")
    def test_real_compiled_callback_cancels_permanent_and_ambiguous_actions(self):
        helper = Path(windows_recycle.__file__).with_suffix(".cs")
        probe = self.root / "policy_probe.cs"
        probe.write_text(PROBE, encoding="utf-8")
        command = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
Add-Type -TypeDefinition ((Get-Content -LiteralPath $env:CC_HELPER -Raw) + [Environment]::NewLine + (Get-Content -LiteralPath $env:CC_PROBE -Raw))
[RecyclePolicyProbe]::Run()
"""
        # Put using directives first when compiling both source fragments together.
        text = PROBE.replace("using System;", "").replace("using System.Runtime.InteropServices;", "").replace("using CodexCleaner;", "")
        probe.write_text("namespace CodexCleaner {" + text + "}", encoding="utf-8")
        command = command.replace("[RecyclePolicyProbe]", "[CodexCleaner.RecyclePolicyProbe]")
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-STA", "-Command", command],
            env={**os.environ, "CC_HELPER": str(helper), "CC_PROBE": str(probe)}, capture_output=True,
            text=True, encoding="utf-8", timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("8 callback and flag checks passed", result.stdout)

    @unittest.skipUnless(sys.platform == "win32", "Windows Shell preflight requires Windows")
    def test_real_helper_missing_source_fails_before_queuing(self):
        with self.assertRaises(windows_recycle.RecycleError) as caught:
            windows_recycle.recycle(self.root / "definitely-missing")
        self.assertEqual(caught.exception.evidence["stage"], "preflight")
        self.assertEqual(caught.exception.evidence["delete_item_calls"], 0)
        self.assertEqual(caught.exception.evidence["pre_count"], 0)
