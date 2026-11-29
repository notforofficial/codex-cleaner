"""Read local archived rollout metadata without modifying session storage."""
from __future__ import annotations

import importlib
import io
import json
import os
import shutil
import stat
import subprocess
from contextlib import closing
from pathlib import Path
from typing import Callable, Iterator

if __package__:
    from .path_safety import is_redirected, redirected_root, redirected_stat
else:
    from path_safety import is_redirected, redirected_root, redirected_stat


def default_codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    return Path(configured).expanduser().resolve() if configured else Path.home() / ".codex"


def archive_inventory_incomplete(warnings: list[str]) -> bool:
    """Recovered title/encoding diagnostics are distinct from unknown ownership."""
    return any(warning.startswith("[incomplete]") for warning in warnings)


_NODE_DECODE = """
const zlib = require('node:zlib');
if (typeof zlib.createZstdDecompress !== 'function') process.exit(2);
require('node:stream').pipeline(process.stdin, zlib.createZstdDecompress(),
    process.stdout, error => { if (error) process.exitCode = 1; });
"""


def _command_lines(path: Path, command: list[str]) -> Iterator[bytes]:
    # The filename never goes through a shell. Only this file is passed to the decoder.
    with path.open("rb") as source:
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            assert proc.stdout is not None
            try:
                yield from proc.stdout
                status = proc.wait()
                if status == 2 and command[-1] == _NODE_DECODE:
                    raise OSError("this Node.js version lacks Zstandard support")
                if status:
                    raise OSError("Zstandard decoding failed (exit %d)" % status)
            finally:
                # A usable title and metadata are usually near the start of a large log.
                proc.stdout.close()
                if proc.poll() is None:
                    proc.terminate()


def _lines(path: Path) -> Iterator[bytes]:
    if path.suffix != ".zst":
        with path.open("rb") as stream:
            yield from stream
        return
    for module in ("compression.zstd", "zstandard"):
        try:
            decoder = importlib.import_module(module)
        except ImportError:
            continue
        try:
            with decoder.open(path, "rb") as stream, io.BufferedReader(stream) as buffered:
                yield from buffered
        except decoder.ZstdError as exc:
            raise OSError("invalid Zstandard stream") from exc
        return
    executable = shutil.which("zstd")
    if executable:
        yield from _command_lines(path, [executable, "-dc"])
        return
    node = shutil.which("node")
    if node:
        yield from _command_lines(path, [node, "--no-warnings", "-e", _NODE_DECODE])
        return
    raise OSError("no Zstandard decoder available (Python compression.zstd, zstandard, zstd CLI, or recent Node.js)")


def _read_metadata(path: Path, extract_text: Callable[[dict], str]) -> tuple[dict | None, str | None]:
    meta = None
    text = ""
    malformed_lines = 0
    error = None
    try:
        with closing(_lines(path)) as lines:
            for raw_line in lines:
                if not raw_line.strip():
                    continue
                try:
                    item = json.loads(raw_line)
                except (json.JSONDecodeError, UnicodeError, RecursionError):
                    malformed_lines += 1
                    continue
                if not isinstance(item, dict) or not isinstance(item.get("payload"), dict):
                    malformed_lines += 1
                    continue
                payload = item["payload"]
                if item.get("type") == "session_meta":
                    if isinstance(payload.get("id"), str) and payload["id"].strip():
                        meta = payload
                    else:
                        malformed_lines += 1
                elif not text and isinstance(payload.get("content"), (list, str)):
                    text = extract_text(item)
                if meta and text:
                    break
    except (OSError, EOFError) as exc:
        error = str(exc)
    problems = []
    if malformed_lines:
        problems.append(f"{malformed_lines} malformed record(s) in scanned metadata prefix")
    if error:
        problems.append(error)
    if meta is None:
        problems.append("session metadata with an ID unavailable")
        return None, f"[incomplete] {path}: " + "; ".join(problems)
    record = {"path": path, "meta": meta, "text": text}
    if not isinstance(meta.get("cwd"), str) or not meta["cwd"].strip():
        problems.append("working directory unavailable")
        return record, f"[incomplete] {path}: " + "; ".join(problems)
    if problems:
        return record, f"[recovered] {path}: " + "; ".join(problems)
    return record, None


def scan_archive_metadata(archive_dir: Path, extract_text: Callable[[dict], str]) -> tuple[list[dict], list[str]]:
    """Return records newest first and diagnostics without logging transcript content."""
    records = []
    warnings = []
    candidates = []
    archive_dir = Path(archive_dir)
    if redirected_root(archive_dir) or not archive_dir.is_dir():
        return [], [f"[incomplete] archive directory unavailable or redirected: {archive_dir}"]

    def walk_error(exc: OSError) -> None:
        warnings.append(f"[incomplete] cannot enumerate archived sessions: {exc}")

    for directory, children, names in os.walk(archive_dir, onerror=walk_error, followlinks=False):
        parent = Path(directory)
        for child in children[:]:
            child_path = parent / child
            if is_redirected(child_path):
                warnings.append(f"[incomplete] linked archive directory skipped: {child_path}")
                children.remove(child)
        for name in names:
            if not name.endswith((".jsonl", ".jsonl.zst")):
                continue
            path = parent / name
            try:
                info = path.lstat()
            except OSError as exc:
                walk_error(exc)
                continue
            if not stat.S_ISREG(info.st_mode) or redirected_stat(info):
                warnings.append(f"[incomplete] non-regular archive skipped: {path}")
                continue
            candidates.append((info.st_mtime_ns, path))
    for _, path in sorted(candidates, key=lambda row: (-row[0], str(row[1]))):
        record, warning = _read_metadata(path, extract_text)
        if record is not None:
            records.append(record)
        if warning:
            warnings.append(warning)
    return records, sorted(warnings)
