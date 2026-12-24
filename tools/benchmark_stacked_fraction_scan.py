"""Score source-mounted stacked component candidates against frozen visual regions.

Predeclared selected region recall and emitted precision within those regions.
Other detected candidates are not automatically correct or false: they remain
a separately enumerated, independently reviewed population.
"""
from __future__ import annotations
import argparse,hashlib,json,sqlite3
from pathlib import Path
from src.engine.extractors.stacked_fraction_candidates import validate_stacked_fractions

SPECS=[("penndot-source-000.jpg","penndot-page2-fraction-review-expected.json"),("penndot-page3-000.jpg","penndot-page3-fraction-expected.json")]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def score(root,work):
    ops=json.loads((work/"operation-results.json").read_text());output=[]
    for name,specfile in SPECS:
        if not any(op["file"]==name for op in ops):continue
        p=root/specfile
        spec=json.loads(p.read_text()) if p.exists() else json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/GENERAL_OCR_SCAN_EXPECTED.json").read_text())[specfile]
        assert sha(root/name)==spec["image_sha256"]
        op=next(o for o in ops if o["file"]==name);assert op["archive_exact"] and op["independent_restore_exact"] and op["required_data_presence"]
        project=next(p for p in work.glob("project_*_"+Path(name).stem) if not p.name.endswith("__original"))
        with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
            assert not db.execute("pragma foreign_key_check").fetchall()
            original=project/".serapeum"/db.execute("select archive_relpath from file_versions").fetchone()[0];assert sha(original)==spec["image_sha256"]
            primary,meta=db.execute("select text_content,metadata_json from pdf_pages").fetchone();meta=json.loads(meta)
            facts=db.execute("select count(*) from facts").fetchone()[0];assert facts==0
            candidate=next(x for x in meta["ocr_candidates"]["passes"] if x.get("strategy")=="INDEPENDENT_RAPIDOCR")
            r=candidate["stacked_fraction_review"]
            validate_stacked_fractions(r,*spec["image_size"])
            assert r["status"]=="UNVERIFIED"
            if (root/(name+"-primary.json")).exists():
                base=json.loads((root/(name+"-primary.json")).read_text())
                unchanged=primary==base["text"] and meta["ocr_regions"]["words"]==base["words"];assert unchanged
            else:unchanged=None
        used=set();checks=[];emitted=0;correct=0
        for a in spec["anchors"]:
            matches=[]
            for i,row in enumerate(r["rows"]):
                if row["angle_degrees"]!=spec["oracle_orientation_degrees"]:continue
                x,y,X,Y=row["oriented_stack_box_px"];cx=(x+X)/2*spec["oracle_scale"];cy=(y+Y)/2*spec["oracle_scale"];b=a["box"]
                if b[0]<=cx<=b[2] and b[1]<=cy<=b[3]:
                    if i in used:raise ValueError("Overlapping independent oracle regions")
                    used.add(i);matches.append(row)
            active=[r for r in matches if r["status"]=="MIXED_FRACTION_GLYPHS_REVIEW_ONLY"]
            ok=len(matches)==1 and len(active)==1 and active[0]["parts"]["top"]["literal"]==a["numerator"] and active[0]["parts"]["bottom"]["literal"]==a["denominator"]
            correct+=int(ok);emitted+=len(active)
            checks.append({"anchor":a,"matched":ok,"observations":matches})
        unscored=[r for i,r in enumerate(r["rows"]) if i not in used]
        output.append({"file":name,"oracle_scope":spec["scope"],"expected":len(spec["anchors"]),"correct":correct,"emitted_in_oracle_regions":emitted,
              "recall_pct":100*correct/len(spec["anchors"]),"precision_pct":100*correct/emitted if emitted else None,
              "all_candidate_rows":len(r["rows"]),"checks":checks,"unscored_source_candidates":unscored,
              "holds":r["holds"],"facts_created":facts,"primary_unchanged":unchanged,"operation":op})
    return {"scope":"Source mounted/independent archive restore. Numerator and denominator only; selected mixed-number regions; no units or whole dimension, no general scan qualification. Page 2 development/post-discovery review, page 3 freshly frozen same-document selected anchors.", "results":output}
if __name__=="__main__":
    a=argparse.ArgumentParser()
    for k in ("root","work","output"):a.add_argument("--"+k,type=Path,required=True)
    q=a.parse_args();r=score(q.root,q.work);q.output.write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
    print([(x["file"],x["correct"],x["expected"],x["precision_pct"],x["recall_pct"]) for x in r["results"]])
