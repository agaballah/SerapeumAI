"""Independent version-scoped Microsoft Project schedule evidence acceptance."""
import json,os,shutil,re
from pathlib import Path
from unittest.mock import patch
import pytest
from src.engine.extractors.mpxj_wrapper import decode_schedule
from src.application.services.msproject_evidence import query_msproject,schedule_inspector
from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.project_backup import create_backup,restore_backup
from src.tests.test_model_independent_sync import until

def test_source_mspdi_unknown_float_and_missing_reader(tmp_path):
    path=tmp_path/"schedule.xml"
    path.write_text('<Project xmlns="http://schemas.microsoft.com/project"><Tasks><Task><UID>10</UID><Name>Demo</Name><WBS>1.1</WBS><Duration>PT8H0M0S</Duration><PredecessorLink><PredecessorUID>7</PredecessorUID><Type>1</Type></PredecessorLink></Task></Tasks></Project>')
    mpp=tmp_path/"unavailable.mpp"
    mpp.write_bytes(b"fake binary")
    with patch("src.engine.extractors.mpxj_wrapper.helper_paths",return_value=None):
        db=run_ingest(tmp_path,[path,mpp])
    try:
        rows=query_msproject(db)
        assert len(rows)==1
        task=json.loads(rows[0]["raw_json"])
        assert task["float_status"]=="UNKNOWN" and task["total_slack_tenths_minute"] is None
        assert task["duration_iso"]=="PT8H0M0S" and task["wbs"]=="1.1"
        rel=json.loads(query_msproject(db,record_kind="relation")[0]["raw_json"])
        assert rel["predecessor_uid"]=="7" and rel["lag_status"]=="UNKNOWN"
        assert "not computed" in schedule_inspector(db,rows[0]["file_version_id"])["consolidated_review"].lower()
        from src.tools.schedule_query_tool import ScheduleQueryTool
        assert "Microsoft Project" in ScheduleQueryTool(db).execute()
        assert "filter unavailable" in ScheduleQueryTool(db).execute(is_critical=True)
        row=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.file_ext='.mpp'").fetchone()
        assert row[0]=="PARTIAL" and json.loads(row[1])["mpp_reader_pending"]
        assert not db.execute("SELECT 1 FROM p6_activities").fetchone()
    finally:
        db.close_all_connections()

def test_mspdi_xml_rejects_dtd(tmp_path):
    path=tmp_path/"unsafe.xml"
    path.write_text('<!DOCTYPE Project [<!ENTITY v "unsafe">]><Project xmlns="http://schemas.microsoft.com/project"><Name>&v;</Name></Project>')
    with pytest.raises(ValueError,match="DTD"):
        decode_schedule(path,"MSPDI_SOURCE")

@pytest.mark.skipif(not os.environ.get("SERAPEUM_MPP_FIXTURES"),reason="Real pinned MPP/MSPDI fixtures")
def test_real_mpp_and_paired_source_mspdi(tmp_path):
    fixtures=Path(os.environ["SERAPEUM_MPP_FIXTURES"])
    root=tmp_path/"project"
    root.mkdir()
    parent=tmp_path/"backups"
    parent.mkdir()
    inputs=[]
    for base in ("task-links","calendar-calendars","task-durations"):
        for ext in (".mpp",".xml"):
            p=root/(base+ext)
            shutil.copy2(fixtures/p.name,p)
            inputs.append(p)
    db=run_ingest(root,inputs)
    try:
        def records(path,kind):
            vid=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=?",(str(path),)).fetchone()[0]
            detail=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()[0])
            assert detail["schedule_status"]=="REVIEW_ONLY",detail
            return vid,detail,[json.loads(x["raw_json"]) for x in query_msproject(db,vid,kind,200)]
        for base in ("task-links","calendar-calendars","task-durations"):
            mpp=root/(base+".mpp")
            xml=root/(base+".xml")
            vid,info,tasks=records(mpp,"task")
            _,_,expected=records(xml,"task")
            assert sha256_file(mpp)==sha256_file(fixtures/mpp.name)==info["original_sha256"]
            assert sha256_file(Path(db.root_dir)/info["derivative_archive_relpath"])==info["derivative_sha256"]
            t={r["uid"]:r for r in tasks if r["uid"]!="0"}
            e={r["uid"]:r for r in expected if r["uid"]!="0"}
            assert set(t)==set(e),(base,len(t),len(e))
            fields=("name","wbs","outline_level","start","finish","duration_iso")
            mismatches={key:sum(t[uid][key]!=e[uid][key] for uid in t) for key in fields}
            print("MPP_PAIRED_FIELDS",base,"tasks",len(t),"mismatches",mismatches)
            assert mismatches["name"]==0
            if base=="task-links":
                _,_,relations=records(mpp,"relation")
                _,_,expected_rel=records(xml,"relation")
                def signatures(rows):
                    return sorted((r["successor_uid"],r["predecessor_uid"],str(r["type_code"]),str(r["lag_raw"]),str(r["lag_format_code"])) for r in rows)
                assert signatures(relations)==signatures(expected_rel)
                print("MPP_PAIRED_RELATIONS",len(relations))
            if base=="calendar-calendars":
                _,_,cal=records(mpp,"calendar")
                _,_,expected_cal=records(xml,"calendar")
                assert cal and expected_cal
                actual_names={r["fields"].get("Name") for r in cal}
                expected_names={r["fields"].get("Name") for r in expected_cal}
                assert actual_names==expected_names
                print("MPP_PAIRED_CALENDARS",len(cal))
        saved=[(r["file_version_id"],r["source_uid"],r["raw_json"]) for r in query_msproject(db,limit=200)]
        assert saved and not db.execute("SELECT 1 FROM p6_activities").fetchone()
        db_path=db.db_path
        db.close_all_connections()
        backup=create_backup(root,db_path,parent)
        def displace():
            try:
                root.rename(tmp_path/"displaced")
                return True
            except PermissionError:
                return False
        until(displace,20)
        restore_backup(backup,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert [(r["file_version_id"],r["source_uid"],r["raw_json"]) for r in query_msproject(restored,limit=200)]==saved
            print("MPP_SOURCE_DERIVATIVE_RESTORED",len(saved),"review-only records")
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections()
