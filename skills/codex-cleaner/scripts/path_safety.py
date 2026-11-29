"""Recognize pathname redirection without rejecting ordinary cloud placeholders."""

from __future__ import annotations

import os
from pathlib import Path
import stat


def redirected_stat(info) -> bool:
    # IsReparseTagNameSurrogate: junctions/mount points and Windows symlinks
    # redirect names. Cloud placeholders are reparse points but do not do this.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def is_redirected(path: Path) -> bool:
    try:
        return redirected_stat(path.lstat())
    except (FileNotFoundError, NotADirectoryError):
        return False


def redirected_root(path: Path) -> bool:
    """Check a scan root, including Windows redirected ancestors.

    POSIX system aliases (e.g. /var on macOS) remain valid scan prefixes.
    Selected cleanup paths additionally require a canonical parent.
    """
    return is_redirected(path) or (os.name == "nt" and any(is_redirected(p) for p in path.parents))


def require_unredirected_tree(path: Path) -> None:
    """Reject links before a whole-directory move can fall back to copying.

    shutil.copytree follows directory junctions even with symlinks=True.
    Refuse these trees rather than copying or deleting an external target.
    """
    if redirected_root(path):
        raise ValueError(f"Linked cleanup directory is protected: {path}")
    def raise_error(error):
        raise error
    for base, dirs, files in os.walk(path, followlinks=False, onerror=raise_error):
        parent = Path(base)
        for name in dirs + files:
            if is_redirected(parent / name):
                raise ValueError(f"Linked cleanup descendant is protected: {parent / name}")
