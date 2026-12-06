"""Atomic single-file publication primitives for the application facade."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from datumtrace.diagnostics import Diagnostic, diagnostic
from datumtrace.project.wire import raw_digest


def atomic_publish(path: Path, data: bytes, *, overwrite: bool) -> Diagnostic | None:
    """Flush a staged file and atomically replace or no-replace its destination."""
    committed = False
    staged: Path | None = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, prefix=".datumtrace-", delete=False
        ) as f:
            staged = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if overwrite:
            os.replace(staged, path)
            committed = True
        else:
            try:
                os.link(staged, path)
            except FileExistsError:
                return diagnostic("DESTINATION_EXISTS", "export", artifact=str(path))
            committed = True
            staged.unlink()
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        message = None
        if committed:
            message = f"Committed artifact SHA-256: {raw_digest(data)}."
        return diagnostic(
            "COMMIT_DURABILITY_UNKNOWN" if committed else "WRITE_FAILED",
            "export",
            message,
            artifact=str(path),
        )
    finally:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
    return None
