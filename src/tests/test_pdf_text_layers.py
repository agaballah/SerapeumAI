"""Verify native and OCR extraction layers separately, without authority changes."""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from src.engine.extractors.pdf_extractor import _text_layer_evidence


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_text_layers_keep_exact_boundaries_even_with_literal_marker():
    native="عنوان\n--OCR--\nembedded native marker"
    ocr="١٢٥٠ proposal"
    combined=native+"\n--OCR--\n"+ocr
    evidence=_text_layer_evidence(combined,native,"hybrid_mixed")
    for key,want in (("native",native),("ocr",ocr)):
        layer=evidence[key]
        assert combined[layer["char_start"]:layer["char_end"]]==want
        assert layer["sha256_utf8"]==_sha(want)
    assert evidence["native"]["status"]=="RAW_NATIVE_TEXT"
    assert evidence["ocr"]["status"]=="OCR_REVIEW_ONLY"
    held=_text_layer_evidence(native,native,"ocr_unavailable")
    assert held["native"]["sha256_utf8"]==_sha(native)
    assert held["ocr"]["status"]=="OCR_REQUIRED_HELD" and held["ocr"]["char_start"] is None
    scan=_text_layer_evidence(ocr,"","pytesseract_ocr")
    assert scan["native"]["status"]=="NO_NATIVE_TEXT"
    assert scan["ocr"]["char_start"]==0 and scan["ocr"]["sha256_utf8"]==_sha(ocr)
    with pytest.raises(ValueError,match="boundary"):
        _text_layer_evidence(native+"wrong delimiter"+ocr,native,"hybrid_mixed")


def test_published_native_layer_survives_ocr_hold_and_restore(tmp_path):
    from pypdf import PdfReader
    from src.infra.adapters.pdfium_page_reader import iter_native_text_pages
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.services.project_backup import create_backup,restore_backup
    from src.infra.persistence.database_manager import DatabaseManager
    fixtures=[
        ("SERAPEUM_UFC_2014","dc55aaea4e68333949d71185aae7588a44f6f1a5e0d041187efe263661b8852c",31,2,1,"1 April 2014"),
        ("SERAPEUM_UFS_2025","73eead4b0c7e1da607daa891a1dc9260fcc5a4c86f0bdb827c7aed3359dee5c0",37,1,2,"Only UFC establish enforceable criteria."),
    ]
    if not all(os.environ.get(e) for e,*_ in fixtures):
        pytest.skip("Requires exact public official native PDF pair")
    pytest.importorskip("pypdfium2")
    root=tmp_path/"project";root.mkdir()
    files=[]
    for env,digest,count,held,anchor_page,anchor in fixtures:
        src=Path(os.environ[env])
        assert hashlib.sha256(src.read_bytes()).hexdigest()==digest
        dest=root/(env+".pdf");shutil.copyfile(src,dest);files.append(dest)
        independent=" ".join(PdfReader(src).pages[anchor_page-1].extract_text().split())
        assert anchor in independent,independent[:1000]
    # Deliberate negative for the visual layer; the native extraction itself
    # uses the real PDFium source reader and actual mounted worker.
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"),patch(
            "src.engine.extractors.pdf_extractor.UniversalPdfExtractor._extract_ocr",side_effect=RuntimeError("OCR deliberately unavailable")):
        db=run_ingest(root,files)
    def check(db):
        receipts=[]
        for path,(_,digest,count,held,anchor_page,anchor) in zip(files,fixtures):
            rows=db.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(digest,)).fetchall()
            assert len(rows)==count
            assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]=="PARTIAL"
            observed_holds=0
            original=list(iter_native_text_pages(path))
            for (i,content,meta),reference in zip(rows,original):
                receipt=json.loads(meta)["text_layer_evidence"]
                native=receipt["native"];ocr=receipt["ocr"]
                assert native["status"]=="RAW_NATIVE_TEXT"
                native_text=content[native["char_start"]:native["char_end"]]
                assert native_text==reference.replace("\r\n","\n").strip()
                assert native["sha256_utf8"]==_sha(native_text)
                if i==anchor_page:
                    assert anchor in " ".join(native_text.split())
                observed_holds+=ocr["status"]=="OCR_REQUIRED_HELD"
                assert ocr["char_start"] is None
                receipts.append((digest,i,native["sha256_utf8"],ocr["status"]))
            assert observed_holds==held
        return receipts
    try:
        before=check(db)
        backup=root.parent/"backup";backup.mkdir()
        db_path=db.db_path;db.close_all_connections()
        archive=create_backup(root,db_path,backup)
        root.rename(root.parent/"displaced");restore_backup(archive,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert check(restored)==before
            assert len(before)==68
            assert restored.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert not restored.execute("PRAGMA foreign_key_check").fetchall()
        finally:restored.close_all_connections()
    finally:db.close_all_connections()
