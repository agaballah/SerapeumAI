"""Hold only requests that explicitly depend on an unready local project file."""
from __future__ import annotations

import re
from pathlib import Path

from src.application.services.project_readiness import read_intake_readiness
from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.windows_paths import io_path


def _mentioned(query, value):
    # Match the whole name, not an extension or part of another file's name.
    return re.search(r"(?<![\w./-])" + re.escape(value) + r"(?![\w/-]|\.[\w])", query) is not None


def explicit_project_source_hold(db, project_id, root, query, observed_paths=()):
    """Check exact current bytes in the background request thread.

    General references are not looked up here. The only candidates are paths
    observed under this project or paths already in this project database.
    Existing engineering source/edition checks still run on allowed requests.
    """
    root = Path(root).resolve()
    query = query.replace("\\", "/").casefold()
    paths = set(map(str, observed_paths))
    paths.update(str(row[0]) for row in db.execute(
        "SELECT abs_path FROM documents WHERE project_id=?", (project_id,)
    ) if row[0])
    groups = {}
    for name in paths:
        path = Path(name)
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        short = path.name.casefold()
        explicit_relative = len(relative.parts)>1 and _mentioned(query,relative.as_posix().casefold())
        if explicit_relative or _mentioned(query,short):
            matches = groups.setdefault(short, [])
            matches.append((path,relative,explicit_relative))
    chosen = {}
    for matches in groups.values():
        scoped = [m for m in matches if m[2]] or matches
        if len(scoped)>1 and not all(m[2] for m in scoped):
            return "Several project files have this name. Specify the folder and file name: " + scoped[0][0].name
        for path, relative, _ in scoped:
            chosen[str(path)] = relative
    if not chosen:
        return None

    from src.application.services.project_intake import SOURCE_EXTENSIONS, authorized_source
    exact = {}
    for path, relative in sorted(chosen.items()):
        if relative.suffix.casefold() not in SOURCE_EXTENSIONS:
            return f"Project source is not supported: {relative.as_posix()}."
        try:
            local = authorized_source(root,path)
            before = Path(io_path(local)).stat()
            digest = sha256_file(local)
            after = Path(io_path(local)).stat()
        except (OSError, ValueError):
            return f"Project source is missing or cannot be read: {relative.as_posix()}."
        if (before.st_size,before.st_mtime_ns,before.st_ctime_ns,before.st_ino) != (
                after.st_size,after.st_mtime_ns,after.st_ctime_ns,after.st_ino):
            return f"Project source is changing or waiting to be read: {relative.as_posix()}."
        exact[path] = digest

    current = read_intake_readiness(db,project_id,exact,enumerated=True)
    for source in current.sources:
        if source.state in {"extracted", "review_required"}:
            continue
        path = chosen[source.path].as_posix()
        labels = {
            "queued": "waiting to be read", "extracting": "still being read",
            "failed": "not readable", "partial": "only partly read",
            "needs_visual": "waiting for visual processing", "unsupported": "not supported",
        }
        return f"Project source is {labels.get(source.state, 'not ready')}: {path}."
    return None
