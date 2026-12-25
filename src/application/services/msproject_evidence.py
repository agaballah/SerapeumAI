"""Version-scoped read-only Microsoft Project records."""
import json

def query_msproject(db, file_version_id=None, record_kind="task",limit=20,count_only=False):
    project=getattr(db,"project_id",None)
    if not project:
        return []
    select=("r.file_version_id, fv.source_path, r.source_kind, COUNT(*) AS count" if count_only else
            "r.file_version_id, fv.source_path, r.source_kind, r.source_uid, r.record_kind, r.raw_json")
    sql=f"""SELECT {select} FROM mspdi_records r JOIN file_versions fv ON fv.file_version_id=r.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        JOIN extraction_runs er ON er.run_id=r.run_id AND er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
        WHERE fr.project_id=? AND r.record_kind=? AND er.status IN ('SUCCESS','PARTIAL')"""
    params=[project,record_kind]
    if file_version_id:
        sql+=" AND r.file_version_id=?"
        params.append(file_version_id)
    else:
        sql+=" AND EXISTS (SELECT 1 FROM documents d WHERE d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256)"
    if count_only:
        sql+=" GROUP BY r.file_version_id,fv.source_path,r.source_kind ORDER BY fv.source_path"
    else:
        sql+=" ORDER BY fv.source_path,r.ordinal LIMIT ?"
        params.append(max(1,min(int(limit),200)))
    return [dict(r) for r in db.execute(sql,tuple(params)).fetchall()]

def schedule_inspector(db,file_version_id):
    row=db.execute("SELECT fv.*,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE file_version_id=?",(file_version_id,)).fetchone()
    if row is None or (db.project_id and row["project_id"]!=db.project_id):
        raise ValueError("Schedule version is outside mounted project")
    run=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    info=json.loads(run[1] or "{}") if run else {}
    records={kind:[json.loads(r["raw_json"]) for r in query_msproject(db,file_version_id,kind,200)] for kind in ("project","task","relation","calendar","mpp_cached_field","mpp_native_fixed_field","mpp_native_manual_field","mpp_native_assignment_field","mpp_native_resource_field","mpp_native_calendar_link","mpp_native_relation")}
    records["mpp_native_relation_raw_stream"]=[json.loads(r["raw_json"]) for r in query_msproject(db,file_version_id,"mpp_native_relation_raw_stream",8)]
    from pathlib import Path
    title=Path(row["source_path"]).name
    report="\n".join(["Microsoft Project schedule - review only","Source: "+row["source_path"],"Version: "+file_version_id,
        "Original SHA-256: "+row["sha256"],"Status: "+str(info.get("schedule_status","ARCHIVE_ONLY")),
        "Derivative SHA-256: "+str(info.get("derivative_sha256","not applicable")),
        "Counts: "+json.dumps(info.get("schedule_diagnostics",{})),"Critical path: not computed",
        "Pre-writer cache: "+str(info.get("mpp_cached_observations_status","not applicable"))+"; cached fields are reader observations, not certified native float.",
        "Native fixed fields: "+str(info.get("mpp_native_fixed_status","not applicable"))+"; "+str((info.get("mpp_native_fixed_summary") or {}).get("total_slack_map_status","not applicable"))+"; original field codes and offsets are review-only.",
        "Total slack source: "+str(((info.get("mpp_native_fixed_summary") or {}).get("total_slack_source_disposition") or {}).get("status","not qualified"))+"; no calculated or converted total is native evidence.",
        "Native manual fields: "+str(info.get("mpp_native_manual_status","not applicable"))+"; raw displayed dates, duration, flags and source text kept separately.",
        "Native assignments: "+str(info.get("mpp_native_assignments_status","not applicable"))+"; source fields are review-only, not calculated totals.",
        "Native resources/calendars: "+str(info.get("mpp_native_resource_calendar_status","not applicable"))+"; raw rates and link IDs are source review only.",
        "Native dependencies: "+str(info.get("mpp_native_relations_status","not applicable"))+"; original qualified relation fields, deleted flags and held raw streams retained; no active identity inferred from irregular layouts.",
        "Coverage: "+"; ".join(info.get("coverage_holds",[]))])
    return {"title":title,"consolidated_review":report,"full_metadata":json.dumps(info,indent=2),
            "raw_deterministic_extraction":"First 200 records per kind (8 raw dependency chunks); full retained raw records in local DB. No certified CPM.\n"+json.dumps(records,indent=2),
            "ai_output_only":"No AI interpretation or critical path certification."}
