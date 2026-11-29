#!/usr/bin/env python3
"""Safely inspect and clean local Codex archived sessions and workspaces."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import stat
from collections import Counter, defaultdict
from contextlib import contextmanager
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

if __package__:
    from .archives import default_codex_home, scan_archive_metadata
    from .disposal import execute_actions
    from .native_threads import native_plan, native_command, delete_native
    from .workspaces import directory_statistics, inventory, unmeasured
else:
    from archives import default_codex_home, scan_archive_metadata
    from disposal import execute_actions
    from native_threads import native_plan, native_command, delete_native
    from workspaces import directory_statistics, inventory, unmeasured


@dataclass
class SessionRecord:
    archive_file: str
    archive_path: str
    session_id: str
    title: str
    timestamp: str
    cwd: str
    project_exists: bool
    project_size_bytes: int
    project_file_count: int
    project_dir_count: int
    shared_project_count: int = 1
    cwd_stats_status: str = "not_measured"
    verified_task_dir: str | None = None
    task_dir_note: str | None = None
    statistics: dict | None = None


def extract_user_text(item: dict) -> str:
    payload = item.get("payload") or {}
    if payload.get("type") != "message" or payload.get("role") != "user":
        return ""

    parts: list[str] = []
    content = payload.get("content") or []
    if isinstance(content, str):
        return content if is_meaningful_user_text(content) else ""

    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get("type") in ("input_text", "text"):
            text = part.get("text")
            if isinstance(text, str):
                parts.append(text)
    text = " ".join(parts)
    return text if is_meaningful_user_text(text) else ""


def is_meaningful_user_text(text: str) -> bool:
    normalized = text.strip()
    if not normalized:
        return False
    technical_prefixes = (
        "<environment_context>",
        "<image>",
        "<INSTRUCTIONS>",
        "# AGENTS.md instructions",
        "AGENTS.md instructions",
        "# Codex 全局规则",
    )
    return not normalized.startswith(technical_prefixes)


def make_title(meta: dict, first_user_text: str, cwd: str, session_id: str) -> str:
    candidates = [
        meta.get("title"),
        meta.get("name"),
        meta.get("conversation_title"),
        first_user_text,
    ]
    source = ""
    for candidate in candidates:
        source = clean_title_candidate(str(candidate or ""))
        if source:
            break

    if not source and cwd:
        source = Path(cwd).name
    if not source:
        source = session_id[:8] or "Untitled session"

    return truncate(source, 64)


def clean_title_candidate(text: str) -> str:
    source = repair_mojibake(text)
    source = normalize_title_source(source)
    source = " ".join(source.split())
    return source if is_meaningful_user_text(source) else ""


def repair_mojibake(text: str) -> str:
    text = text.strip()
    if not text:
        return ""

    candidates = [text]
    for encoding in ("gb18030", "gbk", "latin1", "cp1252"):
        try:
            repaired = text.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        candidates.append(repaired)

    return max(candidates, key=title_quality_score)


def title_quality_score(text: str) -> int:
    mojibake_markers = (
        "浣",
        "跨",
        "敤",
        "甯",
        "鎴",
        "鎵",
        "弿",
        "褰",
        "掓",
        "瀵",
        "硅",
        "瘽",
        "鍓",
        "竴",
        "涔",
        "洿",
        "鏂",
        "Ã",
        "Â",
        "â",
        "ä",
        "å",
        "ç",
        "è",
        "�",
    )
    score = 0
    for char in text:
        if "\u4e00" <= char <= "\u9fff":
            score += 2
        elif char.isalnum():
            score += 1
        elif char.isspace() or char in "-_:/\\.,，。！？!?()[]{}<>#":
            score += 0
        else:
            score -= 1
    for marker in mojibake_markers:
        score -= text.count(marker) * 5
    return score


def normalize_title_source(text: str) -> str:
    text = text.strip()
    markers = (
        "## My request for Codex:",
        "## My request:",
        "My request for Codex:",
        "My request:",
        "## 我的请求：",
        "## 我的请求:",
        "我的请求：",
        "我的请求:",
        "## 给 Codex 的请求：",
        "## 给 Codex 的请求:",
        "给 Codex 的请求：",
        "给 Codex 的请求:",
        "## 给Codex的请求：",
        "## 给Codex的请求:",
        "给Codex的请求：",
        "给Codex的请求:",
        "## 我对 Codex 的请求：",
        "## 我对 Codex 的请求:",
        "我对 Codex 的请求：",
        "我对 Codex 的请求:",
    )
    for marker in markers:
        if marker in text:
            return text.split(marker, 1)[1].strip()
    return text


def truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def dir_stats(path: Path) -> tuple[int, int, int]:
    result = directory_statistics(path)
    return result["bytes"] or 0, result["files"] or 0, result["dirs"] or 0


def add_statistics(records, root=None, ownership=None):
    measurements = {}

    def measure(path):
        if not path:
            return unmeasured("No recorded directory.")
        if path not in measurements:
            measurements[path] = directory_statistics(Path(path), root)
        return measurements[path]

    for row in records:
        # Legacy project_* fields describe the recorded cwd. Preserve their numeric types.
        cwd_stats = measure(row.cwd)
        row.cwd_stats_status = cwd_stats["status"]
        row.project_size_bytes = cwd_stats["bytes"] or 0
        row.project_file_count = cwd_stats["files"] or 0
        row.project_dir_count = cwd_stats["dirs"] or 0
        if ownership is not None:
            target = ownership.output_for(row.session_id)
            if target is None:
                row.task_dir_note = "No unique in-scope task directory recorded for this conversation."
            else:
                try:
                    ownership.check_workspace(target, {row.session_id})
                except (OSError, ValueError) as error:
                    row.task_dir_note = str(error)
                else:
                    row.verified_task_dir = str(target)
        if row.verified_task_dir:
            row.statistics = dict(path=row.verified_task_dir, source="verified_task_dir", **measure(row.verified_task_dir))
        else:
            row.statistics = dict(path=row.cwd or None, source="cwd", **cwd_stats)


def read_records(archive_dir: Path, *, stats_root: Path | None = None, sizes: bool = False):
    items, warnings = scan_archive_metadata(archive_dir, extract_user_text)
    records = []
    counts = Counter()
    for item in items:
        meta = item["meta"]
        path = item["path"]
        cwd = str(meta.get("cwd") or "")
        session_id = str(meta.get("id") or "")
        cwd_path = Path(cwd)
        valid = bool(cwd) and cwd_path.is_absolute()
        try:
            exists = valid and cwd_path.is_dir()
        except OSError:
            exists = False
        records.append(SessionRecord(path.name, str(path), session_id,
                                     make_title(meta, item["text"], cwd, session_id),
                                     str(meta.get("timestamp") or ""), cwd, exists, 0, 0, 0))
        if valid:
            counts[os.path.normcase(os.path.normpath(cwd))] += 1
    for record in records:
        record.shared_project_count = counts.get(os.path.normcase(os.path.normpath(record.cwd)), 1)
    if sizes:
        add_statistics(records, stats_root)
    return records, warnings


def scan_sessions(archive_dir: Path) -> list[SessionRecord]:
    records, warnings = read_records(archive_dir, sizes=True)
    for warning in warnings:
        print(warning, file=sys.stderr)
    return records


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def print_table(records: Iterable[SessionRecord]) -> None:
    rows = list(records)
    if not rows:
        print("No archived Codex sessions found.")
        return

    headers = ["#", "Title", "Session", "Size", "Files", "Status", "Size of", "Shared cwd", "Recorded cwd", "Verified task"]
    table: list[list[str]] = []
    for index, record in enumerate(rows, start=1):
        stats = record.statistics or unmeasured("Statistics unavailable.")
        table.append([
            str(index), truncate(record.title, 42), record.session_id[:8] or "(unknown)",
            human_size(stats["bytes"]) if stats["bytes"] is not None else "unknown",
            str(stats["files"]) if stats["files"] is not None else "unknown",
            stats["status"], stats.get("source", "cwd"), str(record.shared_project_count),
            record.cwd or "(none)", record.verified_task_dir or "(unverified)",
        ])

    widths = [len(header) for header in headers]
    for row in table:
        widths = [max(width, len(cell)) for width, cell in zip(widths, row)]

    fmt = "  ".join(f"{{:<{width}}}" for width in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * width for width in widths]))
    for row in table:
        print(fmt.format(*row))


def parse_indexes(value: str) -> list[int]:
    indexes: list[int] = []
    for piece in value.replace("，", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        try:
            indexes.append(int(piece))
        except ValueError as exc:
            raise SystemExit(f"Invalid index value: {piece}") from exc
    if not indexes:
        raise SystemExit("No indexes provided.")
    return indexes


def choose_records(
    records: list[SessionRecord],
    session_id: str | None,
    archive_file: str | None,
    index: int | None,
    indexes: str | None,
    title: str | None,
) -> list[SessionRecord]:
    if indexes:
        selected: list[SessionRecord] = []
        seen: set[int] = set()
        for parsed_index in parse_indexes(indexes):
            if parsed_index < 1 or parsed_index > len(records):
                raise SystemExit(f"Index {parsed_index} is out of range. Run scan to see available indexes.")
            if parsed_index not in seen:
                selected.append(records[parsed_index - 1])
                seen.add(parsed_index)
        return selected
    if index is not None:
        if index < 1 or index > len(records):
            raise SystemExit(f"Index {index} is out of range. Run scan to see available indexes.")
        return [records[index - 1]]
    if title:
        query = title.casefold()
        matches = [record for record in records if query in record.title.casefold()]
    elif session_id:
        matches = [record for record in records if record.session_id.startswith(session_id)]
    elif archive_file:
        matches = [record for record in records if record.archive_file == archive_file or record.archive_file.startswith(archive_file)]
    else:
        return []

    if len(matches) == 1:
        return matches
    if len(matches) > 1:
        previews = ", ".join(f"{records.index(record) + 1}:{record.title}" for record in matches[:5])
        raise SystemExit(f"Ambiguous selector. Matched {len(matches)} sessions: {previews}. Use --index or a longer title.")
    return []


def absolute(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if ".." in path.parts:
        raise ValueError("Please use an unambiguous path without '..'.")
    return path.absolute()


def archive_inputs(directory, root, *, sizes=False, optional_default=False):
    if optional_default:
        try:
            directory.lstat()
        except FileNotFoundError:
            # New profiles may have no archive tree until the first chat is archived.
            if directory.parent.is_dir():
                return [], [], {}
    records, warnings = read_records(directory, sizes=sizes, stats_root=root)
    claims = defaultdict(set)
    for r in records:
        if r.session_id:
            claims[r.cwd].add(r.session_id)
    return records, warnings, claims


def fingerprint(path: Path, kind: str) -> list[int]:
    st = path.lstat()
    if kind == "archive" and not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Not a regular archive file: {path}")
    if kind == "project" and not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"Not a workspace directory: {path}")
    return [st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_size]


def selected_records(records, args):
    if args.session_ids:
        matches = []
        for ident in dict.fromkeys(args.session_ids):
            candidates = [r for r in records if r.session_id == ident]
            if len(candidates) != 1:
                raise ValueError(f"Expected one archived record for full ID {ident}.")
            matches.extend(candidates)
        return matches
    matches = choose_records(records, args.session_id, args.archive_file, args.index, args.indexes, args.title)
    if not matches:
        raise ValueError("No matching archived session. For a missing chat, run orphans.")
    return matches


def build_plan(args):
    home, root, archive = args.home_path, args.root_path, args.archive_path
    records, warnings, claims = archive_inputs(archive, root, optional_default=args.archive_dir is None)
    target = args.target or "both"
    direct_paths = [args.project] if args.project else args.projects
    use_files = target in ("both", "project")
    use_chat = target in ("both", "archive")
    if direct_paths and args.target is None:
        target, use_files, use_chat = "project", True, False
    if direct_paths and use_chat:
        raise ValueError("An orphan directory has no chat to delete; select files only.")
    if args.delete_thread and not use_chat:
        raise ValueError("A files-only plan cannot include native conversation deletion.")
    native = use_chat and (args.delete_thread or args.permanent)
    chosen = [] if direct_paths else selected_records(records, args)
    selected_ids = {r.session_id for r in chosen}
    if "" in selected_ids:
        raise ValueError("Missing thread ID. Cannot lock the selection to its preview.")
    actions = []
    owners = {}
    if use_files:
        inv = inventory(home, root, claims)
        inv.errors.extend(w for w in warnings if w.startswith("[incomplete]"))
        paths = [absolute(p) for p in direct_paths] if direct_paths else []
        for record in chosen:
            path = inv.output_for(record.session_id)
            if path is None:
                raise ValueError(f"No unique task output directory is recorded for {record.session_id}.")
            paths.append(path)
        for path in sorted(set(paths)):
            inv.check_workspace(path, selected_ids)
            owners[str(path)] = sorted(inv.owner_ids(path))
            actions.append(("project", path))
    if use_chat and not native:
        for path in sorted({Path(r.archive_path) for r in chosen}):
            if archive.is_symlink() or path.resolve() != archive.resolve() / path.relative_to(archive):
                raise ValueError(f"Linked archive paths are protected: {path}")
            actions.append(("archive", path))
    archive_files = {r.session_id: Path(r.archive_path) for r in chosen}
    threads = native_plan(home, sorted(selected_ids), archive_files) if native else {}
    cli = native_command() if threads else None
    plan = {
        "version": 1, "scope": target, "permanent_files": args.permanent,
        "selected_ids": sorted(selected_ids),
        "selected_archives": sorted((r.session_id, r.archive_path) for r in chosen),
        "workspace_owners": owners,
        "archive_root": str(archive), "codex_home": str(home), "workspace_root": str(root),
        "trash": str(absolute(args.trash_dir)) if args.trash_dir else (
            "macOS Trash" if sys.platform == "darwin" else str(Path.home() / "Documents" / "Codex_Trash")),
        "items": [{"kind": kind, "path": str(p), "identity": fingerprint(p, kind)} for kind, p in actions],
        "native_threads": threads, "native_cli": cli,
    }
    token = hashlib.sha256(json.dumps(plan, ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    return plan, token, warnings


def show_plan(plan, token, as_json, warnings):
    if as_json:
        print(json.dumps({"plan": plan, "expect": token, "warnings": warnings}, ensure_ascii=False, indent=2))
        return
    for warning in warnings:
        print(warning, file=sys.stderr)
    for tid in plan["selected_ids"]:
        print(f"Selected archived conversation: {tid}")
    for item in plan["items"]:
        operation = "permanently delete" if plan["permanent_files"] else f'move to {plan["trash"]}'
        print(f'{operation} [{item["kind"]}]: {item["path"]}')
    for tid, children in plan["native_threads"].items():
        print(f"Official Codex permanent chat deletion: {tid}; linked child/side chats: {children}")
    print("Preview token:", token)


@contextmanager
def serialize_apply(home: Path):
    # Independent CLI invocations must not dispose of the same preview concurrently.
    guard = home / "codex-cleaner"
    guard.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (guard / "apply.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            lock = lambda: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            lock()
        except OSError as exc:
            raise ValueError("Another cleanup is applying. Retry after it finishes.") from exc
        yield


def clean(args) -> int:
    plan, token, warnings = build_plan(args)
    if not args.yes:
        show_plan(plan, token, args.json, warnings)
        return 0
    if not args.expect or not hmac.compare_digest(token, args.expect):
        raise ValueError("The preview is missing or has changed. Preview again and confirm the displayed scope.")
    actions = [(item["kind"], Path(item["path"])) for item in plan["items"]]
    scopes = plan["native_threads"]
    archive_by_id = dict(plan["selected_archives"])

    def remove_thread(tid):
        return delete_native(plan["native_cli"], args.home_path, tid, scopes[tid], Path(archive_by_id[tid]))
    def before_file(kind, path):
        if kind == "project":
            _, notices, claims = archive_inputs(args.archive_path, args.root_path, optional_default=args.archive_dir is None)
            refreshed = inventory(args.home_path, args.root_path, claims)
            refreshed.errors.extend(w for w in notices if w.startswith("[incomplete]"))
            refreshed.check_workspace(path, set(plan["selected_ids"]))
            if sorted(refreshed.owner_ids(path)) != plan["workspace_owners"][str(path)]:
                raise ValueError("Workspace ownership changed since the preview.")
    signatures = {Path(i["path"]): i["identity"] for i in plan["items"]}
    with serialize_apply(args.home_path):
        journal = execute_actions(actions, permanent=args.permanent,
                                  trash_dir=absolute(args.trash_dir) if args.trash_dir else None,
                                  journal_dir=args.home_path / "codex-cleaner" / "journals",
                                  thread_ids=list(scopes), thread_scopes=scopes, delete_thread=remove_thread if scopes else None,
                                  expected_fingerprints=signatures, before_file=before_file)
    if args.json:
        print(json.dumps({"applied": True, "journal": str(journal)}, ensure_ascii=False))
    else:
        print(f"Completed. Recovery and progress journal: {journal}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect archived Codex chats and their dedicated workspaces.")
    parser.add_argument("--codex-home", help="Default: CODEX_HOME or ~/.codex.")
    parser.add_argument("--archive-dir", help="Default: archived_sessions under the selected Codex home.")
    parser.add_argument("--codex-root", default=str(Path.home() / "Documents" / "Codex"))
    parser.add_argument("--trash-dir", help="Use a private recovery directory instead of the platform default.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("scan", "orphans"):
        commands.add_parser(name).add_argument("--json", action="store_true")
    action = commands.add_parser("clean")
    sel = action.add_mutually_exclusive_group(required=True)
    sel.add_argument("--index", type=int)
    sel.add_argument("--indexes", help="Comma-separated row numbers from the current scan.")
    sel.add_argument("--title")
    sel.add_argument("--session-id", help="A unique ID prefix.")
    sel.add_argument("--session-ids", nargs="+", help="Exact IDs from the displayed scan.")
    sel.add_argument("--archive-file")
    sel.add_argument("--project", help="An identified orphan task directory.")
    sel.add_argument("--projects", nargs="+", help="Identified orphan directories.")
    mode = action.add_mutually_exclusive_group()
    mode.add_argument("--target", choices=["archive", "project", "both"])
    mode.add_argument("--conversation-only", dest="target", action="store_const", const="archive")
    mode.add_argument("--files-only", dest="target", action="store_const", const="project")
    action.add_argument("--delete-thread", action="store_true", help="Use native permanent chat deletion; workspace disposal is independent.")
    action.add_argument("--permanent", action="store_true", help="Permanently dispose of the selected items. Chats use native Codex deletion.")
    action.add_argument("--expect", help="Token from the exact preview shown to the user.")
    action.add_argument("--yes", action="store_true")
    action.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    import sqlite3
    import subprocess
    args = build_parser().parse_args(argv)
    try:
        args.home_path = absolute(args.codex_home or default_codex_home())
        args.archive_path = absolute(args.archive_dir or args.home_path / "archived_sessions")
        args.root_path = absolute(args.codex_root)
        if args.command == "clean":
            return clean(args)
        records, warnings, claims = archive_inputs(args.archive_path, args.root_path,
                                                  optional_default=args.archive_dir is None)
        if args.command == "scan":
            if records:
                inv = inventory(args.home_path, args.root_path, claims)
                inv.errors.extend(w for w in warnings if w.startswith("[incomplete]"))
                warnings = list(dict.fromkeys(warnings + inv.errors))
                add_statistics(records, args.root_path, inv)
            if args.json:
                print(json.dumps([asdict(record) for record in records], indent=2, ensure_ascii=False))
            else:
                print_table(records)
        else:
            inv = inventory(args.home_path, args.root_path, claims)
            warnings = list(inv.errors) + warnings
            inv.errors.extend(w for w in warnings if w.startswith("[incomplete]"))
            results = inv.orphans()
            if args.json:
                print(json.dumps({"workspaces": results, "warnings": warnings}, indent=2, ensure_ascii=False))
            else:
                for row in results:
                    stats = row["statistics"]
                    size = "unknown" if stats["bytes"] is None else human_size(stats["bytes"])
                    if stats["status"] == "partial":
                        size = f">= {size} (partial)"
                    print(f'{row["status"]}  {size}  {row["path"]}  {row["reason"]}')
                if not results:
                    print("No unmatched dated task directories found.")
        for warning in warnings:
            print(warning, file=sys.stderr)
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
