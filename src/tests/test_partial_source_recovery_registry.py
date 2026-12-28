"""Bounded synthetic controls; actual source qualification retained separately."""
import hashlib,copy
from unittest.mock import patch
from src.infra.dependency_status import DependencyHealthChecker
from src.application.services.source_recovery import routing_projection,OFFICE_PICTURE_CUSTODY,_select
from src.application.services.source_capability_coverage import FORMAT_FAMILIES
from src.engine.extractors.office_picture_source import capture,validate_capture
from src.tests.test_office_picture_source import image
from docx import Document
import pytest

def test_java_helper_presence_not_python_mpxj():
    with patch("src.engine.extractors.mpxj_wrapper.helper_paths",return_value=("java","classes","jars")):
        assert DependencyHealthChecker._check_one("mpxj",DependencyHealthChecker.REGISTRY["mpxj"]).status=="installed"
    with patch("src.engine.extractors.mpxj_wrapper.helper_paths",return_value=None):
        assert DependencyHealthChecker._check_one("mpxj",DependencyHealthChecker.REGISTRY["mpxj"]).status=="missing"

def test_every_routed_family_defaults_to_explicit_no_unqualified_recovery():
    for ext in FORMAT_FAMILIES:
        plan={"source":{"file_ext":ext},"entries":[],"capability_contract":{"capabilities":[{"capability":"x","required_authored_information":"exact source fields","state":"EXPLICIT_SOURCE_GAP"}]}}
        r=routing_projection(plan,{})
        assert r["current_automatic_literal_skills"]==[] and r["eligible_review_only_skills"]==[]
        assert r["default_unresolved_disposition"]=="HOLD_NO_UNQUALIFIED_LITERAL_RECOVERY"
        assert len(r["unresolved_source_capabilities"])==1 and not r["can_govern_truth"]

def test_fixed_office_picture_packet_and_selector_refusals(tmp_path):
    png=tmp_path/"pic.png";image(png)
    p=tmp_path/"original.docx";doc=Document();doc.add_picture(str(png));doc.save(p)
    h=hashlib.sha256(p.read_bytes()).hexdigest();m,rows=capture(p,h)
    assert validate_capture(m,rows,h)==m
    with pytest.raises(ValueError):validate_capture(m,rows,"0"*64)
    bad=copy.deepcopy(rows);bad[0]["source_sha256"]="0"*64
    with pytest.raises(ValueError):validate_capture(m,bad,h)
    bad=copy.deepcopy(rows);next(r for r in bad if r["kind"]=="PICTURE")["media_part"]="missing"
    with pytest.raises(ValueError):validate_capture(m,bad,h)
    entry={"page":1,"scope_label":"Native Office package","eligible_skills":[OFFICE_PICTURE_CUSTODY],"reasons":["missing literal custody"]}
    class Wrong:
        def chat_json(self,**kw):return {"skill":OFFICE_PICTURE_CUSTODY,"source":"NONE"}
    assert _select(Wrong(),entry,{"source_path":"doc.docx"},"review") is None
    assert _select(None,entry,{"source_path":"doc.docx"},"review") is None

def test_dwg_held_rows_do_not_shrink_source_denominator():
    import sqlite3,json
    from src.application.services.source_capability_coverage import inspect_source
    db=sqlite3.connect(":memory:")
    db.execute("create table native_reader_records(file_version_id,run_id,record_type,raw_json)")
    h="a"*64;k="b"*64
    def insert(kind,layer=None):
        db.execute("insert into native_reader_records values(?,?,?,?)",("v","r",kind,json.dumps({"source_sha256":h,"packet_sha256":k,"layer_handle":layer})))
    insert("dwg_native_source_summary")
    insert("dwg_native_circle","AA")
    insert("dwg_native_layer")
    ident={"file_ext":".dwg","file_version_id":"v","extraction_run_id":"r","source_sha256":h}
    m={"source_sha256":h,"packet_sha256":k,"eligible_native_rows":2,"held_native_rows":1,"layer_refs_held":0}
    meta={"reader_diagnostics":{"dwg_native_source_status":"REVIEW_ONLY","dwg_native_source_packet_sha256":k,"dwg_native_source_summary":m}}
    def caps():return {r["capability"]:r for r in inspect_source(db,ident,meta)["capabilities"]}
    r=caps()["native_original_circle_polyline_objects"]
    assert (r["expected"],r["observed"],r["state"])==(2,1,"SOURCE_SCOPE_HOLD")
    assert r["evidence"]["explicit_held_entities"]==1
    insert("dwg_native_lwpolyline","BB")
    m["held_native_rows"]=0;m["layer_refs_held"]=1
    r=caps()["native_original_layer_refs"]
    assert (r["expected"],r["observed"],r["state"])==(2,1,"SOURCE_SCOPE_HOLD")
    assert r["evidence"]["explicit_held_layer_refs"]==1
    db.execute("delete from native_reader_records where record_type='dwg_native_layer'")
    assert caps()["native_original_layer_refs"]["state"]=="SOURCE_MANIFEST_OR_CHUNK_HOLD"

def test_native_helper_status_does_not_claim_runtime_from_python_import():
    for name in ("native_dwg","native_rvt"):
        with patch("src.engine.extractors.native_reader.available",return_value=True):
            assert DependencyHealthChecker._check_one(name,DependencyHealthChecker.REGISTRY[name]).status=="installed"
        with patch("src.engine.extractors.native_reader.available",return_value=False):
            assert DependencyHealthChecker._check_one(name,DependencyHealthChecker.REGISTRY[name]).status=="missing"
