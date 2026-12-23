"""Check pinned public WBDG IFC/IFCAnalyzer identity and dimension evidence.

Run with the acquired Duplex member files in one directory. No network calls,
no fixture substitution, no model, and no modification of historical Gold V1.
"""
import argparse
import hashlib
import json
import io
import urllib.request
import zipfile
import math
import re
import shutil
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook
from src.engine.extractors.ifc_extractor import IFCExtractor

PHYSICAL = {
    "IfcBeam", "IfcCovering", "IfcDoor", "IfcFooting", "IfcFurnishingElement",
    "IfcMember", "IfcOpeningElement", "IfcRailing", "IfcRoof", "IfcSlab",
    "IfcStair", "IfcStairFlight", "IfcWall", "IfcWallStandardCase", "IfcWindow",
    "IfcDistributionControlElement", "IfcEnergyConversionDevice", "IfcFlowController",
    "IfcFlowFitting", "IfcFlowMovingDevice", "IfcFlowSegment", "IfcFlowTerminal",
}

def fetch(directory):
    """Fetch only the eight pinned publisher members for this test."""
    registry = json.loads((ROOT / "benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())
    members = [r for r in registry["artifacts"]
               if r.get("archive_member") and r["file"].startswith("Duplex_")
               and r["file"].endswith((".ifc", "_ifc.xlsx"))]
    if len(members) != 8:
        raise ValueError("Expected eight pinned publisher model/report members")
    directory.mkdir(parents=True, exist_ok=True)
    for url in sorted({r["source_url"] for r in members}):
        if not url.startswith("https://legacy.wbdg.org/FFC/BIM/LCie/Apartment%20Model/"):
            raise ValueError("Unexpected publisher source")
        with urllib.request.urlopen(url, timeout=90) as response:
            archive = response.read(24 * 1024 * 1024 + 1)
        if len(archive) > 24 * 1024 * 1024:
            raise ValueError("Publisher archive exceeds test budget")
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            for row in members:
                if row["source_url"] != url:
                    continue
                member = row["archive_member"]
                if Path(member).name != member or z.getinfo(member).file_size != row["bytes"]:
                    raise ValueError("Publisher member identity/size changed")
                data = z.read(member)
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError("Publisher member digest changed: " + member)
                target = directory / member
                if target.exists() and target.read_bytes() != data:
                    raise ValueError("Refuse to overwrite mismatched file " + member)
                target.write_bytes(data)


def check(directory, persist=False, require_isolated=False):
    registry = json.loads((ROOT / "benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())
    pins = {r["file"]: r["sha256"] for r in registry["artifacts"]}
    reports = []
    for name in ("Duplex_A_20110907", "Duplex_A_20110907_optimized",
                 "Duplex_MEP_20110907", "Duplex_MEP_20110907_optimized"):
        path = directory / (name + ".ifc")
        oracle = directory / (name + "_ifc.xlsx")
        for f in (path, oracle):
            if hashlib.sha256(f.read_bytes()).hexdigest() != pins[f.name]:
                raise ValueError("Pinned corpus mismatch: " + f.name)
        wb = load_workbook(oracle, read_only=True, data_only=True)
        # Published report IDs are STEP IDs; extract first GlobalId of each
        # serialized IFC instance independently of the application/IfcOpenShell.
        ids = {int(num): (typ.upper(), guid) for num, typ, guid in re.findall(
            r"#(\d+)\s*=\s*(IFC\w+)\s*\(\s*'([0-9A-Za-z_$]{22})'",
            path.read_text(encoding="latin-1"), re.I)}
        expected, dimensions, unmapped = {}, [], []
        try:
            for s in wb.worksheets:
                if s.title not in PHYSICAL:
                    continue
                headings = next(s.iter_rows(min_row=3, max_row=3, values_only=True))
                for row in s.iter_rows(min_row=4, values_only=True):
                    if not isinstance(row[0], int):
                        continue
                    step = row[0]
                    if step not in ids or ids[step][0] != s.title.upper():
                        unmapped.append((s.title, step))
                        continue
                    guid = ids[step][1]
                    expected[guid] = s.title
                    if s.title in {"IfcDoor", "IfcWindow"}:
                        for field in ("OverallHeight", "OverallWidth"):
                            if field in headings and row[headings.index(field)] is not None:
                                dimensions.append((guid, field, row[headings.index(field)]))
        finally:
            wb.close()
        if not expected or unmapped:
            raise ValueError(f"Invalid or incomplete independent oracle: {path.name}")
        result = IFCExtractor().extract(str(path))
        if not result.success:
            raise ValueError(f"Extraction failed: {path.name}: {result.diagnostics}")
        if require_isolated:
            assert result.metadata.get("ifc_process_isolation")=="WINDOWS_APPCONTAINER",result.metadata
            # Full record parity with established source parser; independent
            # publisher identity/dimension checks below remain authoritative.
            ordinary=IFCExtractor()._extract_in_process(str(path))
            assert ordinary.success
            from collections import Counter
            def fingerprints(records):
                return Counter(json.dumps(item,ensure_ascii=False,sort_keys=True,default=str) for item in records)
            assert fingerprints(result.records)==fingerprints(ordinary.records),path.name
        actual, native = {}, {}
        for record in result.records:
            if record["type"] == "ifc_element_metadata":
                d = record["data"]
                actual.setdefault(d["ElementId"], {})[d["PSetName"]] = d["Properties"]
                if "NativeAttributes" in d:
                    value = (d["NativeAttributes"], d["NativeAttributeSource"])
                    assert native.setdefault(d["ElementId"], value) == value
        by_class = {}
        for c in sorted(set(expected.values())):
            keys = {k for k, v in expected.items() if v == c}
            by_class[c] = {"expected": len(keys), "recorded": len(keys & actual.keys())}
        direct, alternate, conflicts = 0, 0, []
        for guid, field, expected_value in dimensions:
            properties = actual.get(guid, {})
            # Current product retains type properties; they are not equivalent
            # to direct instance dimensions. Report the distinction.
            raw, source = native.get(guid, ({}, {}))
            instance = raw.get(field)
            if (isinstance(instance, (int, float)) and isinstance(expected_value, (int, float))
                    and math.isclose(instance, expected_value, rel_tol=0, abs_tol=1e-6)
                    and ids.get(source.get("step_id"), (None, None))[1] == guid
                    and source.get("unit_basis") == "IFC_PROJECT_LENGTH_UNIT"
                    and source.get("quantity_status") == "RAW_SOURCE_NOT_VALIDATED"):
                direct += 1
            candidate = properties.get("PSet_Revit_Type_Dimensions", {}).get(field.removeprefix("Overall"))
            if (isinstance(candidate, (int, float)) and isinstance(expected_value, (int, float))
                    and math.isclose(candidate, expected_value, rel_tol=0, abs_tol=1e-6)):
                alternate += 1
            else:
                conflicts.append({"GlobalId": guid, "field": field,
                                  "native": expected_value, "type_value": candidate})
        reports.append({"file": path.name, "oracle": oracle.name,
                        "expected_physical_ids": len(expected),
                        "recorded_physical_ids": len(expected.keys() & actual.keys()),
                        "by_class": by_class, "expected_native_dimensions": len(dimensions),
                        "raw_records":len(result.records),"process_isolation":result.metadata.get("ifc_process_isolation"),
                        "direct_native_dimensions_matching_publisher": direct,
                        "type_dimensions_equal_to_native": alternate,
                        "type_dimension_differences": conflicts})
        if persist and dimensions:
            reports[-1]["persisted_and_restored_dimensions"] = verify_persistence(
                path, dimensions, native, actual, require_isolated)
    return reports

def verify_persistence(path, dimensions, native, actual, require_isolated=False):
    """Use existing application intake and backup services, not direct DB inserts."""
    from src.application.services.project_backup import create_backup, restore_backup
    from src.infra.persistence.database_manager import DatabaseManager
    from src.tests.test_engineering_document_workflow import run_ingest

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="serapeum-public-ifc-") as temp:
        base = Path(temp).resolve(strict=True)  # Windows temp paths may use a short-name alias.
        root = base / "project"
        root.mkdir()
        source = root / path.name
        shutil.copyfile(path, source)
        db = run_ingest(root, [source])
        def check_db(db):
            rows = db.execute("SELECT element_id, raw_properties_json FROM ifc_elements WHERE file_version_id=?", (digest,)).fetchall()
            by_guid = {row[0]: json.loads(row[1]) for row in rows}
            for guid, field, expected_value in dimensions:
                psets = by_guid[guid]
                assert psets
                for name, entry in psets.items():
                    assert entry["properties"] == actual[guid][name]
                    assert entry["native_attributes"] == native[guid][0]
                    assert entry["native_attribute_source"] == native[guid][1]
                    assert math.isclose(entry["native_attributes"][field], expected_value, rel_tol=0, abs_tol=1e-6)
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0] == 1
            if require_isolated:
                receipt=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0])
                assert receipt["ifc_process_isolation"]=="WINDOWS_APPCONTAINER",receipt
            archived = db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?", (digest,)).fetchone()[0]
            assert hashlib.sha256((Path(db.root_dir)/archived).read_bytes()).hexdigest() == digest
        try:
            check_db(db)
            backups = base / "backups"
            backups.mkdir()
            saved = create_backup(root, db.db_path, backups)
        finally:
            db.close_all_connections()
        root.rename(base / "displaced")
        restore_backup(saved, root)
        recovered = DatabaseManager(str(root/".serapeum"), project_id="offline")
        try:
            check_db(recovered)
        finally:
            recovered.close_all_connections()
    return len(dimensions)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Acquire the pinned public archive members into the specified test directory")
    parser.add_argument("--require-native", action="store_true", help="Fail if any independently expected native identity/dimension is missing")
    parser.add_argument("--persist", action="store_true", help="Run real application intake and independent backup restore for dimensional cases")
    parser.add_argument("--isolated-runtime-root",type=Path,help="Route source CI via actual private Windows reader, not in-process parsing")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.directory)
    if args.isolated_runtime_root:
        import os
        from unittest.mock import patch
        if os.name!="nt":
            raise RuntimeError("Windows AppContainer qualification requires Windows")
        root=args.isolated_runtime_root.resolve()
        def through_isolated(self,file_path,context=None):
            return self._extract_isolated(file_path,root)
        with patch.object(IFCExtractor,"extract",through_isolated):
            reports=check(args.directory,persist=args.persist,require_isolated=True)
    else:
        reports=check(args.directory,persist=args.persist)
    print(json.dumps(reports, indent=2))
    if args.require_native and any(
        r["expected_physical_ids"] != r["recorded_physical_ids"]
        or r["expected_native_dimensions"] != r["direct_native_dimensions_matching_publisher"]
        or (args.persist and r["expected_native_dimensions"] != r.get("persisted_and_restored_dimensions", 0))
        for r in reports
    ):
        raise SystemExit(1)
