"""Preview a local native deletion scope. Codex performs all conversation mutations."""
from __future__ import annotations

import json
import os
from pathlib import Path
from contextlib import closing
import shutil
import sqlite3
import subprocess
from uuid import UUID

from collections import defaultdict

if __package__:
    from .workspaces import state_path
else:
    from workspaces import state_path


def native_plan(home: Path, selected: list[str], archives: dict[str, Path] | None = None) -> dict[str, list[str]]:
    """Return each selected root's persisted descendants, including attached side chats."""
    for tid in selected:
        if str(UUID(tid)) != tid:
            raise ValueError("Native deletion requires the full canonical thread UUID.")
    path = state_path(home)
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        cols = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
        if not {"id", "archived", "source"}.issubset(cols):
            raise ValueError("Cannot verify the native thread deletion scope.")
        rows = list(db.execute("SELECT id, archived, source FROM threads"))
        states = {tid: archived for tid, archived, _ in rows}
        if any(states.get(tid) != 1 for tid in selected):
            raise ValueError("A selected thread is absent or no longer archived; refresh the preview.")
        if archives is not None:
            if "rollout_path" not in cols:
                raise ValueError("Cannot verify archive ownership against the Codex deletion store.")
            indexed_paths = dict(db.execute("SELECT id, rollout_path FROM threads WHERE archived=1"))
            for tid in selected:
                recorded = indexed_paths.get(tid)
                # An imported transcript can have exactly the same UUID as a live profile's chat.
                # Native deletion must address the same persisted archive that the user selected.
                if not recorded or not Path(recorded).is_absolute():
                    raise ValueError("The native store has no absolute archive path for this chat.")
                saved = Path(recorded)
                expected = archives[tid]
                if saved != expected and not (saved.exists() and saved.samefile(expected)):
                    raise ValueError("Selected archive is a different copy from the native Codex store.")
        links = defaultdict(set)
        for parent, child in db.execute("SELECT parent_thread_id, child_thread_id FROM thread_spawn_edges"):
            if child in states:
                links[parent].add(child)
        if "attached_thread_parent_id" in cols:
            for tid, parent in db.execute("SELECT id, attached_thread_parent_id FROM threads WHERE attached_thread_parent_id IS NOT NULL"):
                links[parent].add(tid)
        # Older stores can retain the spawning thread ID in source even without an edge row.
        for tid, _, source in rows:
            if not isinstance(source, str) or not source.startswith("{"):
                continue
            sub = json.loads(source).get("subagent")
            spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
            if isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str):
                links[spawn["parent_thread_id"]].add(tid)
    scopes = {}
    covered = set()
    for tid in sorted(set(selected)):
        todo = list(links[tid])
        children = set()
        while todo:
            child = todo.pop()
            if child == tid:
                raise ValueError("Inconsistent parent links in the local thread index.")
            if child not in children:
                children.add(child)
                todo.extend(links[child])
        scopes[tid] = sorted(children)
        covered.update(children)
    return {tid: children for tid, children in scopes.items() if tid not in covered}


def native_command() -> str:
    cli = shutil.which("codex")
    if not cli:
        raise ValueError("The official codex CLI is required for permanent chat deletion.")
    check = subprocess.run([cli, "delete", "--help"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=20)
    if check.returncode or "--force" not in check.stdout:
        raise ValueError("This Codex CLI does not support native deletion by UUID.")
    return cli


class NativeDeletionError(RuntimeError):
    """The CLI was attempted; preserve its outcome and the independent index check."""

    def __init__(self, message, receipt):
        super().__init__(message)
        self.receipt = receipt


def _index_identity(home: Path):
    path = state_path(home).resolve(strict=True)
    details = path.stat()
    return path, {"name": path.name, "device": details.st_dev, "inode": details.st_ino}


def verify_native_absence(home: Path, tid: str, descendants: list[str], *, expected_index=None) -> dict:
    """Read only the confirmed IDs in the local index. Never invoke the deletion CLI."""
    try:
        index = _index_identity(home)
        if expected_index is not None and index[1] != expected_index:
            raise ValueError("The selected native index changed.")
        ids = [tid, *descendants]
        remaining = []
        with closing(sqlite3.connect(index[0].as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("BEGIN")
            for start in range(0, len(ids), 400):
                batch = ids[start:start + 400]
                params = ",".join("?" for _ in batch)
                remaining.extend(row[0] for row in db.execute(
                    f"SELECT id FROM threads WHERE id IN ({params})", batch))
        if _index_identity(home) != index:
            raise ValueError("The selected native index changed during verification.")
    except (OSError, ValueError, sqlite3.Error) as exc:
        return {"status": "unverifiable", "error": str(exc)}
    return {"status": "still_present" if remaining else "verified_absent",
            "remaining_ids": sorted(remaining)}


def delete_native(cli: str, home: Path, tid: str, expected: list[str], archive: Path) -> dict:
    index = _index_identity(home)
    if native_plan(home, [tid], {tid: archive}).get(tid) != expected or _index_identity(home) != index:
        raise ValueError("The native thread scope changed after confirmation.")
    env = dict(os.environ, CODEX_HOME=str(home))
    cli_error = ""
    try:
        result = subprocess.run([cli, "delete", tid, "--force"], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        outcome = {"status": "exited", "returncode": result.returncode}
        if result.returncode:
            cli_error = f"Native Codex deletion returned {result.returncode}."
    except (OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        outcome = {"status": type(exc).__name__, "returncode": None}
        cli_error = f"Native Codex deletion did not finish normally ({type(exc).__name__})."
    observed = verify_native_absence(home, tid, expected, expected_index=index[1])
    receipt = {"cli": outcome, "index": index[1], "postcondition": observed}
    if cli_error or observed["status"] != "verified_absent":
        raise NativeDeletionError(
            f"{cli_error} Local thread index: {observed['status']}. Inspect the journal before any further action.".strip(),
            receipt,
        )
    return receipt
