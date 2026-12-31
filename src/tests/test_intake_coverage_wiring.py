"""Old Gold metric, exact source identity, mounted structural coverage; no fake accuracy."""
import csv
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from src.engine.extractors.base import ExtractionResult
from src.engine.extractors.coverage_metrics import intake_coverage,_provenance_quality_rate


class BenchmarkContractTest(unittest.TestCase):
    def test_shared_original_provenance_function_and_missing_original(self):
        runner=Path(__file__).resolve().parents[2]/"tools/run_gold_benchmark.py"
        spec=importlib.util.spec_from_file_location("gold",runner)
        gold=importlib.util.module_from_spec(spec);spec.loader.exec_module(gold)
        self.assertIs(gold._provenance_quality_rate,_provenance_quality_rate)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);manifest=root/"manifest.csv";corpus=root/"corpus";corpus.mkdir()
            content=b"ORIGINAL"
            with manifest.open("w",encoding="utf-16",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=["SHA256","Extension"]);writer.writeheader()
                writer.writerow({"SHA256":hashlib.sha256(content).hexdigest(),"Extension":".txt"})
            self.assertEqual(gold.verify_original_corpus(corpus,manifest)["status"],"BLOCKED_ORIGINAL_CORPUS")
            (corpus/"file.txt").write_bytes(b"OTHER")
            self.assertEqual(gold.verify_original_corpus(corpus,manifest)["matched_originals"],0)
            (corpus/"file.txt").write_bytes(content)
            self.assertEqual(gold.verify_original_corpus(corpus,manifest)["status"],"READY")
            (corpus/"extra.txt").write_bytes(content)
            self.assertEqual(gold.verify_original_corpus(corpus,manifest)["status"],"BLOCKED_ORIGINAL_CORPUS")

    def test_structural_count_is_not_extraction_accuracy(self):
        result=ExtractionResult(records=[
            {"type":"pdf_page","data":{"page_no":1},"provenance":{"page":1,"method":"native"}},
            {"type":"pdf_page","data":{"page_no":1},"provenance":{"page":1,"method":"native"}},
            {"type":"pdf_page","data":{"page_no":99},"provenance":{"page":99}}],
            metadata={"pdf_page_count":3})
        report=intake_coverage(result,".pdf")
        self.assertEqual(report["structure"],{"unit":"PDF_PAGES","observed":1,"expected":3})
        self.assertEqual(report["provenance_field_fraction"],0.6667)
        self.assertIsNone(report["semantic_accuracy"])
        self.assertIsNone(intake_coverage(result,".unsupported")["provenance_field_fraction"])


def test_actual_pdf_intake_records_structure_and_legacy_score(tmp_path):
    from reportlab.pdfgen import canvas
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.project_readiness import read_intake_readiness
    from src.application.services.trial_diagnostics import build_report
    f=tmp_path/"drawing.pdf"
    c=canvas.Canvas(str(f));c.drawString(20,50,"Comparable drawing 1");c.showPage()
    c.drawString(20,50,"Comparable drawing 2");c.showPage();c.save()
    db=run_ingest(tmp_path,[f],deferred_count=1)
    try:
        r=db.execute("SELECT diagnostics_json FROM extraction_runs").fetchone()
        meta=json.loads(r[0]);proof=meta["intake_coverage"]
        assert proof["structure"]=={"unit":"PDF_PAGES","observed":2,"expected":2}
        assert proof["semantic_accuracy"] is None
        digest=hashlib.sha256(f.read_bytes()).hexdigest()
        readiness=read_intake_readiness(db,"offline",{str(f):digest},enumerated=True)
        source=readiness.sources[0]
        assert source.observed_pages==source.total_pages==2
        assert source.record_count==proof["record_count"]
        report=build_report(db,"offline",readiness)
        assert report["intake"]["files"][0]["structure_expected"]==2
        assert "Comparable drawing" not in json.dumps(report)
    finally:db.close_all_connections()


def test_dxf_entity_cap_is_an_explicit_persisted_partial(tmp_path,monkeypatch):
    import ezdxf
    from src.engine.extractors.dxf_extractor import DXFExtractor
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.project_readiness import read_intake_readiness
    f=tmp_path/"drawing.dxf"
    doc=ezdxf.new();m=doc.modelspace()
    for i in range(3):m.add_line((i,0),(i,1))
    doc.saveas(str(f))
    monkeypatch.setattr(DXFExtractor,"ENTITY_CAP",1)
    # This test lowers an in-process constant to exercise persistence of the
    # cap; child process isolation does not inherit monkeypatches. Ordinary
    # mounted worker boundary checks remain separate and unmodified.
    import src.infra.services.document_reader_process as reader
    original=reader.should_use_worker
    monkeypatch.setattr(reader,"should_use_worker",lambda route,*a:False if route=="dxf" else original(route,*a))
    db=run_ingest(tmp_path,[f])
    try:
        state,raw=db.execute("SELECT status,diagnostics_json FROM extraction_runs").fetchone()
        meta=json.loads(raw);proof=meta["intake_coverage"]
        assert state=="PARTIAL" and meta["cap_reached"]
        assert proof["structure"]=={"unit":"DXF_LAYOUT_ENTITIES_VISITED","observed":1,"expected":3}
        assert proof["semantic_accuracy"] is None
        digest=hashlib.sha256(f.read_bytes()).hexdigest()
        readiness=read_intake_readiness(db,"offline",{str(f):digest},enumerated=True)
        assert readiness.sources[0].state=="partial"
        assert readiness.sources[0].structure_observed==1
    finally:db.close_all_connections()
