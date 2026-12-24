"""Verify native qualifier and leader association on restored originals."""
import hashlib,json,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.application.services.pdfium_path_coordinates import read_projected_page
from tools.benchmark_pdf_dimension_relationships import score_relationships

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main(base):
    manifest=Path("benchmark/manifests")
    previous=json.loads((manifest/"GENERAL_PDF_OUTLINED_EV257_RESULT.json").read_text())
    specs={x["operation"]["file"]:x["oracle"] for x in previous["results"]}
    specs["KYTC_RPM100.pdf"]=json.loads((manifest/"GENERAL_PDF_KYTC_RPM100_EV268_EXPECTED.json").read_text())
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
        projected=read_projected_page(d,vid,1);assert projected["status"]=="PROJECTED_SOURCE_PATHS"
        w=read_pdfium_written_page(archive,sha(p),1);g=discover_dimension_relationships(projected,w)
        assert g["status"]=="SOURCE_RELATIONSHIPS_CAPTURED" and not g["can_govern_quantity"]
        expected_ids={q["source_occurrence"] for q in projected["paths"]}
        evidence=[]
        for q in g["relationships"]:
            if q["status"]!="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY":continue
            for l in q["label_candidates"]:
                if l.get("source_dimension_qualifier"):
                    k=l["source_dimension_qualifier"]
                    assert not k["can_govern_quantity"] and k["source_char_range"][0]==l["source_char_range"][1]
                    for v in k["source_glyph_boxes"]:assert k["source_char_range"][0]<=v["source_char_index"]<k["source_char_range"][1]
                    evidence.append({"label":l,"geometry_class":q.get("geometry_class"),"source_label_leader":q.get("source_label_leader")})
            for v in q.get("source_label_leader",[]):
                assert v["leader"]["source_occurrence"] in expected_ids and v["dot"]["source_occurrence"] in expected_ids
        s=score_relationships(g,spec)
        assert all(not r.get("can_govern_quantity") for r in g["relationships"])
        direct=base/(p.stem if p.name!="KYTC_RPM100.pdf" else "")/("score.json" if p.name!="KYTC_RPM100.pdf" else "ky-score.json")
        prior_direct=json.loads(direct.read_text())
        assert s["checks"]==prior_direct["checks"],"direct/mounted candidate discrepancy"
        compact={k:v for k,v in s.items() if k not in ("held_all","unscored_emitted")}
        results.append({"file":p.name,"operation":op,"source_manifest_sha256":g["source_manifest_sha256"],"score":compact,
                        "qualifier_evidence":evidence,"native_paths":projected["path_count"],
                        "unscored_emitted_count":len(s["unscored_emitted"]),"held_count":len(s["held_all"])})
        c.close()
        print(p.name,s["correct"],s["expected"],s["scoped_precision_pct"],len(evidence),flush=True)
    return results
if __name__=="__main__":
    b=Path(sys.argv[1]).resolve();r=main(b);Path(sys.argv[2]).write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
