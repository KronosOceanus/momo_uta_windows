"""Directory traversal that does not follow nested reparse points.

The application accepts user-selected roots and individual files, but recursive
scans must not walk through a junction (or another reparse-directory link)
embedded below one of those roots.  ``Path.rglob`` follows those links on some
Windows/Python combinations, so the two scanners use this small shared walker.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Iterator


# FILE_ATTRIBUTE_REPARSE_POINT.  Keep the literal as a fallback because this
# constant is not exposed by every Python version supported by the app.
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


def is_reparse_directory(path: Path) -> bool:
    """Return whether *path* is a directory link/reparse point.

    ``Path.is_symlink`` covers POSIX symlinks and Windows symlinks.  Windows
    junctions are not symlinks, but ``lstat`` exposes their reparse attribute
    in ``st_file_attributes``.  Use ``lstat`` so checking a child never follows
    it before deciding whether it may be descended into.
    """
    try:
        if path.is_symlink():
            return True
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    return bool(getattr(info, "st_file_attributes", 0)
                & _FILE_ATTRIBUTE_REPARSE_POINT
                or getattr(info, "st_reparse_tag", 0))


def iter_tree(root: Path) -> Iterator[Path]:
    """Yield a root's descendants without descending nested reparse dirs.

    The selected root itself is deliberately allowed even if it is a junction
    or another reparse directory.  A reparse directory encountered below it
    is yielded as an entry (matching recursive glob accounting) but its
    contents are not visited.  Files and directories are both yielded; callers
    retain their existing suffix filtering, scan limits, and cancellation
    checks.
    """
    root = Path(root)

    def walk(directory: Path, *, selected_root: bool = False) -> Iterator[Path]:
        if not selected_root and is_reparse_directory(directory):
            return
        try:
            children = sorted(directory.iterdir(), key=lambda item: str(item))
        except OSError:
            return
        for child in children:
            yield child
            try:
                is_directory = child.is_dir()
            except OSError:
                continue
            if not is_directory or is_reparse_directory(child):
                continue
            yield from walk(child)

    try:
        if root.is_dir():
            yield from walk(root, selected_root=True)
    except OSError:
        return
