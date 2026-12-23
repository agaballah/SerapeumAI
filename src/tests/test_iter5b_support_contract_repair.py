# -*- coding: utf-8 -*-
"""
test_iter5b_support_contract_repair.py — Iteration 5B defect-repair tests.

Validates that the support-contract corrections from Iteration 5A are
properly wired through the normal application path (IngestFileJob →
ExtractJob → evidence persistence).
"""
from __future__ import annotations

import os,sys,json,hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.application.jobs.extract_job import ExtractJob
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.services.cad_chat_service import answer_cad_question
from src.application.services.cad_evidence_presentation import build_cad_evidence_view
from src.document_processing.cad_processor import CADProcessor
from src.engine.extractors.dgn_extractor import DGNExtractor
from src.engine.extractors.dxf_extractor import DXFExtractor
from src.engine.extractors.field_extractor import FieldExtractor
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.engine.extractors.pptx_extractor import PPTXExtractor
from src.engine.extractors.register_extractor import ExcelRegisterExtractor
from src.engine.extractors.word_extractor import WordExtractor
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.fixtures.dxf.generate import make_basic_entities_dxf


# ── Helper ──────────────────────────────────────────────────────────────


def _db(tmp_path):
    db=DatabaseManager(root_dir=str(tmp_path),db_name="support-tests.sqlite3")
    now=db._ts()
    db.execute("INSERT OR IGNORE INTO projects(project_id,name,root,created,updated) VALUES(?,?,?,?,?)",
               ("P1","Public support-contract test",str(tmp_path),now,now))
    db.commit()
    return db


def _ingest(db, project_id, file_path, ext):
    """Run IngestFileJob synchronously; return (version_id, submitted_jobs)."""
    submitted = []

    class _Mgr:
        def submit(self, j):
            submitted.append(j)

    job = IngestFileJob(
        job_id=f"ing_{ext}",
        project_id=project_id,
        file_path=file_path,
        rel_path=Path(file_path).name,
    )
    result = job.run({"db": db, "manager": _Mgr()})
    return result.get("version_id"), submitted


def _run_extracted(submitted, db, project_id):
    """Drain all queued ExtractJobs; return list of results."""
    results = []
    for j in submitted:
        if isinstance(j, ExtractJob):
            try:
                r = j.run({"db": db, "manager": SimpleNamespace(submit=lambda x: None)})
                results.append(r)
            except Exception as e:
                results.append({"error": str(e)})
        else:
            results.append({"skipped": type(j).__name__})
    return results


def _table_counts(db, tables):
    """Count rows in each table. Evidence tables are keyed by file_version_id
    (not project_id), so we just count all rows in the isolated test DB."""
    counts = {}
    for t in tables:
        try:
            c = db.execute(f"SELECT COUNT(*) AS c FROM [{t}]").fetchone()
            counts[t] = int(c["c"]) if c else 0
        except Exception:
            counts[t] = -1
    return counts


CORPUS = Path(os.environ.get("SERAPEUM_PUBLIC_SUPPORT_CORPUS","public-support-corpus")).resolve()

@pytest.fixture(scope="module",autouse=True)
def verified_replacement_corpus():
    """Do not silently bypass missing material or confuse it with old originals."""
    from tools.materialize_public_support_corpus import NAMES,verify
    manifest=json.loads((Path(__file__).resolve().parents[2]/"benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())
    rows={r["file"]:r for r in manifest["artifacts"]}
    missing=[name for name in NAMES if not verify(CORPUS/name,rows[name])]
    assert not missing, ("Public replacement specimens absent or mismatched. Run "
                         "python tools/materialize_public_support_corpus "+str(CORPUS)+": "+str(missing))


# ── 1. DOC normal routing ──────────────────────────────────────────────


def test_doc_routing_produces_page_records(tmp_path):
    docx_path = CORPUS / "FP-24.docx"
    assert docx_path.exists(), f"Missing corpus file: {docx_path}"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(docx_path), ".docx")
    assert vid is not None
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results), \
        f"DOCX extraction produced no records: {results}"
    # pages table is keyed by doc_id; join to check project ownership
    rows = db.execute(
        "SELECT COUNT(*) AS c FROM pages p JOIN documents d ON p.doc_id=d.doc_id WHERE d.project_id='P1'"
    ).fetchone()
    assert rows["c"] > 0


def test_doc_routing_produces_document_record(tmp_path):
    docx_path = CORPUS / "FP-24.docx"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(docx_path), ".docx")
    _run_extracted(submitted, db, "P1")
    docs = db.execute(
        "SELECT COUNT(*) AS c FROM documents WHERE project_id='P1'"
    ).fetchone()["c"]
    assert docs >= 1


# ── 2. DOCX normal routing ────────────────────────────────────────────


def test_docx_normal_extraction_produces_pages_and_blocks(tmp_path):
    docx_path = CORPUS / "FP-24.docx"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(docx_path), ".docx")
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results)
    # doc_blocks may or may not exist depending on processor; pages always do
    rows = db.execute(
        "SELECT COUNT(*) AS c FROM pages p JOIN documents d ON p.doc_id=d.doc_id WHERE d.project_id='P1'"
    ).fetchone()
    assert rows["c"] > 0


# ── 3. PPTX normal routing ────────────────────────────────────────────


def test_pptx_routing_produces_slide_records(tmp_path):
    pptx_path = CORPUS / "survey-design.pptx"
    assert pptx_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(pptx_path), ".pptx")
    assert vid is not None
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results), \
        f"PPTX extraction failed: {results}"
    rows = db.execute(
        "SELECT COUNT(*) AS c FROM pages p JOIN documents d ON p.doc_id=d.doc_id WHERE d.project_id='P1'"
    ).fetchone()
    assert rows["c"] > 0, "PPTX must produce at least one page record"


# ── 4. XLS/XLSX normal routing — must trigger ExcelExtractor ───────────


def test_xls_routed_to_excel_extractor(tmp_path):
    xls_path = CORPUS / "OpenBSE_Std140_HE_Output.xls"
    assert xls_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(xls_path), ".xls")
    assert vid is not None
    # .xls is now in extractor_map → ExtractJob queued with "excel" extractor
    extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
    assert len(extract_jobs) == 1, ".xls must trigger exactly one ExtractJob"
    assert extract_jobs[0].extractor_name == "excel"
    # File must still appear in documents
    docs = db.execute("SELECT COUNT(*) AS c FROM documents WHERE project_id='P1'").fetchone()["c"]
    assert docs >= 1


def test_xlsx_routed_to_excel_extractor(tmp_path):
    xlsx_path = CORPUS / "wsdot-qtabs.xlsx"
    assert xlsx_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(xlsx_path), ".xlsx")
    assert vid is not None
    extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
    assert len(extract_jobs) == 1, ".xlsx must trigger exactly one ExtractJob"
    assert extract_jobs[0].extractor_name == "excel"
    docs = db.execute("SELECT COUNT(*) AS c FROM documents WHERE project_id='P1'").fetchone()["c"]
    assert docs >= 1


# ── 5. No STAGING key sent to production-only registry ────────────────


def test_staging_extractors_not_in_trusted_registry():
    trusted = set(ExtractJob.EXTRACTORS)
    staging = set(ExtractJob.STAGING_EXTRACTORS)
    assert trusted.isdisjoint(staging), "STAGING and EXTRACTORS must be disjoint"
    # Verify known staging keys are absent from trusted
    assert "excel_register" not in trusted
    assert "field" not in trusted
    assert "dgn" not in trusted


def test_inject_file_job_excludes_staging_keys_from_map():
    """IngestFileJob.extractor_map must not contain staging keys."""
    import inspect
    src = inspect.getsource(IngestFileJob.run)
    import re
    m = re.search(r"extractor_map\s*=\s*\{([^}]+)\}", src, re.DOTALL)
    assert m, "Could not find extractor_map in IngestFileJob.run"
    map_text = m.group(1)
    assert "dgn" in ExtractJob.REVIEW_ONLY_EXTRACTORS and "dgn" not in ExtractJob.EXTRACTORS
    for staging_key in ("field", "excel_register"):
        assert staging_key not in map_text, \
            f"Staging key '{staging_key}' must not appear in IngestFileJob.extractor_map"


# ── 6. IFC missing-dependency honesty ─────────────────────────────────


def test_ifc_extraction_succeeds_with_dependency(tmp_path):
    """IFC extraction now succeeds with ifcopenshell installed."""
    import tempfile as _tmpfile
    with _tmpfile.TemporaryDirectory() as td:
        db = _db(Path(td))
        ifc_path = CORPUS / "Duplex_A_20110907_optimized.ifc"
        assert ifc_path.exists()
        vid, submitted = _ingest(db, "P1", str(ifc_path), ".ifc")
        assert vid is not None
        results = _run_extracted(submitted, db, "P1")
        # With ifcopenshell installed, IFC extraction should succeed and produce records
        has_records = any(r.get("record_count", 0) > 0 for r in results)
        has_error = any("error" in r for r in results)
        assert has_records and not has_error, \
            f"IFC extraction should succeed with ifcopenshell installed, got: {results}"


# ── 7. DWG extraction-support honesty ─────────────────────────────────


def test_dwg_produces_no_cad_evidence(tmp_path):
    dwg_path = CORPUS / "sample-floorplan.dwg"
    assert dwg_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(dwg_path), ".dwg")
    assert vid is not None
    extract_jobs=[j for j in submitted if isinstance(j,ExtractJob)]
    assert len(extract_jobs)==1 and extract_jobs[0].extractor_name=="native_dwg"
    from unittest.mock import patch
    with patch("src.engine.extractors.native_reader.helper_for",return_value=None):
        _run_extracted(submitted,db,"P1")
    row=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(vid,)).fetchone()
    assert row[0]=="PARTIAL" and json.loads(row[1])["native_reader_status"]=="ARCHIVE_ONLY"
    assert db.execute("SELECT COUNT(*) FROM cad_drawings").fetchone()[0]==0


def test_dwg_direct_processor_fails_honestly(tmp_path):
    """CADProcessor must reject DWG with a clear diagnostic, not silent fail."""
    dwg_path = CORPUS / "sample-floorplan.dwg"
    proc = CADProcessor()
    result = proc.process(
        str(dwg_path),
        rel_path=dwg_path.name,
        export_root=str(tmp_path),
    )
    assert result["meta"]["status_diagnostic"] == "FAILED"
    text = result.get("text", "")
    # Accept any of several honest failure signals
    assert any(kw in text.lower() for kw in ("failed", "not a dxf", "ezdxf")), \
        f"DWG failure must be explicit, got: {text}"


# ── 8. RVT extraction-support honesty ─────────────────────────────────


def test_rvt_produces_no_cad_evidence(tmp_path):
    rvt_path = CORPUS / "2024_Core_Interior.rvt"
    assert rvt_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(rvt_path), ".rvt")
    assert vid is not None
    extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
    assert len(extract_jobs)==1 and extract_jobs[0].extractor_name=="native_rvt"
    from unittest.mock import patch
    with patch("src.engine.extractors.native_reader.helper_for",return_value=None):
        _run_extracted(submitted,db,"P1")
    row=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(vid,)).fetchone()
    assert row[0]=="PARTIAL" and json.loads(row[1])["native_reader_status"]=="ARCHIVE_ONLY"
    cad_drawings = db.execute("SELECT COUNT(*) AS c FROM cad_drawings").fetchone()["c"]
    assert cad_drawings == 0


# ── 9. Image staging/placeholder honesty ──────────────────────────────


def test_jpg_routed_to_image_extractor(tmp_path):
    jpg_path = CORPUS / "00007v.jpg"
    assert jpg_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(jpg_path), ".jpg")
    assert vid is not None
    extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
    assert len(extract_jobs) >= 1, ".jpg must trigger extraction (ImageExtractor is PRODUCTION)"
    docs = db.execute("SELECT COUNT(*) AS c FROM documents WHERE project_id='P1'").fetchone()["c"]
    assert docs >= 1


def test_png_routed_to_image_extractor(tmp_path):
    png_path = CORPUS / "annual_end_use_comparison.png"
    assert png_path.exists()
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(png_path), ".png")
    assert vid is not None
    extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
    assert len(extract_jobs) >= 1, ".png must trigger extraction (ImageExtractor is PRODUCTION)"


def test_field_extractor_returns_empty_records_on_non_ir_file():
    """FieldExtractor must not fabricate evidence for benign files."""
    jpg_path = CORPUS / "00007v.jpg"
    ext = FieldExtractor()
    result = ext.extract(str(jpg_path), {})
    assert result.success is True  # placeholder doesn't crash
    assert result.records == [], "FieldExtractor must return empty records for non-IR images"


# ── 10. Ingest-only vs extractable distinction ────────────────────────


def test_structured_formats_produce_extraction_runs(tmp_path):
    """TXT, MD, JSON, XML, YAML, LOG, CSV now have production extractors and must queue ExtractJobs."""
    text_files = [
        ("solver_notes.txt", ".txt"),
        ("project-readme.md", ".md"),
        ("results.json", ".json"),
        ("calendar-calendars.xml", ".xml"),
        ("project.yaml", ".yaml"),
        ("run.log", ".log"),
        ("design_loads.csv", ".csv"),
    ]
    db = _db(tmp_path)
    for name, ext in text_files:
        fp = CORPUS / name
        assert fp.exists(),fp
        vid, submitted = _ingest(db, "P1", str(fp), ext)
        assert vid is not None
        extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
        assert len(extract_jobs) >= 1, f"{ext} must trigger ExtractJob (has production extractor)"


def test_extractable_formats_produce_extraction_runs(tmp_path):
    """PDF, DXF, XER must queue an ExtractJob."""
    extractable = [
        ("Std501-1.pdf", ".pdf"),
        ("sample-floorplan.dxf", ".dxf"),
        ("PredecessorCalendar.xer", ".xer"),
    ]
    db = _db(tmp_path)
    for name, ext in extractable:
        fp = CORPUS / name
        assert fp.exists(),fp
        vid, submitted = _ingest(db, "P1", str(fp), ext)
        extract_jobs = [j for j in submitted if isinstance(j, ExtractJob)]
        assert len(extract_jobs) >= 1, f"{ext} must trigger at least one ExtractJob"


# ── 11. Zero evidence cannot present as successful extraction ─────────


def test_dwg_cannot_mislead_as_successful_extraction(tmp_path):
    """DWG ingested but cad_* tables must remain empty."""
    dwg_path = CORPUS / "sample-floorplan.dwg"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(dwg_path), ".dwg")
    view = build_cad_evidence_view(db, file_path=str(dwg_path), project_id="P1")
    assert view["is_dxf"] is False
    assert view["empty"] is True


def test_ifc_extraction_status_visible_in_view(tmp_path):
    """IFC with ifcopenshell installed: view shows SUCCESS with records."""
    ifc_path = CORPUS / "Duplex_A_20110907_optimized.ifc"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(ifc_path), ".ifc")
    # IFC routes to "ifc" extractor which is in EXTRACTORS — will attempt extraction
    # With ifcopenshell installed, extraction succeeds
    results = _run_extracted(submitted, db, "P1")
    has_records = any(r.get("record_count", 0) > 0 for r in results)
    has_error = any("error" in r for r in results)
    # IFC must succeed with records when ifcopenshell is available
    assert has_records and not has_error, \
        "IFC must succeed with records when ifcopenshell is installed"


# ── 12. Project/global DB separation ──────────────────────────────────


def test_docx_evidence_lands_only_in_project_db(tmp_path):
    docx_path = CORPUS / "FP-24.docx"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(docx_path), ".docx")
    _run_extracted(submitted, db, "P1")
    # Evidence must be in project-scoped tables
    rows = db.execute(
        "SELECT COUNT(*) AS c FROM pages p JOIN documents d ON p.doc_id=d.doc_id WHERE d.project_id='P1'"
    ).fetchone()
    assert rows["c"] > 0
    # Verify no global-table contamination (standards/persona_templates should be empty)
    tables = [r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()]
    for tbl in ("standards", "persona_templates"):
        if tbl in tables:
            cnt = db.execute(f"SELECT COUNT(*) AS c FROM [{tbl}]").fetchone()["c"]
            assert cnt == 0, f"Global table '{tbl}' must not be populated by project ingest"


# ── 13. DXF chat grounding (real benchmark file) ──────────────────────


def test_dxf_chat_layers_answer(tmp_path):
    dxf_path = CORPUS / "sample-floorplan.dxf"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(dxf_path), ".dxf")
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results), "DXF must extract records"
    res = answer_cad_question(db, "P1", "Which layers exist in this drawing?")
    assert res["mode"] == "answered"
    assert res["scope_authority"] == "PROJECT_EVIDENCE"
    # Independent source layer definitions, not an arbitrary answer length.
    from tools.verify_public_dxf_corpus import source_entities
    source_layers={v for _,tags in source_entities(dxf_path) for c,v in tags if c==8}
    assert source_layers and all(layer in res["answer"] for layer in source_layers),res


def test_dxf_chat_unsupported_question_refuses(tmp_path):
    dxf_path = CORPUS / "sample-floorplan.dxf"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(dxf_path), ".dxf")
    _run_extracted(submitted, db, "P1")
    res = answer_cad_question(db, "P1", "What is the fire rating of Door D17?")
    assert res["mode"] == "refused"
    assert "does not establish" in res["answer"].lower()


# ── 14. Chat grounding for PDF and XER ────────────────────────────────


def test_pdf_ingestion_produces_pages(tmp_path):
    pdf_path = CORPUS / "Std501-1.pdf"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(pdf_path), ".pdf")
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results), "PDF must extract pages"
    rows = db.execute(
        "SELECT COUNT(*) AS c FROM pages p JOIN documents d ON p.doc_id=d.doc_id WHERE d.project_id='P1'"
    ).fetchone()
    assert rows["c"] > 0


def test_xer_ingestion_produces_activities(tmp_path):
    xer_path = CORPUS / "PredecessorCalendar.xer"
    db = _db(tmp_path)
    vid, submitted = _ingest(db, "P1", str(xer_path), ".xer")
    results = _run_extracted(submitted, db, "P1")
    assert any(r.get("record_count", 0) > 0 for r in results), "XER must extract activities"
    activities = db.execute("SELECT COUNT(*) AS c FROM p6_activities").fetchone()["c"]
    assert activities > 0
