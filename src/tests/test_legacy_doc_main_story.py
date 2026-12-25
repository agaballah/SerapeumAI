"""Raw original DOC logical text, never fabricated rendered or governing text."""
import copy,hashlib,json,os,shutil
from pathlib import Path
from unittest.mock import patch
import pytest
from src.engine.extractors.legacy_doc_fields import _main_story,validate_main_story_receipt,MAIN_STORY_REVIEW


def test_native_body_control_and_table_mark_preservation():
    text="Room\rWidth 900\x07\x13 DATE\rINSTRUCTION\x14 old\x15\rNext\r"
    def spans(a,b):
        data=text[a:b].encode("utf-16le")
        return [{"stream":"WordDocument","cp_start":a,"cp_end":b,"byte_offset":a*2,
                 "byte_count":len(data),"bytes_hex":data.hex(),"encoding":"utf-16le","pcd_table_offset":100}]
    rows=_main_story(text,0,len(text),spans)
    assert "".join(r["raw_content"] for r in rows)==text
    assert [r["text_review"] for r in rows]==["Room","Width 900",None,None,"Next"]
    assert rows[1]["delimiter"]=="CELL_OR_ROW_MARK"
    assert all(not r["can_govern_project_fact"] and r["physical_page_assignment"]=="NOT_INFERRED" for r in rows)
    payload={"main_story_status":MAIN_STORY_REVIEW,"main_story_cp_count":len(text),"main_story_segments":rows}
    validate_main_story_receipt(payload)
    for mutation in ("gap","bytes","field","governing"):
        corrupt=copy.deepcopy(payload);r=corrupt["main_story_segments"][2]
        if mutation=="gap":r["story_cp_start"]+=1
        if mutation=="bytes":r["source_spans"][0]["bytes_hex"]="00"+r["source_spans"][0]["bytes_hex"][2:]
        if mutation=="field":r["text_review"]="DATE"
        if mutation=="governing":r["can_govern_project_fact"]=True
        with pytest.raises(ValueError):validate_main_story_receipt(corrupt)


def test_actual_doc_old_held_run_backfills_once(tmp_path):
    from src.tests.test_project_intake import mount
    from src.tests.test_model_independent_sync import until
    from src.application.services.file_inspector_presentation import build_file_inspector_payload
    fixture=os.environ.get("SERAPEUM_DOC_FIELD_FIXTURES")
    if not fixture:pytest.skip("Optional exact public original DOC")
    root=tmp_path/"project";root.mkdir()
    source=root/"InputOutputReference.doc";shutil.copyfile(Path(fixture)/source.name,source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    assert digest=="73bf09e56b312e13d4f88207f952ba2d87b2f56d78dd9615f32f180ada2aac45"
    def ready(db,n):
        return until(lambda:db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='PARTIAL'").fetchone()[0]>=n and not db.execute("SELECT 1 FROM job_queue WHERE status IN ('RUNNING','PENDING')").fetchone())
    with patch("src.engine.extractors.legacy_office.executable",return_value=None), patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            ready(db,1)
            rid,raw=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()
            info=json.loads(raw);assert info["native_doc_main_story_cp_count"]==22701 and info["native_doc_main_segment_count"]==719
            expected=db.execute("SELECT COUNT(*) FROM native_reader_records WHERE run_id=? AND record_type='legacy_doc_main_story'",(rid,)).fetchone()[0]
            assert expected==719
            # Emulate a pre-upgrade metadata receipt to exercise the real
            # scanner/ingestion backfill. Do not remove the prior evidence.
            info.pop("native_doc_main_story_status")
            db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(info),rid));db.commit()
        finally:scanner.close();manager.stop();db.close_all_connections()
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            ready(db,2)
            current,newraw=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()
            assert current!=rid and json.loads(newraw)["native_doc_main_story_cp_count"]==22701
            assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE run_id=? AND record_type='legacy_doc_main_story'",(current,)).fetchone()[0]==expected
            assert scanner.scan(manual=True)["queued"]==0
            assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE run_id=? AND record_type='legacy_doc_field_cache'",(current,)).fetchone()[0]==4
            assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE run_id=? AND record_type='legacy_doc_header_story'",(current,)).fetchone()[0]==24
            payload=build_file_inspector_payload(db,file_version_id=digest)
            assert "Original DOC main story" in payload["consolidated_review"]
            assert source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest()==digest
        finally:scanner.close();manager.stop();db.close_all_connections()
