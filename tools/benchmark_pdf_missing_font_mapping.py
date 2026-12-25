"""Actual missing-ToUnicode source operand/cmap candidate evaluation.

Preserve original raw/native glyph evidence. A font code with a visible
candidate is not an authored Unicode assertion; source positions or duplicate
operands never imply a semantic identity. Initial visual oracle frozen before
candidate evaluation; post-candidate corrected crops explicitly diagnostic.
"""
import argparse,collections,hashlib,io,json
from pathlib import Path
from pypdf import PdfReader
from fontTools.ttLib import TTFont
from src.application.services.pdf_authored_text_review import read_page,embedded_cmap_candidates
from src.application.services.pdfium_raw_text_review import read_page as read_native
from src.infra.persistence.database_manager import DatabaseManager
from tools.run_successor_operation import sha

def score(root,oracle_path,out):
    root=Path(root).resolve();o=json.loads(Path(oracle_path).read_text())
    p=root/"Farmhouse.pdf";digest=sha(p);assert digest==o["source_sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id=root.name)
    report={"source_sha256":digest,"oracle":Path(oracle_path).name,"scope":"EXACT_SOURCE_OPERAND_AND_EMBEDDED_CMAP_CANDIDATES_REVIEW_ONLY","pages":[],"checks":[]}
    totals=collections.Counter()
    try:
        vid=db.execute("SELECT file_version_id FROM file_versions WHERE sha256=?",(digest,)).fetchone()[0]
        src=PdfReader(p)
        affected={g["page"] for g in o["groups"]}
        missing_map_pages={r[0] for r in db.execute("SELECT page_no,metadata_json FROM pdf_pages") if "MISSING_TOUNICODE_REVIEW_REQUIRED" in json.loads(r[1]).get("pdf_authored_text_operand_manifest",{}).get("holds",[])}
        assert affected<=missing_map_pages
        for page in sorted(missing_map_pages):
            pg=src.pages[page-1];native=read_native(db,vid,page);assert native["status"]=="NATIVE_TEXT_CAPTURED"
            record=read_page(db,vid,page);candidate=embedded_cmap_candidates(record);assert candidate["status"]=="EMBEDDED_FONT_CANDIDATE_REVIEW_ONLY" and not candidate["can_govern_truth"]
            # Independent FontTools from original PDF; do not inspect incumbent
            # reverse cmap output to decide expected glyph alternatives.
            f=pg["/Resources"]["/Font"]["/F3"].get_object();assert "/ToUnicode" not in f
            desc=f["/DescendantFonts"][0].get_object();assert "/CIDToGIDMap" not in desc
            blob=desc["/FontDescriptor"]["/FontFile2"].get_data();tt=TTFont(io.BytesIO(blob));rev=collections.defaultdict(set)
            for cp,glyph in tt.getBestCmap().items():rev[tt.getGlyphID(glyph)].add(chr(cp))
            font_hash=hashlib.sha256(blob).hexdigest()
            operations=pg.get_contents().operations
            for row in candidate["rows"]:
                args,op=operations[row["operation_index"]];assert row["scope"]==[] and op.decode()==row["operator"]
                a=args[row["operand_path"][0]];a=a[row["operand_path"][1]] if isinstance(a,list) else a
                raw=a.original_bytes if hasattr(a,"original_bytes") else bytes(a)
                assert raw.hex()==row["operand_hex"] and row["font_sha256"]==font_hash
                codes=[int.from_bytes(raw[i:i+2],"big") for i in range(0,len(raw),2)]
                assert row["glyph_unicode_options"]==[sorted(rev[c]) for c in codes]
                totals["independent_glyph_options_verified"]+=len(codes)
            for key in ("codes","unique_candidate_codes","ambiguous_codes","unmapped_codes"):totals[key]+=candidate[key]
            report["pages"].append({"page":page,"native_unresolved":native["manifest"]["unresolved_native_characters"],"source_operands":len(candidate["rows"]),"codes":candidate["codes"],"unique":candidate["unique_candidate_codes"],"ambiguous":candidate["ambiguous_codes"],"unmapped":candidate["unmapped_codes"]})
            for g in [q for q in o["groups"] if q["page"]==page]:
                chars=[native["characters"][i] for i in g["char_ids"]]
                assert all(ch["unicode_map_error_flag"]!=0 and ch["pdfium_generated_flag"]==0 for ch in chars)
                # A code sequence is a diagnostic witness; explicit source map
                # is absent. Repeated operands remain multiple alternatives.
                raw=b"".join(c["unicode_codepoint"].to_bytes(2,"big") for c in chars).hex()
                matches=[row for row in candidate["rows"] if row["operand_hex"]==raw]
                assert matches and all(row["glyph_unicode_options"]==matches[0]["glyph_unicode_options"] for row in matches)
                choices=matches[0]["glyph_unicode_options"]
                updated=g.get("post_candidate_visual_adjudication") or g["literal"]
                def score_literal(literal,skip=0):
                    if literal is None:return None
                    parts=choices[skip:];assert len(parts)==len(literal)
                    return {"glyphs":len(parts),"unique_exact":sum(q==[c] for q,c in zip(parts,literal)),
                       "ambiguous_contains_visible":sum(len(q)>1 and c in q for q,c in zip(parts,literal)),
                       "unresolved_or_wrong":sum(c not in q for q,c in zip(parts,literal)),
                       "whole_literal_unique_exact":all(q==[c] for q,c in zip(parts,literal))}
                before=score_literal(g["literal"])
                after=score_literal(updated,g.get("unrendered_leading_codes",0))
                report["checks"].append({"id":g["id"],"page":page,"raw_error_codes":raw,"matching_source_operands":[r["operation_index"] for r in matches],"choices":choices,
                    "initial_frozen_oracle":g["literal"],"initial_score":before,"post_candidate_visual_audit":updated,"adjudicated_score_diagnostic_only":after})
        report["totals"]=dict(totals)
        raw_native=sum(q["native_unresolved"] for q in report["pages"]);assert raw_native==171
        report["native_error_flags_preserved"]=raw_native
        report["source_quality"]={str(r[0]):json.loads(r[1]).get("evidence_quality") for r in db.execute("SELECT page_no,metadata_json FROM pdf_pages") if r[0] in affected}
        assert all(v=="NATIVE_FONT_MAPPING_UNVERIFIED" for v in report["source_quality"].values())
        # Whole native font candidate is never promoted; raw chars unchanged.
        assert db.execute("SELECT COUNT(*) FROM doc_blocks WHERE file_version_id=? AND source_type='pdf_native_mapping_unverified'",(vid,)).fetchone()[0]>=7
        report["all_affected_native_pages_marked_review_only"]=True
        report["no_unicode_substitution"]=True
        report["initial_frozen_score"]={k:sum((q["initial_score"] or {}).get(k,0) for q in report["checks"]) for k in ("glyphs","unique_exact","ambiguous_contains_visible","unresolved_or_wrong","whole_literal_unique_exact")}
        report["visual_audit_diagnostic"]={k:sum(q["adjudicated_score_diagnostic_only"][k] for q in report["checks"]) for k in ("glyphs","unique_exact","ambiguous_contains_visible","unresolved_or_wrong","whole_literal_unique_exact")}
        Path(out).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        print(report["totals"],report["initial_frozen_score"],report["visual_audit_diagnostic"],flush=True)
    finally:db.close_all_connections()
if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("root");a.add_argument("oracle");a.add_argument("result");p=a.parse_args();score(p.root,p.oracle,p.result)
