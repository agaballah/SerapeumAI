"""Run the actual project intake/extraction pipeline on the accepted public corpus.

This is the operation gate, not the 95% semantic benchmark. Original Gold V1
and its historical scores remain untouched. Each specimen has an isolated
project, including identical TIF/TIFF bytes, so extension routing is tested.
"""
from __future__ import annotations
import argparse, collections, hashlib, json, logging, shutil, sqlite3, sys, time
from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.tests.test_project_intake import mount
from src.application.services.project_backup import create_backup, restore_backup
from src.infra.persistence.database_manager import DatabaseManager

TABLES=("pdf_pages","doc_blocks","native_reader_records","mspdi_records","register_rows","ifc_elements",
        "ifc_spatial_structure","ifc_projects","cad_drawings","cad_entities","cad_layers","cad_blocks","cad_dimensions","cad_text_annotations",
        "p6_projects","p6_wbs","p6_activities","p6_relations","p6_raw_rows")
IMAGES={".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"}
TEXT={".txt",".md",".log",".csv",".tsv",".json",".yaml",".yml"}
SHEETS={".xls",".xlsx",".xlsm"}
DOCS={".doc",".docx",".ppt",".pptx"}
REFERENCES={"publisher_reference_output","reference_output"}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def snapshot(conn,vid):
    result={}
    for table in TABLES:
        cols=[r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if "file_version_id" not in cols:continue
        rows=[tuple(r) for r in conn.execute(f"SELECT * FROM {table} WHERE file_version_id=?",(vid,)).fetchall()]
        # record contents, not only counts; stable order independent of storage.
        encoded=sorted(json.dumps(r,ensure_ascii=False,default=str) for r in rows)
        result[table]={"count":len(rows),"digest":hashlib.sha256("\n".join(encoded).encode()).hexdigest()}
    return result
def fields(db,ext,vid,meta,counts,source):
    def count(t):return counts.get(t,{}).get("count",0)
    pages=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(vid,)).fetchall()
    nonempty=sum(bool((r[0] or "").strip()) for r in pages)
    md=[json.loads(r[1] or "{}") for r in pages]
    out={"nonempty_source_text_records":nonempty}
    if ext in IMAGES:
        out["recognized_word_regions"]=sum(len((p.get("ocr_regions") or {}).get("words",[])) for p in md)
        out["required_information"]="OCR text and pixel regions per image frame; semantic transcription accuracy evaluated later."
        return nonempty>0 and out["recognized_word_regions"]>0,out
    if ext in TEXT or ext in DOCS:
        out["required_information"]="Source text, logical locations, version-linked retrieval; table/structure checks follow in benchmark."
        return nonempty>0 and count("doc_blocks")>0,out
    if ext==".xml":
        if count("mspdi_records"):
            out["record_kinds"]={r[0]:r[1] for r in db.execute("SELECT record_kind,COUNT(*) FROM mspdi_records WHERE file_version_id=? GROUP BY record_kind",(vid,))}
            out["required_information"]="Schedule project/tasks/dependencies/calendars where present."
            return bool(out["record_kinds"].get("task")),out
        out["required_information"]="XML raw text and source location."
        return nonempty>0 and count("doc_blocks")>0,out
    if ext==".pdf":
        out["pdf_page_backend"]=meta.get("pdf_page_backend")
        out["raw_vector_storage_mode"]=meta.get("pdfium_raw_vector_storage_mode")
        out["raw_vector_pages_captured"]=sum((p.get("pdfium_raw_vector_manifest") or {}).get("status")=="RAW_VECTOR_CAPTURED" for p in md)
        out["raw_vector_holds"]=meta.get("pdfium_raw_vector_holds",[])
        out["native_vector_records"]=db.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type='pdf_raw_vector_chunk'",(vid,)).fetchone()[0]
        out["embedded_3d_records"]={r[0]:r[1] for r in db.execute("SELECT record_type,COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type IN ('pdf_3d_model_node','pdf_3d_tessellation') GROUP BY record_type",(vid,))}
        out["embedded_3d_receipts"]=meta.get("pdf_embedded_3d_receipts",[])
        out["required_information"]="Page text and/or native vector evidence; marks missing or partial content rather than guessing."
        return nonempty>0 or out["native_vector_records"]>0 or (out["embedded_3d_records"].get("pdf_3d_model_node",0)>0 and out["embedded_3d_records"].get("pdf_3d_tessellation",0)>0),out
    if ext in SHEETS:
        out["sheet_count"]=db.execute("SELECT COUNT(DISTINCT sheet_name) FROM register_rows WHERE file_version_id=?",(vid,)).fetchone()[0]
        out["required_information"]="Native row/cell values with sheet/row locations, preserved formula/cache distinctions."
        return count("register_rows")>0 and out["sheet_count"]>0,out
    if ext==".dxf":
        out["required_information"]="Native drawing geometry/entities and layers/units where present."
        return count("cad_entities")>0 and count("cad_drawings")>0,out
    if ext==".ifc":
        out["required_information"]="Native BIM element identities/attributes/properties with spatial structure."
        return count("ifc_elements")>0 and count("ifc_spatial_structure")>0,out
    if ext in {".dwg",".rvt",".rfa"}:
        out["required_information"]="Native-derived engineering element/geometry records, review-only, original/derivative digest retained."
        out["derivative_sha256"]=meta.get("derivative_sha256")
        out["process_isolation"]=(meta.get("reader_diagnostics") or {}).get("process_isolation")
        return count("native_reader_records")>0 and bool(out["derivative_sha256"]),out
    if ext==".mpp":
        out["process_isolation"]=meta.get("process_isolation")
        out["record_kinds"]={r[0]:r[1] for r in db.execute("SELECT record_kind,COUNT(*) FROM mspdi_records WHERE file_version_id=? GROUP BY record_kind",(vid,))}
        out["required_information"]="Review-only schedule project/task/dependency/calendar records where present."
        return bool(out["record_kinds"].get("task")),out
    if ext==".xer":
        table=None;expected=collections.Counter()
        for line in source.read_text(encoding="latin1").splitlines():
            if line.startswith("%T\t"):table=line.split("\t",1)[1]
            if line.startswith("%R\t") and table:expected[table]+=1
        out["independent_source_table_rows"]=dict(expected)
        out["persisted_raw_table_rows"]={r[0]:r[1] for r in db.execute("SELECT source_table,COUNT(*) FROM p6_raw_rows WHERE file_version_id=? GROUP BY source_table",(vid,))}
        out["required_information"]="Primavera project/WBS/activities/relationships plus all raw source rows including calendars."
        out["raw_rows_complete"]=out["persisted_raw_table_rows"]=={k:v for k,v in expected.items() if v}
        return count("p6_projects")>0 and (not expected["TASK"] or count("p6_activities")>0) and (not expected["TASKPRED"] or count("p6_relations")>0) and out["raw_rows_complete"],out
    if ext==".dgn":
        n=meta.get("native_ezdgn") or {}
        out.update({"native_entity_count":n.get("entity_count",0),"units":n.get("units"),"text_count":len(n.get("text") or []),
                    "coordinate_entity_count":sum(bool(g.get("vertices_master") or g.get("origin_master")) for g in (n.get("geometry") or [])),
                    "required_information":"Native entity types, text, units, coordinates; no claim of quantity fidelity."})
        out["persisted_native_entity_records"]=db.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type='dgn_native_entity'",(vid,)).fetchone()[0]
        out["all_decoded_entity_count"]=n.get("all_decoded_entity_count",n.get("entity_count",0))
        out["unknown_native_object_count"]=n.get("unsupported_count",0)
        out["persisted_native_unknown_records"]=db.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type='dgn_native_unknown'",(vid,)).fetchone()[0]
        out["persisted_native_model_records"]=db.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type='dgn_native_model'",(vid,)).fetchone()[0]
        required=out["native_entity_count"]>0 and out["coordinate_entity_count"]>0 and out["persisted_native_entity_records"]==out["all_decoded_entity_count"] and out["persisted_native_unknown_records"]==out["unknown_native_object_count"]
        if n.get("native_inventory_version")==3:
            expected={"dgn_native_entity":n.get("all_decoded_entity_count"),"dgn_native_unknown":n.get("unsupported_count"),
                      "dgn_native_structure":n.get("structural_graphical_count"),"dgn_raw_control":n.get("raw_control_object_count"),
                      "dgn_raw_named":n.get("raw_named_object_count"),"dgn_raw_auxiliary":n.get("raw_auxiliary_record_count"),
                      "dgn_native_model":len(n.get("models",[])),"dgn_native_container":1}
            observed={kind:db.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=? AND record_type=?",(vid,kind)).fetchone()[0] for kind in expected}
            out.update({"native_v8_raw_inventory_expected":expected,"native_v8_raw_inventory_observed":observed,
                        "all_native_text_observation_count":len(n.get("all_native_text_observations",[])),"dimension_source_count":n.get("dimension_source_count"),
                        "dimension_marker_observation_count":n.get("dimension_marker_observation_count"),"raw_reference_attachment_record_count":n.get("raw_reference_attachment_record_count"),
                        "complete_raw_record_counts_match":observed==expected})
            required=required and out["complete_raw_record_counts_match"] and n.get("raw_inventory_scope")=="PARSED_GRAPHICAL_CONTROL_NAMED_AUXILIARY_OBJECTS_REVIEW_ONLY" and not n.get("decoded_record_hold")
        return required,out
    return False,out
def one(x,corpus,work,pdf_backend=None):
    # Direct callers may provide relative CLI paths. The mounted DB and
    # independent SQLite restore URI must refer to the same absolute root.
    corpus,work=Path(corpus).resolve(),Path(work).resolve()
    source=corpus/x["file"];ext=source.suffix.lower()
    entry={"file":source.name,"extension":ext,"expected_sha256":x["sha256"],"benchmark_accuracy":None}
    if not source.is_file() or sha(source)!=x["sha256"] or source.stat().st_size!=x["bytes"]:
        return {**entry,"operation":"HOLD","reason":"Exact accepted specimen absent or receipt mismatch"}
    root=work/("project_"+str(x["sha256"])[:12]+"_"+ext[1:]+"_"+source.stem[:30])
    root.mkdir();p=root/source.name;shutil.copy2(source,p);backup_root=work/"backups";backup_root.mkdir(exist_ok=True)
    start=time.monotonic();db=manager=scanner=None
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(work/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden during operation gate")), (patch("src.infra.config.pdf_backend.application_pdf_backend",return_value=pdf_backend) if pdf_backend else nullcontext()):
            db,manager,scanner=mount(root)
            assert scanner.scan()["queued"]==1
            deadline=time.monotonic()+420
            row=None
            while time.monotonic()<deadline:
                row=db.execute("SELECT fv.file_version_id,fv.sha256,fv.archive_relpath,er.status,er.diagnostics_json,er.extractor_id FROM file_versions fv JOIN extraction_runs er ON fv.file_version_id=er.file_version_id WHERE fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(x["sha256"],)).fetchone()
                active=db.execute("SELECT COUNT(*) FROM job_queue WHERE status IN ('PENDING','RUNNING')").fetchone()[0]
                if row and row["status"] in ("SUCCESS","PARTIAL","FAILED") and not active:break
                time.sleep(.1)
            if row is None:raise RuntimeError("No extraction receipt")
            if row["status"] not in ("SUCCESS","PARTIAL","FAILED"):raise RuntimeError("Extraction did not finish within operation budget")
            vid=row["file_version_id"];meta=json.loads(row["diagnostics_json"] or "{}")
            counts=snapshot(db,vid);present,observations=fields(db,ext,vid,meta,counts,p)
            archived=Path(db.root_dir)/row["archive_relpath"]
            assert sha(archived)==sha(p)==x["sha256"]
            entry.update({"extractor":row["extractor_id"],"extraction_status":row["status"],"raw_record_count":(meta.get("intake_coverage") or {}).get("record_count"),
                "persisted_counts":{t:v["count"] for t,v in counts.items() if v["count"]},
                "required_data_presence":present,"observations":observations,
                "holds":{k:v for k,v in meta.items() if k in ("coverage_holds","legacy_conversion_pending","native_reader_status","native_reader_pending","dgn_status","ocr_holds","hold_reason","schedule_format","error","partial")},
                "failed_jobs":[tuple(r) for r in db.execute("SELECT type_name,error_text FROM job_queue WHERE status='FAILED'").fetchall()],
                "archive_exact":True})
            db_path=Path(db.db_path);scanner.close();scanner=None;manager.stop();manager=None;db.close_all_connections();db=None
            # Independent source restore using the existing application's backup service.
            b=create_backup(root,db_path,backup_root);displaced=work/(root.name+"__original")
            root.rename(displaced);restore_backup(b,root)
            relative=db_path.relative_to(root)
            with sqlite3.connect((root/relative).as_uri()+"?mode=ro",uri=True) as conn:
                assert snapshot(conn,vid)==counts
                assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(vid,)).fetchone()[0]==1
            assert sha(root/p.name)==x["sha256"]
            for receipt in observations.get("embedded_3d_receipts",[]):
                for relkey,digestkey in (("stream_archive_relpath","stream_sha256"),("decoded_archive_relpath","decoded_sha256")):
                    if receipt.get(relkey):
                        assert sha(root/".serapeum"/receipt[relkey])==receipt[digestkey]
            entry["independent_restore_exact"]=True
            if row["status"]=="FAILED":entry["operation"]="FAIL"
            elif not present:entry["operation"]="HOLD_NO_REQUIRED_DATA"
            elif row["status"]=="PARTIAL" or ext in IMAGES or ext in {".dwg",".rvt",".rfa",".mpp",".dgn",".doc",".ppt",".xls"}:entry["operation"]="READ_REVIEW_OR_PARTIAL"
            else:entry["operation"]="READ_REQUIRED_DATA_PRESENT"
    except Exception as exc:
        entry.update({"operation":"FAIL_OR_HOLD","reason":f"{type(exc).__name__}: {exc}"})
    finally:
        if scanner:scanner.close()
        if manager:manager.stop()
        if db:db.close_all_connections()
        entry["seconds"]=round(time.monotonic()-start,2)
    return entry
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--corpus",required=True,type=Path);ap.add_argument("--work",required=True,type=Path)
    ap.add_argument("--extension",action="append",default=[]);ap.add_argument("--file",action="append",default=[]);ap.add_argument("--pdf-backend",choices=("pdfium","pymupdf"));args=ap.parse_args()
    args.corpus=args.corpus.resolve();args.work=args.work.resolve();args.work.mkdir(parents=True,exist_ok=False)
    manifest=json.loads((ROOT/"benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text())
    inputs=[x for x in manifest["artifacts"] if x["kind"] not in REFERENCES]
    if args.extension:inputs=[x for x in inputs if Path(x["file"]).suffix.lower() in args.extension]
    if args.file:inputs=[x for x in inputs if x["file"] in args.file]
    results=[]
    for x in inputs:
        result=one(x,args.corpus,args.work,args.pdf_backend);results.append(result)
        (args.work/"operation-results.json").write_text(json.dumps(results,ensure_ascii=False,indent=2))
        print(json.dumps({k:result.get(k) for k in ("file","extension","operation","extraction_status","required_data_presence","seconds","reason")}),flush=True)
    print("SUMMARY",collections.Counter(x["operation"] for x in results),flush=True)
if __name__=="__main__":main()
