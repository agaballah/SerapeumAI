import json
import sqlite3

import pytest

from src.application.services.file_inspector_presentation import recover_archived_pdf_region
from src.engine.extractors import pdf_stroke_region as region
from src.infra.persistence.original_archive import capture_original, resolve_archive
from src.tests.test_pdf_written_anchor import sample, selection


def fixture_database(root,pdf,meta):
    digest,rel,*_=capture_original(pdf,root)
    class Db:
        project_id="Mine"
        root_dir=root
        conn=sqlite3.connect(":memory:")
        conn.row_factory=sqlite3.Row
        execute=conn.execute
    db=Db()
    db.conn.executescript("""
        CREATE TABLE file_registry(file_id,project_id);
        CREATE TABLE file_versions(file_id,file_version_id,source_path,file_ext,sha256,archive_relpath,imported_at);
        CREATE TABLE pdf_pages(file_version_id,page_no,metadata_json);
        INSERT INTO file_registry VALUES('mine','Mine'),('other','Other');
    """)
    for f,v in (("mine","v1"),("other","v2")):
        db.execute("INSERT INTO file_versions VALUES (?,?,?,?,?,?,?)",(f,v,str(pdf),".pdf",digest,rel,"now"))
        db.execute("INSERT INTO pdf_pages VALUES (?,?,?)",(v,1,json.dumps(meta)))
    return db,digest,rel


@pytest.mark.parametrize("rotation",[0,90,180,270])
def test_region_recovers_from_exact_archive_without_upgrading_page(tmp_path,rotation):
    pdf,meta=sample(tmp_path,rotation=rotation)
    old=meta["native_vector_evidence"]
    old.update(status="PARTIAL",issues=["VECTOR_BUDGET"],paths=old["paths"][:1])
    db,digest,rel=fixture_database(tmp_path,pdf,meta)
    pdf.write_text("replacement, not an approved source")
    fields={"page_no":1,"rectangle":[25,40,135,110]}
    got=recover_archived_pdf_region(db,file_version_id="v1",**fields)
    assert got["status"]=="REGION_STROKES_CAPTURED",got
    assert got["source_sha"]==digest and got["file_version_id"]=="v1"
    value=region.measure_region(got,**selection())
    assert value["status"]=="REVIEW_ONLY" and value["length_mm"]==pytest.approx(35.28)
    assert value["selected_pdf_region"]==[25,40,135,110]
    assert json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id='v1'").fetchone()[0])["native_vector_evidence"]["status"]=="PARTIAL"
    assert recover_archived_pdf_region(db,file_version_id="v2",**fields)["status"]=="HOLD"
    resolve_archive(tmp_path,digest,rel).write_bytes(b"corrupt archive")
    assert recover_archived_pdf_region(db,file_version_id="v1",**fields)["reason"]=="ARCHIVED_BYTES_CHANGED"
    db.conn.close()


def test_region_holds_when_budget_or_boundary_is_not_verified(tmp_path,monkeypatch):
    pdf,_=sample(tmp_path)
    digest,rel,*_=capture_original(pdf,tmp_path)
    archive=resolve_archive(tmp_path,digest,rel)
    def scan(rect):
        return region.read_archived_stroke_region(archive,digest,1,rect)
    assert scan([0,0,300,240])["reason"]=="SELECT_SMALLER_REGION"
    assert scan([-1,25,80,105])["reason"]=="REGION_OUTSIDE_PAGE"
    crossing=scan([35,40,135,110])
    assert region.measure_region(crossing,**selection())["reason"]=="LINE_CROSSES_SELECTED_REGION"
    monkeypatch.setattr(region,"MAX_REGION_ITEMS",3)
    limited=scan([25,40,135,110])
    assert limited["reason"]=="REGION_VECTOR_BUDGET"
    assert not region.can_recover_region({"native_vector_evidence":
        {"status":"PARTIAL","issues":["VECTOR_BUDGET","UNSUPPORTED_PATH_KIND"]}})


def test_region_does_not_assume_a_scale_on_nts_view(tmp_path):
    pdf,_=sample(tmp_path,"nts")
    digest,rel,*_=capture_original(pdf,tmp_path)
    result=region.read_archived_stroke_region(resolve_archive(tmp_path,digest,rel),digest,1,[25,40,135,110])
    assert region.measure_region(result,**selection())["reason"]=="VIEW_HOLD_OR_MISSING"


def test_region_cannot_bypass_source_scaling_instruction_outside_selection(tmp_path):
    pdf,_=sample(tmp_path,"written_only")
    digest,rel,*_=capture_original(pdf,tmp_path)
    result=region.read_archived_stroke_region(resolve_archive(tmp_path,digest,rel),digest,1,[25,40,135,110])
    assert result=={"status":"HOLD","reason":"SOURCE_PROHIBITS_SCALING"}



def test_region_worker_runs_in_separate_process_and_returns_source(tmp_path):
    from multiprocessing import get_context
    pdf,_=sample(tmp_path)
    digest,rel,*_=capture_original(pdf,tmp_path)
    archive=resolve_archive(tmp_path,digest,rel)
    ctx=get_context("spawn")
    rx,tx=ctx.Pipe(duplex=False)
    child=ctx.Process(target=region.run_region_worker,args=(tx,str(archive),digest,1,(25,40,135,110)))
    child.start()
    tx.close()
    try:
        assert rx.poll(12),"Worker did not return a result"
        result=rx.recv()
        assert result["status"]=="REGION_STROKES_CAPTURED"
        assert result["source_sha"]==digest
    finally:
        rx.close()
        child.join(2)
        if child.is_alive():
            child.terminate()
            child.join(2)
    assert child.exitcode==0
