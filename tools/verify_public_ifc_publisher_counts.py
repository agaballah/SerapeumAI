"""Check pinned public WBDG IFC/IFCAnalyzer identity and dimension evidence.

Run with the acquired Duplex member files in one directory. No network calls,
no fixture substitution, no model, and no modification of historical Gold V1.
"""
import argparse
import hashlib
import json
import math
import re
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

def check(directory):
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
        actual = {}
        for record in result.records:
            if record["type"] == "ifc_element_metadata":
                d = record["data"]
                actual.setdefault(d["ElementId"], {})[d["PSetName"]] = d["Properties"]
        by_class = {}
        for c in sorted(set(expected.values())):
            keys = {k for k, v in expected.items() if v == c}
            by_class[c] = {"expected": len(keys), "recorded": len(keys & actual.keys())}
        direct, alternate, conflicts = 0, 0, []
        for guid, field, expected_value in dimensions:
            properties = actual.get(guid, {})
            # Current product retains type properties; they are not equivalent
            # to direct instance dimensions. Report the distinction.
            if any(field in p for p in properties.values()):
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
                        "direct_named_dimensions_present_in_psets": direct,
                        "type_dimensions_equal_to_native": alternate,
                        "type_dimension_differences": conflicts})
    return reports

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.directory), indent=2))
