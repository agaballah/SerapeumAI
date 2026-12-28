import hashlib
import os
from pathlib import Path
import sqlite3
import pytest
from scripts.delivery_gui_source_contract import verify_written_scope,verify_schedule_source_candidates,verify_fixed_job_population,expected_fixed_jobs
from scripts.sanitize_distribution_evidence import eligible


def test_fixture_expected_population_and_private_raw_ifc_omission():
    assert expected_fixed_jobs(0,[],False)==32
    assert expected_fixed_jobs(3,[".mpp",".xml"],False)==48
    assert expected_fixed_jobs(0,[],True)==37
    from pathlib import PurePosixPath
    assert not eligible(PurePosixPath("installed-ifc-raw.json"),100)
    assert eligible(PurePosixPath("ifc-source-parity.json"),100)


@pytest.mark.skipif(not os.environ.get("SERAPEUM_ACTUAL_GUI_CONTRACTS"),reason="Exact existing mounted source fixtures required")
def test_existing_actual_current_source_contracts():
    base=Path(os.environ["SERAPEUM_ACTUAL_GUI_CONTRACTS"]).resolve()
    for name,backend in (("GUI-source-fixture","pymupdf"),("GUI-source-pdfium-fixture","pdfium")):
        p=base/name
        digest=hashlib.sha256((p/"Technical-Scope.pdf").read_bytes()).hexdigest()
        with sqlite3.connect(next(p.rglob("*.sqlite3")).as_uri()+"?mode=ro&immutable=1",uri=True) as c:
            verify_written_scope(c,digest,backend)
            if backend=="pdfium":
                assert verify_fixed_job_population(c,["fixture.txt","Technical-Scope.pdf","fixture.docx","fixture.pptx","fixture.xlsx","fixture.png","automatic.txt","automatic.txt"],interrupted=False)==31
                with pytest.raises(AssertionError):
                    verify_fixed_job_population(c,["fixture.txt"],interrupted=False)
    p=base/"gui-schedule-xml"
    digest=hashlib.sha256((p/"plan-source.xml").read_bytes()).hexdigest()
    with sqlite3.connect(next(p.rglob("*.sqlite3")).as_uri()+"?mode=ro&immutable=1",uri=True) as c:
        rows=c.execute("SELECT record_kind,source_uid,raw_json FROM mspdi_records WHERE file_version_id=? ORDER BY ordinal",(digest,)).fetchall()
        assert verify_schedule_source_candidates(c,digest,"MSPDI_SOURCE",rows)==27
        with pytest.raises(AssertionError):
            verify_schedule_source_candidates(c,digest,"MPP_DERIVATIVE",rows)
