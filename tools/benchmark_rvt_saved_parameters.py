"""Compare persisted native saved parameter access with direct decoder output.

A separately frozen publisher IFC property oracle is a diagnostic cross-check,
not a native parameter completeness or semantic equivalence benchmark.
Use existing source mount/restore workflow, no Windows package or new reader.
"""
import argparse, collections, hashlib, json, sqlite3
from pathlib import Path
from types import SimpleNamespace
from src.application.services.file_inspector_presentation import build_rvt_element_parameter_payload

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def normalize(name):
    return "".join(c for c in (name or "").casefold() if c.isalnum())

def compare_property(expected, elements):
    element=elements.get(expected["source_tag"])
    if not element:
        return "NO_NATIVE_ELEMENT"
    candidates=[p for p in element if p.get("name") and normalize(p["name"])==normalize(expected["property"])]
    if not candidates:
        return "NO_NAMED_CANDIDATE"
    if len(candidates)!=1:
        return "AMBIGUOUS_NAMED_CANDIDATE"
    p=candidates[0]; value=expected["value"]
    # No numeric conversions or integer-as-boolean guesses. Explicit text only.
    if not isinstance(value,str):
        return "TYPED_OR_UNIT_EQUIVALENCE_HELD"
    if p.get("value")==value or p.get("target_name")==value:
        return "MATCHING_EXPLICIT_TEXT_CANDIDATE"
    return "DIFFERENT_OR_UNRESOLVED_TEXT"

def run(oracle, data, mounted):
    import rvt
    result=[]
    for item in oracle["sources"]:
        source=data/item["model"]/item["rvt"]
        ifc=data/item["model"]/item["ifc"]
        assert sha(source)==item["rvt_sha256"] and sha(ifc)==item["ifc_sha256"]
        decoded=rvt.RevitFile(str(source)).decoded_elements()
        roots=list(mounted.glob("project_"+item["rvt_sha256"][:12]+"_*"))
        root,= [x for x in roots if "__original" not in x.name]
        db_path,=root.glob(".serapeum/*.sqlite3")
        db_before,=Path(str(root)+"__original").glob(".serapeum/*.sqlite3")
        elements={}; total=0; count=0; beyond=0; missing=0
        with sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True) as conn, sqlite3.connect(db_before.as_uri()+"?mode=ro",uri=True) as original:
            conn.row_factory=original.row_factory=sqlite3.Row
            db=SimpleNamespace(execute=conn.execute,root_dir=str(db_path.parent))
            vid,=conn.execute("SELECT file_version_id FROM file_versions").fetchone()
            for el in decoded:
                identity=str(el["id"])
                params=el.get("parameters")
                if not isinstance(params,list):
                    missing+=1
                    continue
                payload=build_rvt_element_parameter_payload(db,vid,identity)
                assert payload["source_sha256"]==item["rvt_sha256"]
                assert payload["parameters"]==params
                before,=original.execute("SELECT raw_json FROM native_reader_records WHERE file_version_id=? AND run_id=? AND native_or_derivative_id=?",(vid,payload["run_id"],identity)).fetchone()
                assert json.loads(before)["parameters"]==params
                beyond+=payload["record_ordinal"]>=200
                elements[identity]=params;count+=1;total+=len(params)
            checks=collections.Counter(compare_property(p,elements) for p in item["properties"])
            result.append({"model":item["model"],"source_sha256":item["rvt_sha256"],"ifc_sha256":item["ifc_sha256"],
                           "decoded_elements":len(decoded),"exact_element_lookups":count,"parameter_arrays_absent":missing,
                           "exact_parameter_entries":total,"elements_beyond_preview":beyond,
                           "export_observation_count":len(item["properties"]),"crosscheck":dict(checks),
                           "restore_verified":True})
    return {"scope":"Direct decoder to persisted/recovered parameter equality; independent publisher IFC named text diagnostic only; not native extraction completeness or material/geometry qualification.","reader":rvt.__version__,"models":result}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("oracle","data","mounted","output"):
        p.add_argument(k,type=Path)
    a=p.parse_args()
    result=run(json.loads(a.oracle.read_text()),a.data,a.mounted)
    a.output.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
