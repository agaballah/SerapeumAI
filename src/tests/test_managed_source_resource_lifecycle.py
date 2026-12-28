"""Managed lifecycle controls, exact native-source fixture with explicit model test double.

No live model, hardware, or installed Windows acceptance is claimed.
"""
import hashlib,json,threading,time,os
from pathlib import Path
from unittest.mock import patch
import pytest

from src.infra.services import managed_runtime as runtime

class _Child:
    def __init__(self):self.exit=None
    def poll(self):return self.exit
    def terminate(self):self.exit=0
    def wait(self,timeout=None):return self.exit

class _Session(runtime.ManagedRuntime):
    def __init__(self,root,events):
        super().__init__(root);self.events=events;self.starts=0
    def start(self,timeout=120):
        self._restart_permitted=False
        self.starts+=1;self.events.append(("start",self.starts))
        self.ready=True;self.process=_Child()
        self.url=f"http://127.0.0.1:{19000+self.starts}"
        self.token=f"fixture-token-{self.starts}";self.context_tokens=8192
    def stop(self):
        if self.is_live():self.events.append(("stop",self.starts))
        super().stop()

def test_startup_lazy_registration_and_exclusive_source_inference_lease(tmp_path,monkeypatch):
    events=[];active=_Session(tmp_path,events)
    monkeypatch.setattr(runtime,"_SESSION",None)
    monkeypatch.setattr(runtime,"ManagedRuntime",lambda root:active)
    (tmp_path/runtime.MARKER).write_text("test")
    # This is a process lifecycle fixture, not a model-artifact verification.
    monkeypatch.setattr(runtime,"_payload_shape",lambda root:None)
    assert runtime.start_if_required(tmp_path) is active
    assert not active.is_live() and active.can_start_or_live() and active.starts==0
    with runtime.deterministic_phase():assert not active.is_live()
    with runtime.inference_phase():
        assert active.is_live() and active.starts==1
        token=active.token
        attempted=threading.Event();entered=threading.Event()
        def worker():
            attempted.set()
            with runtime.deterministic_phase():
                assert not active.is_live();entered.set()
        thread=threading.Thread(target=worker);thread.start()
        assert attempted.wait(1) and not entered.wait(.15)
    assert entered.wait(1);thread.join(1)
    assert not active.is_live() and active.can_start_or_live()
    with runtime.deterministic_phase():pass
    assert active.starts==1
    with runtime.inference_phase():
        assert active.starts==2 and active.token!=token
    active.process.exit=1
    with pytest.raises(RuntimeError,match="No external fallback"):
        with runtime.inference_phase():pass
    assert active.starts==2 and not active.can_start_or_live()
    runtime.stop_session()
    assert events==[("start",1),("stop",1),("start",2)]

def test_managed_queue_primary_first_and_failure_does_not_retry(tmp_path):
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.jobs.job_queue import SQLiteJobQueue
    from src.application.jobs.analyze_doc_job import AnalyzeDocJob
    from src.application.jobs.extract_job import ExtractJob
    db=DatabaseManager(str(tmp_path),project_id="p");db.upsert_project(project_id="p",name="p",root=str(tmp_path))
    q=SQLiteJobQueue(db);q.register_job_type(AnalyzeDocJob);q.register_job_type(ExtractJob)
    q.enqueue(AnalyzeDocJob("semantic","p","doc",file_version_id="v0"),model_ready=False)
    q.enqueue(AnalyzeDocJob("recover","p","doc",file_version_id="v1",source_recovery_only=True),model_ready=False)
    q.enqueue(ExtractJob("extract","p","v2"),model_ready=False)
    assert q.pick_next("p",model_ready=False,managed_recovery=True,managed_recovery_ready=True).job_id=="extract"
    q.mark_completed("extract",{})
    assert q.pick_next("p",model_ready=False,managed_recovery=True,managed_recovery_ready=True).job_id=="recover"
    q.mark_deferred("recover","Local runtime preflight failed: insufficient RAM")
    assert q.pick_next("p",model_ready=False,managed_recovery=True,managed_recovery_ready=False) is None
    assert q.qualify_pending_source_recovery("p","v0")
    assert q.pick_next("p",model_ready=False,managed_recovery=True,managed_recovery_ready=False).job_id=="semantic"
    q.mark_deferred("semantic","Local runtime preflight failed: insufficient RAM")
    assert q.pick_next("p",model_ready=False,managed_recovery=True,managed_recovery_ready=False) is None
    db.close_all_connections()

@pytest.mark.skipif(not os.environ.get("SERAPEUM_LIVE_RECOVERY_PPTX"),reason="Exact independent native source not staged")
def test_actual_mount_automatic_source_recovery_model_fixture(tmp_path,monkeypatch):
    import shutil
    from src.tests.test_project_intake import mount
    from src.application.services.source_recovery import OFFICE_PICTURE_CUSTODY,_source
    from src.application.services.office_picture_source_review import old_receipts
    from src.infra.services.document_reader_process import execute_reader
    from src.tests.test_model_independent_sync import until
    root=tmp_path/"Project";root.mkdir()
    ppt=root/"MARAD-original.pptx";shutil.copyfile(os.environ["SERAPEUM_LIVE_RECOVERY_PPTX"],ppt)
    sha=hashlib.sha256(ppt.read_bytes()).hexdigest()
    assert sha=="e967f6cf367f2f41c762555abd65f5bf5da6e0bce73d135425bddd4f096311b1"
    # A second complete native document proves deterministic primary/fact work
    # precedes model selection, independently of the controlled legacy gap.
    docx_path=os.environ.get("SERAPEUM_PUBLIC_MODEL_DOCX")
    if docx_path:
        doc=root/"CEQUAL-original.docx";shutil.copyfile(docx_path,doc)
        doc_sha=hashlib.sha256(doc.read_bytes()).hexdigest()
        assert doc_sha=="8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121"
    else:
        txt=root/"scope.txt";txt.write_text("Independent review source: scope is existing site works.")
        doc_sha=None
    events=[];active=_Session(tmp_path,events)
    monkeypatch.setattr(runtime,"_SESSION",active)
    def protected(route,source,context,**kw):
        assert not active.is_live(),"protected worker overlaps resident model"
        events.append(("reader",route,kw.get("operation") is not None,"on_stage" in context))
        if route in ("pptx","word") and "on_stage" in context:kw["include_appenders"]=False
        return execute_reader(route,source,context,**kw)
    from src.application.jobs.build_facts_job import BuildFactsJob
    original_build=BuildFactsJob.run
    def build(job,context):
        assert not active.is_live(),"fact builder overlaps managed resident weights"
        if doc_sha and job.snapshot_id==doc_sha:
            ident,_,_=_source(context["db"],doc_sha)
            receipt,records,rid=old_receipts(context["db"],ident)
            assert rid and receipt["counts"]=={"MEDIA":1,"PICTURE":1,"UNMAPPED_RELATIONSHIP":0},"fact job precedes actual raw receipt"
        events.append(("fact",job.snapshot_id))
        return original_build(job,context)
    class Selector:
        def __init__(self,**kw):pass
        def verify_runtime_ready(self,**kw):
            with runtime.inference_phase():assert active.is_live()
            return {"ok":True}
        def chat_json(self,**kw):
            with runtime.inference_phase():
                assert kw["enforce_transport_schema"] and OFFICE_PICTURE_CUSTODY in kw["schema"]["properties"]["skill"]["enum"]
                events.append(("selector_fixture",OFFICE_PICTURE_CUSTODY))
                return {"skill":OFFICE_PICTURE_CUSTODY,"source":"S1"}
    with patch("src.infra.services.document_reader_process.execute_reader",side_effect=protected), \
         patch("src.application.jobs.analyze_doc_job.LLMService",Selector), \
         patch.object(BuildFactsJob,"run",build), \
         patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
         patch("socket.socket.connect",side_effect=AssertionError("No network in controlled model fixture")):
        db,m,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==2
            def done():
                rows=[tuple(r) for r in db.execute("SELECT type_name,status FROM job_queue")]
                return rows if sum(x==("EXTRACT","COMPLETED") for x in rows)==2 and sum(x==("ANALYZE_DOC","COMPLETED") for x in rows)==(2 if doc_sha else 1) and not any(x[1] in ("RUNNING","PENDING") for x in rows) else None
            rows=until(done,timeout=90)
            assert not any(s=="FAILED" for _,s in rows),rows
            ident,_,_=_source(db,sha);receipt,records,rid=old_receipts(db,ident)
            assert rid and receipt["counts"]=={"MEDIA":8,"PICTURE":40,"UNMAPPED_RELATIONSHIP":0}
            extract_indices=[i for i,e in enumerate(events) if e[0]=="reader" and e[3]]
            start_idx=next(i for i,e in enumerate(events) if e[0]=="start")
            assert len(extract_indices)==2 and max(extract_indices)<start_idx,events
            assert active.starts==(2 if doc_sha else 1) and not active.is_live(),events
            assert sum(e[0]=="selector_fixture" for e in events)==(2 if doc_sha else 1),events
            if doc_sha:
                assert ("fact",doc_sha) in events
                assert db.execute("SELECT COUNT(*) FROM job_queue WHERE type_name='BUILD_FACTS' AND status='COMPLETED' AND json_extract(payload_json,'$.snapshot_id')=?",(doc_sha,)).fetchone()[0]==1
            assert scanner.scan()["queued"]==0
            assert old_receipts(db,ident)[2]==rid
            assert hashlib.sha256(ppt.read_bytes()).hexdigest()==sha
            # Existing backup/restore route. Current raw receipts, source
            # identity and queue must survive without new model calls.
            from src.application.services.project_backup import create_backup,restore_backup
            scanner.close();m.stop(cancel_incomplete=False)
            parent=tmp_path/"backups";parent.mkdir();backup=create_backup(root,db.db_path,parent)
            db.close_all_connections()
            root.rename(tmp_path/"BeforeRestore")
            restore_backup(backup,root)
            starts=active.starts;db,m,scanner=mount(root)
            assert scanner.scan()["queued"]==0
            restored,_,_=_source(db,sha);assert old_receipts(db,restored)[2]==rid
            assert active.starts==starts
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            from types import SimpleNamespace
            from src.application.services.mounted_chat_runtime import run_mounted_chat_query
            ctl=SimpleNamespace(active_project_id=root.name,project_root=str(root),db=db,global_db=None,job_manager=m,
                workspace_chat_mode="REVIEW_ONLY",orchestrator=SimpleNamespace(llm=Selector()))
            answer=run_mounted_chat_query(ctl,"Review original embedded picture custody.",selected_paths=[str(ppt)])
            assert answer["mode"]=="answered" and answer["can_govern_truth"] is False
            negative=run_mounted_chat_query(ctl,"Approve quantities inferred from the embedded image.",selected_paths=[str(ppt)])
            assert negative["mode"]=="refused" and active.starts==starts
            assert not m.is_interactive_active(), "Interactive request lease leaked"
        finally:scanner.close();m.stop(cancel_incomplete=False);db.close_all_connections()

def test_existing_llm_service_rebinds_new_authenticated_loopback_session(tmp_path,monkeypatch):
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from src.infra.adapters.llm_service import LLMService
    from src.utils.hardening import llm_circuit,CircuitState
    seen=[]
    class Endpoint(_Session):
        def start(self,timeout=120):
            super().start(timeout)
            token=self.token;generation=self.starts
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*a):pass
                def reply(self,status,payload):
                    b=json.dumps(payload).encode();self.send_response(status)
                    self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
                def do_GET(self):
                    ok=self.headers.get("Authorization")=="Bearer "+token;seen.append((generation,self.path,ok))
                    self.reply(200,{"data":[{"id":runtime.ALIAS}]}) if ok and self.path=="/v1/models" else self.reply(401 if not ok else 404,{})
                def do_POST(self):
                    ok=self.headers.get("Authorization")=="Bearer "+token;seen.append((generation,self.path,ok))
                    payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if ok and self.path=="/v1/chat/completions" and payload["model"]==runtime.ALIAS and payload["response_format"]["type"]=="json_schema":
                        self.reply(200,{"choices":[{"message":{"content":json.dumps({"generation":generation})}}],"usage":{}})
                    else:self.reply(401 if not ok else 404,{})
            self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
            self.url=f"http://127.0.0.1:{self.server.server_port}"
            self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        def stop(self):
            super().stop()
            if getattr(self,"server",None):
                self.server.shutdown();self.server.server_close();self.thread.join(2);self.server=None
    active=Endpoint(tmp_path,[])
    monkeypatch.setattr(runtime,"_SESSION",active)
    class Config:
        def get_section(self,key):return runtime.apply_config({}).get(key,{})
        def get(self,key,default=None):
            data=runtime.apply_config({})
            for part in key.split("."):
                if not isinstance(data,dict):return default
                data=data.get(part,default)
            return data
    monkeypatch.setattr("src.infra.config.configuration_manager.get_config",lambda:Config())
    monkeypatch.setattr(llm_circuit,"state",CircuitState.CLOSED)
    monkeypatch.setattr(llm_circuit,"failure_count",0)
    service=LLMService()
    assert active.starts==0 and service.use_lm_studio
    schema={"type":"object","properties":{"generation":{"type":"integer"}},"required":["generation"],"additionalProperties":False}
    def call():return service.chat_json(system="Fixture",user="token test",schema=schema,enforce_transport_schema=True)
    try:
        assert call()=={"generation":1}
        url=active.url;token=active.token
        with runtime.deterministic_phase():assert not active.is_live()
        assert call()=={"generation":2}
        assert active.token!=token and service.lm_studio.url==active.url
        assert all(ok for _,path,ok in seen if path=="/v1/chat/completions")
        assert not any(path.startswith("/api/") for _,path,_ in seen)
        assert [g for g,path,_ in seen if path=="/v1/chat/completions"]==[1,2]
    finally:runtime.stop_session()

@pytest.mark.skipif(not os.environ.get("SERAPEUM_PUBLIC_MODEL_DOCX"),reason="Exact independent Word source not staged")
def test_managed_unavailable_source_hold_and_fresh_session_recovery(tmp_path,monkeypatch):
    import shutil
    from src.tests.test_project_intake import mount
    from src.tests.test_model_independent_sync import until
    from src.application.services.source_recovery import OFFICE_PICTURE_CUSTODY,fact_stage,_source
    from src.application.services.office_picture_source_review import old_receipts
    from src.infra.services.document_reader_process import execute_reader
    root=tmp_path/"RecoverAfterHold";root.mkdir()
    doc=root/"CEQUAL-original.docx";shutil.copyfile(os.environ["SERAPEUM_PUBLIC_MODEL_DOCX"],doc)
    vid=hashlib.sha256(doc.read_bytes()).hexdigest()
    assert vid=="8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121"
    events=[]
    class Failed(_Session):
        def start(self,timeout=120):
            self.starts+=1;self._restart_permitted=False;self.reason="Not enough available RAM (controlled test hold)"
    failed=Failed(tmp_path,events);monkeypatch.setattr(runtime,"_SESSION",failed)
    def protected(route,source,context,**kw):
        assert not runtime.session().is_live()
        if route=="word" and "on_stage" in context:kw["include_appenders"]=False
        return execute_reader(route,source,context,**kw)
    class Selector:
        def __init__(self,**kw):pass
        def verify_runtime_ready(self,**kw):
            with runtime.inference_phase():return {"ok":True}
        def chat_json(self,**kw):
            with runtime.inference_phase():
                events.append(("selector_fixture",OFFICE_PICTURE_CUSTODY))
                return {"skill":OFFICE_PICTURE_CUSTODY,"source":"S1"}
    def complete(db):
        rows=[tuple(r) for r in db.execute("SELECT type_name,status FROM job_queue")]
        return rows if ("BUILD_FACTS","COMPLETED") in rows and not any(s in ("PENDING","RUNNING") for _,s in rows) else None
    with patch("src.infra.services.document_reader_process.execute_reader",side_effect=protected), \
         patch("src.application.jobs.analyze_doc_job.LLMService",Selector), \
         patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
         patch("socket.socket.connect",side_effect=AssertionError("No network in controlled selector fixture")):
        db,m,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            jobs=until(lambda:complete(db),timeout=80)
            assert ("ANALYZE_DOC","DEFERRED") in jobs and failed.starts==1, jobs
            assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==1
            assert fact_stage(db,vid)["status"]=="SOURCE_RECOVERY_DISPOSITION_RECORDED"
            before=db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
            assert scanner.scan()["queued"]==0
            assert failed.starts==1 and db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==before
            scanner.close();m.stop(cancel_incomplete=False);db.close_all_connections()
            # A fresh app session permits one new managed recovery attempt,
            # using original version/run and its held prior disposition.
            good=_Session(tmp_path,events);monkeypatch.setattr(runtime,"_SESSION",good)
            db,m,scanner=mount(root)
            assert scanner.scan()["queued"]==0
            jobs=until(lambda:complete(db) if db.execute("SELECT COUNT(*) FROM job_queue WHERE type_name='ANALYZE_DOC' AND status='COMPLETED'").fetchone()[0]==1 else None,timeout=80)
            ident,_,_=_source(db,vid);receipt,_,rid=old_receipts(db,ident)
            assert rid and receipt["counts"]=={"MEDIA":1,"PICTURE":1,"UNMAPPED_RELATIONSHIP":0}
            assert good.starts==1 and not good.is_live()
            assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==1
            assert sum(e[0]=="selector_fixture" for e in events)==1
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        finally:scanner.close();m.stop(cancel_incomplete=False);db.close_all_connections()
