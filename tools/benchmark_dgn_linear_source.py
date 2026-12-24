"""Scoped DGN source extraction proof, numeric candidates never display truth."""
import argparse
import collections
import hashlib
import json
import math
import sqlite3
from pathlib import Path
from src.document_processing.ezdgn_reader import read_dgn

SOURCES={
    "Std501-1":("45fb1dd2aa878354776a3eb9e892c4f4352e095dd2c64242e15b0189cd1462b9","10bff2699c4d2c6f717dba629e19b359044ee3479b51d7898f15365ab5f4365e"),
    "Std501-2":("8f72378695606d315dec8aca0d2e743696ce74e7acaaf8bf02afa904ef0b22b5","327e01273d4c45e3aeba3042a8f286afdb96afae2c61386f4eb0307ea6dd8d72")
}
# Fixed publisher PDF callout populations, independently read before
# scoring native calculations. The second sheet is a distinct drawing but
# the same publisher family. Counts are not per-location or full precision.
EXPECTED={"Std501-1":{"Std 501-1":("in",{2:4,12:1,24:1}),"Std M501-1":("mm",{51:4,305:1,610:1})},
          "Std501-2":{"Std 501-2":("in",{9:6,18:8}),"Std M501-2":("mm",{225:6,450:8})}}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def score(directory,mounted=None):
    results=[]
    for name,(dhash,phash) in SOURCES.items():
        dgn=directory/(name+".dgn");pdf=directory/(name+".pdf")
        assert sha(dgn)==dhash and sha(pdf)==phash
        read=read_dgn(str(dgn),include_records=True)
        rows={r["identifier"]:r["raw"] for r in read["decoded_records"]}
        modelnames={r["identifier"]:r["raw"]["name"] for r in read["decoded_records"] if r["type"]=="dgn_native_model"}
        cand=[]
        for d in read["dimension_source_observations"]:
            if "linear_geometry_observation" not in d:continue
            a=d["linear_geometry_observation"]
            id=f"{d['model_storage_path']}:{d['raw_index']}"
            stored=rows[id]["dimension_source_observation"]["linear_geometry_observation"]
            assert json.loads(json.dumps(a))==stored and not a["can_govern_measurement"]
            assert a["status"]=="LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY"
            u=a["model_master_unit"].strip()
            if u=="'":unit="in";factor=12
            elif u=="m":unit="mm";factor=1000
            else:raise ValueError("Unqualified unit")
            cand.append({"native_id":id,"element_id":d["element_id"],"model_name":modelnames[d["model_storage_path"]],
                         "source_factor_candidate":a["candidate_factor"],"source_axes_candidate":a["candidate_axes"],"points_uor":a["points_uor"],
                         "candidate_values":[x*factor for x in a["scaled_projected_master_candidate"]],"unit":unit,
                         "potential_override_markers":[m["literal_ascii"] for m in a["potential_text_override_observations"]],
                         "can_govern_measurement":False})
        restore=None
        if mounted:
            op=next(x for x in json.loads((mounted/"operation-results.json").read_text()) if x["file"]==name+".dgn")
            assert op["archive_exact"] and op["independent_restore_exact"] and op["required_data_presence"]
            project=next(p for p in mounted.glob("project_*_"+name) if not p.name.endswith("__original"))
            with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
                assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
                assert not db.execute("pragma foreign_key_check").fetchall()
                archive=project/".serapeum"/db.execute("select archive_relpath from file_versions").fetchone()[0]
                assert sha(archive)==dhash
                persisted={i:json.loads(j) for i,j in db.execute("select native_or_derivative_id,raw_json from native_reader_records")}
                assert persisted==json.loads(json.dumps(rows))
                assert db.execute("select count(*) from facts").fetchone()[0]==0
                restore={"restored_raw_records":len(persisted),"exact_source_candidate_parity":True,"facts_created":0,"application_operation":op["operation"]}
        checks=[]
        for model,(unit,expected) in EXPECTED[name].items():
            values=[(v,x["native_id"]) for x in cand if x["model_name"]==model and not x["potential_override_markers"] for v in x["candidate_values"]]
            for n,count in expected.items():
                hits=[id for v,id in values if (abs(v-n)<=0.001 if unit=="in" else abs(v-n)<0.5)]
                checks.append({"model":model,"value":n,"unit":unit,"expected_occurrences":count,"candidate_matches":len(hits),"source_ids":hits,"exact_count":len(hits)==count})
        assert all(c["exact_count"] for c in checks)
        assert sha(dgn)==dhash
        results.append({"file":name,"source_sha256":dhash,"publisher_pdf_sha256":phash,"raw_record_count":read["decoded_record_count"],
                        "linear_source_candidates":len(cand),"selected_candidate_count_matches":checks,"all_linear_candidates":cand,"mounted_restore":restore})
    return {"scope":"Numeric groups only from exact publisher PDFs; empirical raw type-1 geometry/scale observations, not authored display text, no per-location precision or general acceptance. Mounted and independent restore when supplied, no engineering facts.",
            "results":results,"selected_expected":sum(c["expected_occurrences"] for r in results for c in r["selected_candidate_count_matches"]),
            "selected_candidate_matches":sum(c["candidate_matches"] for r in results for c in r["selected_candidate_count_matches"])}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--directory",type=Path,required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--mounted",type=Path);a=p.parse_args()
    r=score(a.directory,a.mounted);a.output.write_text(json.dumps(r,indent=2)+"\n")
    print(r["selected_candidate_matches"],r["selected_expected"])
