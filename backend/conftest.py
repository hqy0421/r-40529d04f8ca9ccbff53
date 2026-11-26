"""Environment resilience for running the suite inside containers.

Some bind-mounted temp directories (observed on 9p/drvfs mounts of a Windows
host folder) allow ``tempfile.TemporaryFile`` creation but fail later when
pytest's file-descriptor output capture rewinds/truncates the file in
``readouterr()``. That surfaces as a cascade of capture-teardown ERRORs even
though every test itself passes.

Only when the default temporary directory actually exhibits the failure do we
redirect :mod:`tempfile` at a local, known-good directory. On a normal
filesystem this module performs one harmless probe and changes nothing.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _truncate_roundtrip_ok(directory: str | None) -> bool:
    try:
        handle = tempfile.TemporaryFile(buffering=0, dir=directory)
    except OSError:
        return False
    try:
        handle.write(b"probe")
        handle.seek(0)
        handle.read()
        handle.seek(0)
        handle.truncate()
    except OSError:
        return False
    finally:
        try:
            handle.close()
        except OSError:
            pass
    return True


if not _truncate_roundtrip_ok(None):
    for candidate in (os.environ.get("PW_TEST_TMPDIR"), "/var/tmp"):
        if not candidate:
            continue
        try:
            target = Path(candidate) / "pulsewatch-pytest-tmp"
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        if _truncate_roundtrip_ok(str(target)):
            tempfile.tempdir = str(target)
            os.environ["TMPDIR"] = str(target)
            break
