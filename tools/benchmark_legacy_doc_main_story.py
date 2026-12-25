"""Score authored DOC main-story CPs using an independent frozen POI oracle.

Development verification only: POI HWPF and olefile are not app dependencies.
Reuse the full mounted application workflow and independent restore, and the
existing required-item precision/recall scorer. Never infer rendered pages,
table cell topology, or governing revision from a literal CP match.
"""
import argparse,hashlib,json,sqlite3,struct
from pathlib import Path
from unittest.mock import patch
import olefile
from tools.run_successor_operation import one,score_required_items,sha

def code_units(text):
    return [v[0] for v in struct.iter_unpack("<H",text.encode("utf-16le"))]

def score(corpus,work,manifest):
    sources=json.loads(manifest.read_text())["sources"]
    if not sources or len({s["sha256"] for s in sources})!=len(sources):
        raise ValueError("Missing or duplicate source oracle")
    work.mkdir()
    results=[]
    for s in sources:
        p=corpus/s["file"];truth=corpus/s["oracle_file"]
        assert p.is_file() and truth.is_file() and sha(p)==s["sha256"] and sha(truth)==s["oracle_sha256"] and p.stat().st_size==s["bytes"]
        oracle=code_units(truth.read_bytes().decode("utf-8"))
        assert len(oracle)==s["expected_utf16_cp"]
        # Simulate the documented installed converter-unavailable boundary.
        # This is source application evidence, not an installed Windows proof.
        with patch("src.engine.extractors.legacy_office.executable",return_value=None):
            op=one(s,corpus,work,"pdfium")
        assert op["archive_exact"] and op["independent_restore_exact"] and op["extraction_status"]=="PARTIAL" and not op["failed_jobs"],op
        project=next(d for d in work.glob("project_"+s["sha256"][:12]+"_*") if not d.name.endswith("__original"))
        with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
            assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
            rows=[json.loads(raw) for raw, in db.execute("select raw_json from native_reader_records where record_type='legacy_doc_main_story' order by ordinal")]
            textrows=[(t,json.loads(m)) for t,m in db.execute("select text_content,metadata_json from pdf_pages order by page_no") if json.loads(m).get("location_kind")=="native_doc_main_story"]
            meta=json.loads(db.execute("select diagnostics_json from extraction_runs order by rowid desc limit 1").fetchone()[0])
            blocks=db.execute("select count(*) from doc_blocks where source_type='legacy_office_unverified' and heading_title like 'Original DOC main story CP %'").fetchone()[0]
        observed=[];spans=0;expected_view=[];pos=0
        with olefile.OleFileIO(str(p)) as ole:
            word=ole.openstream("WordDocument").read()
            for row in rows:
                assert row["story_cp_start"]==pos and row["source_sha256"]==s["sha256"] and not row["can_govern_project_fact"] and row["physical_page_assignment"]=="NOT_INFERRED"
                values=code_units(row["raw_content"])
                assert len(values)==row["story_cp_end"]-pos
                observed.extend({"id":str(pos+i),"value":v} for i,v in enumerate(values))
                table=ole.openstream(row["table_stream"]).read()
                assert hashlib.sha256(word).hexdigest()==row["word_document_sha256"] and hashlib.sha256(table).hexdigest()==row["table_sha256"]
                for span in row["source_spans"]:
                    offset,n=span["byte_offset"],span["byte_count"]
                    assert word[offset:offset+n].hex()==span["bytes_hex"]
                    pcd=table[span["pcd_table_offset"]:span["pcd_table_offset"]+8]
                    assert bool(struct.unpack_from("<I",pcd,2)[0]&0x40000000)==(span["encoding"]=="fc_compressed")
                    spans+=1
                if row["text_review"] and row["text_review"].strip():expected_view.append((row["native_identity"],row["text_review"]))
                pos=row["story_cp_end"]
        assert [(m["native_main_story_identity"],t) for t,m in textrows]==expected_view
        assert blocks==len(expected_view) and all(not m["can_govern_project_fact"] and m["physical_page_assignment"]=="NOT_INFERRED" for _,m in textrows)
        result=score_required_items([{"id":str(i),"value":v} for i,v in enumerate(oracle)],observed)
        results.append({"file":p.name,"sha256":s["sha256"],"source_status":meta.get("native_doc_main_story_status"),
            "authored_cp_score":result,"segments":len(rows),"byte_spans_verified":spans,"literal_review_segments":len(textrows),
            "control_or_structure_holds":sum(not r["simple_literal"] for r in rows),"original_field_records":meta.get("native_doc_field_count"),
            "original_header_stories":meta.get("native_doc_header_story_count"),"source_boundary":meta.get("native_doc_source_boundary"),
            "archive_exact":op["archive_exact"],"independent_restore_exact":op["independent_restore_exact"]})
        (work/"score.json").write_text(json.dumps({"oracle_manifest_sha256":sha(manifest),"scope":"Authored main-story UTF-16 CPs including controls; no table/rendering or universal format accuracy claim.", "results":results},indent=2)+"\n")
        print(p.name,result["correct"],"/",result["expected"],"span checks",spans,"literal",len(textrows),"held",results[-1]["control_or_structure_holds"],flush=True)
    return results
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("corpus","work","manifest"):p.add_argument(name,type=Path)
    arg=p.parse_args();score(arg.corpus,arg.work,arg.manifest)
