"""Shared mounted-source verification for facts and coverage."""
import sqlite3

def verify_fact_source_archives(db,facts,project_id,checked=None):
    """Mounted model authority requires actual immutable bytes, not only a DB status.
    Historical facts remain inspectable through the audit API.
    """
    from src.infra.persistence.original_archive import resolve_archive,sha256_file,current_mounted_source_matches
    checked={} if checked is None else checked
    usable,held=[],[]
    for fact in facts:
        entries=fact.get("lineage") or []
        source_required=str(fact.get("fact_type","")).startswith(("document.","bim.","schedule.","project.assertion."))
        ok=bool(entries) if source_required else True
        if fact.get("project_id") and fact["project_id"]!=project_id:
            ok=False
        for entry in entries:
            version=entry.get("file_version_id")
            if version not in checked:
                try:
                    row=db.execute("""SELECT fv.sha256,fv.archive_relpath,fv.source_path FROM file_versions fv
                        JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=? AND fr.project_id=?""",
                        (version,project_id)).fetchone()
                    path=resolve_archive(db.root_dir,row[0],row[1]) if row and row[1] else None
                    checked[version]=(str(path),row[0]) if path and path.is_file() and sha256_file(path)==row[0] and current_mounted_source_matches(db.root_dir,row[2],row[0]) else None
                except (ValueError,OSError,AttributeError,sqlite3.Error):
                    checked[version]=None
            verified=checked[version]
            if not verified:
                ok=False
                break
            entry["archived_source_path"],entry["archive_sha256"]=verified
            entry["archive_status"]="VERIFIED_SHA256"
        (usable if ok else held).append(fact)
    return usable,held

