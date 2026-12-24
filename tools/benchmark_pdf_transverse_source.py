"""Independent mounted scoring of transverse labels and mixed outlined sources."""
import json,hashlib,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.engine.extractors.pdf_written_anchor import Hold
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.application.services.pdfium_path_coordinates import read_projected_page
from tools.benchmark_pdf_dimension_relationships import score_relationships
from tools.benchmark_pdf_outlined_source_retest import geometry_score

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(base):
    m=Path("benchmark/manifests")
    prior=json.loads((m/"GENERAL_PDF_OUTLINED_EV257_RESULT.json").read_text())
    specs={r["operation"]["file"]:r["oracle"] for r in prior["results"]}
    for n,f in [("KYTC_RPM100.pdf","GENERAL_PDF_KYTC_RPM100_EV268_EXPECTED.json"),
                ("PBOT_P540.pdf","GENERAL_PDF_PBOT_P540_EV269_EXPECTED.json"),
                ("Raleigh_S26.pdf","GENERAL_PDF_RALEIGH_S26_EV270_EXPECTED.json")]:
        specs[n]=json.loads((m/f).read_text())
    results=[]
    for op in json.loads((base/"op"/"operation-results.json").read_text()):
        p=base/"corpus"/op["file"];spec=specs[p.name]
        assert sha(p)==spec["source_sha256"] and op["archive_exact"] and op["independent_restore_exact"]
        project=next(q for q in (base/"op").glob("project_"+op["expected_sha256"][:12]+"_*") if not q.name.endswith("__original"))
        dbp=next(project.rglob("*.sqlite3"));c=sqlite3.connect(dbp.as_uri()+"?mode=ro",uri=True);c.row_factory=sqlite3.Row
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
        vid,rel=c.execute("select file_version_id,archive_relpath from file_versions").fetchone();archive=project/".serapeum"/rel
        assert sha(archive)==sha(p)
        d=SimpleNamespace(execute=c.execute,root_dir=str(dbp.parent),project_id=project.name)
        geo=read_projected_page(d,vid,1);assert geo["status"]=="PROJECTED_SOURCE_PATHS"
        md=json.loads(c.execute("select metadata_json from pdf_pages").fetchone()[0])
        native_hold=None
        try:w=read_pdfium_written_page(archive,sha(p),1)
        except Hold as e:
            native_hold=str(e);assert "No selectable native number" in native_hold
            b=geo["page_frame"]["box"]
            w={"source_sha":sha(p),"page_no":1,"page_frame":{"page_box":[0,0,b[2]-b[0],b[3]-b[1]],"rotation_degrees":geo["page_frame"]["rotation"]},
               "coordinate_frame":"pdf_crop_top_left_unrotated","candidates":[]}
        g=discover_dimension_relationships(geo,w);assert g["status"]=="SOURCE_RELATIONSHIPS_CAPTURED" and not g["can_govern_quantity"]
        s=score_relationships(g,spec)
        if p.name in ("KYTC_RPM100.pdf","PBOT_P540.pdf"):
            direct=base/("ky-score.json" if "KYTC" in p.name else "pbot-score.json")
            assert s["checks"]==json.loads(direct.read_text())["checks"]
        adj=[q for q in w["candidates"] if q.get("source_adjacent_word_boundary")]
        for q in adj:
            b=q["source_adjacent_word_boundary"]
            assert b["next_char_index"]==q["source_char_range"][1] and b["gap_pt"]>0 and not b["can_govern_quantity"]
        out={"file":p.name,"operation":op,"native_hold":native_hold,"source_manifest_sha256":g["source_manifest_sha256"],
             "score":{k:v for k,v in s.items() if k not in ("held_all","unscored_emitted")},
             "native_paths":geo["path_count"],"raw_text_source_boundary_observations":adj,
             "unscored_emitted_count":len(s["unscored_emitted"]),"held_count":len(s["held_all"]),
             "app_composition":md.get("composition"),"app_ocr_regions_status":(md.get("ocr_regions") or {}).get("status"),
             "outlined_review_status":(md.get("pdf_outlined_dimension_review") or {}).get("status")}
        if p.name=="WSDOT_F1012.pdf":
            out["outlined_geometry_ocr_score"]=geometry_score(geo,spec,md.get("pdf_outlined_dimension_review"))
        results.append(out);c.close();print(p.name,s["correct"],s["expected"],s["scoped_precision_pct"],native_hold,out["outlined_review_status"],flush=True)
    return results
if __name__=="__main__":
    r=run(Path(sys.argv[1]).resolve());Path(sys.argv[2]).write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
