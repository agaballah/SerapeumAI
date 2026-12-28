"""Raw XER rows are source truth; schedule projections remain separate."""
import json
from pathlib import Path
from src.engine.extractors.p6_extractor import P6Extractor
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.project_backup import create_backup,restore_backup
from src.infra.persistence.original_archive import sha256_file

def source():
    return "\n".join([
        "%T\tPROJECT","%F\tproj_id\tproj_short_name","%R\t1\tExample",
        "%T\tCALENDAR","%F\tclndr_id\tclndr_name\tclndr_data","%R\t2\tShift\t(working time)",
        "%T\tTASK","%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\tclndr_id\ttotal_float_hr_cnt","%R\t3\t1\tW1\tA1\tInstall\t2",
        "%T\tCURRENCY","%F\tid\tname","%R\t9\tSAR","%E"
    ])

def test_calendar_and_unprojected_rows_keep_exact_line_values_and_restore(tmp_path):
    project=tmp_path/"project";project.mkdir();p=project/"schedule.xer";p.write_text(source(),encoding="latin-1")
    result=P6Extractor().extract(str(p)); assert result.success
    raw=[r["data"] for r in result.records if r["type"]=="p6_raw_row"]
    assert len(raw)==4 and raw[1]["source_table"]=="CALENDAR" and raw[1]["source_line"]==6
    assert raw[2]["field_names"][-1]=="total_float_hr_cnt" and len(raw[2]["field_values"])==6
    db=run_ingest(project,[p]);db_path=Path(db.db_path);v=db.execute("SELECT file_version_id FROM file_versions").fetchone()[0]
    rows=[tuple(r) for r in db.execute("SELECT source_line,source_table,field_names_json,field_values_json FROM p6_raw_rows WHERE file_version_id=? ORDER BY source_line",(v,)).fetchall()]
    assert len(rows)==4 and [r[1] for r in rows]==["PROJECT","CALENDAR","TASK","CURRENCY"]
    assert json.loads(rows[1][3])==["2","Shift","(working time)"]
    assert json.loads(rows[2][3])[-1]=="2"
    assert db.execute("SELECT COUNT(*) FROM p6_activities").fetchone()[0]==1
    assert db.execute("SELECT COUNT(*) FROM p6_raw_rows WHERE run_id IS NOT NULL").fetchone()[0]==4
    digest=sha256_file(p);db.close_all_connections()
    target=tmp_path/"backups";target.mkdir()
    b=create_backup(project,db_path,target)
    project.rename(tmp_path/"displaced");restore_backup(b,project)
    import sqlite3
    with sqlite3.connect(db_path) as c:
        assert c.execute("SELECT source_line,source_table,field_names_json,field_values_json FROM p6_raw_rows WHERE file_version_id=? ORDER BY source_line",(v,)).fetchall()==rows
    assert sha256_file(p)==digest

def test_existing_successful_xer_without_raw_rows_requalifies_once(tmp_path):
    from src.tests.test_project_intake import mount
    from src.tests.test_model_independent_sync import until,completed
    from unittest.mock import patch
    project=tmp_path/"legacy";project.mkdir();p=project/"schedule.xer";p.write_text(source(),encoding="latin-1")
    from src.infra.services.document_reader_process import execute_reader
    real=execute_reader
    def old(route,*args,**kwargs):
        # Simulate the historical persisted response at the mounted return
        # boundary; a class monkeypatch cannot cross the protected subprocess.
        result=real(route,*args,**kwargs)
        if route!="p6":return result
        result.records=[r for r in result.records if r["type"]!="p6_raw_row"]
        result.metadata={}
        return result
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,m,scanner=mount(project)
        try:
            with patch("src.infra.services.document_reader_process.execute_reader",side_effect=old):
                assert scanner.scan()["queued"]==1
                until(lambda:db.execute("SELECT 1 FROM extraction_runs WHERE status='SUCCESS'").fetchone() and completed(db,0))
                assert db.execute("SELECT COUNT(*) FROM p6_raw_rows").fetchone()[0]==0
            assert scanner.scan(manual=True)["queued"]==1
            until(lambda:db.execute("SELECT COUNT(*) FROM p6_raw_rows").fetchone()[0]==4 and completed(db,0))
            assert scanner.scan(manual=True)["queued"]==0
            assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==2
            assert db.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0]==1
            assert db.execute("SELECT COUNT(*) FROM p6_activities").fetchone()[0]==1
        finally:
            scanner.close();m.stop();db.close_all_connections()


def test_non_ascii_xer_byte_evidence_explicit_codepage_hold(tmp_path):
    from src.engine.extractors.p6_extractor import P6Extractor
    # Synthetic byte fixture: the byte is retained exactly, not inferred to
    # be a currency symbol without independently established encoding.
    p=tmp_path/"legacy.xer"
    p.write_bytes(b"ERMHDR\t18.8\n%T\tPROJECT\n%F\tproj_id\tproj_short_name\n%R\t1\tDemo\n%T\tTASK\n%F\ttask_id\tproj_id\twbs_id\ttask_code\n%R\t1\t1\t2\tA\n%T\tCURRTYPE\n%F\tcurr_id\tcurr_symbol\n%R\t1\t\x80\n%E\n")
    got=P6Extractor().extract(str(p),{"run_id":"proof"})
    assert got.success and got.metadata["partial"]
    disposition=got.metadata["raw_xer_text_disposition"]
    assert disposition["status"]=="UNDECLARED_CODEPAGE_BYTE_REVERSIBLE" and disposition["fields_requiring_codepage_review"]==1
    assert disposition["preview_locations"]==[{"source_table":"CURRTYPE","source_line":10,"field_index":1,"field":"curr_symbol"}]
    values=next(x["data"]["field_values"] for x in got.records if x["type"]=="p6_raw_row" and x["data"]["source_table"]=="CURRTYPE")
    assert values[1].encode("latin-1")==b"\x80"
