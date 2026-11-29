"""Read local ownership evidence before identifying disposable Codex task directories."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import sys
import unicodedata
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path

if __package__:
    from .archives import _read_metadata
    from .path_safety import is_redirected, redirected_root, redirected_stat
else:
    from archives import _read_metadata
    from path_safety import is_redirected, redirected_root, redirected_stat


def _key(path: Path) -> Path:
    value = os.path.normcase(os.path.realpath(path))
    if sys.platform == "darwin":
        value = unicodedata.normalize("NFC", value).casefold()
    return Path(value)


def _date_name(name: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", name):
        return False
    try:
        date.fromisoformat(name)
        return True
    except ValueError:
        return False


def _open_db(path: Path):
    # mode=ro includes the live WAL. immutable=1 could silently miss a new owner.
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)


def unmeasured(reason: str) -> dict:
    return {"status": "not_measured", "bytes": None, "files": None, "dirs": None, "reason": reason}


def directory_statistics(path: Path, root: Path | None = None) -> dict:
    """Count logical bytes of regular files and links, without traversing redirections."""
    if not path.is_absolute() or ".." in path.parts:
        return unmeasured("No absolute directory path.")
    if root is not None and root not in path.parents:
        return unmeasured("Outside the configured task directories.")
    total = files = dirs = 0
    first_error = None
    pending = [path]
    try:
        # An existing cwd can contain a redirected ancestor below the configured root.
        parents = (root / part for part in path.relative_to(root).parents) if root is not None else ()
        if redirected_root(path) or any(is_redirected(p) for p in parents):
            return unmeasured("The directory or a parent is a link.")
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            return unmeasured("The path is not a directory.")
    except OSError as error:
        return unmeasured(str(error))

    while pending:
        current = pending.pop()
        try:
            if is_redirected(current):
                raise OSError(f"Directory redirected during scan: {current}")
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name == ".DS_Store":
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError as error:
                        if first_error is None:
                            first_error = str(error)
                        continue
                    if stat.S_ISREG(info.st_mode) or redirected_stat(info):
                        files += 1
                        total += info.st_size
                    elif stat.S_ISDIR(info.st_mode):
                        dirs += 1
                        pending.append(Path(entry.path))
        except OSError as error:
            if current == path and not (files or dirs):
                return unmeasured(str(error))
            if first_error is None:
                first_error = str(error)
    return {"status": "partial" if first_error else "measured", "bytes": total,
            "files": files, "dirs": dirs, "reason": first_error}


def _stat_files(path: Path) -> tuple[int, int]:
    result = directory_statistics(path)
    if result["status"] != "measured":
        raise OSError(result["reason"])
    return result["files"], result["bytes"]


class Inventory:
    def __init__(self, root: Path):
        self.root = root.absolute()
        self._root_key = _key(self.root)
        self._owners = defaultdict(set)
        self._outputs = defaultdict(set)
        # Snapshots can explain a directory name. Only a current mapping can
        # confirm it still belongs to the recorded thread.
        self._current_ownership = set()
        self._claims = defaultdict(set)
        self._active = set()
        self._present = set()
        self._protected = set()
        self._current_map_seen = False
        self.errors = []

    def _add_claim(self, thread_id, value):
        if isinstance(value, str) and Path(value).is_absolute() and thread_id:
            key = _key(Path(value))
            if key != self._root_key and key.is_relative_to(self._root_key):
                self._claims[key].add(thread_id)

    def owner_ids(self, path: Path) -> set[str]:
        return set(self._owners.get(_key(path), ()))

    def output_for(self, thread_id: str) -> Path | None:
        paths = self._outputs.get(thread_id, ())
        if len(paths) == 1:
            path = next(iter(paths))
            if _key(path).is_relative_to(self._root_key):
                return path
        return None

    def _leaf(self, path: Path) -> Path:
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("An absolute task directory without '..' is required.")
        # Permit e.g. /var vs /private/var for the system temp root, but never
        # traverse a linked task, date folder or configured workspace root.
        if redirected_root(self.root) or any(is_redirected(p) for p in (path, path.parent, path.parent.parent)):
            raise ValueError("Linked task directories or workspace roots are protected.")
        try:
            same_root = os.path.samefile(path.parent.parent, self.root)
        except OSError:
            same_root = False
        if (not same_root or _key(path) == self._root_key or not _key(path).is_relative_to(self._root_key)
                or _key(path.parent.parent) != self._root_key or not _date_name(path.parent.name)
                or path.name.startswith(".") or not path.is_dir()):
            raise ValueError("Only an existing task directory directly below a dated folder can be cleaned.")
        if (path / ".git").exists() or is_redirected(path / ".git"):
            raise ValueError("Git project directories are protected.")
        return _key(path)

    def _interested(self, path_key: Path) -> set[str]:
        ids = set()
        for key, claims in self._claims.items():
            if key == path_key or key in path_key.parents or path_key in key.parents:
                ids.update(claims)
        return ids

    def _check(self, path: Path, selected: set[str], require_orphan: bool) -> None:
        key = self._leaf(path)
        if self.errors:
            raise ValueError("Incomplete local ownership evidence: " + "; ".join(self.errors))
        if any(p == key or p in key.parents or key in p.parents for p in self._protected):
            raise ValueError("Directory overlaps a registered project or linked workspace.")
        owners = self._owners.get(key, set())
        if not owners:
            raise ValueError("No recorded projectless output directory for this task.")
        if len(owners) != 1:
            raise ValueError("Multiple conversations own this workspace.")
        owner = next(iter(owners))
        if (owner, key) not in self._current_ownership:
            raise ValueError("Only historical ownership is recorded for this directory; its current owner is unverified.")
        # A case-folded index is useful for finding conflicting references, but
        # two folded names can be different physical folders on case-sensitive APFS.
        recorded = self._outputs[owner]
        try:
            same_owner_dir = all(
                self._leaf(original) == key and os.path.samefile(original, path)
                for original in recorded
            )
        except (OSError, ValueError):
            same_owner_dir = False
        if not same_owner_dir:
            raise ValueError("Recorded ownership does not identify this same physical directory.")
        if self._interested(key) - owners:
            raise ValueError("Another conversation references this workspace or an overlapping directory.")
        if self._active & owners:
            raise ValueError("An active conversation still owns this workspace.")
        if require_orphan:
            if self._present & owners:
                raise ValueError("The owner is still present in local conversation or archive records.")
        elif not owners <= selected:
            raise ValueError("The recorded workspace owner is outside the selection.")

    def check_workspace(self, path: Path, selected_ids: set[str]) -> None:
        self._check(path, selected_ids, require_orphan=not selected_ids)

    def orphans(self) -> list[dict]:
        results = []
        if not self.root.exists():
            return results
        if redirected_root(self.root):
            raise ValueError("Linked workspace root.")
        for day in sorted(self.root.iterdir()):
            if not _date_name(day.name) or is_redirected(day) or not day.is_dir():
                continue
            for path in sorted(day.iterdir()):
                if is_redirected(path) or path.name.startswith(".") or not path.is_dir():
                    continue
                key = _key(path)
                owners = self._owners.get(key, set())
                claims = self._interested(key)
                if self._present & (owners | claims):
                    continue
                try:
                    self._check(path, set(), require_orphan=True)
                    status, reason = "orphan", "Recorded workspace owner is absent from local conversations."
                except ValueError as error:
                    status, reason = "unknown", str(error)
                stats = directory_statistics(path, self.root)
                if stats["status"] != "measured":
                    status, reason = "unknown", "Cannot read the entire directory."
                results.append(dict(path=str(path), status=status, ids=sorted(owners),
                                    files=stats["files"] if stats["status"] == "measured" else None,
                                    bytes=stats["bytes"] if stats["status"] == "measured" else None,
                                    reason=reason, statistics=dict(path=str(path), source="task_dir", **stats)))
        return results

    def _settings(self, key, value, historical=False):
        parts = key.split(":")
        if "thread-projectless-output-directories" in parts:
            if not isinstance(value, dict):
                raise ValueError("Unrecognized output directory mapping.")
            if not historical:
                self._current_map_seen = True
            for tid, raw in value.items():
                if not isinstance(raw, str) or not Path(raw).is_absolute():
                    raise ValueError("Invalid recorded output path.")
                path = Path(raw)
                key_path = _key(path)
                self._outputs[tid].add(path)
                if key_path.is_relative_to(self._root_key):
                    self._owners[key_path].add(tid)
                    if not historical:
                        self._current_ownership.add((tid, key_path))
                    self._add_claim(tid, raw)
        elif not historical and ("thread-writable-roots" in parts or "thread-workspace-root-hints" in parts):
            if not isinstance(value, dict):
                raise ValueError("Unrecognized workspace references.")
            for tid, raw in value.items():
                for item in raw if isinstance(raw, list) else [raw]:
                    if not isinstance(item, str) or not Path(item).is_absolute():
                        raise ValueError("Unrecognized workspace reference path.")
                    self._add_claim(tid, item)
        elif not historical and any(k in parts for k in ("electron-saved-workspace-roots", "saved-workspace-roots")):
            if not isinstance(value, list):
                raise ValueError("Unrecognized registered workspace list.")
            self._protected.update(_key(Path(p)) for p in value if isinstance(p, str) and Path(p).is_absolute())


def _background(source, kind):
    if kind in ("subagent", "guardian_review"):
        return True
    if isinstance(source, str) and source.startswith("{"):
        try:
            parsed = json.loads(source)
        except ValueError:
            return False
        return isinstance(parsed, dict) and "subagent" in parsed
    return source == "subagent"


def state_path(codex_home: Path) -> Path:
    """Resolve the current versioned state database (respect separate SQLite storage)."""
    override = os.environ.get("CODEX_SQLITE_HOME")
    base = Path(override).expanduser() if override else codex_home
    candidates = [(int(m.group(1)), p) for p in base.glob("state_*.sqlite")
                  if (m := re.fullmatch(r"state_(\d+)\.sqlite", p.name))]
    if not candidates:
        raise ValueError("Missing local thread database.")
    return max(candidates)[1]


_ROLLOUT_ID = re.compile(
    r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\.jsonl(?:\.zst)?$"
)


def _read_active_rollouts(inv, home, indexed, workers, parents):
    sessions = home / "sessions"
    if redirected_root(sessions):
        raise ValueError("Active conversation directory is linked.")
    if not sessions.exists():
        return
    if not sessions.is_dir():
        raise ValueError("Active conversation directory cannot be inspected.")

    def raise_error(error):
        raise error
    for base, dirs, names in os.walk(sessions, followlinks=False, onerror=raise_error):
        base_path = Path(base)
        if any(is_redirected(base_path / child) for child in dirs):
            raise ValueError("Linked directory in active conversation storage.")
        for name in names:
            if not name.endswith((".jsonl", ".jsonl.zst")):
                continue
            path = base_path / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or redirected_stat(info):
                raise ValueError(f"Non-regular active conversation file: {path}")
            suffix_id = _ROLLOUT_ID.search(name)
            known_id = suffix_id.group(1).lower() if suffix_id else None
            if known_id in indexed:
                if known_id not in workers:
                    inv._active.add(known_id)
                continue
            # Only records absent from the primary state need decoding, including
            # first-write and migration windows where an active user thread isn't indexed yet.
            record, warning = _read_metadata(path, lambda _: "metadata")
            if record is None or (warning and warning.startswith("[incomplete]")):
                raise ValueError(warning or f"Unreadable active conversation: {path}")
            meta = record["meta"]
            tid, cwd = meta["id"], meta["cwd"]
            if not Path(cwd).is_absolute() or (known_id and known_id != tid.lower()):
                raise ValueError(f"Inconsistent active conversation identity: {path}")
            src = meta.get("source")
            kind = meta.get("thread_source")
            if isinstance(src, dict) and "subagent" in src:
                kind = "subagent"
                subagent = src["subagent"]
                if isinstance(subagent, dict) and isinstance(subagent.get("thread_spawn"), dict):
                    parent = subagent["thread_spawn"].get("parent_thread_id")
                    if parent:
                        parents[tid].add(parent)
            if _background(src, kind):
                workers[tid] = (cwd, 0)
                continue
            inv._active.add(tid)
            inv._present.add(tid)
            inv._add_claim(tid, cwd)


def _read_threads(inv: Inventory, home: Path):
    workers = {}
    indexed = set()
    parents = defaultdict(set)
    with closing(_open_db(state_path(home))) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
        source = "source" if "source" in columns else "NULL"
        kind = "thread_source" if "thread_source" in columns else "NULL"
        for tid, cwd, archived, origin, thread_kind in db.execute(
                f"SELECT id,cwd,archived,{source},{kind} FROM threads"):
            indexed.add(tid)
            if _background(origin, thread_kind):
                workers[tid] = (cwd, archived)
                if isinstance(origin, str) and origin.startswith("{"):
                    subagent = json.loads(origin).get("subagent")
                    if isinstance(subagent, dict):
                        spawn = subagent.get("thread_spawn")
                        if isinstance(spawn, dict) and spawn.get("parent_thread_id"):
                            parents[tid].add(spawn["parent_thread_id"])
                continue
            inv._present.add(tid)
            if archived not in (0, 1):
                raise ValueError("Unrecognized local archive state.")
            if not archived:
                inv._active.add(tid)
            inv._add_claim(tid, cwd)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thread_spawn_edges'").fetchone():
            for parent, child in db.execute("SELECT parent_thread_id,child_thread_id FROM thread_spawn_edges"):
                parents[child].add(parent)
        for (path,) in db.execute("SELECT path FROM project_roots"):
            if not isinstance(path, str) or not Path(path).is_absolute():
                raise ValueError("Invalid registered project path.")
            inv._protected.add(_key(Path(path)))
    desktop = home / "sqlite" / "codex.db"
    if desktop.exists():
        with closing(_open_db(desktop)) as db:
            for tid, cwd in db.execute("SELECT thread_id,cwd FROM local_thread_catalog WHERE host_id='local'"):
                if tid not in inv._present:
                    # Catalog-only local chats have no verified archive flag.
                    inv._active.add(tid)
                    inv._present.add(tid)
                inv._add_claim(tid, cwd)

    _read_active_rollouts(inv, home, indexed, workers, parents)

    # A retained guardian row alone is not proof the user chat still exists.
    # Attribute a helper's working directory to its nearest surviving user chat.
    user_ids = inv._present.copy()
    for worker, (cwd, archived) in workers.items():
        ancestors = list(parents[worker])
        visited = set()
        while ancestors:
            ancestor = ancestors.pop()
            if ancestor in visited:
                continue
            visited.add(ancestor)
            if ancestor in user_ids:
                inv._add_claim(ancestor, cwd)
                if not archived:
                    inv._add_claim(worker, cwd)
                    inv._active.add(worker)
                    inv._present.add(worker)
            else:
                ancestors.extend(parents.get(ancestor, ()))


def inventory(codex_home: Path, root: Path, archive_claims: dict[str, set[str]]) -> Inventory:
    inv = Inventory(root)
    try:
        _read_threads(inv, codex_home)
    except (OSError, sqlite3.Error, ValueError) as error:
        inv.errors.append(str(error))
    for path, ids in archive_claims.items():
        for tid in ids:
            inv._present.add(tid)
            inv._add_claim(tid, path)

    current_json = codex_home / ".codex-global-state.json"
    setting_files = [current_json, codex_home / ".codex-global-state.json.bak"]
    setting_files.extend(sorted(codex_home.glob("..codex-global-state.json.tmp-*")))
    for path in setting_files:
        if path.exists():
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(document, dict):
                    raise ValueError("Unrecognized desktop settings.")
                for key, value in document.items():
                    inv._settings(key, value, historical=path != current_json)
            except (OSError, ValueError) as error:
                if path == current_json:
                    inv.errors.append(f"{path.name}: {error}")
    settings_db = codex_home / ".codex-global-state.sqlite"
    if settings_db.exists():
        try:
            with closing(_open_db(settings_db)) as db:
                for key, value in db.execute(
                    "SELECT key,value FROM settings WHERE scope='global' AND "
                    "(key LIKE '%thread-projectless-output-directories%' OR key LIKE '%thread-writable-roots%' "
                    "OR key LIKE '%thread-workspace-root-hints%' OR key LIKE '%saved-workspace-roots%')"
                ):
                    inv._settings(key, json.loads(value))
        except (OSError, ValueError, sqlite3.Error) as error:
            inv.errors.append(f"{settings_db.name}: {error}")
    if not inv._current_map_seen:
        inv.errors.append("Current desktop output directory mappings are unavailable.")
    return inv
