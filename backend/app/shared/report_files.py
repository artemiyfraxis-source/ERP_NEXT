"""Where a one-off command puts its report when the operator named no file. On the server the container's own files are
read-only (deploy/docker-compose.yml): ERP_REPORT_DIR is the folder kept there; unset — the path as given, as on a developer's PC."""

from __future__ import annotations

import os
from pathlib import Path


def default_report(path: str | Path) -> Path:
    folder = os.environ.get("ERP_REPORT_DIR", "").strip()
    return Path(folder) / Path(path).name if folder else Path(path)


def why_not_writable(*paths: Path) -> str:
    """Empty — every file can be written (an absent one is created); otherwise the reason. Asked BEFORE the database is
    changed: a report that fails afterwards leaves changes nobody has a list of."""
    for path in paths:
        try:
            with path.open("a", encoding="utf-8"):
                pass
        except OSError as error:
            return f"{path}: {error.strerror or error}"
    return ""
