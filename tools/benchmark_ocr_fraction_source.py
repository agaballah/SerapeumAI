"""Independent closed region OCR benchmark and source separator evidence."""
import argparse, hashlib, json, sqlite3, unicodedata
from pathlib import Path
from PIL import Image
from src.engine.extractors.stacked_fraction_candidates import validate_stacked_fractions


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def restored(root,work,op):
    assert sha(root/op["file"])==op["expected_sha256"] and op["archive_exact"] and op["independent_restore_exact"]
    project=next(p for p in work.glob("project_*_"+Path(op["file"]).stem) if not p.name.endswith("__original"))
    dbpath=next(project.rglob("*.sqlite3"))
    c=sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)
    assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
    vid,rel=c.execute("select file_version_id,archive_relpath from file_versions where sha256=?",(op["expected_sha256"],)).fetchone()
    archive=project/".serapeum"/rel;assert sha(archive)==op["expected_sha256"]
    text,raw=c.execute("select text_content,metadata_json from pdf_pages where file_version_id=?",(vid,)).fetchone()
    data=json.loads(raw);candidate=next(r for r in data["ocr_candidates"]["passes"] if r.get("strategy")=="INDEPENDENT_RAPIDOCR")
    with Image.open(archive) as im:img=im.convert("RGB")
    assert hashlib.sha256(img.tobytes()).hexdigest()==candidate["rgb_pixel_sha256"]
    fact_count=c.execute("select count(*) from facts").fetchone()[0]
    assert fact_count==0
    c.close()
    return img,data,candidate,text


def inside(box,center):
    return box[0]<=center[0]<=box[2] and box[1]<=center[1]<=box[3]


def center(box):
    return [(box[i]+box[i+2])/2 for i in (0,1)]


def fraction_score(img,candidate,spec):
    review=candidate["stacked_fraction_review"]
    validate_stacked_fractions(review,*img.size)
    assert review["status"]=="UNVERIFIED"
    source_spans=0
    for row in review["rows"]:
        angle=row["angle_degrees"];im=img.transpose(Image.Transpose.ROTATE_90 if angle==90 else Image.Transpose.ROTATE_270) if angle else img
        for part in [*row["parts"].values(),*([row["source_separator"]] if "source_separator" in row else [])]:
            crop=im.crop(part["oriented_box_px"])
            assert hashlib.sha256(crop.tobytes()).hexdigest()==part["source_rgb_sha256"]
            source_spans+=1
    rows=review["rows"];checks=[];used=set();emitted=0
    for a in spec["anchors"]:
        seen=[]
        for i,row in enumerate(rows):
            x,y=center(row["stack_box_px"]);pos=[y*.3,(img.width-x)*.3]
            if inside(a["box"],pos):seen.append((i,row))
        active=[(i,row) for i,row in seen if row["status"]=="MIXED_FRACTION_GLYPHS_REVIEW_ONLY"]
        emitted+=len(active)
        valid=[i for i,r in active if (r["parts"]["top"]["literal"],r["parts"]["bottom"]["literal"])==(a["numerator"],a["denominator"])]
        ok=len(active)==1 and len(valid)==1 and valid[0] not in used
        if ok:used.add(valid[0])
        checks.append({"anchor":a,"matched":ok,"observations":[r for _,r in seen]})
    correct=sum(r["matched"] for r in checks)
    return {"expected":len(checks),"correct":correct,"emitted":emitted,"recall_pct":100*correct/len(checks),"scoped_precision_pct":100*correct/emitted if emitted else None,
            "source_crop_hashes_verified":source_spans,"rows_total":len(rows),"checks":checks,"unscored_candidate_rows":[r for i,r in enumerate(rows) if i not in used],"holds":review["holds"]}


def norm(s):
    # Do not equate incorrect digits, punctuation or fraction syntax.
    return " ".join(unicodedata.normalize("NFC",s).replace("′","'").replace("’","'").replace("″",'"').replace("“",'"').replace("”",'"').split())


def words_score(rows,spec):
    checks=[]
    for a in spec["anchors"]:
        seen=[r for r in rows if inside(a["box"],center(r["bbox_px"]))]
        actual=" ".join(r["text"] for r in sorted(seen,key=lambda r:center(r["bbox_px"])[0]))
        checks.append({"anchor":a,"observed":actual,"matched":norm(actual)==norm(a["expected"]),"observations":seen})
    correct=sum(r["matched"] for r in checks);emitted=sum(bool(r["observed"]) for r in checks)
    return {"expected":len(checks),"correct":correct,"emitted":emitted,"recall_pct":100*correct/len(checks),"scoped_precision_pct":100*correct/emitted if emitted else None,"checks":checks}


def main():
    p=argparse.ArgumentParser()
    for key in ("root","work","output"):p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--fraction",action="store_true");a=p.parse_args()
    old=json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/GENERAL_OCR_SCAN_EXPECTED.json").read_text())
    results=[]
    for op in json.loads((a.work/"operation-results.json").read_text()):
        im,data,cand,text=restored(a.root,a.work,op)
        if a.fraction:
            spec=old["penndot-page2-fraction-review-expected.json" if op["file"]=="penndot-source-000.jpg" else "penndot-page3-fraction-expected.json"]
            assert spec["image_sha256"]==op["expected_sha256"]
            result=fraction_score(im,cand,spec)
            print(op["file"],result["correct"],result["expected"],result["scoped_precision_pct"],result["source_crop_hashes_verified"])
        else:
            oracle=a.root/("b299-fresh-oracle.json" if op["file"].startswith("fhwa") else "loc-fresh-oracle.json")
            spec=json.loads(oracle.read_text());assert spec["source_sha256"]==op["expected_sha256"]
            result={"oracle_sha256":sha(oracle),"oracle":spec,
                    "primary":words_score(data["ocr_regions"]["words"],spec),"independent_words":words_score(cand["words"],spec),"independent_lines":words_score(cand["lines"],spec),
                    "stacked_candidates_in_inline_oracle_regions":[r for r in cand["stacked_fraction_review"]["rows"] if any(inside(x["box"],center(r["stack_box_px"])) for x in spec["anchors"])],
                    "all_stack_candidates":cand["stacked_fraction_review"]["rows"]}
            print(op["file"],[(k,result[k]["correct"],result[k]["expected"],result[k]["scoped_precision_pct"]) for k in ("primary","independent_words","independent_lines")])
        results.append({"file":op["file"],"operation":op,"source_rgb_sha256":cand["rgb_pixel_sha256"],**result})
    a.output.write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n")


if __name__=="__main__":main()
