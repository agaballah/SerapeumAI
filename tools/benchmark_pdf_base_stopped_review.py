"""Score restored, source-linked outlined dimension candidates against frozen render."""
import hashlib,json,math,sqlite3
from pathlib import Path
from types import SimpleNamespace
from src.application.services.pdfium_path_coordinates import read_projected_page
from src.engine.extractors.pdf_base_stopped_dimensions import discover
from tools.benchmark_pdf_outlined_source_retest import source_point,endpoint_error


def audit(work,source,oracle):
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    assert digest==oracle["source_sha256"]
    op=next(x for x in json.loads((work/"operation-results.json").read_text()) if x["file"]==source.name)
    assert op["independent_restore_exact"]
    project=next(p for p in work.glob("project_"+digest[:12]+"_*") if not p.name.endswith("__original"))
    db=next(project.rglob("*.sqlite3"));c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True);c.row_factory=sqlite3.Row
    assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
    vid,rel=c.execute("select file_version_id,archive_relpath from file_versions").fetchone()
    assert hashlib.sha256((project/".serapeum"/rel).read_bytes()).hexdigest()==digest
    g=read_projected_page(SimpleNamespace(execute=c.execute,root_dir=str(db.parent),project_id=project.name),vid,1)
    raw=discover(g);m=json.loads(c.execute("select metadata_json from pdf_pages").fetchone()[0])
    r=m.get("pdf_outlined_dimension_review") or {};source_paths={p["source_occurrence"] for p in g["paths"]}
    observations=[o for o in r.get("observations",[]) if o.get("shaft",{}).get("geometry_class","").startswith("BASE_STOPPED_TRIANGLE")]
    if observations:assert r["source_manifest_sha256"]==g["chunk_set_sha256"] and not r["can_govern_quantity"]
    for o in observations:
        s=o["shaft"]
        assert set(o["source_path_occurrences"]).issubset(source_paths) and "source_char_range" not in o
        assert not s["interval_is_painted_shaft"] and not s["can_govern_quantity"]
        assert all(p["source_occurrence"] in source_paths for p in s["source_shaft_parts"])
        assert all(p["source_occurrence"] in source_paths for pair in s["arrow_pairs"] for p in pair)
        assert all(p["source_occurrence"] in source_paths for ends in s["extension_candidates"] for p in ends)
    used=set();checks=[]
    for a in oracle["anchors"]:
        ep=[source_point(x,oracle) for x in a["endpoint_90dpi"]]
        hits=[i for i,q in enumerate(raw) if endpoint_error(q["arrow_tip_interval"],ep)<=2]
        geometry=len(hits)==1 and hits[0] not in used
        candidates=[]
        if geometry:
            used.add(hits[0]);q=raw[hits[0]]
            matches=[o for o in observations if o["shaft"]["arrow_tip_interval"]==q["arrow_tip_interval"]]
            for o in matches:
                box=o["source_bbox_px"];cx,cy=(box[0]+box[2])/2,(box[1]+box[3])/2
                region=[v*oracle["display_to_pdf_points"]*r["render_dpi"]/72 for v in a["label_region_90dpi"]]
                if region[0]<=cx<=region[2] and region[1]<=cy<=region[3]:candidates.append(o)
        values={d["literal"] for o in candidates for d in r.get("structured_review_decisions",[]) if d["shaft_index"]==o["shaft_index"] and d["literal"]}
        literal=next(iter(values)) if len(values)==1 else None
        checks.append({"id":a["id"],"expected":a["literal"],"geometry_match":geometry,"review_literal":literal,
            "correct":literal==a["literal"],"raw_text":[p["raw_text"] for p in candidates],"source_occurrences":[p["source_path_occurrences"] for p in candidates]})
    correct=sum(x["correct"] for x in checks);emitted=sum(bool(d["literal"]) for d in r.get("structured_review_decisions",[]) if any(o["shaft_index"]==d["shaft_index"] for o in observations))
    c.close()
    return {"file":source.name,"source_sha256":digest,"oracle_scope":oracle["scope"],"operation":op,"geometry_expected":len(checks),"geometry_correct":sum(x["geometry_match"] for x in checks),"geometry_all":len(raw),
        "structured_correct":correct,"structured_all":emitted,"recall_pct":100*correct/len(checks),"precision_pct":100*correct/emitted if emitted else None,"checks":checks,"candidate_status":r.get("status"),
        "metadata_sha256":hashlib.sha256(json.dumps(r,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}
