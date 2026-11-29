"""Windows Shell recycle-only operation, with verifiable callback evidence.

The helper is compiled in a short-lived STA PowerShell process. No package install,
profile, execution-policy change, private-trash fallback or permanent fallback is used.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


class RecycleError(RuntimeError):
    def __init__(self, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.evidence = evidence or {}


# File paths travel through the child process environment, never PowerShell source.
_POWERSHELL = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    Add-Type -LiteralPath $env:CODEX_CLEANER_RECYCLE_CS -ErrorAction Stop
    [CodexCleaner.WindowsRecycle]::Run($env:CODEX_CLEANER_RECYCLE_PATH) | ConvertTo-Json -Depth 8 -Compress
} catch {
    @{success=$false;error=$_.Exception.Message;stage='helper';original_path=$env:CODEX_CLEANER_RECYCLE_PATH} | ConvertTo-Json -Compress
    exit 3
}
"""


def _validate_result(result: dict, path: Path) -> dict:
    """Check the structured callback proof before claiming a recoverable result."""
    if not isinstance(result, dict):
        raise RecycleError("Windows recycle helper returned invalid evidence.")
    if not result.get("success"):
        raise RecycleError(result.get("error") or "Windows recycling was canceled or unavailable.", result)
    original = result.get("original_path")
    destination = result.get("destination")
    if not isinstance(original, str) or os.path.normcase(os.path.abspath(original)) != os.path.normcase(str(path)):
        raise RecycleError("Windows recycle evidence identifies a different source.", result)
    if (result.get("aborted") is not False or result.get("pre_count") != 1
            or result.get("post_count") != 1 or result.get("delete_item_calls") != 1
            or not (result.get("pre_flags", 0) & 0x80)
            or not (result.get("post_flags", 0) & 0x80)
            or any(result.get(key) is None or result[key] < 0 for key in
                   ("operation_hresult", "delete_hresult", "finish_hresult"))
            or not isinstance(destination, str) or not Path(destination).is_absolute()):
        raise RecycleError("Windows did not confirm a complete recycle-only operation.", result)
    recycle_root = Path(path.anchor) / "$Recycle.Bin"
    if not Path(destination).is_relative_to(recycle_root):
        raise RecycleError("Windows recycle destination is outside the source volume's Recycle Bin.", result)
    if path.exists() or not Path(destination).exists():
        raise RecycleError("Windows recycle source/destination verification failed; inspect the journal before retrying.", result)
    return result


def recycle(path: Path) -> dict:
    """Recycle exactly one complete item, or raise without a destructive fallback."""
    if sys.platform != "win32":
        raise RecycleError("Windows Shell recycling is only available on Windows.")
    path = Path(path).absolute()
    helper = Path(__file__).with_suffix(".cs")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not helper.is_file() or not powershell.is_file():
        raise RecycleError("Windows Shell recycle helper or Windows PowerShell is unavailable.")
    env = dict(os.environ, CODEX_CLEANER_RECYCLE_CS=str(helper), CODEX_CLEANER_RECYCLE_PATH=str(path))
    try:
        process = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-Command", _POWERSHELL],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
        )
    except subprocess.TimeoutExpired as error:
        raise RecycleError("Windows recycle operation timed out; its outcome is unknown. Inspect the source and Recycle Bin before retrying.",
                           {"original_path": str(path), "stage": "timeout", "success": False}) from error
    except OSError as error:
        raise RecycleError("Cannot start the Windows recycle helper: " + str(error),
                           {"original_path": str(path), "stage": "startup", "success": False}) from error
    try:
        result = json.loads(process.stdout.lstrip("\ufeff"))
    except (ValueError, TypeError) as error:
        raise RecycleError("Windows recycle helper did not return verifiable JSON; inspect the source and Recycle Bin before retrying.",
                           {"original_path": str(path), "stage": "protocol", "exit_code": process.returncode, "success": False}) from error
    if process.returncode and isinstance(result, dict):
        raise RecycleError(result.get("error") or "Windows recycle helper failed.", result)
    return _validate_result(result, path)
