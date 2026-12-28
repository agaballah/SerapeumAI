"""Compare source-built Windows raw IFC reader against incumbent (no adoption)."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

try:
    from .check_ifc_sidecar_candidate import download, FIXTURE, FIXTURE_SHA, gold, run_sidecar, verify, DUPLEX_TOTAL, LEGACY_TYPES
    from .check_ifc_full_schema_candidate import SCHEMAS, STEP, SOURCE_BLOB
except ImportError:
    from check_ifc_sidecar_candidate import download, FIXTURE, FIXTURE_SHA, gold, run_sidecar, verify, DUPLEX_TOTAL, LEGACY_TYPES
    from check_ifc_full_schema_candidate import SCHEMAS, STEP, SOURCE_BLOB

def verify_literal_evidence(records, source):
    # Independent single-line publisher-file oracle, rather than calling
    # the production STEP statement scanner to validate itself.
    import re
    authored = {}
    for match in re.finditer(rb"(?m)^[ \t]*(#(\d+)[ \t]*=[^\r\n]*;)[ \t]*\r?$", source):
        authored[int(match.group(2))] = match.group(1).decode("utf-8")
    matches = 0
    for record in records:
        data = record["data"]
        pairs = [(q, "raw_quantity", "quantity_step")
                 for q in data.get("NativeQuantityEvidence", {}).get("occurrence_quantities", [])
                 if q.get("raw_quantity") is not None]
        pairs += [(q, "unit_raw", "unit_step")
                  for q in data.get("NativeQuantityEvidence", {}).get("occurrence_quantities", [])
                  if q.get("unit_raw") is not None]
        g = data.get("NativeGeometryEvidence", {})
        pairs += [(g, field, id_field) for field, id_field in
                  (("profile_raw", "profile_step"), ("solid_raw", "solid_step"), ("unit_raw", "unit_step"))
                  if g.get(field) is not None]
        for obj, field, ident in pairs:
            assert obj[field] == authored[obj[ident]], (field, obj[ident])
            matches += 1
    assert matches > 200, matches
    return matches


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--baseline",type=Path,required=True)
    p.add_argument("--candidate",type=Path,required=True)
    p.add_argument("--work",type=Path,required=True)
    args=p.parse_args()
    work=args.work.resolve();work.mkdir(parents=True,exist_ok=False)
    candidate=args.candidate.resolve()
    baseline=args.baseline.resolve()
    fixture=work/"duplex.ifc";download(FIXTURE,fixture,FIXTURE_SHA)
    oracle=gold(fixture.read_bytes())
    source=work/"buildingSMART-example.ifc"
    import urllib.request
    source.write_bytes(urllib.request.urlopen(
      "https://raw.githubusercontent.com/buildingSMART/IFC4.x-specification-models/56660530270b5b4b778362719ba6db5ecc9846c1/models/alignment-geometries-and-linear-positioning/sectioned-solid-horizontal/sectioned-solid-horizontal.ifc",timeout=60).read())
    raw=source.read_bytes()
    assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()==SOURCE_BLOB
    for schema in SCHEMAS:
        (work/f"{schema}.ifc").write_text(STEP.format(schema=schema),encoding="ascii")
    code=r"""
import sys,json,pathlib
root=pathlib.Path(sys.argv[1]);work=pathlib.Path(sys.argv[2])
sys.path.insert(0,str(root))
import ifcopenshell
assert pathlib.Path(ifcopenshell.__file__).resolve().is_relative_to(root)
schemas={}
for name in sys.argv[3:]:
    doc=ifcopenshell.open(work/(name+'.ifc'))
    assert doc.schema_identifier==name
    point=doc.by_id(1); assert point.is_a()=='IfcCartesianPoint' and tuple(point.Coordinates)==(1.,2.,3.)
    schemas[name]=list(point.Coordinates)
doc=ifcopenshell.open(work/'buildingSMART-example.ifc')
assert doc.schema_identifier=='IFC4X3_ADD2'
assert doc.by_id(7).GlobalId=='0A_yMRoUvBdBdFGHn1GH7s'
assert doc.by_id(116).is_a()=='IfcSectionedSolidHorizontal' and doc.by_id(116).Directrix.id()==79
print(json.dumps({'version':ifcopenshell.version,'schemas':schemas,'publisher_example':'PASS'}))
"""
    result=subprocess.check_output([sys.executable,"-I","-B","-c",code,str(candidate),str(work),*SCHEMAS],text=True)
    report=json.loads(result.strip().splitlines()[-1])
    actual=[]
    literal_evidence=[]
    graph=[]
    for target,version,label in ((baseline,"0.8.5","baseline"),(candidate,report["version"],"source-build")):
        records=run_sidecar(target,version,fixture,work/f"{label}.json")
        graph.append(verify(records,oracle,fixture.read_bytes()))
        literal_evidence.append(verify_literal_evidence(records,fixture.read_bytes()))
        actual.append(Counter(json.dumps(x,sort_keys=True,ensure_ascii=False) for x in records))
    assert actual[0]==actual[1],{"baseline_only":sum((actual[0]-actual[1]).values()),"source_only":sum((actual[1]-actual[0]).values())}
    assert literal_evidence == [396,396], literal_evidence
    report.update(status="PASS",records=DUPLEX_TOTAL,legacy_records=sum(LEGACY_TYPES.values()),source_graph=graph,independent_ids=94,literal_evidence_matches=literal_evidence,scope="source-built raw IFC parity only; not product installation or legal clearance",fixture_sha256=FIXTURE_SHA)
    (work/"report.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report))
if __name__=="__main__":
    main()
