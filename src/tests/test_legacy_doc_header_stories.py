"""Native header-story boundaries, explicit controls, and no invented pages."""
import struct
import pytest

from src.engine.extractors.legacy_doc_fields import _header_stories


def build(slots):
    cp=[0];text=""
    for slot in slots:
        text+=slot
        cp.append(len(text))
    # Last CP is undefined; an enormous value is legal and must be ignored.
    plc=struct.pack("<"+"I"*(len(cp)+1),*cp,0xffffffff)
    return text+"\r",plc


def test_multiple_sections_and_guard_not_displayed():
    slots=[""]*6+["","First section\r\r","","Footer A\r\r","",""]+["","Second section\r\r","","","",""]
    text,plc=build(slots)
    records=_header_stories(text,0,len(text),100,plc,lambda a,b:[{"start":a,"end":b}])
    assert len(records)==18
    assert records[7]["slot"]=="odd_header" and records[7]["section_ordinal"]==1
    assert records[7]["text_review"]=="First section\n"
    assert records[13]["text_review"]=="Second section\n" and records[13]["section_ordinal"]==2
    assert records[15]["raw_content"]=="" # linked/inherited stories not manufactured
    assert all(r["physical_page_assignment"]=="NOT_INFERRED" for r in records)


def test_dynamic_controls_remain_raw_not_literal_text():
    text,plc=build([""]*7+["Revision \x13 PAGE \x14 3\x15\r\r"]+[""]*4)
    rows=_header_stories(text,0,len(text),0,plc,lambda a,b:[])
    r=rows[7]
    assert "\x13" in r["raw_content"] and r["text_review"] is None and not r["simple_literal"]


def test_broken_story_boundary_holds():
    text,plc=build([""]*7+["No guard"]+[""]*4)
    with pytest.raises(ValueError,match="guard"):
        _header_stories(text,0,len(text),0,plc,lambda a,b:[])
    text,plc=build([""]*7+["Correct\r\r"]+[""]*4)
    with pytest.raises(ValueError,match="boundaries"):
        _header_stories(text,0,len(text)+4,0,plc,lambda a,b:[])


def test_actual_header_story_inspector(tmp_path):
    import os,hashlib,shutil,json
    from pathlib import Path
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.file_inspector_presentation import build_file_inspector_payload
    fixture=os.environ.get("SERAPEUM_DOC_HEADER_FIXTURES")
    if not fixture:pytest.skip("Optional pinned Apache POI original DOC")
    p=tmp_path/"POI-HeaderFooterUnicode.doc"
    shutil.copy2(Path(fixture)/p.name,p)
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    assert digest=="8bd7fc9552bccb7b71a0dc34ffd801e7d3547d1317fd75d0c35fca3572f6fa4b"
    db=run_ingest(tmp_path,[p])
    try:
        rows=[json.loads(r[0]) for r in db.execute("select raw_json from native_reader_records where record_type='legacy_doc_header_story'")]
        assert len(rows)==12
        assert any(r["slot"]=="odd_header" and "€ euro" in r["raw_content"] for r in rows)
        assert any(r["slot"]=="odd_footer" and "Molière" in r["raw_content"] for r in rows)
        payload=build_file_inspector_payload(db,file_version_id=digest)
        assert "Original DOC header/footer stories" in payload["consolidated_review"]
        assert "Molière" in payload["raw_deterministic_extraction"] and "€ euro" in payload["raw_deterministic_extraction"]
        assert hashlib.sha256(p.read_bytes()).hexdigest()==digest
    finally:db.close_all_connections()
