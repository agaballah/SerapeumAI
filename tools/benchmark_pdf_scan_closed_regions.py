"""Frozen source label oracle vs separate persisted OCR passes, no union."""
import sqlite3,json,hashlib,sys
from pathlib import Path
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def score(words,w,h,spec):
    def norm(x):return " ".join(x.split())
    result=[]
    for a in spec["anchors"]:
        b=[v*(w/spec["display_size_px"][0] if i%2==0 else h/spec["display_size_px"][1]) for i,v in enumerate(a["bbox_px"])]
        eligible=[]
        for x in words:
            a0,a1,a2,a3=x["bbox_px"]
            if b[0]<=(a0+a2)/2<=b[2] and b[1]<=(a1+a3)/2<=b[3]:eligible.append(x["text"])
        t=" ".join(eligible);result.append({"source":a,"observed":t,"exact":norm(t)==norm(a["literal"])})
    n=len(result);obs=sum(bool(x["observed"]) for x in result);ok=sum(x["exact"] for x in result)
    return {"expected":n,"observed_nonempty":obs,"correct":ok,"recall_pct":100*ok/n,"precision_pct":100*ok/obs if obs else None,"checks":result}
def run(root,out):
    spec=json.loads((root/"F1064-expected.json").read_text());op=json.loads((root/"scan-holdout-op.json").read_text());assert sha(root/op["file"])==spec["source_sha256"] and op["independent_restore_exact"]
    p=next((root/"scan-holdout-mounted").glob("project_"+op["expected_sha256"][:12]+"_*"));db=sqlite3.connect(next(p.rglob("*.sqlite3")))
    assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
    m=json.loads(db.execute("select metadata_json from pdf_pages").fetchone()[0]);primary=m["ocr_regions"];scores={"primary":score(primary["words"],primary["width"],primary["height"],spec)}
    for n,r in enumerate((m.get("ocr_candidates") or {}).get("passes",[])):
        if r["status"]=="UNVERIFIED":scores[f'{n}_{r.get("strategy","candidate")}']=score(r["words"],primary["width"],primary["height"],spec)
    out.write_text(json.dumps({"scope":"Distinct publisher scan; actual app source PDF intake and restore. One label region, exact normalized whitespace; independent passes scored separately, no union.","oracle":spec,"operation":op,"scores":scores},indent=2,ensure_ascii=False)+"\n")
    print({k: (v["correct"],v["expected"],v["observed_nonempty"]) for k,v in scores.items()})
if __name__=="__main__":run(*map(Path,sys.argv[1:]))
