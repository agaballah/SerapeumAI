"""Verify actual restored source curves and dimension labels; no geometry invention."""
import hashlib,json,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.application.services.pdfium_path_coordinates import read_projected_page
from tools.benchmark_pdf_dimension_relationships import score_relationships

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(base):
    m=Path("benchmark/manifests")
    prior=json.loads((m/"GENERAL_PDF_OUTLINED_EV257_RESULT.json").read_text())
    specs={r["operation"]["file"]:r["oracle"] for r in prior["results"]}
    specs["KYTC_RPM100.pdf"]=json.loads((m/"GENERAL_PDF_KYTC_RPM100_EV268_EXPECTED.json").read_text())
    specs["PBOT_P540.pdf"]=json.loads((m/"GENERAL_PDF_PBOT_P540_EV269_EXPECTED.json").read_text())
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
        w=read_pdfium_written_page(archive,sha(p),1);g=discover_dimension_relationships(geo,w);assert g["status"]=="SOURCE_RELATIONSHIPS_CAPTURED" and not g["can_govern_quantity"]
        box=geo["page_frame"]["box"];paths={q["source_occurrence"]:q for q in geo["paths"]};checked=set()
        def verify(marker):
            if marker.get("marker_type") not in ("OBSERVED_CURVED_STROKE_ARROW","OBSERVED_CURVED_HALF_ARROW"):return
            ids=marker["source_occurrences"];assert ids==[q["source_occurrence"] for q in marker["source_cubic_paths"]]
            for curve in marker["source_cubic_paths"]:
                loc=curve["source_occurrence"];q=paths[loc]
                assert q["stroke"] and not q["fill_mode"] and [z[1] for z in q["points"]]==[2,1,1,1]
                assert curve["points"]==[[v[2]-box[0],box[3]-v[3]] for v in q["points"]]
            checked.add(tuple(ids))
        for q in g["relationships"]:
            assert not q["can_govern_quantity"]
            for pair in q.get("arrow_pairs",[]):
                for marker in pair:verify(marker)
            for link in q.get("source_interval_leader",[]):verify(link["marker"])
        s=score_relationships(g,spec)
        direct=base/("ky-score.json" if p.name=="KYTC_RPM100.pdf" else "pbot-score.json")
        if p.name in ("KYTC_RPM100.pdf","PBOT_P540.pdf"):assert s["checks"]==json.loads(direct.read_text())["checks"]
        # Source literal and raw glyph indices retained even where no
        # dimension relationship can be accepted.
        marks=[q for q in w["candidates"] if q.get("inch_mark_source_spelling")=="PAIRED_ASCII_APOSTROPHES"]
        for q in marks:
            assert "''" in q["literal"] and any(v["literal"]=="'" for v in q["source_glyph_boxes"])
        compact={k:v for k,v in s.items() if k not in ("held_all","unscored_emitted")}
        results.append({"file":p.name,"operation":op,"source_manifest_sha256":g["source_manifest_sha256"],"score":compact,
                        "paired_apostrophe_source_labels":len(marks),"native_curve_marker_groups_verified":len(checked),
                        "native_curve_source_occurrences_verified":len({x for group in checked for x in group}),
                        "geometry_paths":geo["path_count"],"unscored_emitted_count":len(s["unscored_emitted"]),
                        "held_count":len(s["held_all"])})
        c.close();print(p.name,s["correct"],s["expected"],s["scoped_precision_pct"],len(checked),len(marks),flush=True)
    return results

if __name__=="__main__":
    r=run(Path(sys.argv[1]).resolve());Path(sys.argv[2]).write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
