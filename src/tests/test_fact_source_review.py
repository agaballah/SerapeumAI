"""Project-level source comparison using actual offline intake and persisted evidence."""
import hashlib
import pytest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from docx import Document
from reportlab.pdfgen import canvas

from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.jobs.build_facts_job import BuildFactsJob
from src.application.services.fact_source_review import fact_source_review
from src.application.services.file_inspector_presentation import build_file_inspector_payload
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import resolve_archive

LINE = "Door D-01 clear width: shall be 900 mm."
DIFFERENT = "Door D-01 clear width: shall be 1000 mm."


def pdf(path, *pages):
    out = canvas.Canvas(str(path))
    for lines in pages:
        for i, line in enumerate(lines):
            out.drawString(45, 760 - 20*i, line)
        out.showPage()
    out.save()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def docx(path, *lines):
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    doc.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def intake(db, path, project="offline", extract=True):
    jobs = []
    ctx = {"db": db, "manager": SimpleNamespace(submit=jobs.append)}
    IngestFileJob("ingest-"+path.name, project, str(path)).run(ctx)
    if extract:
        for job in jobs:
            if isinstance(job, (ExtractJob, BuildFactsJob)):
                job.run(ctx)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_project_fact_cross_document_evidence_and_exact_source_restore(tmp_path):
    root = tmp_path/"project"
    root.mkdir()
    drawing = root/"DoorSchedule.pdf"
    spec = root/"Specification.docx"
    variation = root/"Variation.pdf"
    other = root/"DifferentDoor.pdf"
    old = pdf(drawing, ["DOOR SCHEDULE", LINE], ["SECOND VIEW", LINE])
    specification = docx(spec, "Architectural specification", LINE)
    conflict = pdf(variation, ["REVISION INSTRUCTION", DIFFERENT])
    pdf(other, ["Door D-02 clear width: shall be 900 mm."])
    db = DatabaseManager(str(root/".serapeum"), project_id="offline")
    db.upsert_project(project_id="offline", name="Project", root=str(root))
    try:
        # Current trusted native PDF review uses the qualified application
        # PDFium source lane. Legacy PyMuPDF records lack command provenance
        # and remain explicitly held, not treated as visibly verified.
        with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"), patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")), patch("socket.socket.connect", side_effect=AssertionError("Network forbidden")):
            for path in (drawing, spec, variation, other):
                intake(db,path)
            # Explicit controlled independent source claim, not automatic
            # semantic regex trust. Preserve the generic comparison behavior.
            from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
            from src.domain.facts.repository import FactRepository
            f=Fact(fact_id="controlled_independent_source_claim",project_id="offline",fact_type="document.requirement",
                   subject_kind="document",subject_id="controlled",as_of={"file_version_id":old},value_type=ValueType.TEXT,value=LINE,
                   status=FactStatus.CANDIDATE,method_id="controlled_independent_source_review",created_at=db._ts(),updated_at=db._ts(),
                   inputs=[FactInput(old,{"source_type":"pdf","page_or_slide":1,"snippet":LINE})])
            FactRepository(db).save_facts([f]);fact=f.fact_id
            result = fact_source_review(db,fact)
            assert result["status"] == "REVIEW_ONLY", result
            assert result["unique_matching_hashes"] == 2
            exact = [m for m in result["matches"] if m["relation"]=="EXACT_TEXT"]
            assert {(m["file_version_id"],m["page_no"]) for m in exact} == {(old,1),(old,2),(specification,2)}
            assert next(m for m in exact if m["file_version_id"]==specification)["location_label"] == "Paragraph 2"
            differed = [m for m in result["matches"] if m["relation"]=="POSSIBLE_DIFFERING_VALUE"]
            assert len(differed)==1 and differed[0]["file_version_id"]==conflict and DIFFERENT in differed[0]["literal"]
            for m in result["matches"]:
                raw=db.execute("SELECT text_content FROM pdf_pages WHERE page_id=?",(m["record_id"],)).fetchone()[0]
                assert raw[m["char_start"]:m["char_end"]]==m["literal"]
                payload = build_file_inspector_payload(db,file_version_id=m["file_version_id"],page_no=m["page_no"])
                assert m["literal"].strip() in payload["raw_deterministic_extraction"]
            # Changing the selected file on disk does not alter archived source;
            # once the revision is registered, it cannot seed current comparison.
            pdf(drawing, ["NEW ISSUE", DIFFERENT])
            held=fact_source_review(db,fact)
            assert held["status"]=="HOLD" and held["matches"]==[]
            assert held["sources"][0]["verified_archive"] and not held["sources"][0]["is_current"]
            assert LINE in build_file_inspector_payload(db,file_version_id=old,page_no=1)["raw_deterministic_extraction"]
            archived=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(old,)).fetchone()[0]
            path=resolve_archive(db.root_dir,old,archived)
            preserved=path.read_bytes()
            path.write_bytes(b"deliberate corruption")
            assert fact_source_review(db,fact)["status"]=="HOLD"
            path.write_bytes(preserved)
            # Restore the exact old source bytes before checking foreign isolation.
            drawing.write_bytes(preserved)
            assert fact_source_review(db,fact)["matches"]==result["matches"]
            from src.application.services.project_backup import create_backup,restore_backup
            backup=create_backup(root,db.db_path,tmp_path)
            # Foreign project cannot pollute the mounted source review.
            db.upsert_project(project_id="foreign",name="Foreign",root=str(tmp_path))
            foreign=tmp_path/"foreign.pdf"
            pdf(foreign,["FOREIGN",LINE])
            with pytest.raises(ValueError,match="Fact project scope mismatch"):
                intake(db,foreign,"foreign")
            assert fact_source_review(db,fact)["matches"]==result["matches"]
            # The actual backup contract restores to the original project path.
            with pytest.raises(ValueError,match="Backup recorded origin does not match"):
                create_backup(root,db.db_path,tmp_path)
            db.close_all_connections()
            root.rename(tmp_path/"removed-original-project")
            restore_backup(backup,root)
            db=DatabaseManager(str(root/".serapeum"),project_id="offline")
            assert fact_source_review(db,fact)["matches"]==result["matches"]
            assert LINE in build_file_inspector_payload(db,file_version_id=old,page_no=1)["raw_deterministic_extraction"]
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            pdf(drawing, ["NEW ISSUE", DIFFERENT])
            intake(db,drawing,extract=False)
            held=fact_source_review(db,fact)
            assert held["status"]=="HOLD" and held["sources"][0]["verified_archive"] and not held["sources"][0]["is_current"]
            assert db.execute("SELECT status FROM facts WHERE fact_id=?",(fact,)).fetchone()[0]==result["fact"]["status"]
    finally:
        db.close_all_connections()


def test_fact_open_source_uses_review_not_live_file():
    from src.ui.widgets.fact_table import FactTable
    table=SimpleNamespace(_open_lineage=MagicMock())
    FactTable._open_source_file(table)
    table._open_lineage.assert_called_once_with()


def test_source_button_passes_exact_version_and_refuses_corruption():
    from src.ui.widgets.fact_lineage_popup import FactLineagePopup
    fake=SimpleNamespace(db=object())
    with patch("src.application.services.file_inspector_presentation.resolve_inspector_version",return_value={"file_ext":".pdf"}) as resolve, patch("src.application.services.file_inspector_presentation.verified_inspector_archive") as verify, patch("src.ui.panels.file_detail_panel.FileDetailPanel") as panel:
        FactLineagePopup._open_inspector(fake,"original.pdf",3,"exact-version")
        resolve.assert_called_once_with(fake.db,file_path="original.pdf",file_version_id="exact-version")
        verify.assert_called_once()
        assert panel.call_args.kwargs["page_no"]==3
        assert panel.call_args.kwargs["file_version_id"]=="exact-version"
        panel.return_value.tabview.set.assert_called_once_with("Original Source")
        panel.reset_mock()
        verify.side_effect=ValueError("Corrupt archive")
        with patch("tkinter.messagebox.showwarning") as warning:
            assert FactLineagePopup._open_inspector(fake,"original.pdf",3,"exact-version") is None
            warning.assert_called_once()
        panel.assert_not_called()


def test_rebuild_retains_exact_human_decision_and_changed_evidence_requires_review(tmp_path):
    from src.domain.facts.repository import FactRepository
    from src.engine.builders.document_builder import DocumentBuilder
    from src.domain.facts.models import FactStatus
    root=tmp_path/"project"
    root.mkdir()
    p=root/"Spec.pdf"
    digest=pdf(p,["SCHEDULE",LINE])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Project",root=str(root))
    try:
        intake(db,p)
        repo=FactRepository(db)
        def claim():
            return next(f for f in DocumentBuilder(db).build("offline",digest)
                        if f.fact_type=="document.page_count")
        original=claim()
        fid=original.fact_id
        assert repo.certify_fact(fid)
        repo.save_facts([claim()])
        assert db.execute("SELECT status FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]=="HUMAN_CERTIFIED"
        assert repo.reject_fact(fid)
        repo.save_facts([claim()])
        assert db.execute("SELECT status FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]=="REJECTED"
        changed=claim()
        changed.inputs[0].location["snippet"]="Different exact input"
        assert changed.status==FactStatus.VALIDATED
        repo.save_facts([changed])
        assert db.execute("SELECT status FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]=="CANDIDATE"
        repo.save_facts([changed])
        assert db.execute("SELECT status FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]=="CANDIDATE"
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:
        db.close_all_connections()
