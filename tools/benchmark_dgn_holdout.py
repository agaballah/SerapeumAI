"""Score predeclared independent DGN printed anchors, not general accuracy."""
import argparse
import hashlib
import json
import math
import sqlite3
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm(s):
    return " ".join(s.split()).casefold()


def score(spec_path, root, work):
    spec=json.loads(spec_path.read_text())
    results=[]
    for operation in json.loads((work/"operation-results.json").read_text()):
        stem=Path(operation["file"]).stem
        controls=spec[stem]
        assert sha(root/(stem+".dgn"))==controls["dgn_sha256"]
        assert sha(root/(stem+".pdf"))==controls["pdf_sha256"]
        assert operation["archive_exact"] and operation["independent_restore_exact"]
        projects=[p for p in work.glob("project_*_"+stem) if not p.name.endswith("__original")]
        assert len(projects)==1
        project=projects[0]
        with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as con:
            assert con.execute("pragma integrity_check").fetchone()[0]=="ok"
            assert not con.execute("pragma foreign_key_check").fetchall()
            original=project/".serapeum"/con.execute("select archive_relpath from file_versions").fetchone()[0]
            assert sha(original)==controls["dgn_sha256"]
            metadata=json.loads(con.execute("select diagnostics_json from extraction_runs").fetchone()[0])["native_ezdgn"]
            rows={i:json.loads(j) for i,j in con.execute("select native_or_derivative_id,raw_json from native_reader_records")}
            facts=con.execute("select count(*) from facts").fetchone()[0]
        obs=metadata["all_native_text_observations"]
        # Assert against native records after independent restore, not the diagnostic projection alone.
        for o in obs:
            d=rows[o["native_record_id"]]["data"]
            assert d["text"]==o["source_text"] and d["text_bytes"]==o["source_text_bytes"]
        matches=[]
        for area,expected in controls["anchors"]:
            needle=norm(expected)
            direct=[o["native_record_id"] for o in obs if needle in norm(o["source_text"])]
            joined=[]
            if not direct:
                for a,b in zip(obs,obs[1:]):
                    if a["model_storage_path"]!=b["model_storage_path"] or b["raw_index"]!=a["raw_index"]+1:continue
                    if needle not in norm(a["source_text"]+" "+b["source_text"]):continue
                    da,db=(rows[o["native_record_id"]]["data"] for o in (a,b))
                    pa,pb=(d["origin"]["master"] for d in (da,db))
                    if da["font_id"]==db["font_id"] and da["rotation_radians"]==db["rotation_radians"] and math.dist(pa,pb)<=5*max(da["height_master"],db["height_master"]):
                        joined.append([a["native_record_id"],b["native_record_id"]])
            matches.append({"area":area,"expected":expected,"direct_native_ids":direct,
                            "adjacent_native_ids":joined,"matched":bool(direct or joined)})
        # Contrast critical different variants; this is not a total false-positive denominator.
        wrong='15\'-0"' if stem=="steel-eh" else '10\'-0"'
        negatives=[o["native_record_id"] for o in obs if norm(o["source_text"])==norm(wrong)]
        glyph_holds=[{"native_id":o["native_record_id"],"font_id":o["font_id"],"source_bytes":o["source_text_bytes"],
                      "decoded_candidate":o["source_text"],"status":o["glyph_mapping_status"]} for o in obs
                     if o["glyph_mapping_status"]=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED"]
        results.append({"file":stem,"operation":operation,"expected":len(matches),"matched":sum(m["matched"] for m in matches),
                        "matches":matches,"wrong_variant_ground_rod_dimension":wrong,"wrong_variant_exact_hits":negatives,
                        "legacy_glyph_holds":glyph_holds,"fact_count":facts})
    return {"scope":spec["scope"],"expected_spec_sha256":sha(spec_path),"results":results,
            "total_selected_anchors":sum(r["expected"] for r in results),"total_matched":sum(r["matched"] for r in results),
            "precision_scope":"Ground rod contrast only; other returned text may be valid native content outside the printed sheet; no universal precision claimed."}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("spec","root","work","output"):p.add_argument("--"+name,required=True,type=Path)
    a=p.parse_args();r=score(a.spec,a.root,a.work);a.output.write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
    print(r["total_matched"],r["total_selected_anchors"],[(x["file"],len(x["legacy_glyph_holds"]),len(x["wrong_variant_exact_hits"])) for x in r["results"]])
