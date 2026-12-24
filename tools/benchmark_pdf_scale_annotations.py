"""Score native literal scale annotations, not inferred view scale.

The independent oracle is Poppler bbox-layout and manually frozen explicit
axis label context, in displayed 270-degree frame. Exact literals are compared
one-to-one at distinct locations. Scale expressions cannot become written
dimension candidates or govern a view by themselves.
"""
from pathlib import Path
import argparse,hashlib,json,math,sqlite3
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page

def score(root,work,spec):
    source=root/spec["source_file"];sha=hashlib.sha256(source.read_bytes()).hexdigest();assert sha==spec["source_sha256"]
    op=json.loads((work/"operation-results.json").read_text())[0];assert op["expected_sha256"]==sha and op["archive_exact"] and op["independent_restore_exact"]
    project=next(p for p in work.glob("project_*_"+source.stem) if not p.name.endswith("__original"))
    db_path=next(project.rglob("*.sqlite3"))
    with sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        r=db.execute("select fv.archive_relpath,p.metadata_json from file_versions fv join pdf_pages p on p.file_version_id=fv.file_version_id where fv.sha256=? and p.page_no=1",(sha,)).fetchone()
        archive=project/".serapeum"/r[0];assert hashlib.sha256(archive.read_bytes()).hexdigest()==sha
        meta=json.loads(r[1]);frame=meta["pdf_drawing_markers"];assert frame["status"]=="CAPTURED" and frame["rotation_degrees"]==270
    markers=[x for x in frame["markers"] if x["kind"]=="SCALE_EXPRESSION"]
    w=frame["page_box"][2]
    def display(row):
        x,y,X,Y=row["bbox"];return [y,w-X,Y,w-x]
    def center(b):return [(b[0]+b[2])/2,(b[1]+b[3])/2]
    checks=[];used=set()
    for a in spec["anchors"]:
        matches=[(i,x,math.dist(center(display(x)),center(a["display_bbox"]))) for i,x in enumerate(markers) if x["literal"]==a["literal"] and math.dist(center(display(x)),center(a["display_bbox"]))<=2]
        good=len(matches)==1 and matches[0][0] not in used and matches[0][1]["source_text_context"]==a["expected_context"]
        if good:used.add(matches[0][0])
        checks.append({"expected":a,"match":good,"observed":[{"marker":x,"center_error_pt":e} for i,x,e in matches]})
    unexpected=[x for i,x in enumerate(markers) if i not in used];correct=sum(q["match"] for q in checks)
    written=read_pdfium_written_page(archive,sha,1)
    assert len(written["scale_observations"])==len(markers)
    assert not any(a["source_char_range"][0]<b["source_char_range"][1] and a["source_char_range"][1]>b["source_char_range"][0] for a in written["candidates"] for b in written["scale_observations"])
    assert all(x["view_association"]=="UNVERIFIED" and not x["can_govern_scale"] for x in markers+written["scale_observations"])
    return {"source_file":source.name,"source_sha256":sha,"oracle":spec["oracle"],"expected":len(spec["anchors"]),"correct":correct,"emitted":len(markers),
            "geometry_context_recall_pct":100*correct/len(spec["anchors"]),"geometry_context_precision_pct":100*correct/len(markers) if markers else None,
            "checks":checks,"unexpected":unexpected,"scale_operands_as_dimensions":0,"source_text_origin":written["source_text_origin"],
            "decimal_foot_literals":[m for m in written["candidates"] if m.get("unit")=="in" and "’" in m["literal"] and "." in m["literal"]],"operation":op}
if __name__=="__main__":
    a=argparse.ArgumentParser()
    for n in ("root","work","expected","output"):a.add_argument("--"+n,type=Path,required=True)
    a.add_argument("--source",required=True);q=a.parse_args();spec=next(x for x in json.loads(q.expected.read_text()) if x["source_file"]==q.source)
    r=score(q.root,q.work,spec);q.output.write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n");print(r["source_file"],r["correct"],r["expected"],r["emitted"])
