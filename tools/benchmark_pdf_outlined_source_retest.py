"""Audit independently restored PDF native geometry and separate OCR-only labels.
Frozen publisher anchor locations are scoring only, never used by extractors.
"""
import json,math,sqlite3,hashlib,sys
from pathlib import Path
from types import SimpleNamespace
from src.application.services.pdfium_path_coordinates import read_projected_page
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from tools.benchmark_pdf_dimension_relationships import score_relationships

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def source_point(q,spec):
    x,y=[v*spec["display_to_pdf_points"] for v in q]
    if spec["rotation"]==90:return [y,spec["display_image_72dpi"][0]-x]
    if spec["rotation"]==0:return [x,y]
    raise ValueError("Unsupported oracle rotation")
def endpoint_error(pts,expected):
    return min(max(math.dist(pts[i],expected[i]) for i in (0,1)),max(math.dist(pts[i],expected[1-i]) for i in (0,1)))
def geometry_score(projected,spec,review=None):
    b=projected["page_frame"]["box"];w={"source_sha":projected["source_sha256"],"page_no":projected["page_no"],"page_frame":{"page_box":[0,0,b[2]-b[0],b[3]-b[1]],"rotation_degrees":projected["page_frame"]["rotation"]},"coordinate_frame":"unrotated_source","candidates":[]}
    g=discover_dimension_relationships(projected,w);valid=[r for r in g.get("relationships",[]) if r.get("geometry_class")=="PAINTED_NOTCHED_ARROW_SHAFT" and r.get("distinct_arrow_geometry_pairs")==1 and all(r["extension_candidates"])]
    checks=[];used=set();seen=set(x["source_occurrence"] for x in projected["paths"])
    if review and review.get("status")=="OCR_CANDIDATES_UNVERIFIED":
        assert review["source_manifest_sha256"]==projected["chunk_set_sha256"]
        for o in review["observations"]:
            assert set(o["source_path_occurrences"]).issubset(seen)
            assert set(o["shaft"]["arrow_source_occurrences"]).issubset(seen)
            assert "source_char_range" not in o and not review["can_govern_quantity"]
    for a in spec["anchors"]:
        ep=[source_point(k,spec) for k in a["endpoint_90dpi"]]
        geom=[(i,endpoint_error(r["shaft"]["points"],ep)) for i,r in enumerate(valid) if endpoint_error(r["shaft"]["points"],ep)<=2]
        ok=len(geom)==1 and geom[0][0] not in used
        if ok:used.add(geom[0][0])
        ocr=[];decision=None
        if ok and review and review.get("status")=="OCR_CANDIDATES_UNVERIFIED":
            i=geom[0][0];axis=valid[i]["shaft"]["axis"]
            decision=next((q for q in review.get("structured_review_decisions",[]) if q["shaft_index"]==i),None)
            disp_axis=(1-axis) if spec["rotation"]==90 else axis
            initial=-90 if disp_axis==1 else 0
            region=[v*spec["display_to_pdf_points"]*review["render_dpi"]/72 for v in a["label_region_90dpi"]]
            for row in review["observations"]:
                if row["shaft_index"]!=i:continue
                x,y,X,Y=row["source_bbox_px"];cx,cy=(x+X)/2,(y+Y)/2
                if region[0]<=cx<=region[2] and region[1]<=cy<=region[3] and row["raw_text"]:
                    ocr.append({"text":row["raw_text"],"rotation":row["rotation_degrees"],"primary_orientation":row["rotation_degrees"]==initial,"side":row["side"],"source_bbox_px":row["source_bbox_px"],"source_paths":row["source_path_occurrences"],"structured_candidate":row.get("structured_review_candidate")})
        primary=[x for x in ocr if x["primary_orientation"]]
        norm=lambda x:" ".join(x.split())
        exact=len(primary)==1 and norm(primary[0]["text"])==norm(a["literal"])
        decision_literal=decision.get("literal") if decision else None
        decision_in_region=bool(decision_literal and any((t.get("structured_candidate") or {}).get("literal")==decision_literal for t in ocr))
        checks.append({"source":a,"geometry_match":ok,"structured_decision":decision,"structured_decision_in_region":decision_in_region,"structured_exact":decision_in_region and norm(decision_literal)==norm(a["literal"]),"geometry_candidates":geom,"primary_ocr_exact":exact,"ocr_observations":ocr,"exploratory_any_orientation_match":any(norm(t["text"])==norm(a["literal"]) for t in ocr)})
    observed=sum(bool([x for x in r["ocr_observations"] if x["primary_orientation"]]) for r in checks)
    correct=sum(r["primary_ocr_exact"] for r in checks)
    return {"scope":"Exact painted notched-arrow shaft plus observed extensions; endpoint tolerance 2pt fixed from prior score. Separate OCR label candidate score, one nonempty primary orientation in predeclared label region must match literal exactly after whitespace normalization. Unenumerated geometry not counted as false or true. Alternate OCR is not merged into primary or native source.","geometry_correct":sum(x["geometry_match"] for x in checks),"expected":len(checks),"geometry_all_candidates":len(valid),"primary_ocr_correct":correct,"primary_ocr_nonempty":observed,"primary_ocr_precision_pct":100*correct/observed if observed else None,"primary_ocr_recall_pct":100*correct/len(checks),"exploratory_any_orientation_matches":sum(x["exploratory_any_orientation_match"] for x in checks),"structured_review_correct":sum(x["structured_exact"] for x in checks),"structured_review_nonempty":sum(x["structured_decision_in_region"] for x in checks),"checks":checks}

def audit(root,work,op,spec):
    p=root/op["file"];assert sha(p)==spec["source_sha256"] and op["independent_restore_exact"]
    project=next(q for q in work.glob("project_"+op["expected_sha256"][:12]+"_*") if not q.name.endswith("__original"))
    dbp=next(project.rglob("*.sqlite3"));c=sqlite3.connect(dbp.resolve().as_uri()+"?mode=ro",uri=True);c.row_factory=sqlite3.Row
    assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
    vid,rel=c.execute('select file_version_id,archive_relpath from file_versions').fetchone();archive=project/'.serapeum'/rel;assert sha(archive)==sha(p)
    d=SimpleNamespace(execute=c.execute,root_dir=str(dbp.parent),project_id=project.name)
    projected=read_projected_page(d,vid,1);assert projected["status"]=="PROJECTED_SOURCE_PATHS"
    m=json.loads(c.execute('select metadata_json from pdf_pages').fetchone()[0]);review=m.get("pdf_outlined_dimension_review")
    w=read_pdfium_written_page(archive,sha(p),1);g=discover_dimension_relationships(projected,w);native=score_relationships(g,spec)
    geometry=geometry_score(projected,spec,review)
    # No loss of native or OCR text; candidate stays within metadata only.
    t=c.execute('select text_content from pdf_pages').fetchone()[0];n=m["text_layer_evidence"]["native"];assert hashlib.sha256(t[n["char_start"]:n["char_end"]].encode()).hexdigest()==n["sha256_utf8"]
    if review:assert not review.get("can_govern_quantity",False)
    c.close();return {"operation":op,"oracle":spec,"native_relationship_score":native,"outlined_geometry_and_ocr_score":geometry,"candidate_status":review.get("status") if review else None,"candidate_geometry_shafts":review.get("geometry_shafts") if review else None,"candidate_metadata_sha256":hashlib.sha256(json.dumps(review,sort_keys=True,ensure_ascii=False).encode()).hexdigest() if review else None}

if __name__=="__main__":
    root=Path(sys.argv[1]);out=Path(sys.argv[2]);m=Path("benchmark/manifests")
    outdata=[]
    for o in json.loads((root/"retest-op.json").read_text()):
        name=Path(o["file"]).stem;s=json.loads((m/("GENERAL_PDF_"+name+"_EXPECTED.json")).read_text())
        r=audit(root,root/"retest-mounted",o,s);outdata.append(r)
    if (root/"holdout-op.json").exists():
        o=json.loads((root/"holdout-op.json").read_text());s=json.loads((root/"F1016-expected.json").read_text())
        outdata.append(audit(root,root/"holdout-mounted",o,s))
    out.write_text(json.dumps({"results":outdata},indent=2,ensure_ascii=False)+"\n")
    for r in outdata:
        x=r["native_relationship_score"];y=r["outlined_geometry_and_ocr_score"];print(r["operation"]["file"],"native",x["correct"],x["expected"],"geometry",y["geometry_correct"],"ocr",y["primary_ocr_correct"],y["primary_ocr_nonempty"],y["exploratory_any_orientation_matches"],flush=True)
