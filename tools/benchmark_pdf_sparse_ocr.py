"""Measure native-density sparse PDF OCR against predeclared source anchors."""
import hashlib,json,sqlite3,sys,unicodedata
from pathlib import Path


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def norm(s):
    return " ".join(unicodedata.normalize("NFC",s).replace("′","'").replace("’","'").replace("″",'"').replace("“",'"').replace("”",'"').split())


def evaluate(root):
    work=root/"mounted-ev240"
    previous=json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/GENERAL_OCR_FRACTION_SOURCE_EV232_RESULT.json").read_text())
    results=[]
    for i,receipt in enumerate(json.loads((work/"result.json").read_text())):
        op=receipt["operation"];spec=previous["fresh_distinct_source_challenges"][i]["oracle"];filename=op["file"]
        project=next(p for p in work.glob("project_*_"+Path(filename).stem) if not p.name.endswith("__original"))
        dbpath=next(project.rglob("*.sqlite3"))
        with sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone()[0]=="ok" and not db.execute("pragma foreign_key_check").fetchall()
            rel,=db.execute("select archive_relpath from file_versions").fetchone()
            assert sha(project/".serapeum"/rel)==op["expected_sha256"]
            text,raw=db.execute("select text_content,metadata_json from pdf_pages").fetchone()
            m=json.loads(raw);c=next(a for a in m["ocr_candidates"]["passes"] if a["strategy"]=="PDF_NATIVE_DENSITY_SPARSE")
            assert c["source_sha256"]==op["expected_sha256"] and c["physical_page_no"]==1 and c["authority"]=="OCR_REVIEW_ONLY"
            assert c["source_render"]["rgb_pixel_sha256"]==receipt["render_parity"]["300"][1]
            assert m["ocr_candidates"]["baseline_unchanged"]
            assert m["text_layer_evidence"]["ocr"]["status"]=="OCR_REVIEW_ONLY"
        assert op["archive_exact"] and op["independent_restore_exact"] and spec["pdf_sha256"]==receipt["original_sha256"]
        w,h=spec["image_size"];checks={}
        for label,words,key,W,H in (("primary",m["ocr_regions"]["words"],"bbox_px",m["ocr_regions"]["width"],m["ocr_regions"]["height"]),("sparse",c["words"],"source_render_bbox_px",c["source_render"]["width"],c["source_render"]["height"])):
            rows=[]
            for a in spec["anchors"]:
                x,y,X,Y=a["box"]
                seen=[v for v in words if x<=((v[key][0]+v[key][2])/2)*w/W<=X and y<=((v[key][1]+v[key][3])/2)*h/H<=Y]
                obs=" ".join(v["text"] for v in sorted(seen,key=lambda v:v[key][0]))
                rows.append({"anchor":a,"observed":obs,"exact":norm(obs)==norm(a["expected"]),"source_boxes":[v[key] for v in seen]})
            checks[label]={"expected":len(rows),"correct":sum(x["exact"] for x in rows),"emitted":sum(bool(x["observed"]) for x in rows),"checks":rows}
        results.append({**receipt,"source_url":spec["source_url"],"oracle":spec,"metrics":checks,"candidate_words":len(c["words"])})
    return results


if __name__=="__main__":
    result=evaluate(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print([(r["operation"]["file"],r["metrics"]["primary"]["correct"],r["metrics"]["sparse"]["correct"]) for r in result])
