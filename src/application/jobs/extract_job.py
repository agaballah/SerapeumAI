import logging
import json
import uuid
import hashlib
from typing import Dict, Any, Type
from datetime import datetime

from src.application.jobs.job_base import Job
from src.infra.persistence.original_archive import capture_original, extraction_copy
from src.engine.extractors.base import BaseExtractor
from src.engine.extractors.native_reader import NativeDwgExtractor, NativeRvtExtractor
from src.engine.extractors.p6_extractor import P6Extractor
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.engine.extractors.register_extractor import ExcelRegisterExtractor
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.engine.extractors.field_extractor import FieldExtractor
from src.engine.extractors.word_extractor import WordExtractor
from src.engine.extractors.pptx_extractor import PPTXExtractor
from src.engine.extractors.dgn_extractor import DGNExtractor
from src.engine.extractors.dxf_extractor import DXFExtractor
from src.engine.extractors.mpxj_wrapper import MPXJWrapper, MSPDIExtractor, looks_like_mspdi
from src.engine.extractors.text_extractor import TextExtractor
from src.engine.extractors.json_extractor import JsonExtractor
from src.engine.extractors.xml_extractor import XmlExtractor
from src.engine.extractors.yaml_extractor import YamlExtractor
from src.engine.extractors.csv_extractor import CsvExtractor
from src.engine.extractors.image_extractor import ImageExtractor
from src.engine.extractors.gltf_source import GltfSourceExtractor
from src.engine.extractors.excel_extractor import ExcelExtractor

logger = logging.getLogger(__name__)

EARLY_DOCUMENT_BUILD_PRIORITY = 60

class ExtractJob(Job):
    """
    Job: EXTRACT
    Orchestrates the extraction process:
    1. Resolve file path from Version ID.
    2. Select Extractor.
    3. Run Extractor.
    4. Persist 'staging' records (e.g. p6_activities) to DB.
    """
    
    TYPE_NAME = "EXTRACT"
    
    # Registry of available (trusted) extractors — only PRODUCTION and VERIFIED maturity.
    EXTRACTORS: Dict[str, Type[BaseExtractor]] = {
        "p6": P6Extractor,
        "ifc": IFCExtractor,
        "pdf": UniversalPdfExtractor,
        "word": WordExtractor,
        "pptx": PPTXExtractor,
        "dxf": DXFExtractor,
        "text": TextExtractor,
        "json": JsonExtractor,
        "gltf": GltfSourceExtractor,
        "xml": XmlExtractor,
        "yaml": YamlExtractor,
        "csv": CsvExtractor,
        "image": ImageExtractor,
        "excel": ExcelExtractor,
        # Bounded native ezdgn reader; read-only evidence only, never ODA conversion.
    }

    # Independently parsed derivative evidence is review-only, never a fact builder.
    REVIEW_ONLY_EXTRACTORS = {"native_dwg": NativeDwgExtractor, "native_rvt": NativeRvtExtractor,"mpp":MPXJWrapper, "dgn": DGNExtractor}

    # Staging registry — EXPERIMENTAL and PLACEHOLDER extractors live here.
    # They are NOT triggered by the normal pipeline; they require explicit opt-in.
    STAGING_EXTRACTORS: Dict[str, Type[BaseExtractor]] = {
        "excel_register": ExcelRegisterExtractor,
        "field": FieldExtractor,
        "dgn": DGNExtractor,
    }

    # ... (existing code for init/to_dict/from_dict) ...

    # ... (skipping to _insert_record to keep context small if possible, but replace_file_content works on blocks)
    # Actually, I'll just replace the whole top part and the bottom part in two chunks if possible, or one big chunk if they overlap.
    # But wait, replace_file_content replaces a CONTIGUOUS block.
    # Imports are at lines 7-11.
    # Registry is at lines 28-32.
    # _insert_record is at 146+.
    # This acts on multiple parts. I must use multi_replace_file_content.
    

    # ... (existing code)



    def __init__(self, job_id: str, project_id: str, file_version_id: str, extractor_name: str = "p6"):
        super().__init__(job_id, project_id, priority=30)
        self.file_version_id = file_version_id
        self.extractor_name = extractor_name

    @property
    def type_name(self) -> str:
        return self.TYPE_NAME

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "file_version_id": self.file_version_id,
            "extractor_name": self.extractor_name
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            file_version_id=data["file_version_id"],
            extractor_name=data.get("extractor_name", "p6")
        )

    def run(self, context) -> Any:
        db = context["db"]
        
        # 1. Get File Path
        row = db.execute(
            """SELECT fv.source_path,fv.file_ext,fv.sha256,fv.archive_relpath
               FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
               WHERE fv.file_version_id=? AND fr.project_id=?""",
            (self.file_version_id,self.project_id)
        ).fetchone()
        
        if not row:
            raise ValueError(f"File Version not found: {self.file_version_id}")
            
        source_path = row["source_path"]
        
        # 2. Instantiate Extractor
        extractor_cls = self.EXTRACTORS.get(self.extractor_name) or self.REVIEW_ONLY_EXTRACTORS.get(self.extractor_name)
        if not extractor_cls:
            # Staging extractors are intentionally excluded from the normal
            # pipeline. If one is requested, give a clear diagnostic rather
            # than silently failing or masking the limitation.
            known_staging = list(self.STAGING_EXTRACTORS.keys())
            raise ValueError(
                f"Unknown extractor: {self.extractor_name}. "
                f"Known trusted: {list(self.EXTRACTORS.keys())}; "
                f"known staging (not routed): {known_staging}."
            )
            
        extractor = extractor_cls()
        
        # 3. Log Start
        run_id = uuid.uuid4().hex
        start_ts = db._ts()
        db.execute(
            """INSERT INTO extraction_runs 
               (run_id, file_version_id, extractor_id, extractor_version, started_at, status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (run_id, self.file_version_id, extractor.id, extractor.version, start_ts, "RUNNING")
        )
        db.commit()
        
        pdf_spool=None
        last_pdf_visit=None
        reuse_key=None;reuse_payload=None;reuse_cache=None
        try:
            # 4. Get doc_id for context (needed for block extraction)
            doc_id_row = db.execute(
                """SELECT d.doc_id FROM documents d
                   JOIN file_versions fv ON d.abs_path=fv.source_path
                   WHERE fv.file_version_id=? AND d.project_id=?
                   LIMIT 1""",
                (self.file_version_id,self.project_id)
            ).fetchone()
            doc_id = doc_id_row["doc_id"] if doc_id_row else f"doc_{self.file_version_id}"
            
            # 5. Run Extraction with context
            def _on_stage(stage_name, message="", **kwargs):
                nonlocal last_pdf_visit
                if stage_name=="PDF_PAGE_VISIT":last_pdf_visit=kwargs.get("pdf_visit")
                db.execute(
                    "UPDATE extraction_runs SET status=?, diagnostics_json=? WHERE run_id=?",
                    (f"RUNNING:{stage_name}", json.dumps({**{"message": message, "stage": stage_name}, **kwargs}), run_id)
                )
                db.commit()

            extraction_context = {
                "doc_id": doc_id,
                "file_version_id": self.file_version_id,
                "source_sha256": row["sha256"],
                "on_stage": _on_stage,
                "run_id": run_id,
                "db_root": db.root_dir
            }
            if self.extractor_name in ("pdf","dgn"):
                from src.engine.extractors.pdf_record_spool import PdfRecordSpool
                pdf_spool=PdfRecordSpool(db.root_dir)
                extraction_context[self.extractor_name+"_record_spool"]=pdf_spool
            # Legacy records are recoverable only if the working source still
            # matches their recorded digest. Never read a changed working path.
            archive_relpath = row["archive_relpath"]
            if not archive_relpath:
                _, archive_relpath, _, _ = capture_original(
                    source_path, db.root_dir, expected_sha=row["sha256"]
                )
                db.execute("UPDATE file_versions SET archive_relpath=? WHERE file_version_id=?",
                           (archive_relpath, self.file_version_id))
                db.commit()
            extraction_context["original_source_path"] = source_path
            with extraction_copy(db.root_dir, row["sha256"], archive_relpath, source_path) as archived_copy:
                from src.engine.extractors.legacy_office import LEGACY_FORMATS,convert,executable,conversion_hold_reason
                legacy_ext=str(row["file_ext"]).lower()
                from src.application.jobs.manager import JobManager
                from src.infra.services.document_reader_process import execute_reader,should_use_worker
                mounted_worker=isinstance(context.get("manager"),JobManager)
                if legacy_ext==".ppt":
                    _on_stage("ISOLATED_READING","Reading original binary presentation text")
                    from src.engine.extractors.legacy_ppt_source import extract_legacy_ppt
                    result=(execute_reader("ppt_legacy",archived_copy,extraction_context,include_appenders=False)
                            if mounted_worker else extract_legacy_ppt(archived_copy,extraction_context))
                elif mounted_worker and legacy_ext not in LEGACY_FORMATS and should_use_worker(self.extractor_name,archived_copy):
                    _on_stage("ISOLATED_READING","Reading protected local source")
                    from src.application.services.exact_content_reuse import key,has_pending_exact_copy
                    reuse_key=key(self.extractor_name,legacy_ext,extractor,row["sha256"])
                    reuse_cache=context["manager"].exact_content_cache
                    result=reuse_cache.lookup(reuse_key,archived_copy,extraction_context,source_path)
                    if result is None:
                        result=execute_reader(self.extractor_name,archived_copy,extraction_context,record_spool=pdf_spool if self.extractor_name in ("pdf","dgn") else None)
                        if reuse_key is not None and has_pending_exact_copy(db,self.project_id,self.file_version_id,row["sha256"],legacy_ext):
                            reuse_payload=reuse_cache.snapshot(reuse_key,result,extraction_context)
                elif legacy_ext in LEGACY_FORMATS:
                    from src.engine.extractors.base import ExtractionResult
                    def native_fallback(reason,status):
                        fallback = (execute_reader(self.extractor_name,archived_copy,extraction_context,include_appenders=False)
                                  if mounted_worker and should_use_worker(self.extractor_name,archived_copy)
                                  else extractor.extract(archived_copy,context=extraction_context)) if legacy_ext==".xls" else ExtractionResult()
                        fallback.metadata.update({"partial":True,"legacy_conversion_pending":True,
                            "legacy_conversion_status":status,"coverage_holds":list(fallback.metadata.get("coverage_holds",[]))+[reason]})
                        return fallback
                    if not executable():
                        result=native_fallback(conversion_hold_reason(),"HOLD_UNAVAILABLE")
                    else:
                        try:
                            target,filter_name=LEGACY_FORMATS[legacy_ext]
                            with convert(archived_copy,target,filter_name) as (derived,version):
                                from src.infra.persistence.original_archive import sha256_file
                                converted_digest=sha256_file(derived)
                                if mounted_worker and should_use_worker(self.extractor_name,derived):
                                    converted_context={**extraction_context,"source_sha256":converted_digest}
                                    result=execute_reader(self.extractor_name,derived,converted_context,include_appenders=False)
                                else:result=extractor.extract(str(derived),context=extraction_context)
                                if result.success:
                                    digest,relpath,_,_=capture_original(str(derived),db.root_dir,expected_sha=converted_digest)
                                    result.metadata.update({"partial":True,"legacy_conversion_pending":False,
                                        "converted_sha256":digest,"converted_archive_relpath":relpath,
                                        "converter":version,"converter_boundary":"DEVELOPMENT_PRIVATE_PROFILE_ONLY","original_format":legacy_ext,
                                        "coverage_holds":list(result.metadata.get("coverage_holds",[]))+
                                          ["Converted content requires comparison with original; formulas/cache may change"]})
                                    original_rows={}
                                    if legacy_ext==".xls":
                                        original=(execute_reader(self.extractor_name,archived_copy,extraction_context,include_appenders=False)
                                                  if mounted_worker and should_use_worker(self.extractor_name,archived_copy)
                                                  else extractor.extract(archived_copy,context=extraction_context))
                                        if not original.success:
                                            raise RuntimeError("Original binary workbook values could not be captured")
                                        original_rows={(rec["data"]["sheet_name"],rec["data"]["row_index"]):rec["data"]["content"]
                                                       for rec in original.records if rec["type"]=="register_row"}
                                    for rec in result.records:
                                        data=rec["data"]
                                        if rec["type"]=="pdf_page":
                                            meta=data["metadata"]
                                            if isinstance(meta,str):
                                                meta=json.loads(meta)
                                            meta.update({"source_type":"legacy_office_unverified",
                                                "source_format":legacy_ext,"converted_sha256":digest,
                                                "evidence_quality":"CONVERTED_UNVERIFIED",
                                                "location":"Converted "+str(meta.get("location","record"))})
                                            data["metadata"]=meta
                                        elif rec["type"]=="register_row":
                                            key=(data["sheet_name"],data["row_index"])
                                            data["content"]={"converted_cells":data["content"],
                                                "original_cached_cells":original_rows.pop(key,{}),
                                                "status":"LEGACY_CONVERSION_UNVERIFIED"}
                                    for (sheet,row_index),cells in original_rows.items():
                                        result.records.append({"type":"register_row","data":{"sheet_name":sheet,"row_index":row_index,
                                            "content":{"original_cached_cells":cells,"status":"LEGACY_CONVERSION_UNVERIFIED"}},
                                            "provenance":{"source":"xlrd","sheet":sheet,"row":row_index}})
                            if not result.success:raise ValueError("Converted Office document reader held: "+"; ".join(result.diagnostics)[:160])
                        except Exception as exc:
                            result=native_fallback("Local Office conversion unavailable or failed; original retained: "+str(exc)[:200],"HOLD_FAILED")
                    if legacy_ext==".doc" and result.success:
                        from src.engine.extractors.legacy_doc_fields import append_source_fields
                        append_source_fields(result,archived_copy,extraction_context,isolated=mounted_worker)
                elif self.extractor_name=="xml" and looks_like_mspdi(archived_copy):
                    result=MSPDIExtractor().extract(archived_copy,context=extraction_context)
                else:
                    result = extractor.extract(archived_copy, context=extraction_context)
                    if legacy_ext in (".docx", ".xlsx", ".xlsm", ".pptx") and result.success:
                        from src.engine.extractors.office_chart_source import append_chart_source
                        append_chart_source(result, archived_copy, extraction_context)
                        from src.engine.extractors.office_picture_source import append_picture_source
                        append_picture_source(result, archived_copy, extraction_context)
                        if legacy_ext in (".xlsx",".xlsm"):
                            from src.engine.extractors.workbook_native_definitions import append_definitions
                            append_definitions(result,archived_copy,extraction_context)
                        if legacy_ext == ".pptx":
                            from src.engine.extractors.pptx_native_source import append_pptx_source
                            append_pptx_source(result,archived_copy,extraction_context)
                        if legacy_ext == ".docx":
                            from src.engine.extractors.word_review_source import append_word_review_source
                            append_word_review_source(result, archived_copy, extraction_context)
            
            if not result.success:
                raise Exception(f"Extraction failed: {result.diagnostics}")
            # Suggestions never move data across storage scopes.
            from src.reference_service.reference_authority import classify_scope
            result.metadata.update({"scope_suggestion":classify_scope(str(source_path).replace("\\","/").rsplit("/",1)[-1]),
                                    "storage_scope":"PROJECT_ONLY","scope_decision":"NOT_PROMOTED"})
                
            if result.metadata.get("structured_literal_source"):
                from src.engine.extractors.structured_source import validate_chunks
                validate_chunks(result.records,result.metadata["structured_literal_source"],row["sha256"])

            # 5. Persist Records (Staging)
            _on_stage("PERSISTING", f"Saving {len(result.records)} items")
            # This logic depends on the record 'type' returned by P6Extractor
            with db.transaction():
                if self.extractor_name == "p6" and result.metadata.get("raw_xer_row_count",0):
                    # Rebuild only this source version's derived schedule
                    # projection. Exact raw rows and originals remain intact;
                    # corrected lag/identity must not leave stale duplicates.
                    for table in ("p6_relations","p6_activities","p6_wbs","p6_projects"):
                        db.execute(f"DELETE FROM {table} WHERE file_version_id=?",(self.file_version_id,))
                graph_meta=result.metadata.get("ifc_authored_source_graph",{})
                graph_chunks=graph_entities=graph_references=graph_bytes=0
                native_storage={"schema":"pdf-native-payload-storage/v1","records":0,"compact_records":0,"logical_bytes":0,"stored_payload_bytes":0}
                for rec in result.records:
                    if rec["type"]=="ifc_source_graph_chunk":
                        from src.engine.extractors.ifc_extractor import _ifc_graph_canonical, _IFC_GRAPH_SCHEMA, _IFC_GRAPH_CHUNK_BYTES
                        data=rec["data"];raw=data["raw"]
                        encoded=_ifc_graph_canonical(raw).encode("utf-8")
                        digest=hashlib.sha256(encoded).hexdigest()
                        if (self.extractor_name!="ifc" or graph_meta.get("status")!="LITERAL_SOURCE_GRAPH_RETAINED"
                                or raw.get("schema")!=_IFC_GRAPH_SCHEMA or raw.get("source_sha256")!=row["sha256"]
                                or raw.get("chunk")!=graph_chunks or digest!=data.get("chunk_sha256")
                                or len(encoded)>_IFC_GRAPH_CHUNK_BYTES or not isinstance(raw.get("records"),list)):
                            raise ValueError("IFC source graph chunk identity or envelope mismatch")
                        self._insert_record(db,{"type":"native_reader_record","data":{
                            "run_id":run_id,"ordinal":graph_chunks,"native_or_derivative_id":f"ifc-source:{graph_chunks}",
                            "record_type":"ifc_source_graph_chunk","raw":raw,"derivative_sha256":digest}},doc_id)
                        graph_chunks+=1;graph_entities+=len(raw["records"]);graph_bytes+=len(encoded)
                        graph_references+=sum(len(item["references"]) for item in raw["records"])
                    else:
                        stored=self._insert_record(db, rec, doc_id)
                        if stored is not None:
                            native_storage["records"]+=1
                            native_storage["compact_records"]+=stored[0]
                            native_storage["logical_bytes"]+=stored[1]
                            native_storage["stored_payload_bytes"]+=stored[2]
                if native_storage["records"]:result.metadata["native_payload_storage"]=native_storage
                if graph_meta.get("status")=="LITERAL_SOURCE_GRAPH_RETAINED" and (
                    graph_meta.get("source_sha256")!=row["sha256"] or
                    (graph_chunks,graph_entities,graph_references,graph_bytes)!=tuple(graph_meta.get(k) for k in ("chunks","entities","references","encoded_bytes"))):
                    raise ValueError("IFC source graph manifest completeness mismatch")
            
            # Index native Office, plain text, and image records using their
            # true logical locations; do not call a model or invent pagination.
            if self.extractor_name in ("word", "pptx", "excel", "text", "image", "csv", "json", "xml", "yaml") and self._is_current_document(db, doc_id) and not result.metadata.get("schedule_format"):
                blocks = []
                for index, record in enumerate(result.records):
                    data = record["data"]
                    if record["type"] == "pdf_page":
                        meta = data.get("metadata") or {}
                        if isinstance(meta, str):
                            meta = json.loads(meta) or {}
                        text = data["text_content"].strip()
                        location = meta.get("location") or "Document text (logical source, not physical page)"
                        kind = meta.get("source_type") or self.extractor_name
                        if meta.get("evidence_quality") == "OCR_UNVERIFIED":
                            kind = "image_ocr_unverified"
                        if meta.get("evidence_quality") == "OCR_REQUIRED":
                            kind = "image_ocr_pending"
                        ordinal = data["page_no"] - 1
                        if self.extractor_name in ("text","csv","json","xml","yaml"):
                            from src.application.services.literal_source_index import make_blocks,INDEX_VERSION,TEXT_LINE_INDEX_VERSION
                            blocks.extend(make_blocks(data["text_content"],doc_id,kind,ordinal,index))
                            result.metadata["structured_index_version"]=INDEX_VERSION
                            if self.extractor_name=="text":result.metadata["literal_line_index_version"]=TEXT_LINE_INDEX_VERSION
                            continue
                    elif record["type"] == "register_row":
                        location = f"Sheet {data['sheet_name']}, row {data['row_index']}"
                        text = json.dumps(data["content"], ensure_ascii=False, default=str)
                        kind = "legacy_office_unverified" if result.metadata.get("original_format") or result.metadata.get("legacy_conversion_pending") else "excel"
                        ordinal = data["row_index"] - 1
                    else:
                        continue
                    if text:
                        blocks.append({"block_id":f"{doc_id}_native_{index}",
                                       "page_index":ordinal,"heading_title":location,
                                       "source_type":kind,"text":text})
                db.insert_doc_blocks(doc_id, blocks, source_type=self.extractor_name,file_version_id=self.file_version_id)

            if self.extractor_name=="dxf":
                result.metadata["drawing_fact_status"]="RAW_CAD_ONLY_NO_AUTOMATIC_FACT_BUILDER"
            # Reuse the original benchmark's provenance scoring on the
            # same result actually persisted, without inventing semantic accuracy.
            from src.engine.extractors.coverage_metrics import intake_coverage
            coverage=intake_coverage(result,str(row["file_ext"]))
            result.metadata["intake_coverage"]=coverage
            structural=coverage["structure"]
            if structural and structural["observed"]<structural["expected"]:
                result.metadata["partial"]=True
                result.metadata["coverage_holds"]=list(result.metadata.get("coverage_holds",[]))+[
                    "Structural coverage incomplete"]
            if self.extractor_name=="excel" and str(row["file_ext"]).lower() in (".xlsx",".xlsm"):
                from src.engine.builders.register_builder import row_digest
                # Bind the exact protected reader result, not a digest of
                # materialized or post-processed database rows.
                result.metadata["register_rows_sha256"]=row_digest([r["data"] for r in result.records if r["type"]=="register_row"])
            native_mspdi=bool(self.extractor_name=="xml" and result.metadata.get("schedule_format")=="MSPDI" and result.metadata.get("source_kind")=="MSPDI_SOURCE" and result.metadata.get("schedule_status")=="REVIEW_ONLY")
            if native_mspdi:
                from src.engine.builders.mspdi_source_facts import reader_rows,digest
                result.metadata["native_mspdi_records_sha256"]=digest(reader_rows(result.records))
            # 6. Success or recorded coverage hold
            end_ts = db._ts()
            db.execute(
                "UPDATE extraction_runs SET status=?, ended_at=?, diagnostics_json=? WHERE run_id=?",
                ("PARTIAL" if result.metadata.get("partial") else "SUCCESS",
                 end_ts, json.dumps(result.metadata, ensure_ascii=False, default=str), run_id)
            )
            db.commit()
            
            # Explicit raw source coverage/repair disposition precedes any
            # subsequent fact builder. No source interpretation or raw merge.
            from src.application.services.source_recovery import record_intake_assessment
            manager=context["manager"]
            ready=getattr(manager,"can_schedule_source_recovery",getattr(manager,"is_model_ready",lambda:False))()
            try:
                recovery_stage=(record_intake_assessment(db,self.file_version_id,ready) if mounted_worker else {"status":"NON_MOUNTED_SOURCE_TEST","fact_stage_allowed":True})
            except (ValueError,OSError,RuntimeError,TypeError,KeyError) as exc:
                # Source custody is not erased if a later currentness check
                # cannot assess it. Hold fact stage rather than declare
                # original extraction failed or fabricate a recovery.
                recovery_stage={"status":"SOURCE_RECOVERY_ASSESSMENT_HELD","fact_stage_allowed":False,"reason":str(exc)[:300]}
                result.metadata["source_recovery_assessment_hold"]=recovery_stage
                result.metadata["partial"]=True
                db.execute("UPDATE extraction_runs SET status='PARTIAL',diagnostics_json=? WHERE run_id=?",
                           (json.dumps(result.metadata,ensure_ascii=False,default=str),run_id));db.commit()

            # 7. Trigger Logic
            # One declared automatic source-builder contract is shared with
            # readiness and on-reopen missing-stage handling. Native source
            # readers, not arbitrary document schemas, define eligibility.
            from src.application.services.project_readiness import expected_fact_builder
            expected_builder=expected_fact_builder(row["source_path"],result.metadata)
            if expected_builder in ("bim","schedule","register") and (mounted_worker or self.extractor_name in ("p6","ifc")) and recovery_stage["fact_stage_allowed"]:
                from src.application.jobs.build_facts_job import BuildFactsJob
                build_job = BuildFactsJob(
                    job_id=f"build_{uuid.uuid4().hex[:8]}",
                    project_id=self.project_id,
                    builder_type=expected_builder,
                    snapshot_id=self.file_version_id,source_run_id=run_id
                )
                context["manager"].submit(build_job)
                logger.info(f"Triggered BuildFactsJob ({expected_builder})")

            # The numeric assertion builder compares current native source
            # observations across independently ingested documents.
            if expected_builder=="source_assertion" and recovery_stage["fact_stage_allowed"]:
                from src.application.jobs.build_facts_job import BuildFactsJob
                context["manager"].submit(BuildFactsJob(
                    job_id=f"assert_{uuid.uuid4().hex[:8]}", project_id=self.project_id,
                    builder_type="source_assertion", snapshot_id=self.file_version_id,source_run_id=run_id,
                    priority=EARLY_DOCUMENT_BUILD_PRIORITY,
                ))

            # PDF fact build + analysis trigger
            if self.extractor_name == "pdf":
                from src.application.jobs.build_facts_job import BuildFactsJob
                from src.application.jobs.analyze_doc_job import AnalyzeDocJob

                build_job = BuildFactsJob(
                    job_id=f"build_{uuid.uuid4().hex[:8]}",
                    project_id=self.project_id,
                    builder_type="document",
                    snapshot_id=self.file_version_id,source_run_id=run_id,
                    priority=EARLY_DOCUMENT_BUILD_PRIORITY,
                )
                if recovery_stage["fact_stage_allowed"]:
                    context["manager"].submit(build_job)
                    logger.info(f"Triggered early BuildFactsJob (document) after source disposition for snapshot={self.file_version_id}")
                else:
                    logger.info("Document fact build held before approved raw source recovery.")

                analysis_job = AnalyzeDocJob(
                    job_id=f"analyze_{uuid.uuid4().hex[:8]}",
                    project_id=self.project_id,
                    doc_id=doc_id,
                    file_version_id=self.file_version_id,
                    source_recovery_only=bool(recovery_stage.get("eligible_pages") and getattr(manager,"managed_recovery_mode",lambda:False)()),
                )
                already_queued = db.execute(
                    """SELECT 1 FROM job_queue
                       WHERE project_id=? AND type_name='ANALYZE_DOC'
                       AND status IN ('PENDING','RUNNING','DEFERRED')
                       AND json_extract(payload_json,'$.file_version_id')=?
                       AND json_extract(payload_json,'$.doc_id')=? LIMIT 1""",
                    (self.project_id,self.file_version_id,doc_id)
                ).fetchone() if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_queue'"
                ).fetchone() else None
                if self._is_current_document(db, doc_id) and not already_queued:
                    context["manager"].submit(analysis_job)
                    logger.info(f"Triggered AnalyzeDocJob for doc_id={doc_id}")

            elif recovery_stage.get("eligible_pages") and self._is_current_document(db,doc_id):
                # Native source-only recovery: no artificial page projection,
                # no semantic analyzer and no PDF-native fact builder.
                from src.application.jobs.analyze_doc_job import AnalyzeDocJob
                context["manager"].submit(AnalyzeDocJob(job_id=f"recover_{uuid.uuid4().hex[:8]}",project_id=self.project_id,
                    doc_id=doc_id,file_version_id=self.file_version_id,source_recovery_only=True))

            # Retain only the bounded primary OCR candidate while a distinct
            # exact current PDF copy is already queued in this project.
            # The final committed copy disposes the app-generated cache.
            if self.extractor_name=="pdf" or reuse_key is not None:
                from src.application.services.exact_content_reuse import has_pending_exact_copy
                pending=bool(mounted_worker and has_pending_exact_copy(db,self.project_id,self.file_version_id,row["sha256"],str(row["file_ext"])))
                if self.extractor_name=="pdf" and not pending:
                    from src.engine.extractors.pdf_primary_ocr_recovery import discard_committed
                    discard_committed(db.root_dir,row["sha256"])
                if reuse_key is not None and reuse_cache is not None:
                    if pending and reuse_payload is not None:reuse_cache.remember(reuse_key,reuse_payload)
                    if not pending:reuse_cache.discard(reuse_key)
            return {"run_id": run_id, "record_count": len(result.records),
                    "extraction_status": "PARTIAL" if result.metadata.get("partial") else "SUCCESS", "source_recovery_stage":recovery_stage}
            
        except Exception as e:
            end_ts = db._ts()
            error_details = {
                "error": str(e),
                "type": type(e).__name__,
                "ts": end_ts
            }
            if last_pdf_visit is not None:error_details["last_pdf_visit"]=last_pdf_visit
            db.execute(
                "UPDATE extraction_runs SET status='FAILED', ended_at=?, diagnostics_json=? WHERE run_id=?",
                (end_ts, json.dumps(error_details), run_id)
            )
            db.commit()
            raise
        finally:
            if pdf_spool is not None:
                pdf_spool.close()

    def _is_current_document(self, db, doc_id):
        row = db.execute(
            "SELECT 1 FROM documents d JOIN file_versions fv ON d.abs_path=fv.source_path "
            "WHERE d.doc_id=? AND fv.file_version_id=? AND d.file_hash=fv.sha256",
            (doc_id,self.file_version_id),
        ).fetchone()
        return bool(row)

    def _insert_record(self, db, rec, doc_id: str):
        rtype = rec["type"]
        data = rec["data"]
        vid = self.file_version_id
        
        # Native converted records are intentionally separate from normal CAD/BIM staging.
        if rtype == "mspdi_record":
            db.execute("INSERT INTO mspdi_records(run_id,file_version_id,ordinal,record_kind,source_uid,source_kind,raw_json) VALUES (?,?,?,?,?,?,?)", (data["run_id"],vid,data["ordinal"],data["record_kind"],data["source_uid"],data["source_kind"],json.dumps(data["raw"],ensure_ascii=False,default=str)))
        elif rtype == "native_reader_record":
            storage=None
            if data["record_type"] in ("pdf_raw_vector_chunk","pdf_raw_text_chunk","pdf_authored_text_operand_chunk"):
                from src.engine.extractors.pdfium_vector_evidence import canonical
                from src.infra.persistence.native_payload_codec import encode_payload
                text=canonical(data["raw"])
                encoded=encode_payload(text,data["derivative_sha256"])
                logical=len(text.encode("utf-8"))
                storage=(int(isinstance(encoded,bytes)),logical,len(encoded) if isinstance(encoded,bytes) else logical)
            elif data["record_type"] in ("pdf_3d_model_node","pdf_3d_tessellation"):
                # Producer already emitted bounded canonical review-only record JSON.
                encoded=data["raw"]
            else:
                encoded=json.dumps(data["raw"],ensure_ascii=False,default=str)
            db.execute("INSERT INTO native_reader_records(run_id, file_version_id, ordinal, native_or_derivative_id, record_type, raw_json, derivative_sha256) VALUES (?,?,?,?,?,?,?)",
                       (data["run_id"],vid,data["ordinal"],data["native_or_derivative_id"],data["record_type"],encoded,data["derivative_sha256"]))
            return storage
        # Preserve every source XER row, separate from calculated projections.
        elif rtype == "p6_raw_row":
            fields=json.dumps(data["field_names"],ensure_ascii=False)
            values=json.dumps(data["field_values"],ensure_ascii=False)
            previous=db.execute(
                "SELECT source_table,field_names_json,field_values_json FROM p6_raw_rows WHERE file_version_id=? AND source_line=?",
                (vid,data["source_line"])).fetchone()
            if previous is not None and tuple(previous)!=(data["source_table"],fields,values):
                raise ValueError("Raw XER source line conflicts with previously captured evidence")
            db.execute(
                "INSERT OR IGNORE INTO p6_raw_rows(file_version_id,source_line,source_table,run_id,field_names_json,field_values_json) VALUES (?,?,?,?,?,?)",
                (vid,data["source_line"],data["source_table"],data["run_id"],fields,values))
        # P6 Logic
        elif rtype.startswith("p6_"):
            if rtype == "p6_project":
                 db.execute("INSERT OR REPLACE INTO p6_projects (p6_project_id, file_version_id, short_name, name, raw_json) VALUES (?, ?, ?, ?, ?)", (data.get("proj_id"), vid, data.get("proj_short_name"), data.get("proj_short_name"), json.dumps(data)))
            elif rtype == "p6_wbs":
                 db.execute("INSERT OR REPLACE INTO p6_wbs (wbs_id, file_version_id, p6_project_id, parent_wbs_id, code, name) VALUES (?, ?, ?, ?, ?, ?)", (data.get("wbs_id"), vid, data.get("proj_id"), data.get("parent_wbs_id"), data.get("wbs_short_name"), data.get("wbs_name")))
            elif rtype == "p6_activity":
                 total_float = data.get("total_float")
                 if total_float in (None, ""):
                     float_hours = data.get("total_float_hours") or data.get("total_float_hr_cnt")
                     try:
                         if float_hours not in (None, ""):
                             total_float = round(float(float_hours) / 8.0, 2)
                     except (TypeError, ValueError):
                         total_float = None
                 db.execute("INSERT OR REPLACE INTO p6_activities (activity_id, file_version_id, p6_project_id, wbs_id, code, name, start_date, finish_date, status_code, total_float, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (data.get("task_id"), vid, data.get("proj_id"), data.get("wbs_id") or "", data.get("task_code"), data.get("task_name"), data.get("target_start_date"), data.get("target_end_date"), data.get("status_code"), total_float, json.dumps(data)))
            elif rtype == "p6_relation":
                 pid = data.get("pred_task_id")
                 sid = data.get("task_id")
                 rel_type = data.get("pred_type")
                 lag = data.get("projection_lag",data.get("lag_hr_cnt",data.get("lag")))
                 relation_key = json.dumps(
                     {
                         "pred_task_id": pid,
                         "task_id": sid,
                         "pred_type": rel_type,
                         "lag": lag,
                     },
                     sort_keys=True,
                     ensure_ascii=False,
                 )
                 relation_digest = hashlib.sha1(relation_key.encode("utf-8")).hexdigest()[:12]
                 rel_id = f"{pid}_{sid}_{relation_digest}"
                 db.execute(
                     "INSERT OR REPLACE INTO p6_relations (relation_id, file_version_id, p6_project_id, pred_activity_id, succ_activity_id, rel_type, lag) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (rel_id, vid, data.get("projection_project_id",data.get("proj_id")), pid, sid, rel_type, lag),
                 )

        # IFC Logic
        elif rtype == "ifc_project":
             db.execute("INSERT OR REPLACE INTO ifc_projects (global_id, file_version_id, name, phase, raw_metadata_json) VALUES (?, ?, ?, ?, ?)",
                        (data["GlobalId"], vid, data["Name"], data.get("Phase"),json.dumps({"schema":data.get("Schema"),"raw_units":data.get("Units"),"quantity_status":"RAW_SOURCE_NOT_VALIDATED"})))
        elif rtype == "ifc_spatial":
             db.execute("INSERT OR REPLACE INTO ifc_spatial_structure (element_id, file_version_id, entity_type, name,parent_id) VALUES (?, ?, ?, ?, ?)", (data["GlobalId"], vid, data["EntityType"], data["Name"],data.get("ParentId")))
        elif rtype == "ifc_element_metadata":
             element_id = data.get("ElementId")
             if not element_id:
                 logger.warning("[ExtractJob] Skipping IFC element metadata without ElementId: %s", data)
                 return
             existing = db.execute(
                 "SELECT raw_properties_json FROM ifc_elements WHERE element_id=? AND file_version_id=?",
                 (element_id, vid),
             ).fetchone()
             raw_properties = {}
             if existing and existing["raw_properties_json"]:
                 try:
                     raw_properties = json.loads(existing["raw_properties_json"]) or {}
                 except Exception:
                     raw_properties = {"_previous_raw": existing["raw_properties_json"]}
             pset_name = data.get("PSetName") or "Properties"
             raw_properties[pset_name] = {
                 "properties": data.get("Properties", {}),
                 "is_quantity": data.get("IsQuantity", False),
             }
             # Keep native instance attributes alongside, never inside, the
             # type/property-set values. The enclosing element row binds the
             # evidence to its exact archived source version.
             if "NativeAttributes" in data:
                 raw_properties[pset_name]["native_attributes"] = data["NativeAttributes"]
                 raw_properties[pset_name]["native_attribute_source"] = data.get("NativeAttributeSource", {})
             if "NativeQuantityEvidence" in data:
                 raw_properties[pset_name]["native_quantity_evidence"] = data["NativeQuantityEvidence"]
             if "NativeSpaceEvidence" in data:
                 raw_properties[pset_name]["native_space_evidence"] = data["NativeSpaceEvidence"]
             if "NativeDoorEvidence" in data:
                 raw_properties[pset_name]["native_door_evidence"] = data["NativeDoorEvidence"]
             if "NativeComponentTypeEvidence" in data:
                 raw_properties[pset_name]["native_component_type_evidence"] = data["NativeComponentTypeEvidence"]
             if "NativeGeometryEvidence" in data:
                 raw_properties[pset_name]["native_geometry_evidence"] = data["NativeGeometryEvidence"]
             db.execute(
                 "INSERT OR REPLACE INTO ifc_elements (element_id, file_version_id, spatial_container_id, entity_type, name, tag, raw_properties_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (
                     element_id,
                     vid,
                     data.get("SpatialContainerId"),
                     data.get("EntityType"),
                     data.get("Name"),
                     data.get("Tag"),
                     json.dumps(raw_properties),
                 ),
             )
        elif rtype == "ifc_connection":
             element1 = data.get("Element1Id")
             element2 = data.get("Element2Id")
             if not element1 or not element2:
                 logger.warning("[ExtractJob] Skipping IFC connection without both endpoint ids: %s", data)
                 return
             link_id = f"ifc_conn_{vid}_{element1}_{element2}"
             db.execute(
                 "INSERT OR REPLACE INTO links (link_id, project_id, link_type, from_kind, from_id, to_kind, to_id, status, confidence, method_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (
                     link_id,
                     self.project_id,
                     "ifc.connection",
                     "ifc_element",
                     element1,
                     "ifc_element",
                     element2,
                     "CANDIDATE",
                     1.0,
                     "ifc_extractor_v1",
                     db._ts(),
                 ),
             )
             
        # Register Logic
        elif rtype == "register_row":
            row_id = f"row_{vid}_{data['sheet_name']}_{data['row_index']}"
            db.execute(
                "INSERT OR REPLACE INTO register_rows (row_id, file_version_id, sheet_name, row_index, raw_data_json) VALUES (?, ?, ?, ?, ?)",
                (row_id, vid, data["sheet_name"], data["row_index"], json.dumps(data["content"], ensure_ascii=False, default=str))
            )

        # Field Logic
        elif rtype == "field_request":
             db.execute(
                """INSERT OR REPLACE INTO field_requests 
                   (request_id, file_version_id, req_type, discp_code, location_text, status, inspection_date, raw_vlm_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (data["request_id"], vid, data["type"], data["discp_code"], data["location_text"], data["status"], data["inspection_date"], json.dumps(data.get("raw_json", {})))
             )
             
        # PDF Logic (NEW)
        elif rtype == "pdf_page":
            pg_id = f"pg_{vid}_{data['page_no']}"
            # Native PDF returns JSON text; other deterministic extractors
            # return structured metadata. SQLite requires a serialized value.
            metadata = data["metadata"]
            if not isinstance(metadata, str):
                metadata = json.dumps(metadata, ensure_ascii=False)
            db.execute(
                "INSERT OR REPLACE INTO pdf_pages (page_id, file_version_id, page_no, text_content, metadata_json) VALUES (?, ?, ?, ?, ?)",
                (pg_id, vid, data["page_no"], data["text_content"], metadata)
            )
            
            # Bridge to V01 Page Analysis Layer 
            # This ensures 'PageAnalyzer' (VLM-based) can find the pages to process.
            from src.domain.models.page_record import PageRecord
            page_rec = PageRecord(
                doc_id=doc_id,
                page_index=data["page_no"] - 1,
                py_text=data["text_content"],
                py_text_len=len(data["text_content"]),
                py_text_extracted=True,
                updated=db._ts()
            )
            if self._is_current_document(db, doc_id):
                db.upsert_page(page_rec)
        elif rtype == "doc_classification":
            cls_id = f"cls_{vid}"
            db.execute(
                "INSERT OR REPLACE INTO doc_classifications (class_id, file_version_id, doc_type, confidence, keywords_json) VALUES (?, ?, ?, ?, ?)",
                (cls_id, vid, data["doc_type"], data["confidence"], json.dumps(data.get("keywords_found", [])))
            )
        
        # Doc Blocks Logic (NEW - for RAG)
        elif rtype == "doc_blocks":
            doc_id = data.get("doc_id")
            blocks = data.get("blocks", [])
            if doc_id and self._is_current_document(db, doc_id):
                db.insert_doc_blocks(
                    doc_id=doc_id,
                    blocks=blocks,
                    source_type="pdf",file_version_id=self.file_version_id
                )
                logger.info(f"Inserted {len(blocks)} blocks for doc {doc_id}")

        # CAD/DXF Logic — deterministic evidence staging
        elif rtype.startswith("dxf_"):
            self._insert_cad_record(db, vid, doc_id, rtype, data)

    def _insert_cad_record(self, db, vid: str, doc_id: str, rtype: str, data: Dict[str, Any]) -> None:
        """Persist a single CAD evidence record into the appropriate table.

        Tables:
          cad_drawings   – one row per file_version (drawing metadata)
          cad_layers     – one row per layer per file_version (UNIQUE on fv+name)
          cad_entities   – one row per entity per file_version (UNIQUE on fv+handle)
          cad_blocks     – one row per block definition per file_version
          cad_text_annotations – TEXT/MTEXT records keyed by handle
          cad_dimensions – DIMENSION records keyed by handle
        """
        try:
            if rtype == "dxf_drawing":
                db.execute(
                    """INSERT OR REPLACE INTO cad_drawings
                       (drawing_id, file_version_id, drawing_version, created_at, modified_at,
                        units, modelspace_entity_count, total_entity_types,
                        entity_type_counts_json, layout_count, layout_names_json,
                        layer_count, extents_min_x, extents_min_y, extents_max_x, extents_max_y,
                        cap_reached, raw_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_dwg_{vid}", vid,
                        data.get("drawing_version"), data.get("created"), data.get("modified"),
                        data.get("units"),
                        data.get("modelspace_entity_count"), data.get("total_entity_types"),
                        json.dumps(data.get("entity_type_counts", {}), ensure_ascii=False),
                        data.get("layout_count"),
                        json.dumps(data.get("layout_names", []), ensure_ascii=False),
                        data.get("layer_count"),
                        (data.get("extents") or {}).get("min_x"),
                        (data.get("extents") or {}).get("min_y"),
                        (data.get("extents") or {}).get("max_x"),
                        (data.get("extents") or {}).get("max_y"),
                        1 if data.get("cap_reached") else 0,
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype == "dxf_layer":
                db.execute(
                    """INSERT OR REPLACE INTO cad_layers
                       (layer_id, file_version_id, layer_name, color, linetype,
                        frozen, locked, on_flag, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_lyr_{vid}_{data['layer_name']}", vid,
                        data["layer_name"], data.get("color"), data.get("linetype"),
                        1 if data.get("frozen") else 0,
                        1 if data.get("locked") else 0,
                        1 if data.get("on") else 0,
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype == "dxf_entity":
                handle = data.get("handle", "")
                if not handle:
                    return  # skip entities without stable handles
                db.execute(
                    """INSERT OR REPLACE INTO cad_entities
                       (entity_id, file_version_id, handle, entity_type, layer, layout,
                        source_file, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_ent_{vid}_{handle}", vid, handle,
                        data.get("entity_type", rtype.replace("dxf_", "")),
                        data.get("layer", "0"), data.get("layout", "modelspace"),
                        data.get("source_file"),
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype == "dxf_block":
                name = data.get("block_name", "")
                if not name:
                    return
                db.execute(
                    """INSERT OR REPLACE INTO cad_blocks
                       (block_id, file_version_id, block_name, entity_count,
                        insert_references, is_xref, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_blk_{vid}_{name}", vid, name,
                        data.get("entity_count", 0),
                        data.get("insert_references", 0),
                        1 if data.get("is_xref") else 0,
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype in ("dxf_text", "dxf_mtext"):
                handle = data.get("handle", "")
                if not handle:
                    return
                db.execute(
                    """INSERT OR REPLACE INTO cad_text_annotations
                       (annotation_id, file_version_id, handle, entity_type, layer,
                        text_content, x, y, z, rotation_deg, height, width,
                        text_length, source_file, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_txt_{vid}_{handle}", vid, handle,
                        data.get("entity_type", rtype.replace("dxf_", "")),
                        data.get("layer", "0"),
                        data.get("text"), data.get("x"), data.get("y"), data.get("z"),
                        data.get("rotation_deg"), data.get("height"), data.get("width"),
                        data.get("text_length"), data.get("source_file"),
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype == "dxf_dimension":
                handle = data.get("handle", "")
                if not handle:
                    return
                db.execute(
                    """INSERT OR REPLACE INTO cad_dimensions
                       (dimension_id, file_version_id, handle, layer, dimension_type,
                        dimtype_code, measurement,
                        defpoint_x, defpoint_y, defpoint_z,
                        defpoint2_x, defpoint2_y, defpoint2_z,
                        text_override, dimstyle, source_file, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_dim_{vid}_{handle}", vid, handle,
                        data.get("layer", "0"),
                        data.get("dimension_type"), data.get("dimtype_code"),
                        data.get("measurement"),
                        data.get("defpoint_x"), data.get("defpoint_y"), data.get("defpoint_z"),
                        data.get("defpoint2_x"), data.get("defpoint2_y"), data.get("defpoint2_z"),
                        data.get("text_override"), data.get("dimstyle"),
                        data.get("source_file"),
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            elif rtype == "dxf_unsupported":
                # Unsupported entity summary — stored as a single aggregated row
                etype = data.get("entity_type", "UNKNOWN")
                count = data.get("count", 1)
                db.execute(
                    """INSERT OR REPLACE INTO cad_entities
                       (entity_id, file_version_id, handle, entity_type, layer, layout,
                        source_file, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_unsup_{vid}_{etype}", vid, f"__unsupported__{etype}",
                        f"UNSUPPORTED:{etype}", "0", "summary",
                        data.get("source_file"),
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

            else:
                # Catch-all for any other dxf_* record type (LINE, CIRCLE, ARC, etc.)
                handle = data.get("handle", "") or f"no-handle-{hash(rtype + json.dumps(data, sort_keys=True)) & 0xFFFFFFFF:08x}"
                db.execute(
                    """INSERT OR REPLACE INTO cad_entities
                       (entity_id, file_version_id, handle, entity_type, layer, layout,
                        source_file, raw_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        f"cad_ent_{vid}_{handle}", vid, handle,
                        data.get("entity_type", rtype.replace("dxf_", "")),
                        data.get("layer", "0"),
                        data.get("layout", "modelspace"),
                        data.get("source_file"),
                        json.dumps(data, ensure_ascii=False),
                    ),
                )

        except Exception as exc:
            logger.warning("[ExtractJob] CAD record insertion failed for %s: %s", rtype, exc, exc_info=True)
