"""Independent WSDOT printed-position challenge for flattened written DGN dimensions."""
import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path

# Visually confirmed printed labels and Poppler page 2 textbox centres at
# 90dpi. Two controls register native coordinates; six are challenge points.
ANCHORS=[(624,'7\' - 0"',292.,65.4),(622,'2\' - 0"',188.4,101.4),
         (623,'3\' - 0"',292.4,101.4),(620,'12"',168.1,129.9),
         (682,'≈1\' - 3"',266.1,126.9),(673,'1\' - 6"',323.9,127.4),
         (539,'2" CLR.',462.4,291.3),(621,'12"',417.6,420.6)]

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def score(root,work,specfile):
    spec=json.loads(specfile.read_text())
    assert sha(root/"j10.10-05-zip_j10.10-05_e.dgn")==spec["dgn_sha256"]
    assert sha(root/"j10.10-05.pdf")==spec["pdf_sha256"]
    ops=json.loads((work/"operation-results.json").read_text())
    assert all(o["archive_exact"] and o["independent_restore_exact"] and o["required_data_presence"] for o in ops)
    project=next(x for x in work.glob("project_*j10*") if not x.name.endswith("__original"))
    results=[]
    with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        archive=project/".serapeum"/db.execute("select archive_relpath from file_versions").fetchone()[0]
        assert sha(archive)==spec["dgn_sha256"]
        assert db.execute("select count(*) from facts").fetchone()[0]==0
        for n,label,x,y in ANCHORS:
            native_id=f"/Dgn-Md/#000000:{n}"
            raw=json.loads(db.execute("select raw_json from native_reader_records where native_or_derivative_id=?",(native_id,)).fetchone()[0])
            assert raw["data"]["text"]==label
            bounds=raw["common"]["range_master"]
            results.append({"native_id":native_id,"label":label,"native_range_center_master":[(a+b)/2 for a,b in zip(*bounds)],
                            "printed_center_pixel_90dpi":[x,y]})
    a,b=results[:2]
    factors=[(b["printed_center_pixel_90dpi"][j]-a["printed_center_pixel_90dpi"][j])/(b["native_range_center_master"][j]-a["native_range_center_master"][j]) for j in (0,1)]
    for i,o in enumerate(results):
        pred=[a["printed_center_pixel_90dpi"][j]+factors[j]*(o["native_range_center_master"][j]-a["native_range_center_master"][j]) for j in (0,1)]
        o.update({"predicted_print_center_pixel":pred,"error_px":math.dist(pred,o["printed_center_pixel_90dpi"]),"calibration_anchor":i<2})
    assert all(o["error_px"]<=5 for o in results)
    return {"scope":"Eight exact written dimension labels; six spatial checks independent of two calibration anchors. Source-local registration only; native sheet reference transforms remain unqualified.",
            "source_spec":spec,"source_spec_sha256":sha(specfile),"eight_written_labels":results,
            "six_independent_position_checks_matched":6,"transform_scale_px_per_native_master":factors,"application_operations":ops,
            "other_dgn":"WSDOT D-10.10-01 exact original/restore; no type33 in either WSDOT source, no native generated-dimension qualification."}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for label in ("root","work","spec","output"):p.add_argument("--"+label,type=Path,required=True)
    a=p.parse_args();r=score(a.root,a.work,a.spec);a.output.write_text(json.dumps(r,indent=2)+"\n")
    print("8/8 labels; 6/6 spatial challenges; max error",max(x["error_px"] for x in r["eight_written_labels"]))
