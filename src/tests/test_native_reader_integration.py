"""Native optional readers through actual persistent intake; no certified quantities."""
import json
import os
from pathlib import Path
from unittest.mock import patch
import subprocess
import pytest

from src.engine.extractors.native_reader import NativeDwgExtractor, NativeRvtExtractor
from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.file_inspector_presentation import build_native_reader_payload
from src.application.services.project_backup import create_backup, restore_backup
from src.tests.test_model_independent_sync import until,create_manager,completed
from src.application.jobs.ingest_file_job import IngestFileJob

def status(db,path):
    row=db.execute("SELECT fv.file_version_id,fv.sha256,fv.archive_relpath,er.status,er.diagnostics_json FROM file_versions fv JOIN extraction_runs er ON er.file_version_id=fv.file_version_id WHERE fv.source_path=? ORDER BY er.rowid DESC LIMIT 1",(str(path),)).fetchone()
    return row,json.loads(row["diagnostics_json"])

def test_native_reader_absent_and_budget_hold(tmp_path):
    src=tmp_path/"unavailable.dwg"
    src.write_bytes(b"AC1032 fake native source")
    with patch("src.engine.extractors.native_reader.helper_for",return_value=None):
        db=run_ingest(tmp_path,[src])
    try:
        row,info=status(db,src)
        assert row["status"]=="PARTIAL" and info["native_reader_pending"]
        assert info["native_reader_status"]=="ARCHIVE_ONLY"
        assert sha256_file(Path(db.root_dir)/row["archive_relpath"])==row["sha256"]
        assert not db.execute("SELECT 1 FROM native_reader_records").fetchone()
        assert "ARCHIVE_ONLY" in build_native_reader_payload(db,row["file_version_id"])["consolidated_review"]
    finally:
        db.close_all_connections()
    with patch("src.engine.extractors.native_reader.MAX_SOURCE_BYTES",4):
        result=NativeDwgExtractor().extract(str(src))
        assert result.metadata["native_reader_status"]=="ARCHIVE_ONLY"
        assert "budget" in result.metadata["coverage_holds"][0]

def test_native_reader_timeout_malformed_hold(tmp_path):
    src=tmp_path/"unavailable.rvt"
    src.write_text("fake")
    helper=tmp_path/"test.exe"
    helper.write_bytes(b"fixture")
    for error in (subprocess.TimeoutExpired("test",120),subprocess.CalledProcessError(2,"test")):
        with patch("src.engine.extractors.native_reader.helper_for",return_value=helper),patch("subprocess.run",side_effect=error):
            result=NativeRvtExtractor().extract(str(src))
            assert result.metadata["native_reader_status"]=="ARCHIVE_ONLY" and not result.records

@pytest.mark.parametrize("kind,extractor,isolated_function",[
    ("dwg",NativeDwgExtractor,"_dwg_isolation_required"),
    ("rvt",NativeRvtExtractor,"_rvt_isolation_required"),
])
def test_windows_dwg_isolation_failure_is_archive_only_without_unrestricted_fallback(tmp_path,kind,extractor,isolated_function):
    source=tmp_path/("source."+kind)
    helper=tmp_path/"reader.exe"
    source.write_bytes(b"DWG source")
    helper.write_bytes(b"trusted helper")
    before=sha256_file(source)
    with patch("src.engine.extractors.native_reader.helper_for",return_value=helper), \
         patch("src.engine.extractors.native_reader."+isolated_function,return_value=True), \
         patch("src.infra.services.windows_dwg_isolation.run_"+kind,side_effect=RuntimeError("isolation unavailable")) as isolated, \
         patch("subprocess.run") as unrestricted:
        result=extractor().extract(str(source))
        assert isolated.call_count==1
        unrestricted.assert_not_called()
    assert result.metadata["native_reader_status"]=="ARCHIVE_ONLY"
    assert result.metadata["native_reader_pending"]
    assert "no unrestricted fallback" in result.metadata["coverage_holds"][0]
    assert not result.records and sha256_file(source)==before


@pytest.mark.skipif(not os.environ.get("SERAPEUM_NATIVE_FIXTURES"),reason="Optional real native reader fixtures")
def test_real_native_worker_derivative_preserves_original_and_recovery(tmp_path):
    import shutil
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"/"reader_qualification"))
    from probe import dxf_fingerprint
    fixtures=Path(os.environ["SERAPEUM_NATIVE_FIXTURES"])
    kind=os.environ["SERAPEUM_NATIVE_KIND"]
    project=tmp_path/"project"
    project.mkdir()
    parent=tmp_path/"backup"
    parent.mkdir()
    if kind=="dwg":
        src=project/"drawing.dwg"
        shutil.copy2(fixtures/"sample-bracket.dwg",src)
    else:
        src=project/"model.rvt"
        shutil.copy2(fixtures/"2024_Core_Interior.rvt",src)
    original_sha=sha256_file(src)
    db=run_ingest(project,[src])
    try:
        row,info=status(db,src)
        assert row["status"]=="PARTIAL" and info["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY",info
        assert row["sha256"]==original_sha==sha256_file(src)
        derived=Path(db.root_dir)/info["derivative_archive_relpath"]
        assert sha256_file(derived)==info["derivative_sha256"]!=original_sha
        assert info["quantity_status"]=="NO_CERTIFIED_TAKEOFF"
        count=db.execute("SELECT COUNT(*) FROM native_reader_records").fetchone()[0]
        assert count==info["raw_record_count"] and count>0
        assert not db.execute("SELECT 1 FROM cad_entities").fetchone()
        assert not db.execute("SELECT 1 FROM ifc_elements").fetchone()
        assert not db.execute("SELECT 1 FROM facts").fetchone()
        if kind=="dwg":
            assert info["reader_diagnostics"]["process_isolation"]==("WINDOWS_APPCONTAINER" if os.name=="nt" else "MINIMAL_ENVIRONMENT_ONLY")
            import ezdxf
            expected=dxf_fingerprint(ezdxf.readfile(fixtures/"sample-bracket.dxf"))
            actual=dxf_fingerprint(ezdxf.readfile(derived))
            assert actual==expected
        else:
            import ifcopenshell
            model=ifcopenshell.file.from_string(derived.read_text(encoding='utf-8'))
            ref=ifcopenshell.open(str(fixtures/"reference.ifc"))
            for cat in ("IfcBuildingStorey","IfcWall","IfcSlab","IfcDoor","IfcWindow","IfcColumn","IfcSpace","IfcUnitAssignment"):
                assert len(model.by_type(cat,include_subtypes=False))==len(ref.by_type(cat,include_subtypes=False)),cat
            assert db.execute("SELECT 1 FROM native_reader_records WHERE native_or_derivative_id<>'' LIMIT 1").fetchone()
            assert "material" in " ".join(info["coverage_holds"]).lower()
        version=row["file_version_id"]
        view=build_native_reader_payload(db,version)
        assert "review only" in view["consolidated_review"] and original_sha in view["consolidated_review"]
        assert info["derivative_sha256"] in view["consolidated_review"]
        # Same-path revision retains both version records apart.
        if kind=="dwg":
            shutil.copy2(fixtures/"sample-floorplan.dwg",src)
            manager=create_manager(db)
            with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(project/"global.sqlite3")):
                try:
                    manager.start()
                    manager.submit(IngestFileJob("native-revision","offline",str(src)))
                    until(lambda:completed(db,0) if db.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0]==2 else None,240)
                finally:
                    manager.stop()
            newer,new_info=status(db,src)
            assert newer["file_version_id"]!=version and new_info["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY",new_info
            assert original_sha in build_native_reader_payload(db,version)["consolidated_review"]
            actual2=dxf_fingerprint(ezdxf.readfile(Path(db.root_dir)/new_info["derivative_archive_relpath"]))
            assert actual2==dxf_fingerprint(ezdxf.readfile(fixtures/"sample-floorplan.dxf"))
        job_count=db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
        db_path=db.db_path
        db.close_all_connections()
        backup=create_backup(project,db_path,parent)
        def displace():
            try:
                project.rename(tmp_path/"displaced")
                return True
            except PermissionError:
                return False
        until(displace,20)
        restore_backup(backup,project)
        restored=DatabaseManager(str(project/".serapeum"),project_id="offline")
        try:
            assert build_native_reader_payload(restored,version)==view
            assert restored.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==job_count
            assert sha256_file(Path(restored.root_dir)/info["derivative_archive_relpath"])==info["derivative_sha256"]
            print("NATIVE_READER_APPLICATION_EVIDENCE",kind,"records",count,"jobs",job_count,"original preserved, derivative verified, no certified facts, backup restored")
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_NATIVE_FIXTURES"),reason="Optional independent authoring examples")
def test_independent_autocad_properties_and_revit_variants(tmp_path):
    import shutil,math,re
    fixtures=Path(os.environ["SERAPEUM_NATIVE_FIXTURES"])
    kind=os.environ["SERAPEUM_NATIVE_KIND"]
    project=tmp_path/"project"
    project.mkdir()
    names=("Line.dwg","Arc.dwg","Text.dwg") if kind=="dwg" else ("Column_Sqaure.rfa","I_Single-Flush.rfa","Revit_IFC5_Einhoven.rvt")
    sources=[project/name for name in names]
    for path in sources:
        shutil.copy2(fixtures/path.name,path)
    db=run_ingest(project,sources)
    try:
        for path in sources:
            row,info=status(db,path)
            assert row["sha256"]==sha256_file(path)==sha256_file(fixtures/path.name)
            assert row["status"]=="PARTIAL" and info["quantity_status"]=="NO_CERTIFIED_TAKEOFF"
            if kind=="dwg":
                assert info["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY",info
                import ezdxf
                doc=ezdxf.readfile(Path(db.root_dir)/info["derivative_archive_relpath"])
                oracle=(fixtures/path.with_suffix(".txt").name).read_text(encoding="utf-8")
                assert "[ AutoCAD -" in oracle
                def coordinate(field):
                    m=re.search(r"; +"+re.escape(field)+r" = \(([^)]+)\)",oracle)
                    return tuple(float(x) for x in m.group(1).split())
                def number(field):
                    return float(re.search(r"; +"+re.escape(field)+r" = ([\d.+-]+)",oracle).group(1))
                if path.stem=="Line":
                    entities=list(doc.modelspace().query("LINE"))
                    assert len(entities)==1
                    ent=entities[0]
                    assert tuple(ent.dxf.start)==pytest.approx(coordinate("StartPoint"),abs=0.001)
                    assert tuple(ent.dxf.end)==pytest.approx(coordinate("EndPoint"),abs=0.001)
                elif path.stem=="Arc":
                    entities=list(doc.modelspace().query("ARC"))
                    assert len(entities)==1
                    ent=entities[0]
                    assert tuple(ent.dxf.center)==pytest.approx(coordinate("Center"),abs=0.001)
                    assert ent.dxf.radius==pytest.approx(number("Radius"),abs=0.001)
                    assert math.radians(ent.dxf.start_angle)==pytest.approx(number("StartAngle"),abs=0.001)
                    assert math.radians(ent.dxf.end_angle)==pytest.approx(number("EndAngle"),abs=0.001)
                else:
                    entities=list(doc.modelspace().query("MTEXT"))
                    assert len(entities)==1
                    expected=re.search(r'; +TextString = "([^"]+)"',oracle).group(1)
                    assert entities[0].plain_text()==expected
                    assert tuple(entities[0].dxf.insert)==pytest.approx(coordinate("InsertionPoint"),abs=0.001)
                print("AUTOCAD_INDEPENDENT_PROPERTIES_MATCH",path.name,"source",row["sha256"])
            else:
                assert info["native_reader_status"] in ("ARCHIVE_ONLY","DERIVATIVE_REVIEW_ONLY")
                assert info["coverage_holds"]
                print("REVIT_VARIANT_OBSERVED",path.name,info["native_reader_status"],info.get("raw_record_count",0),info["coverage_holds"])
        assert not db.execute("SELECT 1 FROM facts").fetchone()
        assert not db.execute("SELECT 1 FROM ifc_elements").fetchone()
        assert not db.execute("SELECT 1 FROM cad_entities").fetchone()
    finally:
        db.close_all_connections()


@pytest.mark.parametrize("version,accepted",[("0.29.0",True),("0.30.0",True),("0.31.0",True),("0.32.0",False)])
def test_rvt_release_admission_records_exact_version_without_quantity_authority(tmp_path,version,accepted):
    import ifcopenshell
    source=tmp_path/"source.rvt";source.write_bytes(b"source")
    helper=tmp_path/"reader";helper.write_bytes(b"approved test helper")
    def run(argv,**kwargs):
        ifcopenshell.file(schema="IFC4").write(argv[2])
        Path(argv[3]).write_text(json.dumps({"reader_version":version,"elements":[{"id":1,"class_name":"Wall"}]}))
    with patch("src.engine.extractors.native_reader.helper_for",return_value=helper), \
         patch("src.engine.extractors.native_reader._rvt_isolation_required",return_value=False), \
         patch("subprocess.run",side_effect=run):
        result=NativeRvtExtractor().extract(str(source),{"db_root":str(tmp_path),"run_id":"test"})
    if accepted:
        assert result.metadata["reader_revision"]==version
        assert result.metadata["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY"
        assert result.metadata["quantity_status"]=="NO_CERTIFIED_TAKEOFF"
        assert any("coordinate frame is unverified" in h for h in result.metadata["coverage_holds"])
    else:
        assert not result.records
        assert result.metadata["native_reader_status"]=="ARCHIVE_ONLY"
        assert "Unexpected native reader version" in result.metadata["coverage_holds"][0]


def test_dwg_derived_dxf_reuses_protected_reader_and_retains_exact_receipt(tmp_path,monkeypatch):
    import ezdxf
    source=tmp_path/"source.dwg";source.write_bytes(b"AC1032 controlled helper fixture")
    helper=tmp_path/"reader";helper.write_bytes(b"controlled helper executable fixture")
    def run(argv,**kwargs):
        d=ezdxf.new();d.header["$INSUNITS"]=4;d.modelspace().add_line((0,0),(10,0));d.saveas(argv[2])
    from src.engine.extractors import native_reader
    monkeypatch.setattr(native_reader,"helper_for",lambda _:helper)
    monkeypatch.setattr(native_reader,"_dwg_isolation_required",lambda _:False)
    with patch("subprocess.run",side_effect=run):
        result=NativeDwgExtractor().extract(str(source),{"db_root":str(tmp_path),"run_id":"test"})
    assert result.metadata["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY",result.metadata
    assert result.metadata["reader_diagnostics"]["modelspace_entity_counts"]=={"LINE":1}
    assert result.metadata["reader_diagnostics"]["derived_reader_boundary"]=="DEVELOPMENT_PROCESS_ONLY"
    assert any(r["data"]["record_type"]=="dxf_line" for r in result.records)
