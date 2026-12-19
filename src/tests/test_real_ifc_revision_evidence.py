"""Real local IFC worker: immutable source, two revisions and version-bound retrieval."""
import hashlib
import json
import os
import re
import shutil
import pytest
from pathlib import Path
from unittest.mock import patch

import ifcopenshell
import ifcopenshell.guid
from src.application.jobs.ingest_file_job import IngestFileJob
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager, until, completed
from src.tools.bim_query_tool import BIMQueryTool


def test_real_ifc_two_revisions_preserve_source_records_and_retrieval(tmp_path):
    path=tmp_path/"model.ifc"
    model=ifcopenshell.file(schema="IFC4")
    guid=ifcopenshell.guid.new
    length=model.create_entity("IfcSIUnit",UnitType="LENGTHUNIT",Prefix="MILLI",Name="METRE")
    units=model.create_entity("IfcUnitAssignment",Units=[length])
    project=model.create_entity("IfcProject",GlobalId=guid(),Name="Synthetic Project",UnitsInContext=units)
    site=model.create_entity("IfcSite",GlobalId=guid(),Name="Site")
    building=model.create_entity("IfcBuilding",GlobalId=guid(),Name="Building")
    level=model.create_entity("IfcBuildingStorey",GlobalId=guid(),Name="Level 1")
    for parent,child in ((project,site),(site,building),(building,level)):
        model.create_entity("IfcRelAggregates",GlobalId=guid(),RelatingObject=parent,RelatedObjects=[child])
    wall=model.create_entity("IfcWall",GlobalId=guid(),Name="Wall A")
    other=model.create_entity("IfcWall",GlobalId=guid(),Name="Wall without property set")
    model.create_entity("IfcRelContainedInSpatialStructure",GlobalId=guid(),RelatingStructure=level,RelatedElements=[wall,other])
    rating=model.create_entity("IfcPropertySingleValue",Name="FireRating",NominalValue=model.create_entity("IfcLabel","2HR"))
    pset=model.create_entity("IfcPropertySet",GlobalId=guid(),Name="Pset_WallCommon",HasProperties=[rating])
    model.create_entity("IfcRelDefinesByProperties",GlobalId=guid(),RelatedObjects=[wall],RelatingPropertyDefinition=pset)
    model.write(str(path))
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    manager=create_manager(db)
    def done(n):
        return completed(db,0) if db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0]==n else None
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            manager.submit(IngestFileJob("ifc-first","offline",str(path)))
            until(lambda: done(1),timeout=90)
            rating.NominalValue=model.create_entity("IfcLabel","3HR")
            wall.Name="Wall revised"
            model.write(str(path))
            new=hashlib.sha256(path.read_bytes()).hexdigest()
            assert new!=old
            manager.submit(IngestFileJob("ifc-revised","offline",str(path)))
            until(lambda: done(2),timeout=90)
            manager.stop()
        for digest,expected in ((old,"2HR"),(new,"3HR")):
            rows=db.query_ifc_evidence(digest,element_type="IfcWall",level="Level 1")
            assert len(rows)==2,rows
            record=next(r for r in rows if r["element_id"]==wall.GlobalId)
            assert json.loads(record["raw_properties_json"])["Pset_WallCommon"]["properties"]["FireRating"]==expected
            assert any(r["element_id"]==other.GlobalId for r in rows)
            meta=db.execute("SELECT raw_metadata_json FROM ifc_projects WHERE file_version_id=?",(digest,)).fetchone()
            assert "MILLI" in meta[0] and "RAW_SOURCE_NOT_VALIDATED" in meta[0]
            archive=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()[0]
            assert hashlib.sha256((Path(db.root_dir)/archive).read_bytes()).hexdigest()==digest
        assert db.query_ifc_evidence(element_type="IfcWall",count_only=True)[0]["file_version_id"]==new
        assert db.query_ifc_evidence("unknown",element_type="IfcWall")==[]
        result=BIMQueryTool(db).execute(element_type="IfcWall",count_only=True)
        assert new in result and old not in result and "2 |" in result,result
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
        print("Real IFC revisions: same GUID retained in both snapshots, unit metadata and unqualified properties, archived bytes, current-only retrieval including wall without PSet")
    finally:
        manager.stop()
        db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_PUBLIC_IFC"),reason="Pinned public buildingSMART community sample required")
def test_duplex_public_source_matches_independent_step_guids(tmp_path):
    """BSI (2020), Duplex Apartment Test Files, buildingSMART International (CC BY 4.0)."""
    upstream=Path(os.environ["SERAPEUM_PUBLIC_IFC"])
    path=tmp_path/"Duplex_A_20110907.ifc"
    shutil.copyfile(upstream,path)
    original=path.read_bytes()
    expected="b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed"
    assert len(original)==2380763 and hashlib.sha256(original).hexdigest()==expected
    assert b"FILE_SCHEMA(('IFC2X3'))" in original
    # Independent oracle from exact STEP lines: type and GUID only, not
    # IfcOpenShell geometry or the application's derived database.
    pairs=re.findall(rb"(?im)^\s*#\d+\s*=\s*(IFCDOOR|IFCWINDOW|IFCWALLSTANDARDCASE)\s*\(\s*\x27([^\x27]+)\x27",original)
    gold={part.decode().casefold():{guid.decode() for typ,guid in pairs if typ.upper()==part}
          for part in (b"IFCDOOR",b"IFCWINDOW",b"IFCWALLSTANDARDCASE")}
    assert {typ:len(guids) for typ,guids in gold.items()} == {
        "ifcdoor": 14, "ifcwindow": 24, "ifcwallstandardcase": 56,
    }
    identities = {row: (typ.decode().casefold(), guid.decode())
                  for row, typ, guid in re.findall(
                      rb"(?im)^[ \t]*#(\d+)\s*=\s*(IFCDOOR|IFCWINDOW|IFCWALLSTANDARDCASE)\s*\(\s*\x27([^\x27]+)\x27",
                      original)}
    levels = {row: guid.decode() for row, guid in re.findall(
        rb"(?im)^[ \t]*#(\d+)\s*=\s*IFCBUILDINGSTOREY\s*\(\s*\x27([^\x27]+)\x27", original)}
    assert len(set(levels.values())) >= 2, levels
    containment = {}
    for children, parent in re.findall(
        rb"(?ims)^[ \t]*#\d+\s*=\s*IFCRELCONTAINEDINSPATIALSTRUCTURE\s*\([^;]*,\s*\(([\s#0-9,]+)\)\s*,\s*#(\d+)\s*\)\s*;",
        original,
    ):
        if parent not in levels:
            continue
        for child in re.findall(rb"#(\d+)", children):
            if child in identities:
                assert child not in containment, (child, parent)
                containment[child] = levels[parent]
    assert set(containment.values()) == set(levels.values()), containment
    assert {identities[row][0] for row in containment} == set(gold), containment
    expected_by_guid = {identities[row][1]: level for row, level in containment.items()}
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Public Duplex sample",root=str(tmp_path))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Offline app intake must not connect")):
            manager.start()
            manager.submit(IngestFileJob("public-ifc","offline",str(path)))
            until(lambda: completed(db,0) if db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0]==1 else None,timeout=100)
            manager.stop()
        for typ,guids in gold.items():
            stored=db.execute("""SELECT element_id FROM ifc_elements WHERE file_version_id=? AND lower(entity_type)=?""",(expected,typ)).fetchall()
            assert {row[0] for row in stored}==guids and len(stored)==len(guids),(typ,len(stored),len(guids))
        for typ in ("IfcDoor","IfcWindow"):
            report=BIMQueryTool(db).execute(element_type=typ,count_only=True,file_version_id=expected)
            assert f"{len(gold[typ.casefold()])} |" in report and expected in report and "not a verified takeoff" in report,report
        record=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(expected,)).fetchone()
        assert record and (Path(db.root_dir)/record[0]).read_bytes()==original and path.read_bytes()==original
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
        # Reopen the persisted project DB, without resubmitting any import jobs.
        db.close_all_connections()
        db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
        rows=db.execute("""SELECT element_id, spatial_container_id FROM ifc_elements
                           WHERE file_version_id=?""",(expected,)).fetchall()
        actual={row[0]:row[1] for row in rows if row[0] in expected_by_guid}
        assert actual==expected_by_guid, {
            guid:(level,actual.get(guid)) for guid,level in expected_by_guid.items()
            if actual.get(guid)!=level
        }
        assert db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0]==1
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("Public Duplex reopen:",len(actual),"source-bound elements in",
              len(set(actual.values())),"explicit IFC storeys; no reimport",flush=True)
        print("Public Duplex independent STEP identity test:",{typ:len(guids) for typ,guids in gold.items()},
              "exact source SHA256",expected,"qualification=identity/count only",flush=True)
    finally:
        manager.stop()
        db.close_all_connections()
