"""Use the existing measurement authority on alternate-reader source geometry."""
import shutil
import json
from unittest.mock import patch

import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.application.services.pdfium_measurement_evidence import build_review_metadata,render_review_image
from src.application.services.pdf_preview_selection import PageSelection
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.project_backup import create_backup,restore_backup
from src.tests.test_pdfium_raw_vector_intake import fixture as clipped_fixture
from src.tests.test_model_independent_sync import create_manager,until,completed
from src.tests.test_native_reader_integration import status
from src.tests.test_pdf_written_anchor import sample

pytest.importorskip("pypdfium2")


def test_pdfium_measurement_exact_source_and_view_authority(tmp_path, monkeypatch):
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    project=tmp_path/"project";project.mkdir()
    cases=[("normal",0),("normal",90),("cross",0),("conflict",0),
           ("nts",0),("visible_nts",0),("written_only",0),("no_scale",0)]
    files={}
    for i,(mode,rotation) in enumerate(cases):
        stage=tmp_path/f"fixture-{i}";stage.mkdir()
        f,_=sample(stage,mode,rotation)
        dest=project/f"{mode}-{rotation}.pdf";shutil.copy2(f,dest);files[mode,rotation]=dest
    clipped=project/"clipped.pdf";clipped_fixture(clipped);files["clipped",0]=clipped
    # General-note sheet prohibits scaling even though the next sheet has a
    # valid metric label and view declaration.
    import fitz
    from pypdf import PdfWriter, PdfReader
    note=tmp_path/"notes.pdf"
    with fitz.open() as document:
        document.new_page(width=400,height=300).insert_text((20,40),"GENERAL NOTES: DO NOT SCALE DRAWINGS.")
        document.save(note)
    cross_note=project/"cross-note.pdf"
    writer=PdfWriter();writer.append(str(note));writer.append(str(files["normal",0]));writer.write(str(cross_note))
    files["cross_note",0]=cross_note
    # A real publication can contain vector outlines plus an unreliable
    # embedded OCR layer. Producer-reported OCR may not govern measurement.
    paper=project/"paper-capture.pdf"
    writer=PdfWriter(clone_from=str(files["normal",0]))
    writer.add_metadata({"/Producer":"Adobe Acrobat Paper Capture Plug-in"})
    writer.write(paper);files["paper_capture",0]=paper
    db=DatabaseManager(str(project/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(project))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(project/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            try:
                manager.start()
                for f in files.values():manager.submit(IngestFileJob("vector-"+f.name,"offline",str(f)))
                rows=until(lambda:completed(db,len(files)),timeout=90)
                assert not any(r[1]=="FAILED" for r in rows),rows
            finally:manager.stop()
        results={}
        for key,f in files.items():
            row,_=status(db,f);id_=row["file_version_id"]
            stored=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(id_,)).fetchone()[0])
            expected_manifest=stored["pdfium_raw_vector_manifest"]["chunk_set_sha256"]
            if key[0]=="cross_note":
                stored=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=2",(id_,)).fetchone()[0])
                expected_manifest=stored["pdfium_raw_vector_manifest"]["chunk_set_sha256"]
            result=measure_archived_pdf_line(db,file_version_id=id_,page_no=2 if key[0]=="cross_note" else 1,expected_vector_manifest=expected_manifest,viewport_index=1,label_index=1,
                                               anchor_line=(1,1),measured_line=(2,1))
            results[key]=result
            if key[0]=="normal":
                assert result["status"]=="REVIEW_ONLY",result
                assert result["length_mm"]==pytest.approx(35.28)
                assert measure_archived_pdf_line(db,file_version_id=id_,page_no=1,expected_vector_manifest="f"*64,
                    viewport_index=1,label_index=1,anchor_line=(1,1),measured_line=(2,1))=={"status":"HOLD","reason":"VECTOR_SELECTION_SOURCE_CHANGED"}
                assert result["anchor_occurrence"]!=result["measured_occurrence"]
                assert result["source_sha"]==row["sha256"] and result["file_version_id"]==id_
                metadata=build_review_metadata(db,id_,1)
                image=render_review_image(db.root_dir+"/"+row["archive_relpath"],1)
                page=PageSelection(metadata,image.size)
                assert page.page(page.screen((30,60)))==pytest.approx((30,60))
        for key,reason in {("cross_note",0):"SOURCE_PROHIBITS_SCALING",("paper_capture",0):"SOURCE_TEXT_ORIGIN_OCR_UNVERIFIED",("clipped",0):"SOURCE_CLIPPING_REQUIRES_REVIEW",( "cross",0):"LINE_OR_LABEL_OUTSIDE_VIEW",("conflict",0):"DECLARED_SCALE_CONFLICT",
                            ("nts",0):"VIEW_HOLD_OR_MISSING",
                            ("visible_nts",0):"VISIBLE_NOT_TO_SCALE",("written_only",0):"SOURCE_PROHIBITS_SCALING",("no_scale",0):"SOURCE_PROHIBITS_SCALING"}.items():
            assert results[key]["status"]=="HOLD" and results[key]["reason"]==reason,(key,results[key])
            if key[0]=="cross_note":
                assert results[key]["source_restriction_page"]==1
        old=results["normal",0]
        job_count=db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
        db_path=db.db_path;db.close_all_connections()
        parent=tmp_path/"backup";parent.mkdir()
        backup=create_backup(project,db_path,parent)
        project.rename(tmp_path/"displaced")
        restore_backup(backup,project)
        restored=DatabaseManager(str(project/".serapeum"),project_id="offline")
        try:
            replay=measure_archived_pdf_line(restored,file_version_id=old["file_version_id"],page_no=1,
                expected_vector_manifest=old["source_manifest_sha256"],viewport_index=1,label_index=1,
                anchor_line=(1,1),measured_line=(2,1))
            assert replay==old
            note_row,_=status(restored,files["cross_note",0])
            stored=json.loads(restored.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=2",(note_row["file_version_id"],)).fetchone()[0])
            assert measure_archived_pdf_line(restored,file_version_id=note_row["file_version_id"],page_no=2,
                expected_vector_manifest=stored["pdfium_raw_vector_manifest"]["chunk_set_sha256"],viewport_index=1,label_index=1,
                anchor_line=(1,1),measured_line=(2,1))=={"status":"HOLD","reason":"SOURCE_PROHIBITS_SCALING","source_restriction_page":1,"source_restriction_literal":"DO NOT SCALE"}
            assert restored.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==job_count
        finally:restored.close_all_connections()
    finally:db.close_all_connections()


def test_pdfium_fit_label_click_margin_rejects_ambiguous_labels():
    from src.engine.extractors.pdf_written_anchor import FRAMES,Hold
    from src.application.services.pdf_preview_selection import PageSelection
    frame={"status":"CAPTURED","coordinate_frame":FRAMES[2],"page_box":[0,0,595,842],
           "rotation_degrees":0,"labels":[{"label_index":1,"literal":"352.78 mm","bbox":[50,578,99,585]}]}
    vector={"status":"CAPTURED","coordinate_frame":FRAMES[2],"paths":[]}
    meta={"pdf_written_anchor_evidence":frame,"native_vector_evidence":vector}
    selected=PageSelection(meta,(325,460))
    assert selected.label_hit((75,575),(0,0,200,800))["label_index"]==1
    frame["labels"].append({"label_index":2,"literal":"700 mm","bbox":[50,568,99,573]})
    with pytest.raises(Hold,match="one written dimension"):
        selected.label_hit((75,575),(0,0,200,800))
    with pytest.raises(Hold):
        selected.label_hit((75,560),(0,0,200,800))
