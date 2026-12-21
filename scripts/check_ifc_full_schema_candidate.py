"""Exercise an isolated Windows IFC staging runtime, not the application."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import zipfile

ZIP_SHA256 = "a44d55818d1cb1234815a03454a7d94e71e6b49cae161f4b4f77391dea597e88"
SOURCE_BLOB = "34d7a34c07d5d422c044536d01c0fef90c49968f"
SCHEMAS = "IFC2X3 IFC4 IFC4X1 IFC4X2 IFC4X3_TC1 IFC4X3_ADD1 IFC4X3 IFC4X3_ADD2".split()
STEP = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('probe.ifc','2026-12-21T00:00:00',('Test'),('Test'),'Fixture','Fixture','');
FILE_SCHEMA(('{schema}'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((1.,2.,3.));
ENDSEC;
END-ISO-10303-21;
"""


def main(archive, source, receipt):
    if sys.platform != "win32":
        raise SystemExit("This receipt requires Windows")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != ZIP_SHA256:
        raise SystemExit("Candidate archive SHA-256 mismatch")
    sample = source.read_bytes()
    blob = hashlib.sha1(f"blob {len(sample)}\0".encode("ascii") + sample).hexdigest()
    if blob != SOURCE_BLOB:
        raise SystemExit("Publisher source Git blob mismatch")
    result = {
        "archive_sha256": digest,
        "publisher_source_sha256": hashlib.sha256(sample).hexdigest(),
        "publisher_source_git_blob": blob,
        "python": sys.version.split()[0],
        "schemas": {},
        "scope": "Windows staging parser only; no application or distribution acceptance",
    }
    receipt.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            root = Path(temp)
            with zipfile.ZipFile(archive) as z:
                z.extractall(root)
            sys.path.insert(0, str(root))
            import ifcopenshell

            if not Path(ifcopenshell.__file__).resolve().is_relative_to(root.resolve()):
                raise RuntimeError("Invoked an unexpected IfcOpenShell installation")
            for schema in SCHEMAS:
                path = root / f"{schema}.ifc"
                path.write_text(STEP.format(schema=schema), encoding="ascii")
                doc = ifcopenshell.open(path)
                point = doc.by_id(1)
                if (doc.schema_identifier != schema or point.is_a() != "IfcCartesianPoint"
                        or tuple(point.Coordinates) != (1.0, 2.0, 3.0)):
                    raise RuntimeError(f"Schema, type or coordinate mismatch: {schema}")
                result["schemas"][schema] = list(point.Coordinates)
            doc = ifcopenshell.open(source)
            project = doc.by_id(7)
            solid = doc.by_id(116)
            if (doc.schema_identifier != "IFC4X3_ADD2"
                    or project.is_a() != "IfcProject"
                    or project.GlobalId != "0A_yMRoUvBdBdFGHn1GH7s"
                    or solid.is_a() != "IfcSectionedSolidHorizontal"
                    or solid.Directrix.id() != 79):
                raise RuntimeError("Publisher example did not match raw STEP oracle")
            result["publisher_example"] = {
                "schema": doc.schema_identifier,
                "project_guid": project.GlobalId,
                "solid": solid.id(),
                "directrix": solid.Directrix.id(),
            }
            result["status"] = "PASS"
    except Exception as error:
        result.update(status="FAIL", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
