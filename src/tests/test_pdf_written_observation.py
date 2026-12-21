import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.engine.extractors.pdf_stroke_region import read_archived_stroke_region
from src.engine.extractors.pdf_written_anchor import Hold
from src.engine.extractors.pdf_written_observation import read_archived_written_page, select_written_text
from src.infra.persistence.original_archive import capture_original, resolve_archive


def center(row):
    x0,y0,x1,y1=row["bbox"]
    return ((x0+x1)/2,(y0+y1)/2)


def make_sheet(tmp,notes=("Use written dimensions only.","Dimensions are in mm.")):
    fitz=pytest.importorskip("fitz")
    file=tmp/"drawing.pdf"
    with fitz.open() as doc:
        page=doc.new_page(width=500,height=400)
        page.insert_text((45,60),"6000")
        page.insert_text((45,105),"A-6000")
        page.insert_text((45,150),"600 mm")
        for i,note in enumerate(notes):
            page.insert_text((260,290+i*25),note)
        doc.save(file)
    return file


def box_for(evidence,literal):
    return center(next(row for row in evidence["candidates"] if row["literal"]==literal))


def test_native_note_and_number_remain_separate_from_scale(tmp_path):
    file=make_sheet(tmp_path)
    digest,rel,*_=capture_original(file,tmp_path)
    archive=resolve_archive(tmp_path,digest,rel)
    evidence=read_archived_written_page(archive,digest,1)
    selected=box_for(evidence,"6000")
    assert select_written_text(evidence,selected)["status"]=="SELECT_UNIT_NOTE"
    with pytest.raises(Hold,match="explicit dimension-unit note"):
        select_written_text(evidence,selected,(5,5))
    out=select_written_text(evidence,selected,center(evidence["unit_notes"][0]))
    assert out["value"]=="6000" and out["unit"]=="mm"
    assert out["source_sha"]==digest and out["page_no"]==1
    assert out["status"]=="WRITTEN_TEXT_REVIEW_ONLY" and not out["engineering_dimension_verified"]
    assert len(out["number"]["bbox"])==len(out["unit_note"]["bbox"])==4
    assert out["unit_note"]["literal"]=="Dimensions are in mm"
    assert "length_mm" not in out and "A-6000" not in [r["literal"] for r in evidence["candidates"]]
    explicit=select_written_text(evidence,box_for(evidence,"600 mm"))
    assert explicit["unit"]=="mm" and explicit["unit_note"] is None
    assert read_archived_stroke_region(archive,digest,1,(20,15,165,90))["reason"]=="SOURCE_PROHIBITS_SCALING"
    file.write_bytes(b"changed working copy")
    assert read_archived_written_page(archive,digest,1)==evidence
    archive.write_bytes(b"changed archive")
    with pytest.raises(Hold,match="failed verification"):
        read_archived_written_page(archive,digest,1)


@pytest.mark.parametrize("notes,error",[
    ((),"no explicit dimension-unit note"),
    (("Dimensions in mm", "Dimensions are in cm"),"Conflicting dimension-unit"),
])
def test_never_resolve_bare_numbers_without_one_unit(tmp_path,notes,error):
    file=make_sheet(tmp_path,notes)
    digest=hashlib.sha256(file.read_bytes()).hexdigest()
    page=read_archived_written_page(file,digest,1)
    with pytest.raises(Hold,match=error):
        select_written_text(page,box_for(page,"6000"))


def test_engineer_click_path_labels_result_without_adoption(tmp_path,monkeypatch):
    pytest.importorskip("customtkinter")
    from src.ui.panels import pdf_measurement_panel as panel
    from src.application.services.pdf_preview_selection import PageSelection

    file=make_sheet(tmp_path)
    digest,rel,*_=capture_original(file,tmp_path)
    version={"registry_project_id":"A","sha256":digest,"archive_relpath":rel}
    page=read_archived_written_page(resolve_archive(tmp_path,digest,rel),digest,1)
    messages, rects = [], []
    ctl=SimpleNamespace(database=SimpleNamespace(project_id="A",root_dir=tmp_path),
                        source=version,page_no=1,written_source=page,written_point=None,
                        _rectangle=lambda b,c:rects.append(b),_prompt=messages.append,done=False)
    selector=PageSelection({},(250,200),preview_frame=page["page_frame"])
    number=selector.page(selector.screen(box_for(page,"6000")))
    note=selector.page(selector.screen(center(page["unit_notes"][0])))
    panel.PdfMeasurementPanel._pick_written(ctl,number)
    assert not ctl.done and ctl.written_point==number
    panel.PdfMeasurementPanel._pick_written(ctl,note)
    assert ctl.done and len(rects)==2 and messages[-1].splitlines()==["Written: 6000 mm","Review only, not measured."]
    assert ctl.written_result["source_sha"]==digest
    ctl.database.project_id="B"
    with pytest.raises(Hold,match="active project changed"):
        panel.PdfMeasurementPanel._pick_written(ctl,number)


def test_cook_public_plan_written_size_without_scaling():
    source=os.environ.get("SERAPEUM_TEST_COOK_A100")
    if not source:
        pytest.skip("Supply the public source locally; do not redistribute it.")
    source=Path(source)
    digest="46ce0ce1f431c33ae2f795fdebdce6c906a9317b59dc41f446452fb2cf69e5b9"
    page=read_archived_written_page(source,digest,27)
    assert page["page_frame"]["rotation_degrees"]==90
    assert select_written_text(page,(111,1131))["status"]=="SELECT_UNIT_NOTE"
    note=next(r for r in page["unit_notes"] if r["literal"]=="FIGURED DIMENSIONS IN MM")
    result=select_written_text(page,(111,1131),center(note))
    assert result["value"]=="6000" and result["unit"]=="mm" and result["page_no"]==27
    assert result["unit_note"]==note and result["source_sha"]==digest
    assert read_archived_stroke_region(source,digest,27,[55,990,210,1260])["reason"]=="SOURCE_PROHIBITS_SCALING"
