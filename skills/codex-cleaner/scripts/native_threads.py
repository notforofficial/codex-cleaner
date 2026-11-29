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


def native_plan(home: Path, selected: list[str], archives: dict[str, Path] | None = None) -> dict[str, list[str]]:
    """Return each selected root's persisted descendants, including attached side chats."""
    if __package__:
        from .workspaces import state_path
    else:
        from workspaces import state_path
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


def delete_native(cli: str, home: Path, tid: str, expected: list[str], archive: Path) -> None:
    if native_plan(home, [tid], {tid: archive}).get(tid) != expected:
        raise ValueError("The native thread scope changed after confirmation.")
    env = dict(os.environ, CODEX_HOME=str(home))
    result = subprocess.run([cli, "delete", tid, "--force"], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError("Native Codex deletion failed: " + (result.stderr.strip() or str(result.returncode)))
