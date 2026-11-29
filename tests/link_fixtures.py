"""Create real directory-link fixtures without requiring Windows symlink privilege."""

import errno
import os
from pathlib import Path


JUNCTION_TAG = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT


def _link_path(temp_root: Path, link: Path) -> Path:
    """Check the lexical link location without resolving its final component."""
    root = Path(temp_root).resolve(strict=True)
    path = Path(link).absolute()
    if ".." in path.parts or path == root or not path.is_relative_to(root):
        raise ValueError("The link fixture must stay inside its temporary directory.")
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError("The fixture link parent must not redirect elsewhere.")
    return path


def _remove_directory_link(temp_root: Path, link: Path, kind: str) -> None:
    path = _link_path(temp_root, link)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if kind == "junction":
        if getattr(info, "st_reparse_tag", None) != JUNCTION_TAG or path.is_symlink():
            raise AssertionError("Refusing to remove a replaced junction fixture.")
        # Remove only the junction entry. Never recurse into its target.
        path.rmdir()
    else:
        if not path.is_symlink():
            raise AssertionError("Refusing to remove a replaced symlink fixture.")
        path.unlink()


def create_directory_link(testcase, temp_root, link, target, *, force_junction=False) -> str:
    """Return 'symlink' or 'junction' and register safe, link-only cleanup.

    Both paths must be within the caller's TemporaryDirectory. On Windows,
    insufficient symlink privilege uses CPython's native junction operation;
    it creates a real NTFS reparse point without running a command shell.
    force_junction lets Windows regressions exercise junctions explicitly.
    """
    root = Path(temp_root).resolve(strict=True)
    link = _link_path(root, Path(link))
    target = Path(target).resolve(strict=True)
    if target == root or not target.is_relative_to(root) or not target.is_dir():
        raise ValueError("The fixture target must be a directory inside the temporary root.")
    if os.path.lexists(link):
        raise FileExistsError(link)
    if force_junction and os.name != "nt":
        raise ValueError("Directory junction fixtures require Windows.")

    kind = "symlink"
    if not force_junction:
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            denied = (getattr(exc, "winerror", None) in (5, 1314)
                      or exc.errno in (errno.EACCES, errno.EPERM))
            if os.name != "nt" or not denied:
                raise
            kind = "junction"
    else:
        kind = "junction"

    if kind == "junction":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    testcase.addCleanup(_remove_directory_link, root, link, kind)

    info = link.lstat()
    if kind == "junction":
        testcase.assertEqual(getattr(info, "st_reparse_tag", None), JUNCTION_TAG)
        testcase.assertFalse(link.is_symlink())
    else:
        testcase.assertTrue(link.is_symlink())
    testcase.assertTrue(link.samefile(target))
    return kind
