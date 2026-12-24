"""Measure a single source-localized OCR review lane on restored originals.

Frozen regions are only a scoring oracle. No union of candidate passes.
Whitespace and bidi formatting are normalized consistently. Arabic diacritic
scope is separately declared on the fresh publisher rope diagram.
"""
import json,sqlite3,hashlib,math,re,sys,unicodedata
from pathlib import Path
from src.engine.extractors.localized_ocr import _select
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s,base_arabic=False):
    v=unicodedata.normalize("NFKC",s)
    v="".join(c for c in v if c not in "\u200e\u200f\u061c" and not(base_arabic and 0x064B<=ord(c)<=0x065F))
    return " ".join(v.split()).casefold()
def is_arabic(text):return sum(0x0600<=ord(c)<=0x06ff and c.isalpha() for c in text)>sum(c.isalpha() and ord(c)<128 for c in text)
def score(words,w,h,spec,source_scope=False):
    dims=spec.get("reference_dimensions",spec.get("display_size_px"));checks=[]
    for z in spec["anchors"]:
        b=[v*(w/dims[0] if i%2==0 else h/dims[1]) for i,v in enumerate(z["bbox_px"])]
        found=[q for q in words if b[0]<=(q["bbox_px"][0]+q["bbox_px"][2])/2<=b[2] and b[1]<=(q["bbox_px"][1]+q["bbox_px"][3])/2<=b[3]]
        angles={v.get("angle",0) for v in found}
        # One orientation per closed label region; conflicting orientations
        # are not reordered into an allegedly exact text observation.
        if len(angles)>1:observed=" ".join(q["text"] for q in found);ambiguous=True
        else:
            ambiguous=False
            angle=next(iter(angles),0);theta=math.radians(angle)
            rtl=is_arabic(" ".join(q["text"] for q in found))
            def key(q):
                a=q["bbox_px"];x,y=(a[0]+a[2])/2,(a[1]+a[3])/2
                return (-1 if rtl else 1)*(math.cos(theta)*x+math.sin(theta)*y)
            observed=" ".join(q["text"] for q in sorted(found,key=key)) if source_scope else " ".join(q["text"] for q in found)
        checks.append({"anchor":z,"observed":observed,"mixed_orientation_hold":ambiguous,"exact":not ambiguous and norm(observed)==norm(z["literal"]),
                       "base_arabic_exact":not ambiguous and norm(observed,True)==norm(z["literal"],True)})
    pos=[q for q in checks if q["anchor"]["literal"]];neg=[q for q in checks if not q["anchor"]["literal"]]
    n=len(pos);o=sum(bool(q["observed"]) for q in pos);ok=sum(q["exact"] for q in pos)
    fam={}
    for name in sorted({q["anchor"].get("family","labels") for q in pos}):
        v=[q for q in pos if q["anchor"].get("family","labels")==name];fam[name]={"expected":len(v),"correct":sum(q["exact"] for q in v),"nonempty":sum(bool(q["observed"]) for q in v)}
    return {"expected":n,"observed":o,"correct":ok,"recall_pct":100*ok/n if n else None,"precision_pct":100*ok/o if o else None,
            "base_arabic_correct":sum(q["base_arabic_exact"] for q in pos),"negative_regions":len(neg),"false_positive_negative_regions":sum(bool(q["observed"]) for q in neg),
            "family_scores":fam,"checks":checks}
def find_db(work,op):
    p=next(q for q in work.glob("project_"+op["expected_sha256"][:12]+"_"+op["extension"][1:]+"_*") if not q.name.endswith("__original"))
    c=sqlite3.connect(next(p.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True);assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
    return c
def verify_source_pixels(source,op,m,local,pass_):
    from PIL import Image
    if source.suffix.lower()==".pdf":
        import pypdfium2
        if pass_.get("localized_line_review"):
            dpi=pass_["source_render"]["render_dpi"]
        else:dpi=(m.get("ocr_regions") or {}).get("render_dpi",150)
        with pypdfium2.PdfDocument(source) as doc:
            pg=doc[0];bitmap=pg.render(scale=dpi/72)
            try:rgb=bitmap.to_pil().convert("RGB").copy()
            finally:bitmap.close();pg.close()
    else:
        with Image.open(source) as im:
            if m.get("ocr_canvas_receipt"):
                rgba=im.convert("RGBA")
                assert hashlib.sha256(rgba.getchannel("A").tobytes()).hexdigest()==m["ocr_canvas_receipt"]["source_alpha_sha256"]
                rgb=Image.alpha_composite(Image.new("RGBA",rgba.size,(255,255,255,255)),rgba).convert("RGB")
            else:rgb=im.convert("RGB")
    assert hashlib.sha256(rgb.tobytes()).hexdigest()==local["rgb_pixel_sha256"]
    cached={};verified=0
    for line in local.get("lines",[]):
        if line["source_crop_px"] is not None:crop=rgb.crop(line["source_crop_px"])
        else:
            key=(line["angle"],tuple(line["scaled_source"]))
            if key not in cached:
                im=rgb.resize(key[1],Image.Resampling.LANCZOS) if key[1]!=rgb.size else rgb
                cached[key]=im.rotate(key[0],expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC) if key[0] else im
            crop=cached[key].crop(line["detection_crop_px"])
        assert hashlib.sha256(crop.tobytes()).hexdigest()==line["crop_rgb_sha256"]
        verified+=1
    return {"source_rgb_sha256":local["rgb_pixel_sha256"],"verified_crop_pixel_hashes":verified,"alpha_canvas":m.get("ocr_canvas_receipt")}

def each(work,op,spec,source):
    if not op["independent_restore_exact"]:return {"operation":op,"status":"OPERATING_HOLD"}
    c=find_db(work,op);row=c.execute("select metadata_json from pdf_pages where page_no=?",(spec.get("page",1),)).fetchone()
    if not row:c.close();return {"operation":op,"status":"NO_RESTORED_PAGE"}
    m=json.loads(row[0]);c.close();primary=m.get("ocr_regions") or {};w,h=primary.get("width",m.get("width")),primary.get("height",m.get("height"))
    results={}
    if w and h:results["primary"]=score(primary.get("words",[]),w,h,spec)
    # Source image local pass, low-density PDF pass, or high-density scan nested in sparse review.
    for q in (m.get("ocr_candidates") or {}).get("passes",[]):
        local=q if q.get("strategy")=="SOURCE_LOCALIZED_LINES" else q.get("localized_line_review")
        if not local:continue
        original_words,holds=_select(local.get("lines",[]))
        verified=verify_source_pixels(source,op,m,local,q) if local.get("rgb_pixel_sha256") else None
        # For a high-density scan, original line words remain on its native
        # supplemental canvas; use that exact frame, not scaled primary pixels.
        sw,sh=local["width"],local["height"]
        raw_stored=local.get("words",[])
        if q.get("localized_line_review"):
            persisted=[{**{k:v for k,v in x.items() if k!="source_render_bbox_px"},"bbox_px":x["source_render_bbox_px"]} for x in raw_stored]
        else:persisted=raw_stored
        results["localized_persisted"]=score(persisted,sw,sh,spec,True)
        results["localized_final_selector_replay"]=score(original_words,sw,sh,spec,True)
        results["localized_receipt"]={"schema":local["schema"],"status":local["status"],"source_rgb_sha256":local["rgb_pixel_sha256"],
          "selected_word_count":len(persisted),"raw_line_count":len(local.get("lines",[])),"selector_replay_word_count":len(original_words),
          "passes":local.get("passes",[]),"holds_count":len(holds),"replay_matches_persisted":original_words==persisted,
          "authority":local["authority"],"source_pixels":[sw,sh],"independent_pixel_verification":verified}
        break
    return {"operation":op,"source":spec,"scores":results}
def main(root,out,old_corpus):
    data=[]
    s=json.loads(Path("benchmark/manifests/NEW_CORPUS_RASTER_EV253_EXPECTED.json").read_text())
    sources={x["file"]:x for x in s["sources"]}
    for row in json.loads((root/"raster-primary.json").read_text())["results"]:
        op=row["operation"];data.append(each(root/"raster-mounted",op,sources[op["file"]],old_corpus/op["file"]))
    for op in json.loads((root/"fresh-op.json").read_text()):
        ref={"rope-ar.png":"rope-ar-expected.json","rifai.jpg":"rifai-expected.json","WSDOT_F1064.pdf":"F1064-expected.json","F1062.pdf":"F1062-expected.json","block-ar.png":"block-ar-expected.json","npl-ar.png":"npl-ar-expected.json"}[op["file"]]
        spec=json.loads((root/ref).read_text());data.append(each(root/"fresh-mounted",op,spec,root/op["file"]))
    out.write_text(json.dumps({"scope":"Closed-region scoring on exact restored source. Primary text unchanged; one deterministic selected word lane separate from raw alternatives. Final selector replay does not rerun OCR; fresh sources actual final source path. Mixed orientations held. Negative controls are not a full false-positive inventory.","results":data},indent=2,ensure_ascii=False)+"\n")
    for r in data:
        print(r["operation"]["file"],{k:(v["correct"],v["expected"],v["observed"],v["false_positive_negative_regions"]) for k,v in r.get("scores",{}).items() if "correct" in v},flush=True)
if __name__=="__main__":main(*map(Path,sys.argv[1:]))
