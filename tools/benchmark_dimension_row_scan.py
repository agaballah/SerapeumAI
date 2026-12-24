"""Score exact mounted source-local dimension row candidates, not OCR authority."""
import argparse,hashlib,json,sqlite3
from pathlib import Path
from src.engine.extractors.dimension_row_candidates import validate_dimension_rows

# Independent visual source positions in the upright scan, not detector cells.
SPECS=[
    ("momah-scanned-000.jpg",-90,"momah-expected.json",[328,353,380,404,439,481,517,540,568,590],[310,569,608,589]),
    ("momah-next-000.jpg",90,"momah-next-expected.json",[266,289,323,351,367,412,472,514,558,602,660,707,723,750,785,808],[250,568,820,607]),
    ("momah-third-000.jpg",-90,"momah-third-expected.json",[265,288,322,350,397,456,498,533,566,609,669,714,741,777,799],[251,568,809,604]),
    ("momah-fourth-000.jpg",-90,"momah-fourth-expected.json",[240,263,300,326,375,435,479,513,548,591,636,701,728,764,787],[230,572,801,596])
]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def center(c,w,h,angle):
    box=c["bbox_px"];x=(box[0]+box[2])/2;y=(box[1]+box[3])/2
    return (y,w-x) if angle==90 else (h-y,x)
def score(root,work):
    ops=json.loads((work/"operation-results.json").read_text())
    results=[]
    for name,angle,specname,centers,region in SPECS:
        if not any(o["file"]==name for o in ops):continue
        spec_path=root/specname
        spec=json.loads(spec_path.read_text()) if spec_path.exists() else json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/GENERAL_OCR_SCAN_EXPECTED.json").read_text())[specname]
        assert sha(root/name)==spec["image_sha256"]
        expected=spec.get("expected_ordered_values",[a["expected"] for a in spec.get("anchors",[]) if a["id"].startswith("plan-d")])
        assert len(expected)==len(centers)
        w,h=spec["image_size"];op=next(o for o in ops if o["file"]==name)
        assert op["archive_exact"] and op["independent_restore_exact"] and op["required_data_presence"]
        project=next(p for p in work.glob("project_*_"+Path(name).stem) if not p.name.endswith("__original"))
        with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
            assert not db.execute("pragma foreign_key_check").fetchall()
            original=project/".serapeum"/db.execute("select archive_relpath from file_versions").fetchone()[0]
            assert sha(original)==spec["image_sha256"]
            primary,meta=db.execute("select text_content,metadata_json from pdf_pages").fetchone();meta=json.loads(meta)
            facts=db.execute("select count(*) from facts").fetchone()[0];assert facts==0
            candidate=next(x for x in meta["ocr_candidates"]["passes"] if x.get("strategy")=="INDEPENDENT_RAPIDOCR")
            dim=candidate["dimension_row_review"];validate_dimension_rows(dim,w,h)
            if (root/(name+"-primary.json")).exists():
                base=json.loads((root/(name+"-primary.json")).read_text())
                primary_unchanged=primary==base["text"] and meta["ocr_regions"]["words"]==base["words"]
                assert primary_unchanged
            else:primary_unchanged=None
        candidates=[]
        for row in dim["rows"]:
            if row["angle_degrees"]!=angle or row["status"]!="NUMERIC_ROW_CANDIDATES_REVIEW_ONLY":continue
            row_cells=[]
            for c in dim["cells"]:
                if c["row_id"]!=row["row_id"]:continue
                x,y=center(c,w,h,angle)
                if region[0]<=x<=region[2] and region[1]<=y<=region[3]:row_cells.append((x,y,c))
            if row_cells:candidates.append((row,row_cells))
        # Never combine two alternative detected rows into a passing score.
        if len(candidates)!=1:
            results.append({"file":name,"expected":len(expected),"correct":0,"unique_row":False,"candidate_row_count":len(candidates),"operation":op})
            continue
        row,selected=candidates[0];assigned=[[] for _ in centers];unexpected=[]
        for x,y,c in selected:
            i=min(range(len(centers)),key=lambda k:abs(centers[k]-x))
            if abs(centers[i]-x)>max(5,min(15, (centers[min(i+1,len(centers)-1)]-centers[max(i-1,0)])/2)):
                unexpected.append(c)
            else:assigned[i].append(c)
        checks=[]
        for i,(value,items) in enumerate(zip(expected,assigned)):
            readings=[c["text"] for c in items]
            match=len(items)==1 and readings[0]==value and items[0]["status"]=="NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY"
            checks.append({"expected":value,"oracle_center_x":centers[i],"observed":readings,"matched":match,
                           "source_boxes":[c["bbox_px"] for c in items]})
        correct=sum(c["matched"] for c in checks)
        emitted=sum(c["status"]=="NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY" for _,_,c in selected)
        results.append({"file":name,"scope":"One selected numeric row, not all drawing text or general OCR", "expected":len(expected),"correct":correct,
                        "numeric_candidates_emitted":emitted,"precision_pct":100*correct/emitted if emitted else None,"recall_pct":100*correct/len(expected),
                        "checks":checks,"unassigned_candidates":unexpected,"row_id":row["row_id"],"row_coverage":"PARTIAL" if len(selected)<len(expected) else "DETECTED",
                        "all_detected_rows":len(dim["rows"]),"review_only_other_rows":sum(r["row_id"]!=row["row_id"] and r["status"]=="ROW_CONTENT_UNQUALIFIED" for r in dim["rows"]),
                        "potential_other_numeric_rows":sum(r["row_id"]!=row["row_id"] and r["status"]=="NUMERIC_ROW_CANDIDATES_REVIEW_ONLY" for r in dim["rows"]),
                        "holds":dim["holds"],"primary_unchanged":primary_unchanged,"facts_created":facts,"operation":op})
    return {"scope":"Exact installed-source application mount and independent restore on actual embedded-JPEG scanned roadway drawings; selected results per actual mounted sample. First two development, subsequent frozen scans same document. Source-only opt-in, OCR_REVIEW_ONLY, no accepted engineering facts. Per-row recall/precision, not whole-page or general accuracy.",
            "results":results}
if __name__=="__main__":
    a=argparse.ArgumentParser()
    for k in ("root","work","output"):a.add_argument("--"+k,type=Path,required=True)
    q=a.parse_args();r=score(q.root,q.work);q.output.write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
    print([(x["file"],x["correct"],x["expected"],x.get("precision_pct"),x.get("recall_pct")) for x in r["results"]])
