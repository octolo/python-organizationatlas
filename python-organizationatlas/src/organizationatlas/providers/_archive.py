"""Keep the large files of a source for a day, and for longer when it does not answer."""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

_DAY = 24 * 60 * 60
_folder: Path | None = None


def cache_folder() -> Path:
    """Return the folder of ``ORGANIZATIONATLAS_CACHE_DIR``, or a private one for this process's user."""
    global _folder
    chosen = os.environ.get("ORGANIZATIONATLAS_CACHE_DIR")
    if chosen:
        folder = Path(chosen)
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    if _folder is None or not _folder.is_dir():
        try:
            folder = Path.home() / ".cache" / "organizationatlas"
            folder.mkdir(parents=True, exist_ok=True)
            if not os.access(folder, os.W_OK):
                raise PermissionError(folder)
        except (OSError, RuntimeError):
            folder = Path(tempfile.mkdtemp(prefix="organizationatlas-"))
        _folder = folder
    return _folder


def kept_file(name: str, fetch: Callable[[Path], object], *, max_age: float = _DAY) -> Path:
    """Return a file that ``fetch`` writes, asked for again when it is older than ``max_age`` seconds."""
    path = cache_folder() / name
    known = path.stat().st_mtime if path.exists() else None
    if known is not None and time.time() - known < max_age:
        return path
    handle, temporary = tempfile.mkstemp(prefix=f".{name}-", dir=path.parent)
    os.close(handle)
    try:
        fetch(Path(temporary))
        os.replace(temporary, path)
    except Exception:
        if known is None:
            raise
        # An older copy is worth more than nothing.
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path
