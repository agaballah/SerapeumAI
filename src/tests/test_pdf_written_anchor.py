import json
import sqlite3

import pytest
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, NameObject, NumberObject, RectangleObject

from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.engine.extractors.pdf_written_anchor import measure_from_page
from src.infra.persistence.original_archive import capture_original, resolve_archive
from src.tests.test_pdf_viewport_evidence import _view


def sample(tmp_path, mode="normal", rotation=0):
    fitz=pytest.importorskip("fitz")
    src=tmp_path/"vector.pdf"
    pdf=tmp_path/"drawing.pdf"
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=300)
        page.insert_text((110,84),"70.56 mm",fontsize=10)
        if mode=="visible_nts":
            page.insert_text((95,154),"NOT TO SCALE",fontsize=10)
        if mode=="no_scale":
            page.insert_text((245,190),"NO SCALE",fontsize=10)
        if mode=="written_only":
            # Title block note is outside the selected viewport and on two lines.
            page.insert_text((245,190),"Do Not\nScale this sheet.",fontsize=10)
        page.draw_line((80,90),(180,90))
        page.draw_line((80,130),(130 if mode!="cross" else 260,130))
        doc.save(src)
    out=PdfWriter(clone_from=str(src))
    page=out.pages[0]
    page.cropbox=RectangleObject((50,30,350,270))
    page.rotate(rotation)
    if mode=="userunit":
        page[NameObject("/UserUnit")]=NumberObject(2)
    if mode!="absent":
        page[NameObject("/VP")]=ArrayObject([
            _view("Sketch NTS" if mode=="nts" else "Plan",(70,100,200,240),
                  "1:4" if mode=="conflict" else "1:2"),
            _view("Adjacent detail",((190 if mode=="overlap" else 225),100,330,240),"1:4"),
        ])
    out.write(str(pdf))
    result=UniversalPdfExtractor(page_backend="pymupdf").extract(str(pdf))
    assert result.success, result.diagnostics
    metadata=json.loads(next(r["data"]["metadata"] for r in result.records if r["type"]=="pdf_page"))
    return pdf,metadata


def selection(**changes):
    return {**dict(viewport_index=1,label_index=1,anchor_line=(2,1),measured_line=(3,1)),**changes}


@pytest.mark.parametrize("rotation",[0,90,180,270])
def test_rotated_cropped_native_page_extraction_and_measurement(tmp_path,rotation):
    _,meta=sample(tmp_path,rotation=rotation)
    result=measure_from_page(meta,source_sha="a"*64,page_no=1,**selection())
    assert result["status"]=="REVIEW_ONLY",result
    assert result["length_mm"]==pytest.approx(35.28)
    assert result["anchor_points"]==((30,60),(130,60))
    assert result["view_bbox"]==[20,30,150,170]
    assert result["label"]["literal"]=="70.56 mm"


@pytest.mark.parametrize(("mode","reason"),[
    ("nts","VIEW_HOLD_OR_MISSING"),("conflict","DECLARED_SCALE_CONFLICT"),
    ("cross","LINE_OR_LABEL_OUTSIDE_VIEW"),("overlap","OVERLAPPING_VIEWPORTS"),
    ("userunit","PAGE_GEOMETRY_OR_LABELS_INCOMPLETE"),("visible_nts","VISIBLE_NOT_TO_SCALE"),
    ("written_only","SOURCE_PROHIBITS_SCALING"),("no_scale","SOURCE_PROHIBITS_SCALING"),
])
def test_refuse_uncertain_native_measurements(tmp_path,mode,reason):
    _,meta=sample(tmp_path,mode)
    result=measure_from_page(meta,source_sha="b"*64,page_no=1,**selection())
    assert result=={"status":"HOLD","reason":reason}
    if mode=="userunit":
        assert meta["pdf_written_anchor_evidence"]["reason"]=="NON_DEFAULT_USER_UNIT"


def test_no_default_pagewide_scale_without_view_declaration(tmp_path):
    _,meta=sample(tmp_path,"absent")
    def calculate(**fields):
        return measure_from_page(meta,source_sha="c"*64,page_no=1,
                                 **selection(viewport_index=None,**fields))
    assert calculate()["reason"]=="MANUAL_VIEW_REQUIRED_OR_NTS"
    assert calculate(manual_box=(20,30,150,170),manual_view_note="Detail NTS")["status"]=="HOLD"
    yes=calculate(manual_box=(20,30,150,170),manual_view_note="Engineer selected Plan A")
    assert yes["length_mm"]==pytest.approx(35.28) and yes["view_origin"]=="USER_SELECTED"


@pytest.mark.parametrize("mode",["normal","written_only"])
def test_exact_archive_service_rejects_other_projects_and_changed_original(tmp_path,mode):
    pdf,meta=sample(tmp_path,mode)
    meta["pdf_written_anchor_evidence"].pop("scaling_restriction")
    digest,rel,*_=capture_original(pdf,tmp_path)
    class Db:
        project_id="Project_A"
        root_dir=tmp_path
        connection=sqlite3.connect(":memory:")
        connection.row_factory=sqlite3.Row
        execute=connection.execute
    db=Db()
    db.connection.executescript("""
        CREATE TABLE file_registry(file_id, project_id);
        CREATE TABLE file_versions(file_id,file_version_id,source_path,file_ext,sha256,archive_relpath,imported_at);
        CREATE TABLE pdf_pages(file_version_id,page_no,metadata_json);
        INSERT INTO file_registry VALUES('file-a','Project_A'),('file-b','Project_B');
        """)
    for fid,vid in (("file-a","v1"),("file-b","v2")):
        db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)",(fid,vid,str(pdf),".pdf",digest,rel,"today"))
        db.execute("INSERT INTO pdf_pages VALUES (?,?,?)",(vid,1,json.dumps(meta)))
    def run(vid,page=1):
        return measure_archived_pdf_line(db,file_version_id=vid,page_no=page,**selection())
    # Changing the live source must not affect an exact-version measurement.
    pdf.write_bytes(b"replaced live original")
    result=run("v1")
    if mode=="written_only":
        assert result=={"status":"HOLD","reason":"SOURCE_PROHIBITS_SCALING"}
    else:
        assert result["length_mm"]==pytest.approx(35.28)
        assert (result["file_version_id"],result["page_no"],result["source_sha"])==("v1",1,digest)
    assert run("v2")["status"]=="HOLD"
    assert run("v1",2)["reason"]=="EXACT_PAGE_NOT_AVAILABLE"
    resolve_archive(tmp_path,digest,rel).write_bytes(b"not the archived original")
    assert run("v1")["status"]=="HOLD"
    db.connection.close()


def test_nonrectangular_clip_and_degenerate_stroke_hold(tmp_path):
    _,meta=sample(tmp_path)
    paths=meta["native_vector_evidence"]["paths"]
    def measure():
        return measure_from_page(meta,source_sha="d"*64,page_no=1,**selection())
    path=paths[2]["items"][0]
    target=path[2]
    path[2]=path[1]
    assert measure()["reason"]=="DEGENERATE_LINE"
    path[2]=target
    paths[0]["items"][0][0]="qu"
    assert measure()["reason"]=="NON_RECTANGULAR_OR_UNKNOWN_LINE_CLIP"


def test_multisheet_general_note_blocks_incumbent_source_measurement(tmp_path):
    """A general note on sheet 1 also forbids scale measurements on sheet 2."""
    import fitz
    from src.infra.persistence.original_archive import capture_original
    source,_=sample(tmp_path)
    note=tmp_path/"notes.pdf"
    with fitz.open() as doc:
        doc.new_page(width=400,height=300).insert_text((20,40),"GENERAL NOTES: DO NOT SCALE DRAWINGS.")
        doc.save(note)
    merged=tmp_path/"set.pdf"
    writer=PdfWriter();writer.append(str(note));writer.append(str(source));writer.write(str(merged))
    extracted=UniversalPdfExtractor(page_backend="pymupdf").extract(str(merged))
    assert extracted.success
    digest,rel,*_=capture_original(merged,tmp_path)
    class Db:
        project_id="Project_A"
        root_dir=tmp_path
        connection=sqlite3.connect(":memory:")
        connection.row_factory=sqlite3.Row
        execute=connection.execute
    db=Db()
    try:
        db.connection.executescript("""
            CREATE TABLE file_registry(file_id,project_id);
            CREATE TABLE file_versions(file_id,file_version_id,source_path,file_ext,sha256,archive_relpath,imported_at);
            CREATE TABLE pdf_pages(file_version_id,page_no,metadata_json);
            INSERT INTO file_registry VALUES('file-a','Project_A');
        """)
        db.execute("INSERT INTO file_versions VALUES(?,?,?,?,?,?,?)",("file-a","v1",str(merged),".pdf",digest,rel,"today"))
        for r in extracted.records:
            if r["type"]=="pdf_page":
                db.execute("INSERT INTO pdf_pages VALUES(?,?,?)",("v1",r["data"]["page_no"],r["data"]["metadata"]))
        result=measure_archived_pdf_line(db,file_version_id="v1",page_no=2,**selection())
        assert result=={"status":"HOLD","reason":"SOURCE_PROHIBITS_SCALING","source_restriction_page":1,"source_restriction_literal":"DO NOT SCALE"}
    finally:db.connection.close()
