"""Execute a confirmed cleanup and checkpoint each action in a recoverable manifest."""

from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .native_threads import NativeDeletionError
else:
    from native_threads import NativeDeletionError

if __package__:
    from .path_safety import redirected_stat, require_unredirected_tree
else:
    from path_safety import redirected_stat, require_unredirected_tree


# Return the URL actually chosen by Foundation (colliding names may be renamed).
# Base64 preserves UTF-8 paths, including tabs and newlines, through osascript.
_MAC_TRASH = """
use framework "Foundation"
use scripting additions

on run argv
    set fileURL to current application's NSURL's fileURLWithPath:(item 1 of argv)
    set fm to current application's NSFileManager's defaultManager()
    set {moved, destination, moveError} to fm's trashItemAtURL:fileURL resultingItemURL:(reference) |error|:(reference)
    if not (moved as boolean) then error (moveError's localizedDescription() as text)
    if destination is missing value then error "Foundation returned no destination."
    set receiptData to (destination's |path|())'s dataUsingEncoding:(current application's NSUTF8StringEncoding)
    return (receiptData's base64EncodedStringWithOptions:0) as text
end run
"""


class MacTrashUnconfirmed(OSError):
    def __init__(self, message, returncode=None, destination=None):
        super().__init__(f"{message}; the move may already have completed. Inspect Finder Trash before retrying.")
        self.returncode = returncode
        self.destination = destination


def _mac_trash(path):
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-l", "AppleScript", "-e", _MAC_TRASH, str(path)],
            capture_output=True, check=False,
        )
    except KeyboardInterrupt as error:
        raise MacTrashUnconfirmed("Interrupted while waiting for the macOS Trash receipt") from error

    try:
        destination = base64.b64decode(result.stdout.strip(), validate=True).decode("utf-8")
        if not Path(destination).is_absolute() or "\x00" in destination or Path(destination) == path:
            destination = None
    except (ValueError, UnicodeError):
        destination = None
    if result.returncode or destination is None:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        if not detail:
            detail = f"Trash helper exited with code {result.returncode} without a confirmed destination"
        raise MacTrashUnconfirmed(detail, result.returncode, destination)
    return destination


def _windows_trash(path):
    if __package__:
        from .windows_recycle import recycle
    else:
        from windows_recycle import recycle
    return recycle(path)


def _checkpoint(manifest, record):
    """Never replace the previous checkpoint with a truncated JSON document."""
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=manifest.parent, delete=False,
    ) as stream:
        temp = Path(stream.name)
        try:
            json.dump(record, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, manifest)
        if os.name == "posix":
            directory = os.open(manifest.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temp.unlink(missing_ok=True)


def _overlap(a, b):
    return a == b or a in b.parents or b in a.parents


def _identity(path, label):
    # Callers pass canonical, absolute paths. Reject redirected ancestors rather
    # than resolving the input to a possibly different cleanup target.
    if not path.is_absolute() or path.parent.resolve(strict=True) != path.parent:
        raise ValueError(f"Cleanup path has a noncanonical parent: {path}")
    info = path.lstat()
    expected_type = stat.S_ISDIR if label == "project" else stat.S_ISREG
    if not expected_type(info.st_mode) or redirected_stat(info):
        raise ValueError(f"Invalid {label} type or link: {path}")
    if path.parent == path:
        raise ValueError(f"Cannot clean a filesystem root: {path}")
    if label == "project":
        require_unredirected_tree(path)
    return [info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_size]


def execute_actions(
    actions: list[tuple[str, Path]],
    *,
    permanent: bool,
    trash_dir: Path | None,
    journal_dir: Path,
    thread_ids=(),
    delete_thread=None,
    thread_scopes=None,
    expected_fingerprints: dict[Path, list[int]] | None = None,
    before_file=None,
) -> Path:
    """Execute confirmed file actions, then native deletions; return the journal path.

    A pending action hasn't started. A started or failed action may have had a
    side effect; inspect both locations or the native thread before retrying.
    """
    if before_file is not None and not callable(before_file):
        raise ValueError("Invalid ownership check callback")
    thread_ids = list(thread_ids)
    if thread_ids and not callable(delete_thread):
        raise ValueError("Native conversation deletion requires a native deletion handler")
    valid_ids = all(isinstance(t, str) and t.strip() for t in thread_ids)
    if not valid_ids or len(set(thread_ids)) != len(thread_ids):
        raise ValueError("Native conversation IDs must be nonempty and unique")
    if thread_scopes is not None and set(thread_scopes) != set(thread_ids):
        raise ValueError("Native conversation scopes must match the selected roots")
    if not actions and not thread_ids:
        raise ValueError("No cleanup actions selected")

    journal_dir = Path(journal_dir).expanduser().resolve()
    if trash_dir is None and sys.platform not in ("darwin", "win32") and not permanent:
        trash_dir = Path.home() / "Documents" / "Codex_Trash"
    if trash_dir is not None:
        trash_dir = Path(trash_dir).expanduser().resolve()

    batch = uuid.uuid4().hex
    if permanent:
        file_mode = "permanent"
    elif trash_dir is None:
        file_mode = "windows-recycle-bin" if sys.platform == "win32" else "macos-trash"
    else:
        file_mode = "private-trash"
    record = {
        "version": 1,
        "operation": batch,
        "created": datetime.now(timezone.utc).isoformat(),
        "mode": file_mode,
        "state": "prepared",
        "actions": [],
    }
    identities = {}
    for n, (label, source) in enumerate(actions):
        if label not in ("project", "archive"):
            raise ValueError(f"Unknown file action: {label}")
        source = Path(source)
        identity = _identity(source, label)
        if expected_fingerprints is not None and expected_fingerprints.get(source) != identity:
            raise ValueError(f"Cleanup item changed since preview or was not confirmed: {source}")
        if _overlap(source, journal_dir) or (trash_dir and _overlap(source, trash_dir)):
            raise ValueError(f"Cleanup target overlaps its journal or trash: {source}")
        if any(_overlap(source, other) for other in identities):
            raise ValueError(f"Overlapping or duplicate cleanup paths: {source}")
        identities[source] = identity
        dest = None
        if not permanent and trash_dir is not None:
            dest = str(trash_dir / f"{batch}_{n}_{label}_{source.name}")
        record["actions"].append({
            "label": label,
            "disposition": file_mode,
            "source": str(source),
            "destination": dest,
            "status": "pending",
        })
        if file_mode == "macos-trash":
            record["actions"][-1]["source_identity"] = {"device": identity[0], "inode": identity[1]}
    for thread_id in thread_ids:
        item = {"label": "thread", "disposition": "native-permanent-delete",
                "thread_id": thread_id, "status": "pending"}
        if thread_scopes is not None:
            item["descendant_ids"] = list(thread_scopes[thread_id])
            item["postcondition"] = {"status": "not_checked"}
        record["actions"].append(item)

    journal_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    manifest = journal_dir / f"{batch}.json"
    _checkpoint(manifest, record)
    completed = 0
    item = None
    try:
        for item in record["actions"]:
            record["state"] = "running"
            item["status"] = "started"
            _checkpoint(manifest, record)
            label = item["label"]
            if label == "thread":
                try:
                    receipt = delete_thread(item["thread_id"])
                except NativeDeletionError as exc:
                    item.update(exc.receipt)
                    raise
                if thread_scopes is not None:
                    if not isinstance(receipt, dict) or receipt.get("postcondition", {}).get("status") != "verified_absent":
                        raise RuntimeError("Native deletion handler returned no verified index result")
                    item.update(receipt)
            else:
                source = Path(item["source"])
                if before_file is not None:
                    before_file(label, source)
                if _identity(source, label) != identities[source]:
                    raise ValueError(f"Cleanup item changed since preflight: {source}")
                if permanent:
                    if label == "project":
                        shutil.rmtree(source)
                    else:
                        source.unlink()
                elif trash_dir is None:
                    if sys.platform == "win32":
                        evidence = _windows_trash(source)
                        item["recycle"] = evidence
                        item["destination"] = evidence["destination"]
                    else:
                        item["destination"] = _mac_trash(source)
                else:
                    trash_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                    dest = Path(item["destination"])
                    if os.path.lexists(dest):
                        raise FileExistsError(f"Trash destination already exists: {dest}")
                    shutil.move(str(source), str(dest))
            item["status"] = "done"
            completed += 1
            _checkpoint(manifest, record)
        record["state"] = "done"
        _checkpoint(manifest, record)
        return manifest
    except (Exception, KeyboardInterrupt) as exc:
        if item is not None and item["status"] != "done":
            item["status"] = "failed"
            if isinstance(exc, MacTrashUnconfirmed):
                item["status"] = "unknown"
                try:
                    after = Path(item["source"]).lstat()
                    original = item["source_identity"]
                    original_id = (original["device"], original["inode"])
                    source_state = "same_entry" if (after.st_dev, after.st_ino) == original_id else "replaced"
                except FileNotFoundError:
                    source_state = "absent"
                except OSError:
                    source_state = "unreadable"
                item["trash_receipt"] = {"exit_code": exc.returncode, "source_after": source_state,
                                         "reported_destination": exc.destination}
            item["error"] = str(exc)
            if getattr(exc, "evidence", None) is not None:
                item["recycle"] = exc.evidence
        record["state"] = "interrupted"
        try:
            _checkpoint(manifest, record)
        except OSError:
            # The previous checkpoint still identifies the operation in flight.
            pass
        raise RuntimeError(
            f"Cleanup interrupted ({completed}/{len(record['actions'])} confirmed complete). "
            f"Inspect the journal before retrying: {manifest}. {exc}"
        ) from exc
