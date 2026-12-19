"""Native quotation reuse and explicit review history; no company or customer data."""
from types import SimpleNamespace
from pathlib import Path
import json
import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.private_reuse import publish_quote,compare_quotes,active_records,revoke,history,publish_outcome
from src.infra.persistence.original_archive import resolve_archive
from src.application.services.engineering_context import set_engineering_context
from src.reference_service.reference_manager import ReferenceManager

@pytest.fixture
def fixture(tmp_path):
    p=DatabaseManager(str(tmp_path/"p"),project_id="A")
    p.upsert_project(project_id="A",name="A",root=str(tmp_path))
    g=DatabaseManager(str(tmp_path/"g"),db_name="global.sqlite3")
    jobs=[]
    ctx={"db":p,"global_db":g,"manager":SimpleNamespace(submit=jobs.append)}
    path=tmp_path/"Quotation.txt"
    path.write_text("Synthetic quote. Ceramic tiles grade A, supplied only, Riyadh, SAR 50 per m2. Vendor Test, 2024-01-01.",encoding="utf-8")
    IngestFileJob("quote","A",str(path)).run(ctx)
    for job in list(jobs):
        if isinstance(job,ExtractJob): job.run(ctx)
    rows=p.search_current_evidence("Ceramic tiles",project_id="A",native_only=True)
    assert rows
    yield p,g,ctx,path,rows[0]
    p.close_all_connections();g.close_all_connections()

def quote(**changes):
    return {"item":"Ceramic tiles","specification":"Grade A","scope":"Supply only","vendor":"Test","location":"Riyadh",
           "date":"2024-01-01","unit":"m²","currency":"sar","unit_price":"50.00",**changes}

def test_authorized_quote_compare_revoke_and_reopen(fixture,tmp_path):
    p,g,ctx,path,row=fixture
    ver,bid=row["file_version_id"],row["block_id"]
    before=g.execute("SELECT COUNT(*) FROM standards").fetchone()[0]
    with pytest.raises(ValueError,match="permission"): publish_quote(p,g,"A",ver,bid,quote())
    assert history(g)==[]
    with pytest.raises(ValueError,match="project"): publish_quote(p,g,"B",ver,bid,quote(),confirmed=True,reason="test")
    first=publish_quote(p,g,"A",ver,bid,quote(),confirmed=True,reason="Private local reuse")
    assert first["revision"]==1
    assert publish_quote(p,g,"A",ver,bid,quote(),confirmed=True,reason="Repeat")["event_id"]==first["event_id"]
    out=compare_quotes(g,quote(unit_price="100",date="2025-01-01",vendor="Other"))
    assert len(out["comparable"])==1 and out["comparable"][0]["difference"]=="50" and not out["can_adopt_price"]
    for diff in ({"unit":"ea"},{"currency":"USD"},{"scope":"Supply and install"},{"specification":"Grade B"},{"location":"Jeddah"},{"date":"2023-12-31"}):
        assert not compare_quotes(g,quote(**diff))["comparable"]
    assert g.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==before
    old=active_records(g)[0]
    source=old["sources"][0]
    private=resolve_archive(Path(g.root_dir)/"private-reuse",source["source_sha256"],source["private_archive_relpath"])
    assert private.read_bytes()==path.read_bytes()
    with pytest.raises(ValueError,match="transcribed price"): publish_quote(p,g,"A",ver,bid,quote(unit_price="55"),confirmed=True,reason="wrong number")
    old_bytes=path.read_bytes()
    path.write_text("Synthetic revised quote. Ceramic tiles grade A, supply only, Riyadh, SAR 55 per m2. Vendor Test, 2024-01-01.",encoding="utf-8")
    jobs=[];ctx["manager"]=SimpleNamespace(submit=jobs.append)
    IngestFileJob("quote-corrected","A",str(path)).run(ctx)
    for job in list(jobs):
        if isinstance(job,ExtractJob): job.run(ctx)
    revised=p.search_current_evidence("Ceramic tiles",project_id="A",native_only=True)[0]
    updated=publish_quote(p,g,"A",revised["file_version_id"],revised["block_id"],quote(unit_price="55"),confirmed=True,reason="New authorized source",replace_id=first["record_id"])
    assert private.read_bytes()==old_bytes
    source=active_records(g)[0]["sources"][0]
    private=resolve_archive(Path(g.root_dir)/"private-reuse",source["source_sha256"],source["private_archive_relpath"])
    assert updated["revision"]==2 and compare_quotes(g,quote(unit_price="100"))["comparable"][0]["difference"]=="45"
    assert len(history(g,first["record_id"]))==2
    with pytest.raises(ValueError,match="permission"): revoke(g,first["record_id"],reason="not confirmed")
    g.close_all_connections()
    reopened=DatabaseManager(str(tmp_path/"g"),db_name="global.sqlite3")
    try:
        assert active_records(reopened)[0]["revision"]==2
        private.write_text("corrupt",encoding="utf-8")
        assert active_records(reopened)[0]["state"]=="HOLD_ARCHIVE"
        assert not compare_quotes(reopened,quote())["comparable"]
        private.write_bytes(path.read_bytes())
        assert active_records(reopened)[0]["state"]=="HISTORICAL_REVIEW_ONLY"
        revoke(reopened,first["record_id"],confirmed=True,reason="Remove from active comparison")
        assert not active_records(reopened) and len(history(reopened,first["record_id"]))==3
        assert reopened.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally: reopened.close_all_connections()

def test_obsolete_or_unapproved_outcomes_held(fixture):
    p,g,ctx,path,row=fixture
    path.write_text("Synthetic quote. Ceramic tiles new version: 60 SAR.",encoding="utf-8")
    IngestFileJob("quote-revised","A",str(path)).run(ctx)
    with pytest.raises(ValueError,match="obsolete"): publish_quote(p,g,"A",row["file_version_id"],row["block_id"],quote(),confirmed=True,reason="old")
    with pytest.raises(ValueError,match="approved"): publish_outcome(p,g,"A","not-reviewed",confirmed=True,reason="test")
    assert not active_records(g)

def test_approved_result_private_reuse_is_historical(tmp_path):
    from src.tests.test_real_legacy_office import run_ingest
    from src.tests.test_engineering_quantity_workflow import Planner
    from src.application.services.engineering_quantity_workflow import run_quantity_workflow,review_quantity_workflow
    from src.compliance.standards_db import StandardsDatabase
    f=tmp_path/"plant_room.txt"
    f.write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
    db=run_ingest(tmp_path,[f])
    g=DatabaseManager(str(tmp_path/"g"),db_name="global.sqlite3")
    ref=tmp_path/"rule.txt"
    ref.write_text("Room volume = length times width times height. Synthetic test reference.",encoding="utf-8")
    try:
        rid=StandardsDatabase(g.db_path).import_reference_document(str(ref),code="Fixture method",edition="2026",region="Test",publisher="Test issuer",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Test")
        manager=ReferenceManager(db);selected=manager.create_set("References",meta={"project_id":"offline"})
        manager.pin_standard("offline",selected["id"],g,rid)
        work=run_quantity_workflow(db,g,Planner(),"offline","Tender calculate room volume for plant room.")["engineering_work_run"]
        assert work["state"]=="PROPOSED" and work["result"]["computed_result"]=="30"
        run=work["run_id"]
        with pytest.raises(ValueError,match="approved"): publish_outcome(db,g,"offline",run,confirmed=True,reason="not approved")
        review_quantity_workflow(db,g,"offline",run,"APPROVE","Reviewed fixture only")
        receipt=publish_outcome(db,g,"offline",run,confirmed=True,reason="Local private precedent")
        result=active_records(g,"OUTCOME")[0]
        assert result["record_id"]==receipt["record_id"] and result["payload"]["result"]["computed_result"]=="30"
        assert result["state"]=="HISTORICAL_REVIEW_ONLY" and not result["can_govern_truth"]
        assert len(result["sources"])==3 and len(result["payload"]["references"])==1
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="DESIGN",substage="Detailed",reason="Changed")
        with pytest.raises(ValueError,match="context changed"): publish_outcome(db,g,"offline",run,confirmed=True,reason="stale")
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
    finally:
        db.close_all_connections();g.close_all_connections()
