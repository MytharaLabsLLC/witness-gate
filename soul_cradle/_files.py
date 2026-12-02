"""Private file handling for the package's record files.

One helper, used for the files this package writes that carry the
record: the judgment ledger (plug.py) and the standing audit log
(standing.py). Kept in its own module because the import graph
between the assessors, standing, and the gate cannot carry it.
"""

from __future__ import annotations

import os


def open_append_private(path: str):
    """Open a record file for appending text, owner-only where the
    platform supports it.

    On POSIX the file is created with 0600 permissions, and an
    existing file found with wider permissions is tightened to
    0600 on open. Permission handling never alters the contents,
    so ledger verification is unaffected; on platforms without
    POSIX modes the file is opened normally.
    """
    if os.name == "posix":
        try:
            mode = os.stat(path).st_mode
            if mode & 0o077:
                os.chmod(path, 0o600)
        except OSError:
            # Missing file (created below) or a platform that will
            # not report or set modes: the os.open mode still
            # governs creation.
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        return os.fdopen(fd, "a", encoding="utf-8")
    return open(path, "a", encoding="utf-8")
