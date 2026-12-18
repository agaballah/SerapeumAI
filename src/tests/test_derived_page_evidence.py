"""Deterministic contract fixture: no real model, no Chroma installation."""
import hashlib
from pathlib import Path
from unittest.mock import patch
import pytest
from src.analysis_engine.page_analysis import PageAnalyzer
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.services.derived_page_evidence import read_version,read_current,persist_page,source_pages
from src.application.services.file_inspector_presentation import build_file_inspector_payload
from src.application.services.vision_vector_service import VisionVectorService
from src.application.services.rag_service import RAGService
from src.tests.test_model_independent_sync import create_manager,completed,until,make_pdf
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import resolve_archive


class SyntheticModel:
    def __init__(self):
        self.prompts=[]
    def chat_json(self,**kwargs):
        self.prompts.append(kwargs["user"])
        marker="OLD" if "45 square meters" in kwargs["user"] else "NEW"
        return {"summary":marker+" synthetic review only, not an engineering fact",
                "type":"specification","entities":[],"relationships":[]}


class Cache:
    _initialized=True
    def __init__(self):
        self.hits=[]
    def add_texts(self,texts,metadatas,ids):
        self.hits=[{"text":t,"metadata":m,"id":i,"score":0.8} for t,m,i in zip(texts,metadatas,ids)]
        return True
    def similarity_search(self,*a,**kwargs):
        return self.hits


def test_exact_derived_receipt_cannot_mutate_parser_or_reuse_unbound_or_old(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    path=tmp_path/"Scope.pdf"
    make_pdf(path,45)
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            manager.submit(IngestFileJob("old","offline",str(path)))
            until(lambda:completed(db,1),timeout=120)
            doc=db.execute("SELECT doc_id FROM documents WHERE file_hash=?",(old,)).fetchone()[0]
            db.execute("UPDATE pages SET vision_detailed='POISON-UNBOUND',page_summary_short='POISON-SUMMARY' WHERE doc_id=?",(doc,))
            db.commit()
            original_pages=db.list_pages(doc)
            assert "POISON-SUMMARY" not in build_file_inspector_payload(db,file_version_id=old)["ai_output_only"]
            svc=VisionVectorService(db)
            with patch("src.application.services.vision_vector_service.VectorStore",side_effect=AssertionError("No cache load for unbound data")):
                assert svc.index_vision_for_document(doc)==0
            fake=SyntheticModel()
            analyzer=PageAnalyzer(db,fake)
            analyzer.bind_source("offline",doc,old,{"resolved_model":"synthetic-test","mode":"fixture"})
            analyzer.analyze_document_pages(doc)
            rows=read_version(db,"offline",old)
            assert rows and all(r["status"]=="AI_REVIEW_ONLY" for r in rows)
            assert all(r["source_sha256"]==old for r in rows)
            assert db.list_pages(doc)==original_pages
            assert fake.prompts and all("POISON" not in p for p in fake.prompts)
            assert "OLD synthetic review" in build_file_inspector_payload(db,file_version_id=old)["ai_output_only"]
            assert "synthetic review" not in RAGService(db).retrieve_context("synthetic review")
            cache=Cache()
            svc.vector_store=cache
            assert svc.index_vision_for_document(doc)>0
            assert svc.search_review_only("offline","review")
            real_hits=list(cache.hits)
            # A cache score or matching source metadata cannot authorize fabricated text.
            cache.hits=[{**real_hits[0],"text":"POISON-CACHE"}, {"id":"legacy","text":"POISON-LEGACY","metadata":{}}]
            assert not svc.search_review_only("offline","review")
            cache.hits=real_hits
            path.unlink()
            make_pdf(path,125)
            new=hashlib.sha256(path.read_bytes()).hexdigest()
            manager.submit(IngestFileJob("new","offline",str(path)))
            until(lambda:completed(db,2),timeout=120)
            new_doc=db.execute("SELECT doc_id FROM documents WHERE file_hash=?",(new,)).fetchone()[0]
            assert not read_current(db,"offline")
            assert not svc.search_review_only("offline","review")
            assert "OLD synthetic review" in build_file_inspector_payload(db,file_version_id=old)["ai_output_only"]
            assert "OLD synthetic review" not in build_file_inspector_payload(db,file_version_id=new)["ai_output_only"]
            with pytest.raises(ValueError,match="superseded"):
                persist_page(db,project_id="offline",doc_id=doc,version=old,page_no=rows[0]["page_no"],
                             input_sha256=rows[0]["input_sha256"],model_receipt={"model":"fixture"},result={"summary":"stale"},analysis_status="success")
            # New source has independent derived identity; unknown model explicitly held.
            pages=source_pages(db,"offline",new_doc,new)
            persist_page(db,project_id="offline",doc_id=new_doc,version=new,page_no=pages[0]["page_index"]+1,
                         input_sha256=pages[0]["input_sha256"],model_receipt={},result={"summary":"UNVERIFIED RECEIPT"},analysis_status="success")
            assert read_version(db,"offline",new)[0]["status"]=="AI_PARTIAL_HOLD"
            assert svc.index_vision_for_project("offline")["pages"]==0
            assert not svc.search_review_only("foreign","review")
            reg=db.execute("SELECT sha256,archive_relpath FROM file_versions WHERE file_version_id=?",(old,)).fetchone()
            archive=resolve_archive(db.root_dir,reg[0],reg[1]); saved=archive.read_bytes()
            archive.write_bytes(b"deliberate synthetic damage")
            assert not read_version(db,"offline",old)
            assert "OLD synthetic review" not in build_file_inspector_payload(db,file_version_id=old)["ai_output_only"]
            archive.write_bytes(saved)
            assert read_version(db,"offline",old)
            print("DERIVED_RECEIPT: real parser inputs, non-governing fixture model, untouched native projection, version isolation, poisoned cache held, unknown model held, archive corruption held")
    finally:
        manager.stop()
        db.close_all_connections()
