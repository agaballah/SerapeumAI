"""Score exact source arrow/shaft/label associations; never a measurement."""
import argparse,hashlib,json,math,sqlite3
from pathlib import Path
from types import SimpleNamespace
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships

PASS="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
def score_relationships(data,spec):
    rows=data["relationships"];checks=[];used=set();emitted_in_regions=0
    scale=spec["display_to_pdf_points"]
    def source_point(q):
        x,y=(v*scale for v in q)
        if spec.get("rotation",0)==90:
            return [y,spec["display_image_72dpi"][0]-x]
        if spec.get("rotation",0)==270:
            return [spec["display_image_72dpi"][1]-y,x]
        if spec.get("rotation",0)==180:
            return [spec["display_image_72dpi"][0]-x,spec["display_image_72dpi"][1]-y]
        if spec.get("rotation",0)!=0:
            raise ValueError("Unsupported oracle rotation")
        return [x,y]
    for a in spec["anchors"]:
        b=a["label_region_90dpi"]
        corners=[source_point(q) for q in ((b[0],b[1]),(b[0],b[3]),(b[2],b[1]),(b[2],b[3]))]
        region=[min(q[0] for q in corners),min(q[1] for q in corners),max(q[0] for q in corners),max(q[1] for q in corners)]
        ep=[source_point(q) for q in a["endpoint_90dpi"]]
        matches=[]
        for i,r in enumerate(rows):
            shaft=r["shaft"]["points"] if r.get("shaft") else r["arrow_tip_interval"]
            err=min(max(math.dist(shaft[k],ep[k]) for k in (0,1)),max(math.dist(shaft[k],ep[1-k]) for k in (0,1)))
            for label in r["label_candidates"]:
                b=label["bbox"];cx=(b[0]+b[2])/2;cy=(b[1]+b[3])/2
                if region[0]<=cx<=region[2] and region[1]<=cy<=region[3]:
                    matches.append({"row_index":i,"literal":label["literal"],"status":r["status"],"shaft_error_pt":err,
                                    "source_char_range":label["source_char_range"],"source_occurrence":r["shaft"]["source_occurrence"] if r.get("shaft") else None,"geometry_class":r.get("geometry_class","PAINTED_SHAFT")})
        active=[q for q in matches if q["status"]==PASS]
        emitted_in_regions+=len(active)
        ok=len(matches)==1 and len(active)==1 and active[0]["row_index"] not in used and active[0]["literal"]==a["literal"] and active[0]["shaft_error_pt"]<=2.
        if ok:used.add(active[0]["row_index"])
        checks.append({"expected":a,"matched":ok,"candidates":matches})
    correct=sum(c["matched"] for c in checks)
    axis=[c for c in checks if c["expected"].get("geometry_class","AXIS_ALIGNED")=="AXIS_ALIGNED"]
    axis_correct=sum(c["matched"] for c in axis)
    emitted_all=[r for r in rows if r["status"]==PASS]
    extra=[r for i,r in enumerate(rows) if i not in used and r["status"]==PASS]
    return {"expected":len(checks),"correct":correct,"recall_pct":100*correct/len(checks),"axis_expected":len(axis),"axis_correct":axis_correct,
            "axis_recall_pct":100*axis_correct/len(axis),"emitted_in_regions":emitted_in_regions,"scoped_precision_pct":100*correct/emitted_in_regions if emitted_in_regions else None,
            "emitted_all":len(emitted_all),"unscored_emitted":extra,"held_all":[r for r in rows if r["status"]!=PASS],
            "checks":checks,"can_govern_quantity":False}


def main():
    a=argparse.ArgumentParser()
    for n in ("root","work","output"):a.add_argument("--"+n,type=Path,required=True)
    a.add_argument("--ev226",action="store_true");q=a.parse_args();root=q.root;work=q.work
    provenance=json.loads((root/"fhwa604-slice-provenance.json").read_text())
    original=root/"fhwa-std604.pdf";derivative=root/"fhwa604-pages12-14-16.pdf"
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    assert sha(original)==provenance["original_source_sha256"] and sha(derivative)==provenance["derivative_sha256"]
    op=json.loads((work/"operation-results.json").read_text())[0]
    assert op["expected_sha256"]==sha(derivative) and op["archive_exact"] and op["independent_restore_exact"]
    project=next(p for p in work.glob("project_*_"+derivative.stem) if not p.name.endswith("__original"))
    dbpath=next(project.rglob("*.sqlite3"));conn=sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True);conn.row_factory=sqlite3.Row
    try:
        assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not conn.execute("pragma foreign_key_check").fetchall()
        db=SimpleNamespace(execute=conn.execute,root_dir=str(dbpath.parent),project_id=project.name)
        vid=conn.execute("select file_version_id from file_versions where sha256=?",(sha(derivative),)).fetchone()[0]
        rel=conn.execute("select archive_relpath from file_versions where file_version_id=?",(vid,)).fetchone()[0]
        archive=project/".serapeum"/rel;assert sha(archive)==sha(derivative)
        records=[]
        for entry in provenance["page_mapping"]:
            original_page=entry["original_page"];page=entry["derivative_page"];spec_name="fhwa604-dimension-expected.json" if original_page==12 else f"fhwa604-p{original_page}-dimension-expected.json"
            if q.ev226 and original_page==16:spec_name="fhwa604-p16-dimension-corrected-expected.json"
            spec=json.loads((root/spec_name).read_text());assert spec["source_sha256"]==sha(original) and spec["page"]==original_page
            written=read_pdfium_written_page(archive,sha(derivative),page)
            data=attach_dimension_relationships(db,vid,page,written)["source_dimension_relationships"]
            assert data["status"]=="SOURCE_RELATIONSHIPS_CAPTURED",data.get("reason")
            assert data["can_govern_quantity"] is False and data["calibration"]=="UNVERIFIED"
            direct=json.loads((root/(f"fhwa604-p{original_page}-relationship-ev226-direct.json" if q.ev226 else f"fhwa604-p{original_page}-relationship-final-direct.json")).read_text())
            assert direct["relationships"]==data["relationships"],"Source slice relationship parity failed"
            r=score_relationships(data,spec)
            records.append({"original_page":original_page,"derivative_page":page,"expected_spec_sha256":sha(root/spec_name),
                "source_manifest_sha256":data["source_manifest_sha256"],"original_direct_relationship_parity":True,
                "conditional_observations":written.get("conditional_dimension_observations",[]),
                "split_native_tokens":[x for x in written["candidates"] if "source_unsplit_literal" in x],
                "printed_dimension_chains":[x for x in written["candidates"] if x["kind"]=="PRINTED_DIMENSION_CHAIN"],**r})
        result={"scope":"Strict source-only associations on exact page-content/render-equivalent derivative, actual project intake and independent restore. Original page mapping retained. Page12 and page14 development; page16 frozen fresh same-document. No scale, inferred geometry measurement, visibility, or engineering quantity certification.","source_slice_provenance":provenance,"operation":op,"pages":records}
        q.output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
        print([(r["original_page"],r["correct"],r["expected"],r["axis_correct"],r["axis_expected"],r["scoped_precision_pct"]) for r in records])
    finally:conn.close()
if __name__=="__main__":main()
