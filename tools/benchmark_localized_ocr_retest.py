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
def unified_mounted_batch(root,work,batch_path,out):
    """Use the same restored project receipts, without mounting again."""
    from tools.run_successor_operation import qualification_batch_inputs
    m=json.loads(Path("benchmark/manifests/PUBLIC_CORPUS_ACCURACY_SCORECARD.json").read_text())["general_qualification"]["qualification_matrix_v2"]
    batch=json.loads(batch_path.read_bytes());inputs=qualification_batch_inputs(batch,root,m)
    receipts={r["file"]:r for r in json.loads((work/"operation-results.json").read_text())}
    data=[]
    for entry in inputs:
        op=receipts.get(entry["file"])
        if not op:continue
        assert op["expected_sha256"]==entry["sha256"] and op["qualification_freeze"]["batch_sha256"]==sha(batch_path)
        spec=json.loads((root/entry["oracle_file"]).read_bytes())
        # A09 outlined geometry-linked review belongs to B01, not generic
        # localized OCR; plain native or outlined OCR literal scoring only.
        data.append(each(work,op,spec,root/entry["file"]))
    out.write_text(json.dumps({"scope":"Exact restored sources; literal primary/localized candidate region diagnostic, no candidate union. Selected regions not final qualification.","batch_sha256":sha(batch_path),"results":data},indent=2,ensure_ascii=False)+"\n")


def _canvas_study(args):
    """Independent complete-canvas OCR diagnostic, never oracle crops."""
    import os,time,io
    from PIL import Image
    from src.engine.extractors import local_ocr
    from src.engine.extractors.image_extractor import _ocr_canvas
    from src.infra.adapters.pdfium_page_reader import PdfiumDocument
    from tools.run_successor_operation import score_literal_regions
    root,row,mode,data_dir,data_hashes,psm=args
    os.environ["TESSDATA_PREFIX"]=str(data_dir)
    p=root/row["file"];a=json.loads((root/row["oracle_file"]).read_bytes())
    start=time.monotonic()
    base={"file":p.name,"mode":mode,"psm":psm,"source_sha256":row["sha256"],"oracle_sha256":row["oracle_sha256"],"language_data_sha256":data_hashes,"language":"eng+ara"}
    try:
        if p.suffix.lower()==".pdf":
            doc=PdfiumDocument(p);page=doc[a.get("page",1)-1]
            try:rgb=Image.open(io.BytesIO(page.get_pixmap(dpi=150).tobytes("png"))).convert("RGB")
            finally:page.close();doc.close()
        else:
            with Image.open(p) as im:rgb,_=_ocr_canvas(im)
        _,tsv=local_ocr._recognize_text_and_regions(rgb,"eng+ara",timeout=40,psm=psm)
        try:w=local_ocr._parse_regions(tsv,rgb.width,rgb.height)
        except ValueError as exc:
            if str(exc)!="No OCR word regions":raise
            w=[]
        dims=a["reference_dimensions"];sc=(rgb.width/dims[0],rgb.height/dims[1])
        score_=score_literal_regions(a["anchors"],w,sc,typography_quotes=True,complete_scope=a.get("complete_literal_region_scope",False))
        return {**base,"pixel_sha256":hashlib.sha256(rgb.tobytes()).hexdigest(),"canvas":list(rgb.size),"tsv_sha256":hashlib.sha256(tsv.encode()).hexdigest(),"score":score_,"seconds":round(time.monotonic()-start,2)}
    except Exception as e:return {**base,"hold":str(e)[:200]}


def compare_language_data(root,batch_path,fast,best,out):
    """Predeclared 2x2 diagnostic: actual source canvas, fast/best x PSM3/11.

    Results remain separate lanes. No favorable candidate union, automatic
    model adoption, or final holdout tuning is permitted.
    """
    from concurrent.futures import ProcessPoolExecutor,as_completed
    from tools.run_successor_operation import qualification_batch_inputs
    matrix=json.loads(Path("benchmark/manifests/PUBLIC_CORPUS_ACCURACY_SCORECARD.json").read_text())["general_qualification"]["qualification_matrix_v2"]
    manifest=json.loads(batch_path.read_bytes())
    if manifest["purpose"]=="holdout":raise ValueError("Language-data comparison on a sealed holdout forbidden")
    rows=qualification_batch_inputs(manifest,root,matrix)
    configs={"fast":fast,"best":best};hashes={n:{l:sha(p/(l+".traineddata")) for l in ("eng","ara")} for n,p in configs.items()}
    args=[(root,r,n,configs[n],hashes[n],psm) for n in configs for psm in (3,11) for r in rows]
    results=[]
    if out.exists():
        prior=json.loads(out.read_bytes());assert prior["batch_sha256"]==sha(batch_path) and prior["language_data_sha256"]==hashes
        results=list(prior["results"])
    done={(r["file"],r["mode"],r["psm"]) for r in results}
    with ProcessPoolExecutor(max_workers=3) as pool:
        jobs=[pool.submit(_canvas_study,a) for a in args if (a[1]["file"],a[2],a[5]) not in done]
        for f in as_completed(jobs):
            r=f.result();results.append(r)
            out.write_text(json.dumps({"batch_sha256":sha(batch_path),"language_data_sha256":hashes,"scope":"Development full source canvas diagnostics only; independent lanes, no union/adoption; complete and selected region scopes distinguished.","results":results},indent=2,ensure_ascii=False)+"\n")
            score_=r.get("score",{});print(r["mode"],r["psm"],r["file"],score_.get("correct"),score_.get("expected"),score_.get("precision_pct"),r.get("hold"),flush=True)


if __name__=="__main__":
    if sys.argv[1]=="--unified-batch":unified_mounted_batch(*map(Path,sys.argv[2:]))
    elif sys.argv[1]=="--compare-language-data":compare_language_data(*map(Path,sys.argv[2:]))
    else:main(*map(Path,sys.argv[1:]))
